// The film, with no page: the Timeline's state and selection. A view (the Studio's editor, the node's face)
// subscribes to it and draws what it reports. Nothing here, or in anything this imports, touches the page.
// host: read() -> JSON text, write(text, typing), context() -> carried frames, connected() -> {images, audios},
// queue(count, box?, bridge?), changed() after every edit.
import * as model from './h3c_timeline_model.mjs?v=c5490aeac5c2';
import * as tracks from './h3c_tracks.mjs?v=b9e1a5596ac8';
import {syncTargets, adoptEndpointGuides} from './h3c_shot_preview.mjs?v=c5490aeac5c2';

import {followNote} from './h3c_take_rules.mjs?v=395cc85b2f3d';

// A clip Render skips: it has a saved take, current or outdated.
export function hasTake(status) {
  return status?.status === 'done' || status?.status === 'outdated';
}

// How long typing pauses before views redraw the whole film; drawing a long Timeline on every key lags the keyboard.
export const TYPING_PAUSE = 200;

// The fields a view reads and writes through the core. The Studio's editor forwards each of these names to it.
export const CORE_FIELDS = ['host', 'state', 'selected', 'selectionAnchor', 'selectedIds', 'picked', 'selectedShot',
  'status', 'statusById', 'bridgeById', 'lastGoodStatus', 'stale', 'queuing', 'queueBatch', 'followNote',
  'typingTimer', 'editRevision'];

export class FilmCore {
  // parse: false makes an empty film without reading the host, for a view that fills the fields itself.
  constructor(host = null, {parse = true} = {}) {
    this.host = host;
    this.state = model.parseState(parse ? host.read() : '{}');
    this.selected = 0;
    this.selectionAnchor = 0;
    this.selectedIds = new Set(this.state.boxes[0] ? [this.state.boxes[0].id] : []);
    this.picked = null;
    this.selectedShot = 1;
    this.status = null;
    this.statusById = new Map();
    this.bridgeById = new Map();
    this.lastGoodStatus = null;
    this.stale = true;
    this.queuing = false;
    this.queueBatch = false;
    this.followNote = '';
    this.typingTimer = null;
    this.editRevision = 0;
    // Why the last seed typed was refused, or ''.
    this.seedError = '';
    // How the core asks a yes-or-no question; the view on screen replaces it. With no view the answer is no.
    this.ask = () => false;
    this.listeners = new Set();
    this.guards = new Set();
  }

  // listener(event) hears every change. Returns the function that stops it.
  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  // Every listener hears the event even when one throws; the first error is thrown after the last listener, so a
  // view that fails to draw still stops the edit that caused it.
  emit(event) {
    let failed = false, error;
    for (const listener of [...this.listeners]) {
      try {
        listener(event);
      } catch (caught) {
        if (!failed) { failed = true; error = caught; }
      }
    }
    if (failed) throw error;
  }

  // guard() answers false while its view holds work the next edit would lose. Returns the function that removes it.
  addGuard(guard) {
    this.guards.add(guard);
    return () => this.guards.delete(guard);
  }

  ready() {
    for (const guard of [...this.guards]) if (guard() === false) return false;
    return true;
  }

  // The features this film needs that this Studio does not know; a film with any is read-only.
  get readOnly() {
    return model.unknownFeatures(this.state);
  }

  box() {
    return this.state.boxes[this.selected];
  }

  // The video of the selected clip a view edits: the clip itself, or one of its other videos.
  video() {
    const box = this.box();
    return box?.layers?.find((layer) => layer.id === this.picked) ?? box;
  }

  pickedLayer() {
    const video = this.video();
    return video && video !== this.box() ? video : null;
  }

  // Loading and writing. Views hear {kind: 'loading'} before the film is re-read, {kind: 'film', reload,
  // renderPanel} once the film changed (reload: everything may differ), and {kind: 'settled'} after the host was told.

  load() {
    this.editRevision=(this.editRevision??0)+1;
    this.emit({kind: 'loading'});
    this.state = model.parseState(this.host.read());
    syncTargets(this.state,this.host.context());
    // Endpoints adopted and Cast ids made e1-style are written back at once, before any status is read from the text.
    if (!this.readOnly.length && [this.adoptEndpoints(), model.renumberEntities(this.state)].some(Boolean)) this.save(model.serialize(this.state));
    this.selected = Math.min(this.selected, Math.max(0, this.state.boxes.length - 1));
    this.syncSelectedIds();
    this.stale = true;
    this.seedError = '';
    this.emit({kind: 'film', reload: true, renderPanel: true});
    this.emit({kind: 'settled'});
    this.host.loaded?.();
  }

  // An empty film gets its first clip. A film with lanes is its view's to start. Whether a clip was added.
  startIfEmpty() {
    if (this.state.boxes.length || this.readOnly.length || tracks.enabled(this.state)) return false;
    model.addBox(this.state, this.host.context());
    this.save(model.serialize(this.state));
    this.emit({kind: 'film', reload: true, renderPanel: true});
    return true;
  }

  contextChanged() {
    if (!this.readOnly.length) {
      const before = model.serialize(this.state);
      model.normalize(this.state, this.host.context());
      syncTargets(this.state,this.host.context());
      const after = model.serialize(this.state);
      if (after !== before) this.save(after);
    }
    this.emit({kind: 'film', reload: true, renderPanel: true});
  }

  // Every write of the Timeline text. One from a newer Studio is never written, since parseState drops what this
  // Studio doesn't know: the edit is undone from the node's text instead. Whether the text was written.
  save(text, typing = false) {
    if (!this.readOnly.length) {
      this.editRevision=(this.editRevision??0)+1;
      this.host.write(text, typing);
      return true;
    }
    this.state = model.parseState(this.host.read());
    syncTargets(this.state, this.host.context());
    this.selected = Math.min(this.selected, Math.max(0, this.state.boxes.length - 1));
    this.emit({kind: 'film', reload: true, renderPanel: true});
    return false;
  }

  // Converted clips keep one image per endpoint: free guides on their first/last frame become First/Last stills.
  adoptEndpoints() {
    let changed = false;
    this.state.boxes.forEach((box, index) => {
      if (box.flf_refmods && adoptEndpointGuides(this.state, index, this.host.context())) changed = true;
    });
    return changed;
  }

  // Writes the film and tells the views, then the host. renderPanel: false when the selected clip's fields
  // already show the edit (typing). Whether the film was written.
  commit(renderPanel = true) {
    clearTimeout(this.typingTimer);
    this.typingTimer = null;
    if (!this.writeState()) return false;
    this.stale = true;
    this.followNote = '';
    this.emit({kind: 'film', reload: false, renderPanel});
    this.host.changed();
    this.emit({kind: 'settled'});
    return true;
  }

  // A key typed into a text field: the Timeline text follows every key, and the rest of commit(), with the edit's
  // place in the undo history, waits for a pause.
  typed() {
    if (!this.writeState(true)) return;
    clearTimeout(this.typingTimer);
    this.typingTimer = setTimeout(() => this.commit(false), TYPING_PAUSE);
  }

  // Undo and Redo first take typing that hasn't paused yet, or they would step past it.
  flushTyping() {
    if (this.typingTimer != null) this.commit(false);
  }

  cancelPendingTyping() {
    if (this.typingTimer != null) {
      clearTimeout(this.typingTimer);
      this.typingTimer = null;
    }
  }

  writeState(typing = false) {
    this.adoptEndpoints();
    model.normalize(this.state, this.host.context());
    syncTargets(this.state,this.host.context());
    return this.save(model.serialize(this.state), typing);
  }

  // Keeps the selection inside the film: ids the film no longer has are dropped, and the selected clip is always one of them.
  syncSelectedIds() {
    this.selectedIds ??= new Set();
    const valid = new Set(this.state.boxes.map((box) => box.id));
    for (const id of [...this.selectedIds]) {
      if (!valid.has(id)) this.selectedIds.delete(id);
    }
    if (this.state.boxes.length) {
      this.selected = Math.max(0, Math.min(this.selected, this.state.boxes.length - 1));
      const cur = this.state.boxes[this.selected];
      if (cur && !this.selectedIds.size) this.selectedIds.add(cur.id);
    } else {
      this.selected = 0;
      this.selectedIds.clear();
    }
  }

  // Selection. Views hear {kind: 'selection', picked}: picked when only the video within the selected clip changed.

  select(index) {
    if (index !== this.selected && !this.ready()) return;
    if (this.selected !== index) {
      this.selectedShot = 1;
      this.picked = null;
    }
    this.selected = index;
    this.selectionAnchor = index;
    const box = this.state.boxes[index];
    this.selectedIds = box ? new Set([box.id]) : new Set();
    this.seedError = '';
    this.emit({kind: 'selection', picked: false});
  }

  selectClip(index, { shiftKey = false, ctrlKey = false, metaKey = false } = {}) {
    const box = this.state.boxes[index];
    if (!box) return;
    if (!shiftKey && !ctrlKey && !metaKey) return this.select(index);
    if (index !== this.selected && !this.ready()) return;
    this.syncSelectedIds();
    if (shiftKey) {
      const anchor = Math.max(0, Math.min(this.selectionAnchor ?? this.selected, this.state.boxes.length - 1));
      let ordered;
      if (tracks.enabled(this.state) && this.state.boxes[anchor]?.track === box.track) {
        ordered = tracks.trackIndices(this.state, index);
      } else {
        ordered = this.state.boxes.map((_, i) => i);
      }
      const posA = ordered.indexOf(anchor);
      const posB = ordered.indexOf(index);
      const lo = Math.min(posA, posB);
      const hi = Math.max(posA, posB);
      const next = new Set(ctrlKey || metaKey ? this.selectedIds : []);
      if (lo >= 0 && hi >= 0) {
        for (let p = lo; p <= hi; p += 1) next.add(this.state.boxes[ordered[p]].id);
      } else {
        next.add(box.id);
      }
      this.selectedIds = next;
      this.selected = index;
      this.selectedShot = 1;
      this.picked = null;
    } else {
      if (this.selectedIds.has(box.id)) {
        if (this.selectedIds.size > 1) {
          this.selectedIds.delete(box.id);
          if (this.selected === index) {
            const fallback = this.state.boxes.findIndex((b) => this.selectedIds.has(b.id));
            if (fallback >= 0) this.selected = fallback;
          }
        }
      } else {
        this.selectedIds.add(box.id);
        this.selected = index;
        this.selectionAnchor = index;
        this.selectedShot = 1;
        this.picked = null;
      }
    }
    this.seedError = '';
    this.emit({kind: 'selection', picked: false});
  }

  setSelectedIds(ids, primaryIndex = null) {
    const valid = new Set(this.state.boxes.map((b) => b.id));
    const filtered = [...ids].filter((id) => valid.has(id));
    if (!filtered.length) return;
    this.selectedIds = new Set(filtered);
    const nextPrimary = primaryIndex != null && primaryIndex >= 0 && primaryIndex < this.state.boxes.length
      ? primaryIndex
      : this.state.boxes.findIndex((b) => this.selectedIds.has(b.id));
    if (nextPrimary >= 0) {
      if (this.selected !== nextPrimary) {
        this.selectedShot = 1;
        this.picked = null;
      }
      this.selected = nextPrimary;
      this.selectionAnchor = nextPrimary;
    }
    this.seedError = '';
    this.emit({kind: 'selection', picked: false});
  }

  // Picks which video of the selected clip a view edits: the clip's own (its id) or one of its other videos.
  pick(id) {
    if (!this.ready()) return;
    this.picked = id === this.box()?.id ? null : id;
    this.emit({kind: 'selection', picked: true});
  }

  // Render status. Views hear {kind: 'status', stale}: stale when the status no longer matches the film.

  setStatus(status) {
    // A status request that fails or times out never hides saved takes: the clips the last good status showed are
    // still on disk, so they stay, with a note that status is unavailable.
    if (status && !status.ok && this.lastGoodStatus) {
      status = {...this.lastGoodStatus, unavailable: status.error};
    } else if (status?.ok) this.lastGoodStatus = status;
    this.status = status;
    this.statusById = new Map((status?.ok ? status.boxes : []).map((box) => [box.id, box]));
    this.bridgeById = new Map((status?.ok ? status.bridges ?? [] : []).map((item) => [item.box, item]));
    if (status?.followed?.length) this.followNote = followNote(this.state, status.followed);
    this.stale = false;
    this.emit({kind: 'status', stale: false});
  }

  // The status no longer matches the Timeline. It stays, marked stale, until the next one arrives: dropping it
  // would draw every clip without its take and then again with it.
  markStale() {
    if (this.stale) return;
    this.stale = true;
    this.emit({kind: 'status', stale: true});
  }

  statusOf(box) {
    return this.statusById.get(box.id);
  }

  bridgeStatusOf(id) {
    return this.bridgeById.get(id);
  }

  // The status of video `id` of `box`: the box's own, or one of its videos'.
  videoStatusOf(box, id) {
    const status = this.statusOf(box);
    return id === box.id ? status : status?.videos?.find((video) => video.id === id) ?? null;
  }

  isClipRendered(index) {
    const box = this.state?.boxes?.[index];
    if (!box) return false;
    const status = this.statusOf(box);
    if (status?.status === 'missing') return false;
    return hasTake(status) || Boolean(box.source_take) || Boolean(box.freeze);
  }
}
