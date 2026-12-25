// For tests that open Canvas: importing this installs the fake page with the few things a full-window view asks
// of it, and gives a host standing in for the Timeline node's, on a real film core.
import {installDom, findAll} from './fake_dom.mjs';
import {hostOn} from '../js/film_core_helpers.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.closest ??= () => null;
element.focus ??= function focus() { document.activeElement = this; };
element.blur ??= function blur() { if (document.activeElement === this) document.activeElement = null; };
element.insertBefore ??= function insertBefore(node, next) {
  node.parentNode?.removeChild(node);
  const at = next ? this.childNodes.indexOf(next) : -1;
  this.childNodes.splice(at < 0 ? this.childNodes.length : at, 0, node);
  node.parentNode = this;
  return node;
};
element.showModal ??= function showModal() { this.open = true; };
element.close ??= function close() {
  if (!this.open) return;
  this.open = false;
  this.dispatchEvent({type: 'close'});
};
if (!('isConnected' in element)) {
  Object.defineProperty(element, 'isConnected', {get() {
    for (let node = this; node; node = node.parentNode) if (node === document.body) return true;
    return false;
  }});
}
document.body ??= document.createElement('body');
document.documentElement ??= document.createElement('html');
document.addEventListener ??= () => {};

export const {FilmCore} = await import('../../web/h3c_film_core.mjs');
export const {Canvas} = await import('../../web/h3c_canvas.mjs');
export {findAll};

const memory = () => {
  const kept = new Map();
  return {getItem: (key) => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, String(value)),
    removeItem: (key) => kept.delete(key), kept};
};

// The node's host, as far as a full-window view uses it. calls: what the view asked of it, in order.
export function shellHost(core, extra = {}) {
  const calls = [];
  const host = {core, calls, editor: {cast: null}, project: null, savedBar: document.createElement('span'),
    history: {canUndo: false, canRedo: false, endGroup() {}},
    state: {running: false, turn: false}, running: null, text: '',
    watch() { return this.state; }, runningBox() { return this.running; }, progress() { return this.text; },
    connected: () => core.host.connected(), viewUrl: (file) => core.host.viewUrl(file),
    title: () => 'My film', sequenceName: () => 'my_film', projectId: 'p1',
    undo() { calls.push(['undo']); }, redo() { calls.push(['redo']); }, stop() { calls.push(['stop']); },
    switchInterface(which, options) { calls.push(['switch', which, options?.page ?? null]); },
    openStudio(page) { calls.push(['open', page ?? null]); },
    async buildVideo(quality) { calls.push(['build', quality]); return {ok: true}; },
    settings: {width: 768, height: 448, context_frames: '39', carry_audio: true}, locked: new Set(),
    timelineSize() { return this.locked.has('width') ? null : [this.settings.width, this.settings.height]; },
    setSize(width, height) {
      calls.push(['size', width, height]);
      if (this.locked.has('width')) return false;
      Object.assign(this.settings, {width: Math.round(width / 32) * 32, height: Math.round(height / 32) * 32});
      return true;
    },
    setting(name) {
      return name in this.settings ? {value: this.settings[name], locked: this.locked.has(name),
        values: name === 'context_frames' ? ['22', '39', '90', '141'] : null} : null;
    },
    setSetting(name, value) {
      calls.push(['setting', name, value]);
      if (this.locked.has(name)) return false;
      this.settings[name] = value;
      return true;
    },
    ...extra};
  return host;
}

// A Canvas open on `text`. services: extra host services for the film core (takes, uploadPicture, …).
export function canvasOn(text, {services = {}, host: extra = {}, phone = false, status = null} = {}) {
  globalThis.localStorage = memory();
  globalThis.matchMedia = () => ({matches: phone, addEventListener() {}});
  const filmHost = hostOn(text, services), core = new FilmCore(filmHost);
  if (status) core.setStatus(status);
  const host = shellHost(core, extra), view = new Canvas();
  view.open(host);
  return {view, host, core, filmHost, writes: filmHost.writes};
}

export const byClass = (root, name) => findAll(root, (node) => node.classList.contains(name));
export const byText = (root, text, tag = 'BUTTON') => findAll(root, (node) => node.tagName === tag && node.textContent === text);
// The items of the menu that is open.
export const menuItems = (view) => findAll(view.view.menu.root, (node) => node.tagName === 'BUTTON');
// A status as the server sends it: every clip given as [status, video?].
export function statusOf(core, made) {
  return {ok: true, boxes: core.state.boxes.map((box, index) => {
    const [status, video] = made[index] ?? ['pending'];
    return {id: box.id, status, ...(video ? {video: {file: {filename: video, type: 'output', subfolder: ''}, frames: box.frames, fps: 24}} : {})};
  })};
}
