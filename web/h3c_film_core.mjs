// The film, with no page: the Timeline's state and selection. A view (the Studio's editor, the node's face)
// subscribes to it and draws what it reports. Nothing here, or in anything this imports, touches the page.
// host: read() -> JSON text, write(text, typing), context() -> carried frames, connected() -> {images, audios},
// queue(count, box?, bridge?), changed() after every edit.
import * as model from './h3c_timeline_model.mjs?v=c5490aeac5c2';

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
}
