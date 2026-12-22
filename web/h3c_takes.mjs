// The Box page's takes: the take in use and the saved takes of the selected box, then of the bridge before it, with
// Play, Use and Delete, Delete other takes and Delete unusable takes in this sequence. Plain DOM without ComfyUI
// imports; the editor's host sends the requests, and Play asks the Studio to show the take.
import * as model from './h3c_timeline_model.mjs?v=c4303436d152';
import {parseJSON, stringifyJSON, seedValue} from './h3c_project.mjs?v=e208a8947e2d';
import {drawsSame, setText} from './h3c_dom.mjs?v=584a9bf55653';
import {applyTakeBoxPatch} from './h3c_video_import.mjs?v=17ba1587984b';

export const MAX_TAKES = 6;
const TAKES_URLS = {list: '/h3c/timeline/takes', use: '/h3c/timeline/takes/use', clear: '/h3c/timeline/takes/clear',
  delete: '/h3c/timeline/takes/delete', rate: '/h3c/timeline/takes/rate'};
const STYLE_ID = 'h3ctk-style';
const CSS = `
.h3ctk-root { display: flex; flex-direction: column; gap: 5px; padding: 6px 8px; min-width: 0;
  background: rgba(0,0,0,.12); border: 1px solid #465066; border-radius: 4px; }
.h3ctk-root[hidden], .h3ctk-root [hidden] { display: none; }
.h3ctk-head, .h3ctk-row, .h3ctk-confirm { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.h3ctk-title { margin-right: auto; font-weight: 600; }
.h3ctk-in-use { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin: 0; overflow-wrap: anywhere; }
.h3ctk-note { margin: 0; overflow-wrap: anywhere; }
.h3ctk-row { padding-top: 4px; border-top: 1px solid #343a46; }
.h3ctk-why { margin-right: auto; color: #aab1bd; }
.h3ctk-why.problem, .h3ctk-note.problem { color: #ff8a80; }
.h3ctk-details { flex: 1 0 100%; color: #aab1bd; overflow-wrap: anywhere; }
.h3ctk-confirm { padding: 4px 6px; border: 1px solid #c49a3a; border-radius: 4px; }
.h3ctk-rows .h3ctk-confirm { margin: 4px 0; }
.h3ctk-ask { flex: 1 1 260px; overflow-wrap: anywhere; }
.h3ct-number.h3ctk-count, .h3ct-select.h3ctk-count { width: 52px; min-width: 44px; }
.h3ctk-takes { display: inline-flex; align-items: center; gap: 4px; }
.h3ctk-render { display: inline-flex; align-items: center; gap: 6px; }
.h3ctk-marks { display: inline-flex; align-items: center; gap: 1px; }
.h3ctk-star { padding: 0 3px; min-width: 0; }
.h3ctk-tag { width: 90px; }
.h3ctk-imported { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: 999px; font-size: 11px; font-weight: 600; background: #22384c; border: 1px solid #4d7ea8; color: #cfe8ff; }
`;
const WAIT = 'Wait for the Timeline’s status to catch up with the last edit.';
const BUSY = 'Wait until this sequence’s runs finish.';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

const when = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}` : 'at an unknown time');
const seedText = (seed) => (seedValue(seed) !== undefined ? `seed ${seed}` : 'seed not recorded');
const importedLabel = (take) => (take?.source_name ? `Imported · ${take.source_name}` : 'Imported');

function size(bytes) {
  if (bytes < 1024 ** 2) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

// Where a take came from: "from box 2’s take of 11-04 07:30 (in use)", or '' for a take that carried nothing or
// was saved before takes recorded it. inUse: the box before's take in use, {created} or null.
export function fromText(carriedFrom, number, inUse) {
  if (!carriedFrom || number < 2) return '';
  return `from box ${number - 1}’s take of ${when(carriedFrom)}${inUse?.created === carriedFrom ? ' (in use)' : ''}`;
}

// "★★★★☆ · keeper", "tag: keeper" or '' for a take's rating (0-5) and tag.
export function marksText(rating = 0, tag = '') {
  const stars = rating ? '★'.repeat(rating) + '☆'.repeat(5 - rating) : '';
  return [stars, tag ? (stars ? tag : `tag: ${tag}`) : ''].filter(Boolean).join(' · ');
}

const shortName = (name) => String(name).split(/[\\/]/).pop().replace(/\.(safetensors|sft|ckpt|pt|pth|bin|gguf)$/i, '');
const rounded = (value) => Number(Number(value).toFixed(3));

// "1280×720 · 97 frames at 24 fps · Model: h3_video · LoRAs: detail (0.8), style" for a take's `generation`: what its
// video is, then what its run loaded. Takes saved before runs were recorded say only what their video is; '' when
// the list has neither.
export function generationText(generation) {
  if (!generation) return '';
  const {width, height, frames, fps, models, loras} = generation;
  const parts = [];
  if (width && height) parts.push(`${width}×${height}`);
  if (frames) parts.push(`${frames} frames${fps ? ` at ${rounded(fps)} fps` : ''}`);
  if (models?.length) parts.push(`Model: ${models.map(shortName).join(', ')}`);
  if (loras) {
    parts.push(loras.length ? `LoRAs: ${loras.map(({name, strength}) =>
      `${shortName(name)}${strength != null ? ` (${rounded(strength)})` : ''}`).join(', ')}` : 'No LoRAs');
  }
  return parts.join(' · ');
}

// The line of a take's `generation`, with the files' full names as its tip, or null when there is nothing to say.
function generationLine(generation) {
  const text = generationText(generation);
  if (!text) return null;
  const line = el('span', 'h3ctk-details', text);
  line.title = [...(generation.models ?? []), ...(generation.loras ?? []).map((lora) => lora.name)].join('\n');
  return line;
}

const counted = ({count, bytes}) => `${count} ${count === 1 ? 'take' : 'takes'} (${size(bytes)})`;

export function renderLabel(number, count) {
  return count > 1 ? `Generate ${count} takes` : `Generate clip ${number}`;
}

// The hint after a status put back the takes `followed` names, in order; ids the Timeline no longer has are left out.
export function followNote(state, followed) {
  const parts = (followed ?? []).flatMap((item) => {
    const number = state.boxes.findIndex((box) => box.id === (item.bridge ?? item.box)) + 1;
    if (!number) return [];
    return [item.bridge != null ? `the take of the bridge before box ${number} rendered ${when(item.created)}`
      : `box ${number}’s take rendered ${when(item.created)}`];
  });
  if (!parts.length) return '';
  return `Put back ${parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`}.`;
}

// The host's side of the takes requests. post(url, body) answers the parsed JSON. A status sent while a Use or a
// delete is on its way doesn't follow, and a Use or a delete waits for every status in flight, so a status that still
// names the old seed can't put the old take back.
export class TakesClient {
  constructor(post, {listKey} = {}) {
    this.post = post;
    this.listKey = listKey ?? ((body) => stringifyJSON(body));
    this.pending = 0;
    this.inFlight = new Set();
    this.listInFlight = new Map();
  }

  statusBody(body) {
    return stringifyJSON({...body, follow: this.pending === 0});
  }

  watch(request) {
    this.inFlight.add(request);
    const settled = () => this.inFlight.delete(request);
    request.then(settled, settled);
    return request;
  }

  async send(action, body, {signal} = {}) {
    if (signal?.aborted) return {ok: false, aborted: true, error: 'Takes request cancelled.'};
    if (action === 'list') return this.sendList(body, signal);
    this.pending += 1;
    try {
      await Promise.allSettled([...this.inFlight]);
      if (signal?.aborted) return {ok: false, aborted: true, error: 'Takes request cancelled.'};
      return await (signal ? this.post(TAKES_URLS[action], body, {signal}) : this.post(TAKES_URLS[action], body));
    } catch (error) {
      if (signal?.aborted || error?.name === 'AbortError') return {ok: false, aborted: true, error: 'Takes request cancelled.'};
      return {ok: false, error: `Takes unavailable: ${error?.message ?? error}`};
    } finally {
      this.pending -= 1;
    }
  }

  async sendList(body, signal) {
    const key = this.listKey(body);
    let entry = this.listInFlight.get(key);
    if (!entry) {
      const controller = new AbortController();
      const waiters = new Set();
      const promise = Promise.resolve()
        .then(() => this.post(TAKES_URLS.list, body, {signal: controller.signal}))
        .catch((error) => {
          if (controller.signal.aborted || error?.name === 'AbortError') {
            return {ok: false, aborted: true, error: 'Takes request cancelled.'};
          }
          return {ok: false, error: `Takes unavailable: ${error?.message ?? error}`};
        })
        .finally(() => {
          if (this.listInFlight.get(key) === entry) this.listInFlight.delete(key);
        });
      entry = {controller, waiters, promise};
      this.listInFlight.set(key, entry);
    }
    const waiter = {signal};
    entry.waiters.add(waiter);
    if (!signal) {
      try { return await entry.promise; } finally { entry.waiters.delete(waiter); }
    }
    return new Promise((resolve) => {
      const onAbort = () => {
        entry.waiters.delete(waiter);
        if (entry.waiters.size === 0) entry.controller.abort(signal.reason);
        resolve({ok: false, aborted: true, error: 'Takes request cancelled.'});
      };
      signal.addEventListener('abort', onAbort, {once: true});
      entry.promise.then((result) => {
        signal.removeEventListener('abort', onAbort);
        entry.waiters.delete(waiter);
        if (!signal.aborted) resolve(result);
      });
    });
  }
}

// One Takes section: the box's, the bridge's before it, or a chunk patch's.
class Section {
  constructor(panel, kind) {
    this.panel = panel;
    this.bridge = kind === true || kind === 'bridge';
    this.patch = kind === 'patch';
    this.kind = this.patch ? 'patch' : this.bridge ? 'bridge' : 'box';
    this.confirm = null;
    this.note = null;
    this.root = el('div', 'h3ctk-root');
    this.root.setAttribute('aria-label', this.patch ? 'Patch takes' : this.bridge ? 'Bridge takes' : 'Clip takes');
    this.root.hidden = true;
    this.titleEl = el('span', 'h3ctk-title');
    const head = el('div', 'h3ctk-head');
    head.append(this.titleEl);
    this.headEl = head;
    this.inUseEl = el('p', 'h3ctk-in-use');
    this.rowsEl = el('div', 'h3ctk-rows');
    this.otherButton = button('Delete other takes', '', () => panel.remove(this, {scope: 'other'}));
    this.actions = el('div', 'h3ctk-head');
    this.actions.append(this.otherButton);
    if (this.kind === 'box') {
      this.unusableButton = button('Delete unusable takes in this sequence', '', () => panel.remove(this, {scope: 'unusable'}));
      this.actions.append(this.unusableButton);
    }
    this.confirmEl = el('div', 'h3ctk-confirm');
    this.askEl = el('span', 'h3ctk-ask');
    this.yesButton = button('', '', () => this.confirm?.go(), 'h3ct-primary');
    this.noButton = button('Cancel', 'Keep the takes as they are', () => {
      this.confirm = null;
      if (this.patch) panel.showPatch();
      else panel.show();
    });
    this.confirmEl.append(this.askEl, this.yesButton, this.noButton);
    this.noteEl = el('p', 'h3ctk-note');
    this.noteEl.setAttribute('role', 'status');
    this.root.append(head, this.inUseEl, this.rowsEl, this.actions, this.confirmEl, this.noteEl);
  }

  // part: the list's {in_use, takes} for this section, {error} when the list failed, or null. off: why Use and the
  // deletes are off, or ''.
  show(part, off) {
    this.root.hidden = !part || (!part.error && !part.in_use && !part.takes?.length && !this.note);
    if (this.root.hidden) return;
    setText(this.titleEl, this.patch ? 'Patch takes' : this.bridge ? 'Bridge takes' : 'Clip takes');
    const inUse = part.in_use, inUseNodes = [];
    if (inUse) {
      const from = this.kind === 'box' ? fromText(inUse.carried_from, this.panel.editor.selected + 1, part.before) : '';
      if (inUse.imported) {
        inUseNodes.push(document.createTextNode('In use: '), el('span', 'h3ctk-imported', importedLabel(inUse)),
          document.createTextNode(` · ${when(inUse.created)}${from ? ` · ${from}` : ''} `));
      } else {
        inUseNodes.push(document.createTextNode(`In use: rendered ${when(inUse.created)} · ${seedText(inUse.seed)}${from ? ` · ${from}` : ''} `));
      }
      if (this.panel.editor.host.projectAttached !== true) {
        inUseNodes.push(this.marks(inUse));
        if (this.kind === 'box') {
          const readOnly = this.panel.editor.readOnly?.length > 0;
          const currentOff = off || (readOnly ? (model.readOnlyNote?.(this.panel.editor.readOnly) || 'This Timeline is read-only.') : '');
          const newTake = button('New take', currentOff || 'Archive this take and clear the clip to start a new take',
            () => this.panel.clearCurrent(this));
          newTake.disabled = !!currentOff;
          const removeCurrent = button('Delete', currentOff || 'Delete the current take’s files and clear the clip',
            () => this.panel.remove(this, {scope: 'current'}));
          removeCurrent.disabled = !!currentOff;
          inUseNodes.push(newTake, removeCurrent);
        }
      }
      const details = generationLine(inUse.generation);
      if (details) inUseNodes.push(details);
    }
    this.inUseEl.hidden = !inUse;
    const rows = (part.takes ?? []).map((take) => this.row(take, off, part.before));
    // The rows' listeners hold the list's takes; while it is the same list, equal markup keeps them.
    if (part !== this.drawnPart || !drawsSame(this.inUseEl, inUseNodes)) this.inUseEl.replaceChildren(...inUseNodes);
    let shown = [...this.rowsEl.children].filter((node) => node !== this.confirmEl);
    if (part !== this.drawnPart || rows.length !== shown.length
      || !rows.every((row, index) => row.isEqualNode(shown[index]))) {
      this.rowsEl.replaceChildren(...rows);
      shown = rows;
    }
    this.drawnPart = part;
    // The question shows where it was asked, since a long list puts the section's end out of view: under the row of
    // its take, under the take in use, or under the section's own buttons.
    const asked = this.confirm?.take == null ? -1 : (part.takes ?? []).findIndex((take) => take.folder === this.confirm.take);
    const above = asked >= 0 ? shown[asked] : this.confirm?.inUse && inUse ? this.inUseEl : this.actions;
    const beside = [...above.parentNode.children];
    if (beside[beside.indexOf(above) + 1] !== this.confirmEl) above.after(this.confirmEl);
    this.actions.hidden = !!part.error || this.panel.editor.host.projectAttached === true;
    this.otherButton.disabled = !!off;
    this.otherButton.title = off || `Delete every saved take of this ${this.patch ? 'patch' : this.bridge ? 'bridge' : 'box'}, keeping the take in use`;
    if (this.unusableButton) {
      this.unusableButton.disabled = !!off;
      this.unusableButton.title = off || 'Delete every saved take in this sequence that can’t be used';
    }
    this.confirmEl.hidden = !this.confirm;
    setText(this.askEl, this.confirm?.text);
    setText(this.yesButton, this.confirm?.label);
    if (this.confirm && this.confirm !== this.shownConfirm) this.confirmEl.scrollIntoView?.({block: 'nearest'});
    this.shownConfirm = this.confirm;
    const note = part.error ? {text: part.error, problem: true} : this.note;
    setText(this.noteEl, note?.text);
    this.noteEl.classList.toggle('problem', !!note?.problem);
    this.noteEl.hidden = !note;
  }

  row(take, off, before = null) {
    const panel = this.panel;
    const row = el('div', 'h3ctk-row');
    const why = el('span', 'h3ctk-why', take.usable ? 'Can be used' : `Can’t be used: ${take.why}`);
    why.classList.toggle('problem', !take.usable);
    const play = button('Play', take.video ? 'Play this take in the player' : 'This take has no video', () => panel.play(this, take));
    play.disabled = !take.video;
    let addToComp = null;
    if (this.kind === 'box') {
      addToComp = button(
        'Add to Comp',
        'Add this saved take as a non-destructive comp lane over the active [In, Out] range (or the full clip) — zero GPU render',
        () => panel.addToComp(this, take),
        'h3ctk-add-comp',
      );
      addToComp.disabled = panel.editor.readOnly?.length > 0
        || panel.editor.host.projectAttached === true
        || !take.created;
      addToComp.hidden = panel.editor.host.projectAttached === true;
    }
    const use = button('Use', off || (take.usable ? 'Put this take in place of the take in use' : why.textContent),
      () => panel.askUse(this, take));
    use.disabled = !!off || !take.usable;
    const remove = button('Delete', off || 'Delete this take’s files', () => panel.remove(this, {scope: 'take', take: take.folder}));
    remove.disabled = !!off || panel.editor.host.projectAttached === true;
    remove.hidden = panel.editor.host.projectAttached === true;
    const from = this.kind === 'box' ? fromText(take.carried_from, panel.editor.selected + 1, before) : '';
    if (take.imported) {
      row.append(el('span', 'h3ctk-imported', importedLabel(take)),
        el('span', 'h3ctk-line', `${when(take.created)}${from ? ` · ${from}` : ''}`));
    } else {
      row.append(el('span', 'h3ctk-line', `Rendered ${when(take.created)} · ${seedText(take.seed)}${from ? ` · ${from}` : ''}`));
    }
    if (panel.editor.host.projectAttached !== true) row.append(this.marks(take));
    row.append(why, play, ...(addToComp ? [addToComp] : []), use, remove);
    const details = generationLine(take.generation);
    if (details) row.append(details);
    return row;
  }

  // Five stars (pressing the current rating clears it) and a short tag, saved with the render's time.
  marks(take) {
    const rating = take.rating ?? 0;
    const wrap = el('span', 'h3ctk-marks');
    wrap.title = marksText(rating, take.tag) || 'Not rated';
    for (let n = 1; n <= 5; n += 1) {
      const star = button(n <= rating ? '★' : '☆', n === rating ? 'Clear the rating' : `Rate ${n} of 5`,
        () => this.panel.rate(this, take, n === rating ? 0 : n, take.tag ?? ''), 'h3ctk-star');
      star.setAttribute('aria-pressed', String(n <= rating));
      wrap.append(star);
    }
    const tag = el('input', 'h3ct-input h3ctk-tag');
    tag.value = take.tag ?? '';
    tag.maxLength = 40;
    tag.placeholder = 'tag';
    tag.title = 'A short tag for this take, such as wide or best smile';
    tag.addEventListener('change', () => this.panel.rate(this, take, rating, tag.value));
    wrap.append(tag);
    return wrap;
  }
}

export class TakesPanel {
  // editor: the Timeline editor, whose host's takes(action, body) sends the takes requests.
  // options.target: 'box' (default: clip + bridge sections) or 'patch' (single patch takes section inside PatchInspector).
  constructor(editor, {target = 'box'} = {}) {
    injectStyle();
    this.editor = editor;
    this.targetKind = target === 'patch' ? 'patch' : 'box';
    this.ticket = 0;
    this.asked = null;
    this.list = null;
    this.loadingBox = null;
    this.shownBox = null;
    this.patchTarget = null;
    this.shownPatch = null;
    if (this.targetKind === 'patch') {
      this.patchSection = new Section(this, 'patch');
      this.boxSection = null;
      this.bridgeSection = null;
      this.root = this.patchSection.root;
      this.bridgeRoot = null;
    } else {
      this.boxSection = new Section(this, 'box');
      this.bridgeSection = new Section(this, 'bridge');
      this.patchSection = null;
      this.root = this.boxSection.root;
      this.bridgeRoot = this.bridgeSection.root;
    }
  }

  statusKey(boxId, status) {
    const editor = this.editor;
    const box = editor.box()?.id === boxId ? editor.box() : editor.state?.boxes?.find((item) => item.id === boxId);
    const boxStatus = (box && editor.statusOf?.(box)) ?? status.boxes?.find((item) => item.id === boxId) ?? null;
    const bridgeStatus = editor.bridgeStatusOf?.(boxId) ?? status.bridges?.find((item) => item.box === boxId) ?? null;
    return stringifyJSON([boxStatus, bridgeStatus, Boolean(status.busy)]);
  }

  // Asks for the list once per fresh status slice and box on Takes or the legacy Box tab.
  render() {
    if (this.targetKind === 'patch') {
      if (this.patchTarget) this.renderPatch(this.patchTarget.boxId, this.patchTarget.patchId);
      return;
    }
    const editor = this.editor;
    const box = editor.box();
    if (typeof editor.host.takes !== 'function' || !box) {
      this.root.hidden = this.bridgeRoot.hidden = true;
      return;
    }
    const active = editor.activeTab === 'takes' || editor.activeTab === 'box';
    if (!active && this.listAbort) {
      this.listAbort.abort();
      this.listAbort = null;
      this.asked = null;
    }
    const status = editor.stale ? null : editor.status;
    if (active && status?.ok === true && !status.unavailable) {
      const key = this.statusKey(box.id, status);
      if (this.asked?.box !== box.id || this.asked?.key !== key) {
        this.ask(box.id, status, key);
      }
    }
    this.show();
  }

  // Asks for the list of takes for patch `patchId` on box `boxId` inside PatchInspector.
  renderPatch(boxId, patchId) {
    if (!this.patchSection) return;
    const editor = this.editor;
    this.patchTarget = boxId && patchId ? {boxId, patchId} : null;
    if (typeof editor.host.takes !== 'function' || !this.patchTarget) {
      if (this.listAbort) {
        this.listAbort.abort();
        this.listAbort = null;
        this.asked = null;
      }
      this.patchSection.root.hidden = true;
      return;
    }
    const status = editor.stale ? null : editor.status;
    if (status?.ok === true && !status.unavailable) {
      const key = this.statusKey(boxId, status);
      if (this.asked?.box !== boxId || this.asked?.patch !== patchId || this.asked?.key !== key) {
        this.askPatch(boxId, patchId, status, key);
      }
    }
    this.showPatch();
  }

  async ask(boxId, status = this.editor.status, key = status?.ok && !status.unavailable ? this.statusKey(boxId, status) : null) {
    this.listAbort?.abort();
    const controller = this.listAbort = new AbortController();
    const ticket = ++this.ticket;
    this.asked = {status, box: boxId, key};
    this.loadingBox = boxId;
    this.editor.syncTakesEmpty?.();
    let found;
    try {
      found = await this.editor.host.takes('list', {box: boxId}, {signal: controller.signal});
    } finally {
      if (this.listAbort === controller) this.listAbort = null;
      if (ticket === this.ticket) {
        this.loadingBox = null;
        this.editor.syncTakesEmpty?.();
      }
    }
    if (ticket !== this.ticket || controller.signal.aborted || found?.aborted) return;
    this.list = {box: boxId, found};
    this.show();
    this.root.dispatchEvent(new CustomEvent('h3c-takes-listed', {bubbles:true}));
  }

  async askPatch(boxId, patchId, status = this.editor.status, key = status?.ok && !status.unavailable ? this.statusKey(boxId, status) : null) {
    this.listAbort?.abort();
    const controller = this.listAbort = new AbortController();
    const ticket = ++this.ticket;
    this.asked = {status, box: boxId, patch: patchId, key};
    this.loadingBox = `${boxId}:${patchId}`;
    let found;
    try {
      found = await this.editor.host.takes('list', {box: boxId, patch: patchId}, {signal: controller.signal});
    } finally {
      if (this.listAbort === controller) this.listAbort = null;
      if (ticket === this.ticket) this.loadingBox = null;
    }
    if (ticket !== this.ticket || controller.signal.aborted || found?.aborted) return;
    this.list = {box: boxId, patch: patchId, found};
    this.showPatch();
    this.root.dispatchEvent(new CustomEvent('h3c-takes-listed', {bubbles: true}));
  }

  show() {
    if (this.targetKind === 'patch') return this.showPatch();
    const editor = this.editor;
    const box = editor.box();
    if (this.shownBox !== box?.id) {
      this.shownBox = box?.id;
      for (const section of [this.boxSection, this.bridgeSection]) section.confirm = section.note = null;
    }
    const found = this.list?.box === box?.id ? this.list.found : null;
    // While the status catches up, Use and the deletes stay as the last one left them and a press says to wait:
    // switching them off and on for every edit restyles the whole ComfyUI page twice.
    const off = editor.status?.ok !== true ? WAIT : found?.busy ? BUSY : '';
    for (const section of [this.boxSection, this.bridgeSection]) {
      if (section.note?.text === WAIT && !editor.stale) section.note = null;
    }
    this.boxSection.show(found && (found.ok ? found.box : {error: found.error}), off);
    this.bridgeSection.show(found?.ok ? found.bridge : null, off);
  }

  showPatch() {
    if (!this.patchSection) return;
    const editor = this.editor;
    const target = this.patchTarget;
    const key = target ? `${target.boxId}:${target.patchId}` : null;
    if (this.shownPatch !== key) {
      this.shownPatch = key;
      this.patchSection.confirm = this.patchSection.note = null;
    }
    const found = target && this.list?.box === target.boxId && this.list?.patch === target.patchId
      ? this.list.found : null;
    const off = editor.status?.ok !== true ? WAIT : found?.busy ? BUSY : '';
    if (this.patchSection.note?.text === WAIT && !editor.stale) this.patchSection.note = null;
    const part = found ? (found.ok ? found.patch : {error: found.error}) : null;
    this.patchSection.show(part, off);
  }

  setNote(section, boxId, text, problem = false, patchId = null) {
    if (section.patch) {
      if (this.patchTarget?.boxId !== boxId || (patchId && this.patchTarget?.patchId !== patchId)) return;
      section.note = {text, problem};
      this.showPatch();
      return;
    }
    if (this.editor.box()?.id !== boxId) return;
    section.note = {text, problem};
    this.show();
  }

  play(section, take) {
    const boxId = this.list.box;
    const idx = this.editor.state.boxes.findIndex((b) => b.id === boxId);
    const number = (idx >= 0 ? idx : this.editor.selected) + 1;
    const label = section.patch
      ? `Box ${number} · patch ${this.list.patch} · take rendered ${when(take.created)} · ${seedText(take.seed)}`
      : take.imported
        ? `Box ${number} · ${importedLabel(take)} · ${when(take.created)}`
        : `${section.bridge ? `Bridge before box ${number}` : `Box ${number}`} · take rendered ${when(take.created)}`
          + ` · ${seedText(take.seed)}`;
    section.root.dispatchEvent(new CustomEvent('h3c-play-take', {bubbles: true,
      detail: {box: boxId, bridge: section.bridge, ...(section.patch ? {patch: this.list.patch} : {}),
        video: take.video, label}}));
  }

  // Adds a saved clip take as a non-destructive `kind: 'take'` patch over the active [In, Out] range (or the full clip)
  // with zero GPU render.
  addToComp(section, take) {
    const editor = this.editor;
    if (editor.readOnly?.length || editor.promptDraftsReady?.() === false || !take?.created) return null;
    const boxId = this.list?.box ?? editor.box()?.id;
    const boxIndex = editor.state.boxes.findIndex((box) => box.id === boxId);
    if (boxIndex < 0) return null;
    const box = editor.state.boxes[boxIndex];
    const rendered = model.renderedFrames(editor.state, boxIndex);
    if (!(rendered > 0)) return null;
    let inFrame = Number.isInteger(box.trim_in) && box.trim_in > 0 ? box.trim_in : 0;
    let outFrame = Number.isInteger(box.trim_out) ? Math.min(rendered, box.trim_out) : rendered;
    const range = editor.activeRange?.();
    if (range) {
      const cls = editor.classifyActiveRange?.(range);
      if (cls?.kind === 'clip' && cls.boxIndex === boxIndex && cls.localOut > cls.localIn) {
        inFrame = cls.localIn;
        outFrame = cls.localOut;
      }
    }
    if (outFrame <= inFrame) {
      inFrame = 0;
      outFrame = rendered;
    }
    try {
      editor.host.undoStep?.();
      const patchId = model.addPatch(editor.state, boxIndex, {
        kind: 'take',
        in_frame: inFrame,
        out_frame: outFrame,
        source_take: take.created,
      }, {bypassOverlapping: true});
      editor.commit();
      editor.host.undoStep?.();
      this.setNote(section, boxId, `Added take rendered ${when(take.created)} to comp (f${inFrame}–f${outFrame}).`);
      return patchId;
    } catch (error) {
      this.setNote(section, boxId, error?.message ?? String(error), true);
      return null;
    }
  }

  // Whether a press must wait for the status, saying so.
  waiting(section) {
    if (this.editor.stale) this.setNote(section, this.list.box, WAIT, false, this.list.patch ?? null);
    return this.editor.stale;
  }

  askUse(section, take) {
    if (this.waiting(section)) return;
    const warnings = (section.bridge || section.patch) ? [] : this.list.found.box.warnings ?? [];
    if (!warnings.length) return this.use(section, take);
    section.confirm = {text: warnings.join(' '), label: 'Use this take', take: take.folder, go: () => this.use(section, take)};
    this.show();
  }

  // The posted Timeline gives the take its seed; the editor's own state takes the seed once the take is in place.
  async use(section, take) {
    const editor = this.editor;
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const target = (state) => {
      if (section.patch) {
        const box = state.boxes.find((item) => item.id === boxId);
        return box?.patches?.find((item) => item.id === patchId) ?? null;
      }
      return section.bridge
        ? state.bridges?.find((bridge) => bridge.before === boxId)
        : state.boxes.find((box) => box.id === boxId);
    };
    const timeline = parseJSON(model.serialize(editor.state));
    const postedTarget = target(timeline);
    if (!postedTarget) return;
    if (take.seed !== undefined) postedTarget.seed = take.seed;
    if (section.patch) delete postedTarget.active_take;
    else if (!section.bridge) {
      delete postedTarget.source_take;
      delete postedTarget.source_box;
      delete postedTarget.freeze;
    }
    section.confirm = null;
    // The Studio keeps plain keys from ComfyUI, so a Use pressed from the keyboard comes with no click that records the
    // edits before it, such as Render box's new seed. Unless they are recorded first, the Use's Undo also undoes them.
    editor.host.undoStep?.();
    const requestBody = section.patch
      ? {box: boxId, patch: patchId, take: take.folder, created: take.created, timeline: stringifyJSON(timeline)}
      : {box: boxId, bridge: section.bridge, take: take.folder, created: take.created, timeline: stringifyJSON(timeline)};
    await this.change(section, 'use', requestBody, (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
      const live = target(editor.state);
      if (live) {
        if (take.seed !== undefined) live.seed = take.seed;
        if (section.patch) delete live.active_take;
        else if (!section.bridge) {
          delete live.source_take;
          delete live.source_box;
          delete live.freeze;
          if (found.box_patch) applyTakeBoxPatch(live, found.box_patch, editor.state);
        }
      }
      editor.commit();
      editor.host.undoStep?.();
      const number = editor.state.boxes.findIndex((box) => box.id === boxId) + 1;
      const who = section.patch ? `Patch ${patchId}` : section.bridge ? `The bridge before box ${number}` : `Box ${number}`;
      const what = take.imported
        ? `the imported video${take.source_name ? ` (${take.source_name})` : ''}`
        : `the take rendered ${when(take.created)}`;
      this.setNote(section, boxId, `${who} now uses ${what}.`, false, patchId);
      if (section.patch) this.askPatch(boxId, patchId);
    });
  }

  async rate(section, take, rating, tag) {
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const found = await this.editor.host.takes('rate', {created: take.created, rating, tag});
    if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
    if (section.patch) {
      if (this.patchTarget?.boxId === boxId && this.patchTarget?.patchId === patchId) this.askPatch(boxId, patchId);
    } else if (this.editor.box()?.id === boxId) {
      this.ask(boxId);
    }
  }

  _clearClipSourceState(boxId) {
    const editor = this.editor;
    if (editor.readOnly?.length) return false;
    const live = editor.state?.boxes?.find((box) => box.id === boxId);
    if (!live) return false;
    const hadFields = 'source_take' in live || 'source_box' in live || 'freeze' in live
      || 'imported' in live || 'import_name' in live;
    if (!hadFields) return false;
    editor.host.undoStep?.();
    delete live.source_take;
    delete live.source_box;
    delete live.freeze;
    delete live.imported;
    delete live.import_name;
    editor.commit();
    editor.host.undoStep?.();
    return true;
  }

  _needsListAsk(boxId) {
    if (this.editor.box()?.id !== boxId) return false;
    const status = this.editor.stale ? null : this.editor.status;
    if (status?.ok === true && !status.unavailable) {
      const key = this.statusKey(boxId, status);
      if (this.asked?.box === boxId && this.asked?.key === key) return false;
    }
    return true;
  }

  async clearCurrent(section) {
    if (this.editor.readOnly?.length || this.waiting(section)) return;
    const boxId = this.list.box;
    section.confirm = null;
    await this.change(section, 'clear', {box: boxId}, async (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true);
      this._clearClipSourceState(boxId);
      await this.editor.host.refresh?.();
      const number = this.editor.state.boxes.findIndex((box) => box.id === boxId) + 1;
      const msg = found.archived
        ? `Clip ${number} cleared for a new take; previous take moved to Takes.`
        : `Clip ${number} is ready for a new take.`;
      return this.setNote(section, boxId, msg, false);
    });
    if (this._needsListAsk(boxId)) this.ask(boxId);
  }

  // Counts what a delete would remove, then asks before removing it.
  async remove(section, request) {
    if (request.scope === 'current' && this.editor.readOnly?.length) return;
    if (this.waiting(section)) return;
    const boxId = this.list.box;
    const patchId = section.patch ? this.list.patch : null;
    const otherTarget = section.patch ? {box: boxId, patch: patchId} : {box: boxId, bridge: section.bridge};
    const body = {
      ...request,
      ...(request.scope === 'other' ? otherTarget : {}),
      ...(request.scope === 'current' ? {box: boxId} : {}),
    };
    const found = await this.editor.host.takes('delete', {...body, apply: false});
    if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
    const protectedCount = Number(found.protected_by_checkpoints) || 0;
    const protectedNote = protectedCount > 0
      ? ` (${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints)` : '';
    if (!found.count) {
      if (request.scope === 'current' && protectedCount > 0) {
        return this.setNote(section, boxId,
          'Can’t delete the current take: it is referenced by a checkpoint, split clip, or comp. Use New take instead to clear the clip while keeping the take.',
          false, patchId);
      }
      return this.setNote(section, boxId,
        request.scope === 'current' ? 'No current take to delete.' : `No takes to delete${protectedNote}.`,
        false, patchId);
    }
    const keptNote = protectedCount > 0
      ? ` ${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints will be kept.` : '';
    const askText = request.scope === 'current'
      ? `Delete current take (${size(found.bytes)})? This can’t be undone.`
      : `Delete ${counted(found)}? This can’t be undone.${keptNote}`;
    section.confirm = {text: askText, label: 'Delete', take: request.scope === 'take' ? request.take : null,
      inUse: request.scope === 'current', go: () => this.removeNow(section, boxId, body, patchId)};
    if (section.patch) this.showPatch();
    else this.show();
  }

  async removeNow(section, boxId, body, patchId = null) {
    section.confirm = null;
    await this.change(section, 'delete', {...body, apply: true}, async (found) => {
      if (!found?.ok) return this.setNote(section, boxId, found?.error ?? 'Takes unavailable.', true, patchId);
      if (body.scope === 'current') {
        if (found.count > 0) {
          this._clearClipSourceState(boxId);
          await this.editor.host.refresh?.();
          return this.setNote(section, boxId, `Deleted current take (${size(found.bytes)}).`, false, patchId);
        }
        if (Number(found.protected_by_checkpoints) > 0) {
          return this.setNote(section, boxId,
            'Can’t delete the current take: it is referenced by a checkpoint, split clip, or comp. Use New take instead to clear the clip while keeping the take.',
            false, patchId);
        }
      }
      const protectedCount = Number(found.protected_by_checkpoints) || 0;
      const protectedNote = protectedCount > 0
        ? ` (${protectedCount} ${protectedCount === 1 ? 'take' : 'takes'} protected by checkpoints kept)` : '';
      return this.setNote(section, boxId, `Deleted ${counted(found)}${protectedNote}.`, false, patchId);
    });
    if (section.patch) {
      if (this.patchTarget?.boxId === boxId && this.patchTarget?.patchId === patchId) this.askPatch(boxId, patchId);
    } else if (body.scope === 'current' ? this._needsListAsk(boxId) : this.editor.box()?.id === boxId) {
      this.ask(boxId);
    }
  }

  // A request that moves or removes take files: the player lets go of its video first, and takes it back after.
  async change(section, action, body, done) {
    if (section.patch) this.showPatch();
    else this.show();
    section.root.dispatchEvent(new CustomEvent('h3c-takes-changing', {bubbles: true}));
    try {
      await done(await this.editor.host.takes(action, body));
    } finally {
      section.root.dispatchEvent(new CustomEvent('h3c-takes-changed', {bubbles: true}));
    }
  }
}
