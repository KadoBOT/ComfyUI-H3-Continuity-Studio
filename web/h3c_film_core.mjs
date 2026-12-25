// The film, with no page: the Timeline's state and selection. A view (the Studio's editor, the node's face)
// subscribes to it and draws what it reports. Nothing here, or in anything this imports, touches the page.
// host: read() -> JSON text, write(text, typing), context() -> carried frames, connected() -> {images, audios},
// queue(count, box?, bridge?), changed() after every edit.
import * as model from './h3c_timeline_model.mjs?v=125a5ad4cf64';
import * as videoLayers from './h3c_layers.mjs?v=125a5ad4cf64';
import * as tracks from './h3c_tracks.mjs?v=a8f55509d32d';
import {syncTargets, adoptEndpointGuides} from './h3c_shot_preview.mjs?v=125a5ad4cf64';
import {compilePromptSpec, normalizePromptSpec} from './h3c_prompt_spec.mjs?v=41bcdb6fe9d4';

import {MAX_TAKES, followNote} from './h3c_take_rules.mjs?v=395cc85b2f3d';
import {addPictures, removePicture, usedBy} from './h3c_picture_slots.mjs?v=977241fd9971';
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';
import {joinRegion} from './h3c_partial_video.mjs?v=54451c125ae3';
import {applyTakeBoxPatch} from './h3c_video_import.mjs?v=a58e89c40905';

// A clip Render skips: it has a saved take, current or outdated.
export function hasTake(status) {
  return status?.status === 'done' || status?.status === 'outdated';
}

// Pre-allocates `count` (clamped 1..MAX_TAKES) strictly unique seeds for a batch run.
// Run 0 honors `savedSeed` when `seedMode !== 'randomize'` without mutating caller state; runs 1..count-1 always get distinct random seeds.
export function allocateBatchSeeds(count, savedSeed, seedMode = 'fixed', nextSeed = model.newSeed) {
  const total = Number.isFinite(Number(count))
    ? Math.min(MAX_TAKES, Math.max(1, Math.round(Number(count))))
    : 1;
  const hasSaved = Number.isSafeInteger(savedSeed) && savedSeed >= 0;
  const randomize = seedMode === 'randomize';
  const used = new Set();
  const seeds = [];
  const rollUnique = (avoid = null) => {
    let candidate;
    do {
      candidate = nextSeed();
    } while (used.has(candidate) || (avoid !== null && candidate === avoid));
    used.add(candidate);
    return candidate;
  };
  if (!randomize && hasSaved) {
    used.add(savedSeed);
    seeds.push(savedSeed);
  } else {
    seeds.push(rollUnique(hasSaved ? savedSeed : null));
  }
  for (let run = 1; run < total; run += 1) {
    seeds.push(rollUnique(randomize && hasSaved ? savedSeed : null));
  }
  return seeds;
}

// Whether Render next / Render remaining should auto-queue `box`: imported clips and missing imported media are skipped.
// The most moments of earlier clips one clip remembers.
export const MAX_MOMENTS = 3;

export function needsAutoRender(box, status) {
  if (box?.imported === true) return false;
  if (status?.status === 'missing') return false;
  return !hasTake(status);
}

// Whether batch outdated detection may include `box` (mirrors h3_continuity/batch_plan.py:_is_excluded).
export function isBatchEligible(box) {
  if (!box || box.imported === true) return false;
  if (typeof box.source_take === 'string' ? box.source_take.trim() : Boolean(box.source_take)) return false;
  if (box.freeze) return false;
  return true;
}

// The other videos of `box` without a take, by the status item of its clip (all of them before a status).
export function videosToRender(box, status) {
  return (box.layers ?? []).filter((layer) => !hasTake(status?.videos?.find((video) => video.id === layer.id)));
}

// What the "FLF2VA + cached RefMods" switch of a clip does, for the tip of whichever control sets it.
export const FLF_REFMODS_HELP = 'Experimental. Fresh clips use native First/Last endpoints. Continuous clips keep the full carried video/audio overlap without creating a still. Additional image references use cached RefMods, and audio references are passed on as audio references. Use FLF2VA video model weights and FLF2VA-compatible LoRAs. Stills also reuse compressed image references and accepted guides, with less reference detail. Raw video references retain REF2VA.';

// How long typing pauses before views redraw the whole film; drawing a long Timeline on every key lags the keyboard.
export const TYPING_PAUSE = 200;

// The fields a view reads and writes through the core. The Studio's editor forwards each of these names to it.
export const CORE_FIELDS = ['host', 'state', 'selected', 'selectionAnchor', 'selectedIds', 'picked', 'selectedShot',
  'status', 'statusById', 'bridgeById', 'lastGoodStatus', 'stale', 'queuing', 'queueBatch', 'batchBusy', 'followNote',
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
    this.batchBusy = false;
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
    if (!this.writeState(true)) return false;
    clearTimeout(this.typingTimer);
    this.typingTimer = setTimeout(() => this.commit(false), TYPING_PAUSE);
    return true;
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

  // Clip operations. Each edits the film and commits. A film with lanes places its clips by time, which its own
  // editor does: adding, duplicating, moving and deleting leave such a film alone.

  // The new clip's index, or null when none was added.
  addBox() {
    if (!this.ready() || tracks.enabled(this.state)) return null;
    this.selected = model.addBox(this.state, this.host.context());
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    return this.commit() ? this.selected : null;
  }

  // The copy's index, or null when none was made.
  duplicate() {
    if (!this.ready() || tracks.enabled(this.state)) return null;
    this.selected = model.duplicateBox(this.state, this.selected, this.host.context());
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    return this.commit() ? this.selected : null;
  }

  // Moves the selected clip (or multi-selected group). A Continue clip that lands after a clip with several videos must become a Cut, so that
  // is asked first. Whether the film changed.
  move(delta) {
    if (!this.ready() || tracks.enabled(this.state)) return false;
    this.syncSelectedIds();
    const context = this.host.context();
    const indices = this.state.boxes.map((b, i) => (this.selectedIds.has(b.id) ? i : -1)).filter((i) => i >= 0);
    if (indices.length > 1) {
      const step = delta < 0 ? -1 : 1;
      if ((step < 0 && indices[0] === 0) || (step > 0 && indices.at(-1) >= this.state.boxes.length - 1)) return false;
      const trial = model.parseState(model.serialize(this.state));
      const order = step < 0 ? indices : [...indices].reverse();
      for (const idx of order) model.moveBox(trial, idx, step, context);
      const stacked = trial.boxes.findIndex((box, index) => videoLayers.continueAfterStack(trial, index));
      if (stacked >= 0 && !this.ask(videoLayers.continueAfterStack(trial, stacked))) return false;
      this.host.undoStep?.();
      for (const idx of order) model.moveBox(this.state, idx, step, context);
      if (stacked >= 0) this.state.boxes[stacked + 1].cut = true;
      this.selected = Math.max(0, Math.min(this.state.boxes.length - 1, this.selected + step));
      this.selectionAnchor = this.selected;
      const written = this.commit();
      this.host.undoStep?.();
      return written;
    }
    const trial = model.parseState(model.serialize(this.state));
    model.moveBox(trial, this.selected, delta, context);
    const stacked = trial.boxes.findIndex((box, index) => videoLayers.continueAfterStack(trial, index));
    if (stacked >= 0 && !this.ask(videoLayers.continueAfterStack(trial, stacked))) return false;
    this.selected = model.moveBox(this.state, this.selected, delta, context);
    this.selectionAnchor = this.selected;
    if (stacked >= 0) this.state.boxes[stacked + 1].cut = true;
    return this.commit();
  }

  // The clips Delete would remove, as {ids, indexes}, after asking about any with several videos; null when
  // there is nothing to delete or the answer was no.
  deleteTargets() {
    if (!this.ready()) return null;
    if (this.readOnly.length) return null;
    this.syncSelectedIds();
    const ids = this.selectedIds.size
      ? [...this.selectedIds]
      : (this.box() ? [this.box().id] : []);
    if (!ids.length) return null;
    const indexes = ids.map((id) => this.state.boxes.findIndex((b) => b.id === id)).filter((i) => i >= 0);
    if (!indexes.length) return null;
    const multiVideo = indexes.filter((idx) => (this.state.boxes[idx]?.layers?.length ?? 0) > 0);
    if (multiVideo.length) {
      const msg = indexes.length === 1
        ? `Delete clip ${indexes[0] + 1} and its ${1 + this.state.boxes[indexes[0]].layers.length} videos?`
        : `Delete ${indexes.length} selected clips (including ${multiVideo.length} with multiple videos)?`;
      if (!this.ask(msg)) return null;
    }
    return {ids, indexes};
  }

  // Whether the selected clips were removed.
  deleteSelected() {
    if (tracks.enabled(this.state)) return false;
    const targets = this.deleteTargets();
    if (!targets) return false;
    this.picked = null;
    this.host.undoStep?.();
    const descending = [...targets.indexes].sort((a, b) => b - a);
    let nextSel = Math.min(...targets.indexes);
    for (const idx of descending) {
      nextSel = Math.max(0, model.removeBox(this.state, idx, this.host.context()));
    }
    this.selected = Math.max(0, Math.min(nextSel, this.state.boxes.length - 1));
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    this.commit();
    this.host.undoStep?.();
    return true;
  }

  // The selected clip's settings. Each answers whether the film was written.

  // How the selected clip joins the one before; without a note, the join keeps the one it has.
  setJoin(kind, note) {
    const box = this.box();
    if (!box) return false;
    model.setJoin(this.state, this.selected, kind, note ?? box.join?.note ?? '', this.host.context());
    return this.commit();
  }

  // An imported clip keeps the length of its file.
  setFrames(frames) {
    if (!this.box() || model.isImported(this.state, this.selected)) return false;
    model.setFrames(this.state, this.selected, frames, this.host.context());
    return this.commit();
  }

  setExact(exact) {
    if (!this.box() || model.isImported(this.state, this.selected)) return false;
    model.setExact(this.state, this.selected, exact, this.host.context());
    return this.commit();
  }

  // '' lets the render choose. Text that is not a seed is refused: seedError says why and views hear {kind: 'seed'}.
  setSeed(text) {
    const video = this.video();
    if (!video) return false;
    const parsed = model.parseState(`{"boxes":[{"seed":${JSON.stringify(text)}}]}`).boxes[0].seed;
    if (text && parsed === undefined) {
      this.seedError = 'Use an unsigned 64-bit integer.';
      this.emit({kind: 'seed'});
      return false;
    }
    this.seedError = '';
    video.seed = parsed;
    return this.commit();
  }

  // For a view that has just redrawn its seed field from the film.
  clearSeedError() {
    this.seedError = '';
  }

  setSeedMode(mode) {
    const box = this.box();
    if (!box) return false;
    if (mode === 'randomize') box.seed_mode = 'randomize';
    else delete box.seed_mode;
    return this.commit();
  }

  newSeed() {
    const video = this.video();
    if (!video) return false;
    video.seed = model.newSeed();
    return this.commit();
  }

  setPrompt(text) {
    const video = this.video();
    if (!video || video.prompt_spec) return false;
    video.prompt = text;
    return this.typed();
  }

  // What is said before every clip's own prompt.
  setSharedPrompt(text) {
    this.state.prompt = text;
    return this.typed();
  }

  applyPromptSpec(nextSpec, { structural = false } = {}) {
    const video = this.video();
    if (this.readOnly.length || !video) return false;
    const norm = normalizePromptSpec(nextSpec);
    const compiled = compilePromptSpec(norm);
    const sameSpec = video.prompt_spec && JSON.stringify(video.prompt_spec) === JSON.stringify(norm);
    if (sameSpec && video.prompt === compiled) return true;
    video.prompt_spec = norm;
    video.prompt = compiled;
    if (structural) {
      this.host?.undoStep?.();
      this.commit();
      this.host?.undoStep?.();
    } else {
      this.typed();
    }
    return true;
  }

  detachPromptSpec({ compiledPrompt = null } = {}) {
    const video = this.video();
    if (this.readOnly.length || !video?.prompt_spec || !this.ready()) return false;
    video.prompt = compiledPrompt ?? compilePromptSpec(video.prompt_spec);
    delete video.prompt_spec;
    this.host?.undoStep?.();
    this.commit();
    this.host?.undoStep?.();
    return true;
  }

  setMemory(mode) {
    const box = this.box();
    if (!box) return false;
    box.memory = mode;
    return this.commit();
  }

  setFlfRefmods(on) {
    const box = this.box();
    if (!box || this.readOnly.length) return false;
    const next = !!on;
    if (!!box.flf_refmods === next) return false;
    this.host.undoStep?.();
    if (next) {
      box.flf_refmods = true;
      adoptEndpointGuides(this.state, this.selected, this.host.context());
    } else {
      delete box.flf_refmods;
    }
    const written = this.commit();
    this.host.undoStep?.();
    return written;
  }

  // By clip. A board acts on the clip it names, not on a selection made earlier. Each of these selects that clip
  // first, as a click on it would, and answers false (or null) when a view's unfinished work refuses the selection.

  // Makes clip `index` the one selected clip, with its own video picked. Whether it is.
  focus(index) {
    if (!this.state.boxes[index]) return false;
    if (this.selected !== index || this.selectedIds.size !== 1) this.select(index);
    if (this.selected !== index) return false;
    if (this.picked) this.pick(this.box().id);
    return !this.picked;
  }

  // Adds a clip after the last one, joined to it as `kind` ('continue', 'cut' or 'new_scene'), as one edit. The
  // new clip's index, or null when none was added.
  addClip(kind = 'continue') {
    if (!['continue', 'cut', 'new_scene'].includes(kind)) return null;
    if (!this.ready() || this.readOnly.length || tracks.enabled(this.state)) return null;
    const context = this.host.context();
    this.picked = null;
    this.selected = model.addBox(this.state, context);
    if (this.selected > 0 && kind !== 'continue') model.setJoin(this.state, this.selected, kind, '', context);
    this.selectionAnchor = this.selected;
    this.selectedIds = this.box() ? new Set([this.box().id]) : new Set();
    return this.commit() ? this.selected : null;
  }

  // Moves clip `index` to position `target` along the line, asking as move() does.
  moveTo(index, target) {
    if (!Number.isInteger(target) || target < 0 || target >= this.state.boxes.length || target === index) return false;
    return this.focus(index) && this.move(target - index);
  }

  deleteClip(index) {
    return this.focus(index) && this.deleteSelected();
  }

  // The copy's index, or null when none was made.
  duplicateClip(index) {
    return this.focus(index) ? this.duplicate() : null;
  }

  // The joins clip `index` can take: none for the first clip; with a bridge leading in, the two that keep the cut
  // the bridge crosses; a Transition in a film with a Cast, or where the join already is one.
  joinChoices(index) {
    const box = this.state.boxes[index];
    if (!box || index === 0) return [];
    if (model.bridgeOf(this.state, index)) return ['cut', 'new_scene'];
    return ['continue', 'cut', 'new_scene', ...(this.state.bible || model.joinKind(box) === 'transition' ? ['transition'] : [])];
  }

  // How clip `index` joins the one before.
  setJoinOf(index, kind) {
    const box = this.state.boxes[index];
    if (!box || !this.joinChoices(index).includes(kind) || model.joinKind(box) === kind) return false;
    return this.focus(index) && this.setJoin(kind);
  }

  // Bridges: a short generated shot that adds time between two clips at a cut.

  // The few seconds of the film around the join into clip `index`, or null while no video covers it.
  joinRegion(index) {
    return joinRegion(this.state, this.status, index, {
      statusOf: (item) => this.statusOf(item),
      bridgeStatusOf: (id) => this.bridgeStatusOf(id),
    });
  }

  // What stands in the way of a bridge that adds time into clip `index`, as model.bridgeCheck says it.
  bridgeCheck(index) {
    return model.bridgeCheck(this.state, index, {ready: !this.stale && !!this.status?.ok, statusOf: (box) => this.statusOf(box)});
  }

  // Adds a bridge into clip `index`: one that adds time ('insert', only where bridgeCheck finds nothing in the way),
  // or one that replaces footage around the cut ('replace').
  addBridge(index, mode = 'insert') {
    const box = this.state.boxes[index];
    if (!box || this.readOnly.length || model.bridgeOf(this.state, index)) return false;
    if (mode === 'insert' && this.bridgeCheck(index).why) return false;
    if (this.selected !== index && !this.focus(index)) return false;
    model.insertBridge(this.state, index, mode);
    return this.commit();
  }

  removeBridgeOf(index) {
    if (this.readOnly.length || !model.bridgeOf(this.state, index)) return false;
    model.removeBridge(this.state, index);
    return this.commit();
  }

  // One of model.BRIDGE_FRAMES. A replacement keeps its share before the cut.
  setBridgeFrames(index, frames) {
    const bridge = model.bridgeOf(this.state, index), length = Number(frames);
    if (!bridge || this.readOnly.length || !model.BRIDGE_FRAMES.includes(length)) return false;
    if (model.isReplacement(bridge)) {
      if (bridge.left + bridge.right === length) return false;
      model.setCoverage(bridge, length, Math.round(bridge.left * length / (bridge.left + bridge.right)));
    } else if (bridge.frames === length) return false;
    else bridge.frames = length;
    return this.commit();
  }

  setBridgePrompt(index, text) {
    const bridge = model.bridgeOf(this.state, index);
    if (!bridge || this.readOnly.length) return false;
    bridge.prompt = text;
    return this.typed();
  }

  // A whole number from 0, or null for a new one.
  setBridgeSeed(index, seed) {
    const bridge = model.bridgeOf(this.state, index);
    if (!bridge || this.readOnly.length) return false;
    if (seed == null) bridge.seed = model.newSeed();
    else if (Number.isSafeInteger(seed) && seed >= 0) bridge.seed = seed;
    else return false;
    return this.commit();
  }

  // Generates only the bridge into clip `index`, with its saved seed, or a new one for another go. Whether it queued.
  async generateBridge(index, {again = false} = {}) {
    const bridge = model.bridgeOf(this.state, index);
    if (!bridge || this.queuing || this.host.batchActive?.()) return false;
    if (again && !this.setBridgeSeed(index, null)) return false;
    return this.submit(1, null, bridge.before);
  }

  // Mentions @name at the end of clip `index`'s prompt, unless the prompt already mentions it.
  plug(index, name) {
    const box = this.state.boxes[index];
    if (!box || !/^(image|audio|video_audio|video)\d+$/.test(name)) return false;
    if (model.mentions(box.prompt).some((item) => item.name === name) || !this.focus(index)) return false;
    const text = String(box.prompt ?? '');
    box.prompt = `${text}${text && !/\s$/.test(text) ? ' ' : ''}@${name}`;
    return this.commit();
  }

  // Takes every mention of @name out of clip `index`'s prompt, with the one space that set it apart.
  unplug(index, name) {
    const box = this.state.boxes[index];
    if (!box) return false;
    const parts = model.mentionParts(box.prompt);
    if (!parts.some((part) => part.name === name) || !this.focus(index)) return false;
    const texts = parts.map((part) => part.text);
    parts.forEach((part, at) => {
      if (part.name !== name) return;
      texts[at] = '';
      const before = texts.slice(0, at).findLast((text) => text !== ''), beforeAt = texts.lastIndexOf(before, at - 1);
      const after = texts[at + 1] ?? '';
      if (before !== undefined && /[ \t]$/.test(before) && (at === parts.length - 1 || /^[\s.,;:!?]/.test(after))) {
        texts[beforeAt] = before.slice(0, -1);
      } else if (before === undefined && /^[ \t]/.test(after)) texts[at + 1] = after.slice(1);
    });
    box.prompt = texts.join('');
    return this.commit();
  }

  // The picture clip `index` starts from ('first') or ends on ('last'); '' for none. Refused where the clip has no
  // such frame to set: a clip that continues another has no first frame, and a clip another continues no last.
  setGuide(index, end, name) {
    const box = this.state.boxes[index], value = name ?? '';
    if (!box || (end !== 'first' && end !== 'last') || (box[end] ?? '') === value) return false;
    if (end === 'first' ? !model.isFresh(this.state, index) : model.isLastFrameDisabled(this.state, index)) return false;
    if (!this.focus(index)) return false;
    this.box()[end] = value;
    return this.commit();
  }

  // Remembering. Each of these edits the video of clip `index` a view edits: the clip, or the one of its other videos
  // that is picked when the clip is already the selected one.

  // The ways clip `index` can remember. Cast is offered in a film with a Cast, or to a clip already set to it.
  memoryModes(index) {
    const video = this.state.boxes[index] === this.box() ? this.video() : this.state.boxes[index];
    if (!video) return [];
    return ['off', 'scene', 'scene_tail', 'selected', ...(this.state.bible || video.memory === 'cast' ? ['cast'] : [])];
  }

  memoryTarget(index) {
    if (!this.state.boxes[index] || this.readOnly.length) return null;
    if (this.selected !== index && !this.focus(index)) return null;
    return this.video() ?? null;
  }

  setMemoryOf(index, mode) {
    if (!this.memoryModes(index).includes(mode)) return false;
    const video = this.memoryTarget(index);
    if (!video || (video.memory ?? 'off') === mode) return false;
    video.memory = mode;
    return this.commit();
  }

  // Remembers a moment of an earlier clip: {box: its id, frame, label: what to keep there}. At most MAX_MOMENTS.
  addMoment(index, {box: source, frame = 0, label = ''} = {}) {
    const at = this.state.boxes.findIndex((item) => item.id === source), text = String(label ?? '').trim();
    if (at < 0 || at >= index || !text) return false;
    const video = this.memoryTarget(index);
    if (!video || (video.memories?.length ?? 0) >= MAX_MOMENTS) return false;
    const last = Math.max(0, this.state.boxes[at].frames - 1), wanted = Math.round(Number(frame));
    video.memories ??= [];
    video.memories.push({box: source, frame: Math.min(last, Math.max(0, Number.isFinite(wanted) ? wanted : 0)), label: text});
    return this.commit();
  }

  removeMoment(index, at) {
    const video = this.memoryTarget(index);
    if (!video?.memories?.[at]) return false;
    video.memories.splice(at, 1);
    return this.commit();
  }

  setMomentLabel(index, at, label) {
    const video = this.memoryTarget(index), moment = video?.memories?.[at];
    if (!moment || (moment.label ?? '') === label) return false;
    moment.label = label;
    return this.commit();
  }

  // Adds uploaded pictures ({file} each) to the film as one edit. Their slots, or none when the film was not written.
  addPictures(uploads) {
    if (!uploads?.length || !this.ready() || this.readOnly.length) return [];
    const slots = addPictures(this.state, uploads);
    if (!this.commit()) return [];
    this.host.undoStep?.();
    return slots;
  }

  // Removes a picture nothing in the film uses. A picture in use stays, so no mention is left pointing at nothing.
  removePicture(slot) {
    if (!(this.state.pictures ?? []).some((picture) => picture.slot === slot)) return false;
    if (usedBy(this.state, slot) || !this.ready() || this.readOnly.length) return false;
    removePicture(this.state, slot);
    return this.commit();
  }

  // Queues one take of clip `index`. again: with a new seed, so the take differs from the last one.
  // video: the id of one of the clip's other videos, to generate that one.
  async generate(index, {again = false, count = 1, video = null} = {}) {
    if (this.isBusy() || !(video ? this.pickVideo(index, video) : this.focus(index))) return null;
    if (again && this.box().seed_mode !== 'randomize' && !this.newSeed()) return null;
    return this.queueBox(count);
  }

  // Videos in one clip: up to videoLayers.MAX_VIDEOS that share the clip's time, and the switch between them.

  // The videos of clip `index`, the main one first: {id, label, main, state: 'done' | 'outdated' | 'ready'}.
  videosOf(index) {
    const box = this.state.boxes[index];
    if (!box) return [];
    return videoLayers.videosOf(this.state, index).map((video) => {
      const status = this.videoStatusOf(box, video.id)?.status;
      return {...video, state: status === 'done' || status === 'outdated' ? status : 'ready'};
    });
  }

  // Why clip `index` can't take another video, or ''.
  addVideoBlock(index) {
    const box = this.state.boxes[index];
    if (!box) return 'Select a clip first.';
    if ((box.layers?.length ?? 0) >= videoLayers.MAX_VIDEOS - 1) return `A clip holds at most ${videoLayers.MAX_VIDEOS} videos.`;
    const trial = model.parseState(model.serialize(this.state));
    videoLayers.addVideo(trial, index);
    return videoLayers.clampSwitch(trial, index) ? '' : 'This clip is too short for another swap with this fade.';
  }

  // Adds a video to clip `index` and picks it. A clip that continues it must become a Cut first, so that is asked.
  // The new video's id, or null.
  addVideoOf(index) {
    if (this.readOnly.length || this.addVideoBlock(index)) return null;
    if (this.selected !== index && !this.focus(index)) return null;
    const question = videoLayers.continueAfterStack(this.state, index, true);
    if (question) {
      if (!this.ask(question)) return null;
      this.state.boxes[index + 1].cut = true;
    }
    delete this.state.boxes[index].loop_to_start;
    this.picked = videoLayers.addVideo(this.state, index);
    return this.commit() ? this.picked : null;
  }

  removeVideoOf(index, id) {
    const box = this.state.boxes[index];
    if (this.readOnly.length || !box?.layers?.some((layer) => layer.id === id)) return false;
    videoLayers.removeVideo(this.state, index, id);
    if (this.picked === id) this.picked = null;
    return this.commit();
  }

  // Picks which video of clip `index` a view edits: one of its other videos by id, or null for the main one.
  pickVideo(index, id) {
    const box = this.state.boxes[index];
    if (!box || (id != null && id !== box.id && !box.layers?.some((layer) => layer.id === id))) return false;
    if (this.selected !== index || this.selectedIds.size !== 1) this.select(index);
    if (this.selected !== index) return false;
    this.pick(id ?? box.id);
    return true;
  }

  // The frame where swap `cut` of clip `index` brings the next video on screen.
  setSwapOf(index, cut, at) {
    const box = this.state.boxes[index];
    if (this.readOnly.length || !box?.switch?.cuts?.[cut]) return false;
    videoLayers.setSwap(this.state, index, cut, at);
    return this.commit();
  }

  // Frames of fade, centred on each swap; 0 is a hard cut.
  setFadeOf(index, fade) {
    if (this.readOnly.length || !this.state.boxes[index]?.switch) return false;
    videoLayers.setFade(this.state, index, fade);
    return this.commit();
  }

  // Whose sound plays: 'screen' for the video on screen, or one video's id for the whole clip.
  setSoundOf(index, sound) {
    const box = this.state.boxes[index];
    if (this.readOnly.length || !box?.switch) return false;
    if (sound !== 'screen' && sound !== box.id && !box.layers?.some((layer) => layer.id === sound)) return false;
    videoLayers.setSound(this.state, index, sound);
    return this.commit();
  }

  // Deletes the files of one saved take by its folder. Without `apply` nothing is removed: the answer says what
  // would go ({ok, count, bytes, protected_by_checkpoints}). The server's answer, or {ok: false, error}.
  async deleteTake(folder, {apply = false} = {}) {
    if (!folder || !this.host.takes) return {ok: false, error: 'This take cannot be deleted here.'};
    try {
      return await this.host.takes('delete', {scope: 'take', take: folder, apply}) ?? {ok: false, error: 'Takes unavailable.'};
    } catch (error) {
      return {ok: false, error: `Takes unavailable: ${error?.message ?? error}`};
    }
  }

  // Puts a saved take of clip `index` in use: {folder, created, seed}. The posted film gives the take its seed; the
  // film here takes the seed once the take is in place. The server's answer, or {ok: false, error}.
  async useTake(index, take) {
    const box = this.state.boxes[index];
    if (!box || !take?.folder || !this.ready() || this.readOnly.length) return {ok: false, error: 'This take cannot be used here.'};
    const id = box.id, timeline = parseJSON(model.serialize(this.state));
    const posted = timeline.boxes.find((item) => item.id === id);
    if (!posted) return {ok: false, error: 'This clip is no longer in the film.'};
    const settle = (target) => {
      if (take.seed !== undefined) target.seed = take.seed;
      delete target.source_take;
      delete target.source_box;
      delete target.freeze;
    };
    settle(posted);
    this.host.undoStep?.();
    let found;
    try {
      found = await this.host.takes('use', {box: id, bridge: false, take: take.folder, created: take.created, timeline: stringifyJSON(timeline)});
    } catch (error) {
      found = {ok: false, error: `Takes unavailable: ${error?.message ?? error}`};
    }
    if (!found?.ok) return found ?? {ok: false, error: 'Takes unavailable.'};
    const live = this.state.boxes.find((item) => item.id === id);
    if (live) {
      settle(live);
      if (found.box_patch) applyTakeBoxPatch(live, found.box_patch, this.state);
    }
    this.commit();
    this.host.undoStep?.();
    return found;
  }

  // Whether a take is being queued right now.
  isBusy() {
    return this.queuing || this.queueBatch;
  }

  // Generating. Views hear {kind: 'busy', what: 'batch' | 'submit', on} as queueing starts and ends.

  // The runs Render all queues: every box that isn't done and every other video of a clip without a take, then every
  // bridge that isn't done and has no problem, and a candidate for every replacement whose confirmed region has none
  // yet.
  remaining() {
    const nativeCount = this.state.boxes.filter((box) => box.imported !== true).length;
    const bridges = model.keptBridges(this.state).filter((bridge) => bridge.bypass !== true);
    const indexOf = (bridge) => this.state.boxes.findIndex((box) => box.id === bridge.before);
    if (this.stale || !this.status?.ok) {
      return nativeCount + videoLayers.layerIds(this.state).length + bridges.filter((bridge) => (!model.isReplacement(bridge) || bridge.review)
        && !model.bridgeProblem(this.state, indexOf(bridge))).length;
    }
    const queued = (bridge) => {
      const status = this.bridgeStatusOf(bridge.before)?.status;
      return model.isReplacement(bridge) ? ['pending', 'next'].includes(status) : !['done', 'problem'].includes(status);
    };
    const videos = this.state.boxes.reduce((sum, box) => sum + videosToRender(box, this.statusOf(box)).length, 0);
    return this.state.boxes.filter((box) => needsAutoRender(box, this.statusOf(box))).length + videos + bridges.filter(queued).length;
  }

  // Eligible outdated boxes plus outdated video layers belonging to eligible boxes (0 when status is stale or missing).
  outdatedCount() {
    if (this.stale || !this.status?.ok) return 0;
    let total = 0;
    for (const box of this.state.boxes) {
      if (!isBatchEligible(box)) continue;
      const boxStatus = this.statusOf(box);
      if (boxStatus?.status === 'outdated') total += 1;
      for (const layer of box.layers ?? []) {
        const video = boxStatus?.videos?.find((item) => item.id === layer.id);
        if (video?.status === 'outdated') total += 1;
      }
    }
    return total;
  }

  // Eligible rendered boxes, rendered video layers on eligible boxes, and active non-replacement rendered bridges.
  rerenderableCount() {
    if (this.stale || !this.status?.ok) return 0;
    let total = 0;
    for (const box of this.state.boxes) {
      if (!isBatchEligible(box)) continue;
      const boxStatus = this.statusOf(box);
      if (boxStatus?.status === 'done') total += 1;
      for (const layer of box.layers ?? []) {
        const video = boxStatus?.videos?.find((item) => item.id === layer.id);
        if (video?.status === 'done') total += 1;
      }
    }
    for (const bridge of model.keptBridges(this.state)) {
      if (bridge.bypass === true || model.isReplacement(bridge)) continue;
      if (this.bridgeStatusOf(bridge.before)?.status === 'done') total += 1;
    }
    return total;
  }

  // The clip the next run renders: the other videos of the clips before the next box without a take come first.
  nextBox() {
    if (!this.state.boxes.length) return null;
    const boxes = this.state.boxes;
    if (this.stale || !this.status?.ok) {
      const idx = boxes.findIndex((box) => box.imported !== true);
      return idx < 0 ? null : idx + 1;
    }
    const index = boxes.findIndex((box) => needsAutoRender(box, this.statusOf(box)));
    const layer = boxes.slice(0, index < 0 ? boxes.length : index)
      .findIndex((box) => videosToRender(box, this.statusOf(box)).length);
    if (layer >= 0) return layer + 1;
    return index < 0 ? null : index + 1;
  }

  async queue(reviewOutdated = this.reviewOutdated) {
    if (!this.ready()) return;
    if (this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    if (this.stale || !this.status?.ok || this.status.unavailable) await this.host.refresh?.();
    if (!this.ready() || this.readOnly?.length || this.batchBusy || this.queuing || this.host.feeding?.()) return;
    const remaining = this.remaining();
    const outdated = this.outdatedCount();
    const rerenderable = (!remaining && !outdated && !this.host.isManaged?.()) ? this.rerenderableCount() : 0;
    if (!remaining && !outdated && !rerenderable) return;
    if (this.host.isManaged?.()) {
      await this.submit(Math.max(1, remaining + outdated));
      return;
    }
    if (!outdated && !rerenderable) {
      await this.submit(remaining);
      return;
    }
    if (typeof this.host.batchPreflight !== 'function' || typeof reviewOutdated !== 'function') {
      if (remaining > 0) await this.submit(remaining);
      return;
    }
    const rerenderAll = !remaining && !outdated && rerenderable > 0;
    this.batchBusy = true;
    this.emit({kind: 'busy', what: 'batch', on: true});
    let result = null;
    let fallbackRemaining = 0;
    try {
      const preflight = await this.host.batchPreflight(rerenderAll ? {includeAll: true} : undefined);
      if (!preflight?.plan?.ok) {
        this.setStatus({
          ok: false,
          error: preflight?.plan?.error ?? (
            rerenderAll
              ? 'Could not inspect clips for batch re-render.'
              : 'Could not inspect outdated clips for batch render.'
          ),
        });
        return;
      }
      if (rerenderAll) {
        if (!preflight.plan.rendered_items?.length && !preflight.plan.steps?.length) return;
        result = await reviewOutdated(preflight.plan, { mode: 'rerender_all' });
        if (!result || result.action === 'cancel') return;
        if (typeof preflight.isUnchanged === 'function' && !preflight.isUnchanged()) {
          this.setStatus({ok: false, error: 'The Timeline changed while reviewing the batch; press Render again.'});
          return;
        }
      } else if (!preflight.plan.outdated_items?.length) {
        fallbackRemaining = this.remaining();
        if (!fallbackRemaining) return;
      } else {
        result = await reviewOutdated(preflight.plan);
        if (!result || result.action === 'cancel') return;
        if (typeof preflight.isUnchanged === 'function' && !preflight.isUnchanged()) {
          this.setStatus({ok: false, error: 'The Timeline changed while reviewing the batch; press Render again.'});
          return;
        }
      }
    } catch (error) {
      this.setStatus({ok: false, error: `Could not prepare batch render: ${error?.message ?? error}`});
      return;
    } finally {
      this.batchBusy = false;
      this.emit({kind: 'busy', what: 'batch', on: false});
    }
    if (fallbackRemaining > 0) {
      await this.submit(fallbackRemaining);
      return;
    }
    if (result.action === 'skip_outdated') {
      const nextRemaining = this.remaining();
      if (nextRemaining > 0) await this.submit(nextRemaining);
      return;
    }
    if (result.action === 'render') {
      const steps = result.steps ?? [];
      if (!steps.length) return;
      if (!rerenderAll && !steps.some((step) => step.role !== 'unrendered')) {
        const nextRemaining = this.remaining();
        if (nextRemaining > 0) await this.submit(nextRemaining);
        return;
      }
      await this.submitSteps(steps);
    }
  }

  async submitSteps(steps) {
    if (!this.ready()) return false;
    if (this.readOnly?.length || this.queuing || !steps?.length) return false;
    const needsSeedCheck = steps.some((step) => step.kind !== 'bridge');
    if (needsSeedCheck && this.seedError !== '') return false;
    this.queuing = true;
    this.emit({kind: 'busy', what: 'submit', on: true});
    try {
      await this.host.queueSteps(steps);
      return true;
    } catch (error) {
      this.setStatus({ok: false, error: `Could not queue: ${error?.message ?? error}`});
      return false;
    } finally {
      this.queuing = false;
      this.emit({kind: 'busy', what: 'submit', on: false});
    }
  }

  async queueNext() {
    if (!this.ready()) return;
    if (this.stale || !this.status?.ok || this.status.unavailable) await this.host.refresh?.();
    if (this.remaining() > 0) await this.submit(1);
  }

  // Unified 1..6 multi-take batching for box, layer, and patch targets:
  // 1) Pre-allocates distinct seeds (preserving fixed seed on run 0 without mutating it; commits once before loop),
  // 2) Unifies box / layer / patch targets cleanly,
  // 3) Passes rebuild continuity approval.receipt ONLY on run === 0,
  // 4) Sets deferFullVideo = (run < count - 1) so full_video rebuilds once after the final take.
  async queueBatchTarget({ count = 1, boxIndex = this.selected, layerId = null, patchId = null, rebuild = false } = {}) {
    const clamped = Number.isFinite(Number(count))
      ? Math.min(MAX_TAKES, Math.max(1, Math.round(Number(count))))
      : 1;
    const outcome = { requested: clamped, queued: 0, remaining: clamped, retryable: false, seeds: [] };
    if (!this.ready()) return outcome;
    const box = this.state?.boxes?.[boxIndex];
    if (!box || (typeof this.host.hasVideo === 'function' && !this.host.hasVideo())
        || this.readOnly?.length || this.queuing || this.queueBatch || this.host.batchActive?.()
        || this.seedError !== '') {
      return outcome;
    }
    const id = box.id;
    let layerObj = null;
    let patchObj = null;
    if (layerId != null) {
      layerObj = (box.layers ?? []).find((item) => item.id === layerId) ?? null;
      if (!layerObj) return outcome;
    } else if (patchId != null) {
      patchObj = (box.patches ?? []).find((item) => item.id === patchId) ?? null;
      if (!patchObj) return outcome;
    }
    const startedSelected = this.selected;
    const isBoxTarget = layerId == null && patchId == null;
    const same = () => {
      const currentBox = this.state.boxes[boxIndex];
      if (!currentBox || currentBox.id !== id) return false;
      if (layerId != null) return (currentBox.layers ?? []).some((item) => item.id === layerId);
      if (patchId != null) return (currentBox.patches ?? []).some((item) => item.id === patchId);
      return boxIndex !== startedSelected
        || (this.box?.()?.id === id && (this.pickedLayer?.()?.id ?? null) === null);
    };
    this.queueBatch = true;
    this.emit({kind: 'busy', what: 'batch', on: true});
    const editBackup = (isBoxTarget && model.hasRenderableClipEdits(this.state, boxIndex))
      ? structuredClone(box)
      : null;
    const restoreEditBackup = () => {
      if (!editBackup) return;
      const cur = this.state.boxes[boxIndex];
      if (cur && cur.id === id) {
        this.state.boxes[boxIndex] = editBackup;
        this.commit();
      }
    };
    try {
      if (editBackup) {
        this.host.undoStep?.();
        model.commitClipEditsForRender(this.state, boxIndex, this.host.context());
        this.commit();
      }
      // Only whole-clip box renders can replace a continuation; layers always pass rebuild=false, and patches skip box preflight.
      const approval = patchId == null
        ? await this.host.preflight?.(boxIndex + 1, (rebuild && isBoxTarget) ? 1 : clamped, Boolean(rebuild && isBoxTarget))
        : null;
      if (approval?.cancelled) {
        restoreEditBackup();
        return outcome;
      }
      if (!same()) {
        restoreEditBackup();
        this.setStatus({ ok: false, error: `Queued 0 of ${clamped} takes. The selected clip changed; ${clamped} takes were not queued.` });
        return outcome;
      }
      const seedTarget = patchObj ?? layerObj ?? box;
      const savedSeed = seedTarget.seed ?? (patchObj ? box.seed : undefined);
      const seedMode = seedTarget.seed_mode ?? box.seed_mode ?? 'fixed';
      const seeds = allocateBatchSeeds(clamped, savedSeed, seedMode);
      outcome.seeds = seeds;
      // Commit ONCE before the loop; never overwrite a fixed saved seed.
      if (seedMode === 'randomize' || (savedSeed == null && !patchObj)) {
        seedTarget.seed = seeds[0];
        this.commit();
      }
      for (let run = 0; run < clamped; run += 1) {
        if (!same()) {
          this.setStatus({ ok: false, error: `Queued ${outcome.queued} of ${clamped} takes. The selected clip changed; ${outcome.remaining} takes were not queued.` });
          return outcome;
        }
        const singleDirect = clamped === 1 && patchId == null;
        const runReceipt = run === 0
          ? (isBoxTarget ? (approval?.receipt ?? (singleDirect ? undefined : null)) : (singleDirect ? approval?.receipt : null))
          : null;
        const deferFullVideo = run < clamped - 1;
        const options = singleDirect ? null : { seedOverride: seeds[run], deferFullVideo };
        if (!await this.submit(1, isBoxTarget ? boxIndex + 1 : null, null, runReceipt, layerId, patchId, options)) {
          outcome.retryable = same();
          const detail = this.status?.error ?? 'Could not queue this take.';
          if (outcome.queued > 0) {
            this.setStatus({
              ok: false,
              error: `Queued ${outcome.queued} of ${clamped} takes. ${outcome.retryable
                ? `${outcome.remaining} takes remain; Generate retries the remaining takes.`
                : `The selected clip changed; ${outcome.remaining} takes were not queued.`} ${detail}`,
            });
          }
          return outcome;
        }
        outcome.queued += 1;
        outcome.remaining -= 1;
      }
      return outcome;
    } catch (error) {
      if (outcome.queued === 0) restoreEditBackup();
      this.setStatus({ ok: false, error: error?.message ?? String(error) });
      return outcome;
    } finally {
      this.queueBatch = false;
      this.emit({kind: 'busy', what: 'batch', on: false});
    }
  }

  // Queues takes using the selected clip's seed mode; stop if its identity or position changes.
  async queueBox(count = 1, { rebuild = false } = {}) {
    const layerId = this.pickedLayer?.()?.id ?? null;
    return this.queueBatchTarget({ count, boxIndex: this.selected, layerId, patchId: null, rebuild });
  }

  // Whether the run was queued: false while another is being queued, or when queueing failed.
  // `layer` / `patch` target one of a clip's other videos or patches; `options` carries `{ seedOverride, deferFullVideo }`.
  async submit(count, box, bridge, receipt, layer = null, patch = null, options = null) {
    if (!this.ready()) return false;
    if (this.readOnly?.length || this.queuing || (bridge == null && this.seedError !== '')) return false;
    this.queuing = true;
    this.emit({kind: 'busy', what: 'submit', on: true});
    try {
      const hasPreallocated = options != null && options.seedOverride != null;
      // Multi-step non-managed whole-sequence batches run on the server, which prepares trims/seeds lazily per step.
      const isServerBatch = !this.host.isManaged?.()
        && count >= 2
        && box == null
        && bridge == null
        && layer == null
        && patch == null
        && options?.flatten == null;
      if (!hasPreallocated && !this.queueBatch && !isServerBatch) {
        const targets = bridge != null || layer != null || patch != null || options?.flatten != null ? [] : box != null ? [this.state.boxes[box - 1]]
          : this.state.boxes.filter(item => needsAutoRender(item, this.statusOf(item))).slice(0, count);
        let changed = false;
        const context = this.host.context?.() ?? 39;
        for (const target of targets) {
          if (!target) continue;
          const idx = this.state.boxes.indexOf(target);
          if (idx >= 0 && model.hasRenderableClipEdits(this.state, idx)) {
            this.host.undoStep?.();
            model.commitClipEditsForRender(this.state, idx, context);
            changed = true;
          }
          if (target.seed_mode !== 'randomize' && target.seed != null) continue;
          const previous = target.seed;
          do { target.seed = model.newSeed(); } while (target.seed === previous);
          changed = true;
        }
        if (changed) this.commit();
      }
      const extra = options != null
        ? [layer, patch, options]
        : patch != null
          ? [layer, patch]
          : layer != null
            ? [layer]
            : [];
      await this.host.queue(count, box, bridge, receipt, ...extra);
      return true;
    } catch (error) {
      this.setStatus({ ok: false, error: `Could not queue: ${error?.message ?? error}` });
      return false;
    } finally {
      this.queuing = false;
      this.emit({kind: 'busy', what: 'submit', on: false});
    }
  }

  // Answers. What a view shows about the film and the selected clip, so no view has to read another view's controls.

  connectedSets(connected = typeof this.host.connected === 'function' ? this.host.connected() : {images: [], audios: []}) {
    return {
      images: new Set(connected.images.filter(ref=>!ref.problem).map((ref) => ref.name)),
      audios: new Set(connected.audios.filter(ref=>!ref.problem).map((ref) => ref.name)),
      videos: new Set((connected.videos ?? []).filter(ref=>!ref.problem).map(ref => ref.name)),
      video_audios: new Set((connected.video_audios ?? []).filter(ref=>!ref.problem).map(ref => ref.name)),
      problems:new Map(Object.values(connected).flat().filter(ref=>ref.problem).map(ref=>[ref.name,ref.problem])),
      conflicts: new Map([...connected.images, ...connected.audios].filter(ref => ref.conflict)
        .map(ref => [ref.name, typeof ref.conflict === 'string' ? ref.conflict : ''])),
    };
  }

  // The picked video as describeBox sees it: what it renders as and what stops Generate.
  pickedInfo(connected = this.connectedSets(), context = this.host.context?.() ?? 39, renderIndex = null) {
    const layer = this.pickedLayer();
    if (!layer) return model.describeBox(this.state, this.selected, connected, context, renderIndex);
    const info = model.describeBox(videoLayers.layerView(this.state, this.selected, layer.id), this.selected, connected,
      context);
    if (!videoLayers.switchFits(this.state, this.selected)) info.problems.push(videoLayers.SWAPS_DONT_FIT);
    info.warnings = model.swapWarnings(this.state, this.selected, renderIndex);
    return info;
  }

  // Whether the picked video of the selected clip can be generated now, or null with no clip. `why` names the
  // first thing in the way: 'read_only', 'no_video_output', 'busy', 'bad_seed', 'too_long' (an imported clip
  // longer than H3 renders), 'problems' (listed in `problems`), or '' when nothing is. `following` is the clip
  // that continues this one, and `keptEnding` whether its take keeps this clip's ending as it is.
  // cache: {connectedSets, renderIndex} when the caller already has them.
  generateCheck(cache = null) {
    const box = this.box();
    if (!box) return null;
    const context = this.host.context();
    const renderIndex = cache?.renderIndex ?? model.buildAudioIndex(this.state);
    const trackIndex = renderIndex.trackIndex;
    const layer = this.pickedLayer();
    const info = this.pickedInfo(cache?.connectedSets ?? this.connectedSets(), context, renderIndex);
    const status = this.stale || layer ? null : this.statusOf(box);
    const spoken = status?.dialogue_problem;
    const problems = [...info.problems, ...(spoken ? [`${spoken.charAt(0).toUpperCase()}${spoken.slice(1)}.`] : [])];
    const visibleLen = model.visibleFrames(this.state, this.selected);
    const h3Max = model.limits(model.isFresh(this.state, this.selected, trackIndex), context, model.maxFrames(this.state)).max;
    const tooLong = !layer && model.isImported(this.state, this.selected) && visibleLen > h3Max;
    const following = layer ? null : tracks.followingIndex(this.state, this.selected, trackIndex);
    const keptEnding = following != null && !model.isFresh(this.state, following, trackIndex)
      && hasTake(this.statusOf(this.state.boxes[following]));
    const why = this.readOnly.length > 0 ? 'read_only'
      : this.host.hasVideo?.() === false ? 'no_video_output'
        : this.queuing || this.queueBatch || Boolean(this.host.batchActive?.()) ? 'busy'
          : this.seedError ? 'bad_seed'
            : tooLong ? 'too_long'
              : problems.length ? 'problems' : '';
    return {ok: why === '', why, problems, info, tooLong, visibleLen, h3Max, following, keptEnding};
  }

  // The most frames clip `index` can be set to play. trackIndex: the film's lane index when the caller has one.
  frameLimit(index = this.selected, trackIndex = null) {
    return model.isImported(this.state, index)
      ? model.IMPORTED_MAX_FRAMES
      : model.limits(model.isFresh(this.state, index, trackIndex), this.host.context(), model.maxFrames(this.state)).max;
  }

  // The film in one line: its clips and length, its bridges, and what the last status said.
  summary() {
    const count = this.state.boxes.length;
    const ok = this.status?.ok === true;
    const bridges = model.keptBridges(this.state);
    const activeBridges = bridges.filter((bridge) => bridge.bypass !== true);
    const onScreen = model.seconds(model.totalFrames(this.state));
    let summary = `${count} ${count === 1 ? 'clip' : 'clips'} · ` + (videoLayers.hasLayers(this.state)
      ? `on screen ${onScreen} s · renders ${model.seconds(videoLayers.renderFrames(this.state))} s` : `${onScreen} s`);
    const legacyReplaced = activeBridges.filter(model.isReplacement).length;
    const inPlaceEdits = activeBridges.filter(model.isEditBridge).length;
    const inserted = activeBridges.length - legacyReplaced - inPlaceEdits;
    if (inserted) {
      summary += ` · ${inserted} ${inserted === 1 ? 'bridge' : 'bridges'}, +${model.seconds(model.insertedFrames(this.state))} s`;
    }
    if (inPlaceEdits) {
      summary += ` · ${inPlaceEdits} ${inPlaceEdits === 1 ? 'in-place join' : 'in-place joins'} (0s)`;
    }
    if (legacyReplaced) summary += ` · ${legacyReplaced} ${legacyReplaced === 1 ? 'replacement' : 'replacements'}`;
    if (model.isLoopEnabled(this.state)) summary += ' · ↻ Loop';
    if (ok && !this.stale) summary += ` · ${this.status.message}`;
    const seamCount = ok && !this.stale ? (this.status.seam_warnings?.length ?? 0) : 0;
    if (seamCount) summary += ` · ${seamCount} seam ${seamCount === 1 ? 'warning' : 'warnings'}`;
    if (ok && !this.stale && this.status.full_video_building) summary += ' · Building the full video in the background…';
    else if (ok && !this.stale && this.status.partial_video_building) summary += ' · Building the partial video…';
    else if (ok && !this.stale && this.status.preview_video_building) summary += ' · Building the video so far…';
    else if (ok && !this.stale && this.status.preview_error && !this.status.preview_video) summary += ` · ${this.status.preview_error}`;
    return summary;
  }

  // What the button that renders everything left says. remaining: the count when the caller already has it.
  renderAllLabel(
    remaining = this.remaining(),
    outdated = this.outdatedCount(),
    rerenderable = (!remaining && !outdated && !this.host?.isManaged?.()) ? this.rerenderableCount() : 0,
  ) {
    const count = this.state.boxes.length;
    if (count && !remaining && !outdated) return rerenderable > 0 ? 'Re-render all' : 'All rendered';
    if (remaining > 0 && outdated > 0) return `Render ${remaining} remaining (+${outdated} outdated)`;
    if (!remaining && outdated > 0) return `Re-render ${outdated} outdated`;
    return `Render ${remaining} remaining`;
  }

  // Whether Render next can queue now.
  canRenderNext(remaining = this.remaining()) {
    return !(this.host.hasVideo?.() === false || !remaining || this.queuing || this.batchBusy
      || this.host.feeding?.() || this.seedError || this.readOnly.length > 0);
  }

  // Whether Render remaining / Re-render outdated / Re-render all can queue now.
  canRenderRemaining(
    remaining = this.remaining(),
    outdated = this.outdatedCount(),
    rerenderable = (!remaining && !outdated && !this.host?.isManaged?.()) ? this.rerenderableCount() : 0,
  ) {
    return !(this.host.hasVideo?.() === false || (!remaining && !outdated && !rerenderable) || this.queuing || this.batchBusy
      || this.host.feeding?.() || this.seedError || this.readOnly.length > 0);
  }
}
