// The Studio's scene map: the clip panel's Scene map section and the map page in the centre. Edits go through
// h3c_scene_maps.mjs, so a clip that continues another keeps sharing its map; the timeline editor commits them.
import * as maps from './h3c_scene_maps.mjs?v=1264025414f1';
import {SceneMapEditor, el, inputFile} from './h3c_scene_map_editor.mjs?v=bde2780568d9';
import {drawLayout, setLayoutAxisResolver} from './h3c_scene_map_draw.mjs?v=993368fe424e';
import {parseLayout} from './h3c_scene_map_model.mjs?v=e7a88f4152e0';
import {SwitchSection} from './h3c_switch_section.mjs?v=3555e2f9c2d9';
import {bindActionButton, bindTablist} from './h3c_a11y.mjs?v=07682f0adb7b';
import {focusSurface} from './h3c_focus.mjs?v=6ff91d818c20';
import {createAsyncResource, renderAsyncStatus} from './h3c_async.mjs?v=0bfe6bac6bbe';
import {
  CinematographyDirectorBar,
  analyzeClipContinuity,
  applyCameraPresetToState,
  applyEyelineClauseToBox,
  buildCanvasAxisGuide,
} from './h3c_eyeline_axis.mjs?v=92361d5fd660';

let nextSceneMapPageId = 0;

const MARKER_LOOK = ['label', 'icon', 'color', 'size', 'legend', 'text'];
const CAMERA_LOOK = ['fov', 'height', 'label', 'color'];
const PLACE = ['x', 'y', 'tx', 'ty'];
const PREVIEW_URL = '/h3c/scene-map/preview';
const STYLE_ID = 'h3csm-panel-style';
const STYLE = `
.h3csm-preview{width:100%;aspect-ratio:16/9;display:block;background:#14161b;border:1px solid #2c313c;border-radius:5px}
.h3csm-prompt pre{margin:4px 0 0;white-space:pre-wrap;font:11px/1.4 ui-monospace,monospace;color:#c6cbd4}
.h3csm-prompt-status{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:4px 0 0;font-size:11px;color:#f3b0a8}
.h3csm-prompt-status[hidden]{display:none}
.h3csm-page{height:100%;min-height:560px;gap:8px}
.h3csm-page-head{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.h3csm-tabs{display:inline-flex;align-items:center;gap:2px;padding:2px;border-radius:7px;background:#14171d;border:1px solid #2e3440;width:fit-content}
.h3csm-tabs .h3csm-tab,.h3cx-studio .h3csm-tabs .h3csm-tab{min-height:26px;padding:3px 10px!important;border:1px solid transparent!important;border-radius:5px;background:transparent;color:#aab1bd;font-size:12px;font-weight:500;cursor:pointer;transition:background-color .14s ease,border-color .14s ease,color .14s ease}
.h3csm-tabs .h3csm-tab:not(.on):not([aria-selected="true"]):hover:not(:disabled),.h3cx-studio .h3csm-tabs .h3csm-tab:not(.on):not([aria-selected="true"]):hover:not(:disabled){color:#e8ecf2;background:#ffffff0d;border-color:transparent!important;filter:none}
.h3csm-tabs .h3csm-tab.on,.h3csm-tabs .h3csm-tab[aria-selected="true"],.h3cx-studio .h3csm-tabs .h3csm-tab.on,.h3cx-studio .h3csm-tabs .h3csm-tab[aria-selected="true"]{background:#2a3a55;border-color:#5b84c9!important;color:#e3edff}
.h3csm-tabs .h3csm-tab:focus-visible{outline:2px solid #8fbcff;outline-offset:-2px}
.h3csm-holder{flex:1;min-height:0;display:flex;flex-direction:column}
@media(pointer:coarse){.h3csm-tabs .h3csm-tab,.h3cx-studio .h3csm-tabs .h3csm-tab{min-height:36px}}
`;

const pick = (value, keys) => Object.fromEntries(keys.map(key => [key, value[key]]));

// What the clip panel shows: whether the map is on, which clip it continues (as numbered in the Studio), and whether
// the map picture can go to the video, from the server's preview of this clip.
export function panelState(state, index, preview) {
  const box = state.boxes[index], source = maps.source(state, index);
  const video = preview?.video ?? {}, reason = video.reason ?? '';
  const sendVisible = video.mode === 'ref2va';
  return {on: !!box?.scene_map?.on, linkedTo: source === null ? null : source + 1, sendVisible,
    canSendPicture: sendVisible && !reason, sendReason: reason, multiShot: /\[Shot 2\]/.test(box?.prompt ?? '')};
}

// Applies what the editor changed in box `index`'s `phase` layout; true when the state changed.
export function applyLayout(state, index, phase, layout) {
  const shown = maps.layoutFor(state, index, phase);
  if (!shown) return false;
  const resolved = maps.resolve(state, index), was = parseLayout(shown), now = parseLayout(layout);
  let changed = false;
  const shared = {};
  if (now.width !== was.width || now.height !== was.height) Object.assign(shared, {width: now.width, height: now.height});
  if (now.scale !== was.scale) shared.scale = now.scale;
  if (now.legend.show !== was.legend.show || now.legend.position !== was.legend.position) shared.legend = {...now.legend};
  const look = was.camera ?? resolved.look;
  if (now.camera && CAMERA_LOOK.some(key => now.camera[key] !== look[key])) shared.camera = pick(now.camera, CAMERA_LOOK);
  if (Object.keys(shared).length) { maps.setShared(state, index, shared); changed = true; }
  if (!now.camera && was.camera) { maps.move(state, index, phase, {kind: 'camera'}, null); changed = true; }
  else if (now.camera && (!was.camera || PLACE.some(key => now.camera[key] !== was.camera[key]))) {
    maps.move(state, index, phase, {kind: 'camera'}, pick(now.camera, PLACE));
    changed = true;
  }
  const before = new Map(was.markers.map(marker => [marker.id, marker])), kept = new Set(now.markers.map(marker => marker.id));
  for (const marker of was.markers) {
    if (kept.has(marker.id)) continue;
    if (resolved.owners[marker.id] === index) maps.removeMarker(state, index, marker.id);
    else maps.setAbsent(state, index, marker.id, true);
    changed = true;
  }
  for (const marker of now.markers) {
    const prior = before.get(marker.id);
    if (!prior) {
      maps.addMarker(state, index, pick(marker, MARKER_LOOK), {x: marker.x, y: marker.y});
      changed = true;
      continue;
    }
    const patch = Object.fromEntries(MARKER_LOOK.filter(key => marker[key] !== prior[key]).map(key => [key, marker[key]]));
    if (Object.keys(patch).length) { maps.setLook(state, index, marker.id, patch); changed = true; }
    if (marker.x !== prior.x || marker.y !== prior.y) {
      maps.move(state, index, phase, {kind: 'marker', id: marker.id}, {x: marker.x, y: marker.y});
      changed = true;
    }
  }
  return changed;
}

// The editor's name for a map picture in the input folder (subfolder/name.png), or '' for none.
export function pictureName(picture) {
  if (!picture || picture.type !== 'input') return '';
  return picture.subfolder ? `${picture.subfolder}/${picture.filename}` : picture.filename;
}

// The "Added to the prompt" text for a preview from the server.
export function promptText(preview) {
  const video = preview?.video ?? {}, parts = video.parts;
  const lines = parts ? [parts.definition, parts.retention, parts.blocking].filter(Boolean) : [];
  const blocks = [['Video', ...(lines.length ? lines : [`Nothing: ${video.reason || 'the map is off.'}`]),
    ...(lines.length && video.reason ? [`(${video.reason})`] : [])].join('\n')];
  const stills = preview?.stills ?? {};
  if (stills.first) blocks.push(`First-frame still\n${stills.first}`);
  if (stills.last) blocks.push(`Last-frame still\n${stills.last}`);
  return blocks.join('\n\n');
}

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head.append(el('style', {id: STYLE_ID, textContent: STYLE}));
}

function viewUrl(api, file) {
  return api.apiURL(`/view?filename=${encodeURIComponent(file.filename)}&type=${file.type}&subfolder=${encodeURIComponent(file.subfolder ?? '')}`);
}

// The clip panel's Scene map section. `editor` is the TimelineEditor; render() follows its selected clip.
export class SceneMapSection {
  constructor(editor) {
    injectStyle();
    this.editor = editor;
    this.destroyed = false;
    this.preview = null;
    this.continuity = null;
    this.timer = null;
    this.pending = null;
    this.block = new SwitchSection('Scene map', {onToggle: on => {
      if (editor.readOnly.length) return;
      if (on) maps.enable(editor.state, editor.selected);
      else maps.disable(editor.state, editor.selected);
      editor.commit();
    }});
    this.root = this.block.root;
    this.canvas = el('canvas', {className: 'h3csm-preview', width: 320, height: 180});
    this.editButton = el('button', {type: 'button', className: 'h3ct-button', textContent: 'Edit map', title: 'Open the map in the centre'});
    // Move focus into the opened Scene Map editor instead of blurring to document.body so SwitchSection releases cleanly.
    bindActionButton(this.editButton, () => {
      const opened = editor.host.openSceneMap?.();
      if (opened && typeof document !== 'undefined' && document.activeElement === this.editButton) {
        if (typeof opened.focus === 'function') opened.focus();
        else if (opened.root) focusSurface(opened.root);
      }
    });
    this.director = new CinematographyDirectorBar({
      onToggleAxis: () => this.drawPreview(),
      onPairChange: () => {
        const locked = editor.readOnly.length > 0;
        const resolved = maps.resolve(editor.state, editor.selected);
        const phase = this.previewPhase(resolved);
        this.continuity = this.director.update(editor.state, editor.selected, {
          phase,
          locked,
          phaseNote: resolved?.source !== null ? 'Rigs animate clip end' : '',
        });
        this.drawPreview();
      },
      onPreset: (preset, pair) => {
        if (editor.readOnly.length) return;
        const resolved = maps.resolve(editor.state, editor.selected);
        if (!resolved) return;
        const targetPhase = resolved.source !== null ? 'end' : 'opening';
        const res = applyCameraPresetToState(editor.state, editor.selected, targetPhase, preset, pair);
        if (res.changed) editor.commit();
      },
      onInsertClause: clause => {
        if (editor.readOnly.length) return;
        if (applyEyelineClauseToBox(editor.state, editor.selected, clause)) editor.commit();
      },
    });
    this.sendInput = el('input', {type: 'checkbox'});
    this.sendInput.addEventListener('change', () => {
      const map = editor.box()?.scene_map;
      if (!map || editor.readOnly.length) return;
      map.video_picture = this.sendInput.checked;
      editor.commit();
    });
    this.sendField = el('label', {className: 'h3ct-check'}, this.sendInput, ' Send map picture to video');
    this.sendNote = el('p', {className: 'h3ct-hint'});
    this.shotNote = el('p', {className: 'h3ct-hint', textContent: 'The map applies to the first shot only.'});
    this.stillNote = el('p', {className: 'h3ct-hint', textContent: 'Only the MiniMax still recipe uses the map.'});
    this.promptEl = el('pre');
    this.previewStatus = el('div', {className: 'h3csm-prompt-status', hidden: true});
    this.promptDetails = el('details', {className: 'h3csm-prompt'}, el('summary', {textContent: 'Added to the prompt'}), this.promptEl, this.previewStatus);
    this.previewResource = createAsyncResource({
      isAvailable: () => Boolean(this.editor.host.api?.fetchApi),
      unavailableError: 'Could not reach the ComfyUI server. Check that ComfyUI is running and try again.',
      fallbackError: 'Could not load the scene map preview.',
      load: async ({text, boxId}) => {
        const api = this.editor.host.api;
        const response = await api.fetchApi(PREVIEW_URL, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({timeline: text, box: boxId}),
        });
        if (response?.status === 404 || response?.status === 405) {
          throw new Error('Restart ComfyUI, then refresh this page, to see what the map adds.');
        }
        if (response?.ok === false || (typeof response?.status === 'number' && response.status >= 400)) {
          const contentType = response?.headers?.get?.('content-type') ?? '';
          let serverError = '';
          if (typeof contentType === 'string' && contentType.toLowerCase().includes('application/json') && typeof response.json === 'function') {
            try {
              const body = await response.json();
              if (typeof body?.error === 'string' && body.error.trim()) serverError = body.error.trim();
            } catch {
              // Fall back to statusText / HTTP status if JSON error body is malformed.
            }
          }
          const err = new Error(serverError || response.statusText || `HTTP ${response.status}`);
          err.status = response.status;
          throw err;
        }
        const result = await response.json();
        if (result?.ok) return result;
        throw new Error(result?.error ?? `The preview failed (${response?.status ?? 'error'}).`);
      },
      onStateChange: (snap) => {
        if (this.destroyed) return;
        if (snap.status === 'ready') {
          if (this.pending === snap.key) this.pending = null;
          this.preview = {key: snap.key, value: snap.data, error: ''};
        } else if (snap.status === 'error') {
          if (this.pending === snap.failedKey) this.pending = null;
          if (this.preview?.key === snap.failedKey) this.preview = null;
        } else if (snap.status === 'idle') {
          if (this.pending === snap.pendingKey || snap.pendingKey === null) this.pending = null;
        }
        this.render();
      },
    });
    this.block.body.append(this.canvas, this.editButton, this.director.root, this.sendField, this.sendNote, this.shotNote, this.stillNote, this.promptDetails);
  }

  previewPhase(resolved) {
    return resolved?.source !== null && this.editor.box()?.scene_map?.end?.camera ? 'end' : 'opening';
  }

  cancelPendingPreview() {
    clearTimeout(this.timer);
    this.timer = null;
    this.pending = null;
    this.previewResource?.invalidate?.();
  }

  destroy() {
    this.destroyed = true;
    clearTimeout(this.timer);
    this.timer = null;
    this.pending = null;
    this.previewResource?.destroy?.();
    this.picture = null;
    this.adapterLoading = null;
  }

  render() {
    if (this.destroyed) return;
    const editor = this.editor, box = editor.box(), index = editor.selected, locked = editor.readOnly.length > 0;
    this.root.hidden = !box;
    if (!box) {
      this.cancelPendingPreview();
      return;
    }
    const key = `${box.id}\n${editor.host.read?.() ?? ''}`;
    const preview = this.previewResource.hasLoadedKey(key) ? this.previewResource.data : null;
    const info = panelState(editor.state, index, preview);
    this.block.set(info.on, {disabled: locked, state: info.on && info.linkedTo ? `Continues clip ${info.linkedTo}` : ''});
    if (!info.on) {
      this.director.root.hidden = true;
      this.continuity = null;
      this.cancelPendingPreview();
      return;
    }
    const resolved = maps.resolve(editor.state, index);
    const phase = this.previewPhase(resolved);
    this.continuity = this.director.update(editor.state, index, {
      phase,
      locked,
      phaseNote: info.linkedTo ? 'Rigs animate clip end' : '',
    });
    this.drawPreview(phase);
    this.editButton.disabled = false;
    this.sendField.hidden = !info.sendVisible;
    this.sendInput.checked = !!box.scene_map.video_picture;
    this.sendInput.disabled = locked || (!info.canSendPicture && !this.sendInput.checked);
    this.sendNote.textContent = info.sendReason;
    this.sendNote.hidden = !info.sendReason;
    this.shotNote.hidden = !info.multiShot;
    this.loadAdapter(box.id);
    this.stillNote.hidden = this.adapter?.box !== box.id || this.adapter.value === 'pixels';
    if (preview) {
      this.promptEl.hidden = false;
      this.promptEl.textContent = promptText(preview);
      renderAsyncStatus(this.previewStatus, {message: ''});
    } else if (this.previewResource.status === 'error' && this.previewResource.failedKey === key) {
      this.promptEl.hidden = true;
      this.promptEl.textContent = '';
      renderAsyncStatus(this.previewStatus, {
        resource: this.previewResource,
        showRetry: true,
        onRetry: () => this.fetchPreview(key, box.id, {immediate: true}),
      });
    } else {
      this.promptEl.hidden = false;
      this.promptEl.textContent = 'Checking…';
      renderAsyncStatus(this.previewStatus, {message: ''});
    }
    if (!this.previewResource.hasLoadedKey(key) && this.pending !== key && this.previewResource.failedKey !== key) {
      this.fetchPreview(key, box.id);
    }
  }

  fetchPreview(key, boxId, {immediate = false} = {}) {
    if (this.destroyed) return undefined;
    this.pending = key;
    clearTimeout(this.timer);
    this.timer = null;
    const run = () => {
      this.timer = null;
      if (this.destroyed) return undefined;
      const text = key.slice(key.indexOf('\n') + 1);
      if (!this.editor.host.api && this.pending === key) {
        this.pending = null;
      }
      return this.previewResource.load({text, boxId}, {key, force: immediate});
    };
    if (immediate) return run();
    this.timer = setTimeout(run, 300);
    return undefined;
  }

  async loadAdapter(boxId) {
    if (this.destroyed || this.adapter?.box === boxId || this.adapterLoading === boxId || !this.editor.host.stillControls) return;
    this.adapterLoading = boxId;
    let value = null;
    try { value = (await this.editor.host.stillControls())?.adapter ?? null; } catch { value = null; }
    if (this.destroyed) return;
    this.adapterLoading = null;
    this.adapter = {box: boxId, value};
    if (this.editor.box()?.id === boxId) this.render();
  }

  drawPreview(phase = null) {
    const editor = this.editor, resolved = maps.resolve(editor.state, editor.selected);
    const activePhase = phase ?? this.previewPhase(resolved);
    const layout = maps.layoutFor(editor.state, editor.selected, activePhase);
    const ratio = globalThis.devicePixelRatio || 1, box = this.canvas.getBoundingClientRect?.();
    if (!layout || !box?.width) return;
    this.canvas.width = Math.round(box.width * ratio);
    this.canvas.height = Math.round(box.height * ratio);
    const ctx = this.canvas.getContext('2d'), parsed = parseLayout(layout);
    const width = parsed.width ?? 1600, height = parsed.height ?? 900;
    const scale = Math.min(this.canvas.width / width, this.canvas.height / height);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.translate((this.canvas.width - width * scale) / 2, (this.canvas.height - height * scale) / 2);
    ctx.scale(scale, scale);
    const picture = resolved?.picture, api = editor.host.api;
    const url = picture && api ? viewUrl(api, picture) : null;
    if (url && this.picture?.url === url && this.picture.image.complete) ctx.drawImage(this.picture.image, 0, 0, width, height);
    else {
      ctx.fillStyle = '#26272b';
      ctx.fillRect(0, 0, width, height);
      if (url && this.picture?.url !== url) {
        const image = new Image();
        this.picture = {url, image};
        image.onload = () => { if (!this.destroyed && this.picture?.url === url) this.drawPreview(); };
        image.src = url;
      }
    }
    const axis = buildCanvasAxisGuide(this.continuity, {show: this.director.showAxis});
    drawLayout(ctx, parsed, width, height, {editor: false, axis});
  }
}

// The map page in the Studio's centre: Opening and End tabs over the editor for the selected clip.
export class SceneMapPage {
  constructor(root) {
    injectStyle();
    this.root = root;
    this.root.classList.add('h3csm-page');
    this.phase = 'opening';
    this.tabs = Object.fromEntries([['opening', 'Opening'], ['end', 'End']].map(([phase, text]) => {
      const tab = el('button', {type: 'button', className: 'h3ct-button h3csm-tab', textContent: text, title: `Where everything is at the clip’s ${text.toLowerCase()}`});
      tab.addEventListener('click', () => { this.phase = phase; this.refresh(this.timeline); });
      return [phase, tab];
    }));
    this.director = new CinematographyDirectorBar({
      onToggleAxis: () => this.editor?.draw(),
      onPairChange: () => this.refresh(this.timeline),
      onPreset: (preset, pair) => this.edit(() => (
        applyCameraPresetToState(this.timeline.state, this.timeline.selected, this.phase, preset, pair).changed
      )),
      onInsertClause: clause => this.edit(() => (
        applyEyelineClauseToBox(this.timeline.state, this.timeline.selected, clause)
      )),
    });
    this.message = el('p', {className: 'h3cx-note'});
    this.absentRow = el('div', {className: 'h3csm-page-head'});
    const tabTrack = el('div', {className: 'h3csm-tabs'}, ...Object.values(this.tabs));
    this.head = el('div', {className: 'h3csm-page-head'}, tabTrack);
    this.holder = el('div', {className: 'h3csm-holder'});
    this.phaseTabs = bindTablist({
      container: tabTrack,
      tabs: Object.entries(this.tabs).map(([key, tab]) => ({key, tab})),
      panel: this.holder,
      activeKey: this.phase,
      prefix: `h3csm-${++nextSceneMapPageId}`,
      label: 'Scene map phase',
      onSelect: (phase) => { this.phase = phase; this.refresh(this.timeline); },
    });
    this.root.append(this.head, this.absentRow, this.director.root, this.message, this.holder);
  }

  focus() {
    if (!this.head.hidden && this.phaseTabs?.focus(this.phase)) return true;
    return focusSurface(this.root);
  }

  refresh(timeline) {
    this.timeline = timeline;
    const box = timeline?.box(), index = timeline?.selected, state = timeline?.state;
    const resolved = box ? maps.resolve(state, index) : null;
    this.head.hidden = this.holder.hidden = this.absentRow.hidden = !resolved;
    this.message.hidden = !!resolved;
    if (!resolved) {
      this.director.root.hidden = true;
      this.message.textContent = box ? 'Turn on Scene map in this clip’s settings to give it a map.' : 'No clip selected.';
      return;
    }
    if (this.shown?.split(':')[0] !== box.id) this.phase = 'opening';
    for (const [phase, tab] of Object.entries(this.tabs)) {
      tab.classList.toggle('on', phase === this.phase);
    }
    this.phaseTabs.sync(this.phase);
    const other = this.phase === 'opening' ? 'end' : 'opening';
    const notice = this.phase === 'opening' && resolved.source !== null ? `Shared with clip ${resolved.source + 1}’s end` : '';
    const layout = resolved[this.phase], ghost = resolved[other], image = pictureName(resolved.picture);
    const locked = timeline.readOnly.length > 0;
    this.director.update(state, index, {phase: this.phase, locked});
    if (!this.editor) {
      this.editor = new SceneMapEditor({api: timeline.host.api, height: 0, layout, image, ghost, notice,
        onLayout: changed => this.changed(changed), onDragCancel: () => this.syncDirector(), onImage: name => this.picked(name),
        markerId: () => maps.nextMarkerId(this.timeline.state), decorate: (panel, marker) => this.decorate(panel, marker)});
      this.holder.append(this.editor.root);
    } else {
      this.editor.api = timeline.host.api;
      if (this.shown !== `${box.id}:${this.phase}`) this.editor.selected = null;
      this.editor.setLayout(layout, {ghost, notice, force: this.shown !== `${box.id}:${this.phase}`});
      if (this.editor.image !== image) this.editor.setImage(image);
    }
    setLayoutAxisResolver(this.editor.layout, liveLayout => {
      const pair = this.director.pairSelection(box.id);
      const liveContinuity = analyzeClipContinuity(state, index, {
        phase: this.phase,
        subjectAId: pair.subjectAId,
        subjectBId: pair.subjectBId,
        layoutOverride: liveLayout,
      });
      if (this.editor?.drag) {
        this.director.update(state, index, {phase: this.phase, locked, layoutOverride: liveLayout});
      }
      return buildCanvasAxisGuide(liveContinuity, {show: this.director.showAxis});
    });
    this.editor.draw();
    this.shown = `${box.id}:${this.phase}`;
    this.editor.root.inert = locked;
    this.renderAbsent(state, index, resolved, locked);
  }

  renderAbsent(state, index, resolved, locked) {
    const absent = resolved.source === null ? [] : state.boxes[index].scene_map.absent;
    const previous = absent.length ? maps.layoutFor(state, resolved.source, 'end') : null;
    const items = absent.map(id => previous?.markers.find(marker => marker.id === id)).filter(Boolean);
    this.absentRow.replaceChildren(...(items.length ? [el('span', {className: 'h3csm-hint', textContent: 'Not in this clip:'}),
      ...items.map(marker => {
        const back = el('button', {type: 'button', className: 'h3ct-button', textContent: `${marker.label || marker.id} · Bring back`, disabled: locked});
        back.addEventListener('click', () => this.edit(() => maps.setAbsent(state, index, marker.id, false)));
        return back;
      })] : []));
  }

  edit(change) {
    const timeline = this.timeline;
    if (!timeline || timeline.readOnly.length) return;
    if (change() !== false) timeline.commit();
  }

  syncDirector() {
    const timeline = this.timeline;
    const index = timeline?.selected, state = timeline?.state;
    if (!timeline || !state?.boxes?.[index]) return;
    this.director.update(state, index, {phase: this.phase, locked: timeline.readOnly.length > 0});
  }

  changed(layout) {
    this.edit(() => applyLayout(this.timeline.state, this.timeline.selected, this.phase, layout));
  }

  picked(name) {
    this.edit(() => maps.setShared(this.timeline.state, this.timeline.selected, {picture: name ? inputFile(name) : null}));
  }

  decorate(panel, marker) {
    const timeline = this.timeline, state = timeline.state, index = timeline.selected;
    const resolved = maps.resolve(state, index);
    if (resolved.owners[marker.id] !== index) {
      const absent = el('button', {type: 'button', className: 'h3ct-button', textContent: 'Not in this clip',
        title: 'Leave this marker out of this clip and the clips that continue it'});
      absent.addEventListener('click', () => this.edit(() => maps.setAbsent(state, index, marker.id, true)));
      panel.append(absent);
    }
    const entities = state.bible?.entities ?? [];
    if (!entities.length) return;
    const current = resolved.opening.markers.find(item => item.id === marker.id)?.entity ?? '';
    const select = el('select', {title: 'The Cast entry this marker stands for; the prompt then names it'},
      el('option', {value: '', textContent: '(not linked)'}),
      ...entities.map(entity => el('option', {value: entity.id, textContent: entity.name || entity.id})));
    select.value = current;
    select.addEventListener('change', () => this.edit(() => maps.setLook(state, index, marker.id, {entity: select.value})));
    panel.append(el('label', {}, 'Cast', select));
  }
}
