// The scene map editor without a node: pick a map picture, place markers and the camera, and edit the legend. The
// H3 Scene Map node (h3c_scene_map.js) and the Studio's map page both build one and keep the layout themselves.
import {LEGEND_POSITIONS, PALETTE, addMarker, hitTest, iconNames, parseLayout, serializeLayout, placeCamera} from './h3c_scene_map_model.mjs?v=e7a88f4152e0';
import {badge, drawLayout} from './h3c_scene_map_draw.mjs?v=993368fe424e';
import {ensureFocusStyle} from './h3c_dom.mjs?v=59dbfd6fe908';
import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {formatUserError} from './h3c_copy.mjs?v=57ebc74834cd';
import {createAsyncResource, renderAsyncStatus, runAsyncAction} from './h3c_async.mjs?v=0bfe6bac6bbe';

export const HEIGHT = 640;
const MODES = [['move', 'Move', 'Drag markers, the camera arrow or its aim ring'], ['marker', 'Add marker', 'Click the map to add a marker'],
  ['camera', 'Place camera', 'Press where the camera stands and drag towards where it looks']];
const PALETTE_NAMES = {
  '#e0352b': 'Red',
  '#ff7a1a': 'Orange',
  '#ffd23f': 'Yellow',
  '#2ec4b6': 'Teal',
  '#3a86ff': 'Blue',
  '#7b4bd6': 'Purple',
  '#ffffff': 'White',
  '#1d1d1f': 'Black',
};
let nextInstanceId = 0;
const clampUnit = value => Math.min(1, Math.max(0, value));
const percent = value => Math.round(clampUnit(value) * 100);
const MIN_CAMERA_DISTANCE = 1e-3;
function ensureCameraOffset(camera) {
  if (!camera || Math.hypot(camera.tx - camera.x, camera.ty - camera.y) >= MIN_CAMERA_DISTANCE) return;
  const offset = 0.05;
  camera.ty = camera.y + offset <= 1 ? camera.y + offset : Math.max(0, camera.y - offset);
}
const STYLE = `
.h3csm{box-sizing:border-box;display:flex;flex-direction:column;gap:6px;padding:4px;font:12px/1.3 system-ui,sans-serif;color:#dfe3ea}
.h3csm *{box-sizing:border-box}
.h3csm-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.h3csm-inline-label{display:inline-flex;gap:5px;align-items:center}
.h3csm button,.h3csm select,.h3csm input{font:inherit;color:#dfe3ea;background:#252a33;border:1px solid #3a414d;border-radius:5px;padding:3px 8px;min-height:26px;transition:background-color .14s ease,border-color .14s ease,color .14s ease}
.h3csm select,.h3csm input{background:#14171d;border-color:#343a46}
.h3csm button{cursor:pointer}
.h3csm button:not(.on):hover:not(:disabled){background:#2e343f;border-color:#4b5363}
.h3csm button:focus-visible,.h3csm select:focus-visible,.h3csm input:focus-visible{outline:var(--h3c-focus-width) solid var(--h3c-focus-color);outline-offset:var(--h3c-focus-offset)}
.h3csm button.on{background:#2a3a55;border-color:#5b84c9;color:#e3edff}
.h3csm-modes{display:inline-flex;align-items:center;gap:2px;padding:2px;border-radius:7px;background:#14171d;border:1px solid #2e3440}
.h3csm .h3csm-modes button,.h3cx-studio .h3csm .h3csm-modes button{min-height:24px;padding:2px 9px;border:1px solid transparent;border-radius:5px;background:transparent;color:#aab1bd;font-size:12px;font-weight:500}
.h3csm .h3csm-modes button:not(.on):not([aria-pressed="true"]):hover:not(:disabled),.h3cx-studio .h3csm .h3csm-modes button:not(.on):not([aria-pressed="true"]):hover:not(:disabled){color:#e8ecf2;background:#ffffff0d;border-color:transparent;filter:none}
.h3csm .h3csm-modes button.on,.h3csm .h3csm-modes button[aria-pressed="true"],.h3cx-studio .h3csm .h3csm-modes button.on,.h3cx-studio .h3csm .h3csm-modes button[aria-pressed="true"]{background:#2a3a55;border-color:#5b84c9;color:#e3edff}
.h3csm-icon{padding:1px!important;width:28px;height:28px;display:inline-flex;align-items:center;justify-content:center;background:#1c2028;border-color:#2f3644}
.h3csm button.h3csm-swatch{width:var(--h3c-target-min,24px);height:var(--h3c-target-min,24px);min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);padding:0;border-radius:50%}
.h3csm button.h3csm-swatch.on{outline:2px solid #ffd23f;outline-offset:1px}
.h3csm button.h3csm-swatch:focus-visible{outline:2px solid #8fbcff;outline-offset:2px}
.h3csm-stage{flex:1;min-height:200px;position:relative;background:#14161b;border:1px solid #2c313c;border-radius:6px;overflow:hidden}
.h3csm-stage canvas{width:100%;height:100%;display:block;touch-action:none}
.h3csm-stage canvas:focus-visible{outline:var(--h3c-focus-width) solid var(--h3c-focus-color);outline-offset:var(--h3c-focus-offset-inset)}
.h3csm-panel{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;min-height:34px;padding:5px 8px;border-radius:6px;background:#181b22;border:1px solid #2c313c}
.h3csm-panel label{display:inline-flex;gap:5px;align-items:center}
.h3csm-coord{width:56px}
.h3csm-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.h3csm-hint{color:#9aa3b2;font-size:11px}
.h3csm-image-status{display:inline-flex;flex-wrap:wrap;align-items:center;gap:6px;color:#f3b0a8;font-size:11px}
.h3csm-image-status[hidden]{display:none}
.h3csm-notice{color:#e8c872;font-size:11px}
.h3csm-notice:empty{display:none}
.h3csm select.h3csm-image{max-width:260px}
@media(pointer:coarse){.h3csm .h3csm-modes button,.h3cx-studio .h3csm .h3csm-modes button{min-height:36px}.h3csm button.h3csm-swatch{width:var(--h3c-target-coarse,44px);height:var(--h3c-target-coarse,44px);min-width:var(--h3c-target-coarse,44px);min-height:var(--h3c-target-coarse,44px)}}
`;

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(child => child != null));
  return node;
}

export function inputFile(value) {
  const parts = String(value).split('/');
  return {filename: parts.pop(), subfolder: parts.join('/'), type: 'input'};
}

// options: {layout, image, onLayout(layout), onDragCancel(), onImage(name), linked() -> bool, background, ghost, notice, height,
// decorate(panel, marker), markerId() -> string, api}. `image` is a name in ComfyUI's input folder (subfolder/name.png);
// `background` is a file shown instead while linked() is true; `ghost` is a layout drawn faintly under the live one;
// `height` 0 fills the parent.
export class SceneMapEditor {
  constructor(options) {
    this.options = options;
    this.api = options.api;
    this.layout = parseLayout(options.layout);
    this.last = serializeLayout(this.layout);
    this.image = options.image ?? '';
    this.background = options.background ?? null;
    this.ghost = options.ghost ? parseLayout(options.ghost) : null;
    this.selected = null;
    this.mode = 'move';
    this.icon = 'dot';
    this.color = PALETTE[0];
    this.picture = null;
    this.pictureUrl = null;
    this.drawFrame = null;
    this.destroyed = false;
    this.build();
    const height = options.height ?? HEIGHT;
    this.root.style.height = height ? `${height}px` : '100%';
    this.notice.textContent = options.notice ?? '';
    if (typeof ResizeObserver === 'function') {
      this.observer = new ResizeObserver(() => {
        if (this.drag) this.drag.box = null;
        this.draw();
      });
      this.observer.observe(this.stage);
    }
    this.loadImages();
    this.loadPicture();
    this.renderPanel();
  }

  // --- building -------------------------------------------------------------------------------------------------

  build() {
    ensureThemeStyle();
    ensureFocusStyle();
    if (!document.getElementById('h3csm-style')) document.head.append(el('style', {id: 'h3csm-style', textContent: STYLE}));
    const instanceId = ++nextInstanceId;
    this.imageSelect = el('select', {className: 'h3csm-image', title: 'Map picture from the input folder'});
    this.imageSelect.addEventListener('change', () => this.chooseImage(this.imageSelect.value));
    this.fileInput = el('input', {type: 'file', accept: 'image/*', hidden: true});
    this.fileInput.addEventListener('change', () => this.upload(this.fileInput.files?.[0]));
    this.uploadButton = el('button', {type: 'button', textContent: 'Upload…', title: 'Upload a map picture to the input folder'});
    this.uploadButton.addEventListener('click', () => {
      if (!this.uploadButton.disabled && !this.fileInput.disabled) this.fileInput.click();
    });
    this.sourceNote = el('span', {className: 'h3csm-hint'});
    this.imageStatus = el('span', {className: 'h3csm-image-status', hidden: true});
    this.imagesResource = createAsyncResource({
      isAvailable: () => Boolean(this.api?.fetchApi),
      unavailableError: 'Could not reach the ComfyUI server. Check that ComfyUI is running and try again.',
      fallbackError: 'Could not load map pictures from the input folder.',
      load: async () => {
        const response = await this.api.fetchApi('/h3c/scene-map/images');
        if (response?.ok === false || (typeof response?.status === 'number' && response.status >= 400)) {
          const err = new Error(response.statusText || `HTTP ${response.status}`);
          err.status = response.status;
          throw err;
        }
        const payload = await response.json();
        return Array.isArray(payload?.images) ? payload.images : [];
      },
    });
    const pictureRow = el('div', {className: 'h3csm-row'},
      el('label', {className: 'h3csm-inline-label'}, 'Map', this.imageSelect), this.uploadButton, this.fileInput, this.sourceNote, this.imageStatus);

    this.modeButtons = MODES.map(([mode, text, title]) => {
      const button = el('button', {type: 'button', className: 'h3csm-mode', textContent: text, title});
      button.addEventListener('click', () => { this.mode = mode; this.renderTools(); });
      return button;
    });
    this.iconButtons = iconNames().map(({key, name}) => {
      const canvas = el('canvas', {width: 48, height: 48});
      canvas.style.cssText = 'width:24px;height:24px';
      canvas.setAttribute('aria-hidden', 'true');
      const button = el('button', {type: 'button', className: 'h3csm-icon', title: name}, canvas);
      button.setAttribute('aria-label', name);
      button.dataset.icon = key;
      button.addEventListener('click', () => this.chooseIcon(key));
      return button;
    });
    this.swatches = PALETTE.map(color => {
      const name = PALETTE_NAMES[color.toLowerCase()] ?? color;
      const button = el('button', {type: 'button', className: 'h3csm-swatch', title: name});
      button.setAttribute('aria-label', name);
      button.style.background = color;
      button.dataset.color = color;
      button.addEventListener('click', () => this.chooseColor(color));
      return button;
    });
    this.colorInput = el('input', {type: 'color', title: 'Other color', value: this.color});
    this.colorInput.setAttribute('aria-label', 'Custom marker color');
    this.colorInput.style.cssText = 'width:30px;padding:0';
    this.colorInput.addEventListener('input', () => this.chooseColor(this.colorInput.value));
    const modeTrack = el('div', {className: 'h3csm-modes'}, ...this.modeButtons);
    modeTrack.setAttribute('role', 'group');
    modeTrack.setAttribute('aria-label', 'Map edit mode');
    const toolRow = el('div', {className: 'h3csm-row'}, modeTrack);
    const iconRow = el('div', {className: 'h3csm-row'}, ...this.iconButtons);
    iconRow.setAttribute('role', 'group');
    iconRow.setAttribute('aria-label', 'Marker icon');
    const colorRow = el('div', {className: 'h3csm-row'}, ...this.swatches, this.colorInput);
    colorRow.setAttribute('role', 'group');
    colorRow.setAttribute('aria-label', 'Marker color');

    this.notice = el('div', {className: 'h3csm-notice'});
    this.summary = el('div', {id: `h3csm-summary-${instanceId}`, className: 'h3csm-sr'});
    this.liveStatus = el('div', {className: 'h3csm-sr'});
    this.liveStatus.setAttribute('aria-live', 'polite');
    this.liveStatus.setAttribute('aria-atomic', 'true');
    this.canvas = el('canvas', {tabIndex: 0});
    this.canvas.setAttribute('role', 'application');
    this.canvas.setAttribute('aria-roledescription', 'interactive scene map');
    this.canvas.setAttribute('aria-label', 'Scene map canvas');
    this.canvas.setAttribute('aria-describedby', this.summary.id);
    this.stage = el('div', {className: 'h3csm-stage'}, this.canvas, this.summary, this.liveStatus);
    this.canvas.addEventListener('pointerdown', event => this.pointerDown(event));
    this.canvas.addEventListener('pointermove', event => this.pointerMove(event));
    this.canvas.addEventListener('pointerup', event => this.pointerUp(event));
    this.canvas.addEventListener('pointercancel', event => this.cancelDrag(event));
    this.canvas.addEventListener('lostpointercapture', event => this.cancelDrag(event));
    this.canvas.addEventListener('keydown', event => this.keyDown(event));
    this.onWindowBlur = () => {
      if (this.drag) this.cancelDrag();
    };
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('blur', this.onWindowBlur);
    }

    this.itemSelect = el('select', {className: 'h3csm-item-select', title: 'Select a marker, the camera, or its aim target'});
    this.itemSelect.addEventListener('change', () => {
      const hit = this.parseItemValue(this.itemSelect.value);
      this.select(hit, {announce: true});
    });
    const itemRow = el('div', {className: 'h3csm-row'}, el('label', {className: 'h3csm-inline-label'}, 'Selected item', this.itemSelect));

    this.panel = el('div', {className: 'h3csm-panel'});
    this.legendShow = el('input', {type: 'checkbox'});
    this.legendShow.addEventListener('change', () => { this.layout.legend.show = this.legendShow.checked; this.commit(); });
    this.legendPosition = el('select', {}, ...LEGEND_POSITIONS.map(value => el('option', {value, textContent: value.replace('-', ' ')})));
    this.legendPosition.setAttribute('aria-label', 'Legend position');
    this.legendPosition.addEventListener('change', () => { this.layout.legend.position = this.legendPosition.value; this.commit(); });
    this.scaleInput = el('input', {type: 'range', min: 0.5, max: 2.5, step: 0.05, title: 'Size of every marker, label and the legend'});
    this.scaleInput.addEventListener('input', () => { this.layout.scale = Number(this.scaleInput.value); this.commit(); });
    const legendRow = el('div', {className: 'h3csm-row'},
      el('label', {className: 'h3csm-inline-label'}, this.legendShow, 'Legend'), this.legendPosition,
      el('label', {className: 'h3csm-inline-label'}, 'Size', this.scaleInput));
    const hint = el('div', {className: 'h3csm-hint', textContent:
      'The arrow is the camera: its tip is the lens. The dashed view cone and aim ring are only shown here, never drawn into the map. '
      + 'Keyboard: Tab or [ / ] cycles items, Arrow keys nudge (Shift for fine), Enter/Space places in Add/Camera mode, Delete removes, Escape cancels drag or clears selection.'});
    this.root = el('div', {className: 'h3csm'}, pictureRow, toolRow, iconRow, colorRow, this.notice, this.stage, itemRow, this.panel, legendRow, hint);
    this.renderTools();
  }

  // --- state ----------------------------------------------------------------------------------------------------

  commit() {
    const value = serializeLayout(this.layout);
    if (value !== this.last) {
      this.last = value;
      this.options.onLayout?.(JSON.parse(value));
    }
    this.renderItemPicker();
    this.updateAccessibleState();
    this.draw();
  }

  // Replaces the layout without reporting it back; a selected marker stays selected when it is still there. The same
  // layout again leaves the panel alone, so a field being typed in keeps its focus.
  setLayout(layout, extra = {}) {
    const hadDrag = Boolean(this.drag);
    if (hadDrag) {
      const pointerId = this.drag.pointerId;
      this.drag = null;
      this.moved = false;
      this.cancelScheduledDraw();
      if (pointerId !== undefined) {
        try { this.canvas.releasePointerCapture?.(pointerId); } catch {}
      }
      this.options.onDragCancel?.();
    }
    const marker = this.selectedMarker(), parsed = parseLayout(layout);
    if ('ghost' in extra) this.ghost = extra.ghost ? parseLayout(extra.ghost) : null;
    if ('notice' in extra && this.notice.textContent !== (extra.notice ?? '')) this.notice.textContent = extra.notice ?? '';
    if (serializeLayout(parsed) === this.last && !extra.force && !hadDrag) return this.draw();
    this.layout = parsed;
    this.last = serializeLayout(parsed);
    if (marker) {
      const index = this.layout.markers.findIndex(item => item.id === marker.id);
      this.selected = index >= 0 ? {kind: 'marker', index} : null;
    } else if (this.selected && !this.layout.camera) this.selected = null;
    this.renderPanel();
    this.renderTools();
    this.draw();
  }

  selectedMarker() {
    return this.selected?.kind === 'marker' ? this.layout.markers[this.selected.index] : null;
  }

  selectableItems() {
    const items = this.layout.markers.map((_, index) => ({kind: 'marker', index}));
    if (this.layout.camera) items.push({kind: 'camera'}, {kind: 'target'});
    return items;
  }

  itemValue(hit) {
    if (!hit) return '';
    if (hit.kind === 'marker') return `marker:${hit.index}`;
    return hit.kind;
  }

  parseItemValue(value) {
    if (!value) return null;
    if (value === 'camera' && this.layout.camera) return {kind: 'camera'};
    if (value === 'target' && this.layout.camera) return {kind: 'target'};
    if (value.startsWith('marker:')) {
      const index = Number(value.slice(7));
      if (Number.isInteger(index) && index >= 0 && index < this.layout.markers.length) return {kind: 'marker', index};
    }
    return null;
  }

  itemName(hit) {
    if (!hit) return 'none';
    if (hit.kind === 'marker') {
      const marker = this.layout.markers[hit.index];
      if (!marker) return 'marker';
      return marker.label ? `Marker ${hit.index + 1}: ${marker.label}` : `Marker ${hit.index + 1} (${marker.id})`;
    }
    const cameraLabel = this.layout.camera?.label || 'CAMERA';
    return hit.kind === 'target' ? `${cameraLabel} aim target` : `${cameraLabel} position`;
  }

  announce(message) {
    if (this.liveStatus) this.liveStatus.textContent = message;
  }

  updateAccessibleState() {
    if (!this.summary) return;
    const modeLabel = MODES.find(([mode]) => mode === this.mode)?.[1] ?? this.mode;
    const count = this.layout.markers.length;
    const markerText = `${count} ${count === 1 ? 'marker' : 'markers'}`;
    const camera = this.layout.camera;
    const cameraText = camera
      ? `Camera at ${percent(camera.x)}%, ${percent(camera.y)}% aiming at ${percent(camera.tx)}%, ${percent(camera.ty)}%`
      : 'No camera placed';
    const selectedText = this.selected ? `Selected: ${this.itemName(this.selected)}` : 'No item selected';
    this.summary.textContent = `Mode: ${modeLabel}. ${cameraText}. ${markerText}. ${selectedText}.`;
  }

  renderItemPicker() {
    if (!this.itemSelect) return;
    const options = [el('option', {value: '', textContent: '(none)'}),
      ...this.selectableItems().map(hit => el('option', {value: this.itemValue(hit), textContent: this.itemName(hit)}))];
    this.itemSelect.replaceChildren(...options);
    this.itemSelect.value = this.itemValue(this.selected);
  }

  select(hit, {announce = false} = {}) {
    this.selected = hit;
    const marker = this.selectedMarker();
    if (marker) { this.icon = marker.icon; this.color = marker.color; }
    this.renderPanel();
    this.renderTools();
    this.draw();
    if (announce) this.announce(hit ? `Selected ${this.itemName(hit)}.` : 'Selection cleared.');
  }

  chooseIcon(icon) {
    this.icon = icon;
    const marker = this.selectedMarker();
    if (marker) { marker.icon = icon; this.renderPanel(); this.commit(); }
    if (!marker && this.mode !== 'marker') this.mode = 'marker';
    this.renderTools();
  }

  chooseColor(color) {
    this.color = color;
    const marker = this.selectedMarker();
    if (marker) { marker.color = color; this.commit(); }
    this.renderTools();
  }

  removeSelected() {
    const removed = this.selected ? this.itemName(this.selected) : null;
    if (this.selected?.kind === 'marker') this.layout.markers.splice(this.selected.index, 1);
    else if (this.selected?.kind === 'camera' || this.selected?.kind === 'target') this.layout.camera = null;
    else return;
    this.select(null);
    this.commit();
    if (removed) this.announce(`Removed ${removed}.`);
  }

  // --- the map picture ------------------------------------------------------------------------------------------

  linked() {
    return Boolean(this.options.linked?.());
  }

  viewUrl(file) {
    const name = file.filename, subfolder = file.subfolder ?? '';
    return this.api.apiURL(`/view?filename=${encodeURIComponent(name)}&type=${file.type}&subfolder=${encodeURIComponent(subfolder)}`);
  }

  async loadImages({force = true} = {}) {
    if (this.destroyed) return undefined;
    const pending = this.imagesResource.load(undefined, {force});
    const reqGen = this.imagesResource.generation;
    const result = await pending;
    if (this.destroyed || !this.imagesResource.isCurrent(reqGen)) return undefined;
    const current = this.image;
    if (this.imagesResource.status === 'error') {
      const preserved = current ? [el('option', {value: current, textContent: current})] : [];
      this.imageSelect.replaceChildren(
        el('option', {value: '', textContent: '(could not load pictures)'}),
        ...preserved,
      );
      this.imageSelect.value = current;
      renderAsyncStatus(this.imageStatus, {
        resource: this.imagesResource,
        showRetry: true,
        onRetry: () => this.loadImages({force: true}),
      });
      return undefined;
    }
    const images = Array.isArray(result) ? [...result] : [];
    if (current && !images.includes(current)) images.unshift(current);
    this.imageSelect.replaceChildren(el('option', {value: '', textContent: images.length ? '(choose a picture)' : '(no pictures in input)'}),
      ...images.map(name => el('option', {value: name, textContent: name})));
    this.imageSelect.value = current;
    renderAsyncStatus(this.imageStatus, {message: ''});
    return images;
  }

  // Shows a picture without reporting it back.
  setImage(name) {
    this.image = name ?? '';
    if (this.imageSelect.value !== this.image) this.imageSelect.value = this.image;
    this.loadPicture();
  }

  chooseImage(name) {
    this.options.onImage?.(name);
    this.setImage(name);
  }

  async upload(file) {
    if (!file || this.destroyed) return undefined;
    return runAsyncAction({
      button: this.uploadButton,
      busyLabel: 'Uploading…',
      onBusyChange: (busy) => {
        if (!this.destroyed) this.fileInput.disabled = busy;
      },
    }, async () => {
      if (this.destroyed) return;
      const body = new FormData();
      body.append('image', file);
      body.append('type', 'input');
      body.append('subfolder', 'maps');
      this.sourceNote.setAttribute?.('role', 'status');
      this.sourceNote.textContent = 'Uploading map picture…';
      try {
        const response = await this.api.fetchApi('/upload/image', {method: 'POST', body});
        if (this.destroyed) return;
        if (response?.ok === false || (typeof response?.status === 'number' && response.status >= 400)) {
          const err = new Error(response.statusText || '');
          err.status = response.status;
          throw err;
        }
        const saved = await response.json();
        if (this.destroyed) return;
        const name = saved.subfolder ? `${saved.subfolder}/${saved.name}` : saved.name;
        this.chooseImage(name);
        await this.loadImages({force: true});
      } catch (error) {
        if (this.destroyed) return;
        this.sourceNote.setAttribute?.('role', 'alert');
        this.sourceNote.textContent = `Upload failed: ${formatUserError(error, 'Could not upload the map picture. Please try again.')}`;
      } finally {
        this.fileInput.value = '';
      }
    });
  }

  loadPicture() {
    let file = null;
    const linked = this.linked();
    if (linked) {
      file = this.background;
      this.sourceNote.textContent = file ? 'Showing the connected background from the last run.' : 'Run the node once to show the connected background.';
    } else {
      file = this.image ? inputFile(this.image) : null;
      this.sourceNote.textContent = '';
    }
    this.imageSelect.disabled = linked;
    const url = file ? this.viewUrl(file) : null;
    if (url === this.pictureUrl) return this.draw();
    this.pictureUrl = url;
    this.picture = null;
    this.draw();
    if (!url) return;
    const picture = new Image();
    picture.onload = () => {
      if (this.destroyed || this.pictureUrl !== url) return;
      this.picture = picture;
      // The Studio describes the camera from these before the node runs, so keep them with the layout.
      const width = file.width ?? picture.naturalWidth, height = file.height ?? picture.naturalHeight;
      if (this.layout.width !== width || this.layout.height !== height) {
        this.layout.width = width;
        this.layout.height = height;
        this.commit();
      } else this.draw();
    };
    picture.onerror = () => { if (this.pictureUrl === url) this.sourceNote.textContent = 'The map picture could not be loaded.'; };
    picture.src = url;
  }

  // --- drawing --------------------------------------------------------------------------------------------------

  size() {
    return {width: this.layout.width ?? this.picture?.naturalWidth ?? 1600, height: this.layout.height ?? this.picture?.naturalHeight ?? 900};
  }

  frame(box) {
    const {width, height} = this.size();
    const rect = box ?? this.canvas.getBoundingClientRect();
    const scale = Math.min(rect.width / width, rect.height / height) || 1;
    return {width, height, scale, x: (rect.width - width * scale) / 2, y: (rect.height - height * scale) / 2, box: rect};
  }

  scheduleDraw() {
    if (this.destroyed) return;
    if (typeof requestAnimationFrame !== 'function') {
      this.draw();
      return;
    }
    if (this.drawFrame != null) return;
    this.drawFrame = requestAnimationFrame(() => {
      this.drawFrame = null;
      if (!this.destroyed) this.draw();
    });
  }

  cancelScheduledDraw() {
    if (this.drawFrame == null) return;
    if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.drawFrame);
    this.drawFrame = null;
  }

  draw(box) {
    this.cancelScheduledDraw();
    const ratio = window.devicePixelRatio || 1;
    const rect = box ?? this.drag?.box ?? this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    if (this.drag && !this.drag.box) this.drag.box = rect;
    const targetWidth = Math.round(rect.width * ratio);
    const targetHeight = Math.round(rect.height * ratio);
    if (this.canvas.width !== targetWidth) this.canvas.width = targetWidth;
    if (this.canvas.height !== targetHeight) this.canvas.height = targetHeight;
    const ctx = this.canvas.getContext('2d');
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    const view = this.frame(rect);
    ctx.save();
    ctx.translate(view.x, view.y);
    ctx.scale(view.scale, view.scale);
    if (this.picture) ctx.drawImage(this.picture, 0, 0, view.width, view.height);
    else {
      ctx.fillStyle = '#26272b';
      ctx.fillRect(0, 0, view.width, view.height);
    }
    if (this.ghost) {
      ctx.save();
      ctx.globalAlpha = 0.35;
      drawLayout(ctx, this.ghost, view.width, view.height, {editor: false});
      ctx.restore();
    }
    drawLayout(ctx, this.layout, view.width, view.height, {selected: this.selected});
    ctx.restore();
    if (!this.picture) {
      ctx.fillStyle = '#aaa';
      ctx.font = '13px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(this.linked() ? 'Run once to show the connected background' : 'Choose or upload a map picture', rect.width / 2, 22);
    }
  }

  renderTools() {
    this.modeButtons.forEach((button, index) => {
      const active = MODES[index][0] === this.mode;
      button.classList.toggle('on', active);
      button.setAttribute('aria-pressed', String(active));
    });
    for (const button of this.iconButtons) {
      const active = button.dataset.icon === this.icon;
      button.classList.toggle('on', active);
      button.setAttribute('aria-pressed', String(active));
      const ctx = button.firstChild.getContext('2d');
      ctx.clearRect(0, 0, 48, 48);
      badge(ctx, 24, 24, 19, button.dataset.icon, this.color, button.dataset.icon === 'text' ? 'A' : '');
    }
    for (const swatch of this.swatches) {
      const active = swatch.dataset.color === this.color;
      swatch.classList.toggle('on', active);
      swatch.setAttribute('aria-pressed', String(active));
    }
    this.colorInput.value = this.color;
    this.legendShow.checked = this.layout.legend.show;
    this.legendPosition.value = this.layout.legend.position;
    this.scaleInput.value = String(this.layout.scale);
    this.canvas.style.cursor = this.mode === 'move' ? 'default' : 'crosshair';
    this.updateAccessibleState();
  }

  field(labelText, input, apply) {
    input.addEventListener(input.type === 'checkbox' ? 'change' : 'input', () => { apply(input); this.commit(); });
    return el('label', {}, labelText, input);
  }

  coordInput(value) {
    return el('input', {type: 'number', className: 'h3csm-coord', min: 0, max: 100, step: 1, value: percent(value)});
  }

  parseCoord(input) {
    if (input.value === '') return null;
    const value = Number(input.value);
    return Number.isFinite(value) ? clampUnit(value / 100) : null;
  }

  renderPanel() {
    this.renderItemPicker();
    this.updateAccessibleState();
    const marker = this.selectedMarker(), camera = this.selected && this.selected.kind !== 'marker' ? this.layout.camera : null;
    const remove = el('button', {type: 'button', textContent: 'Delete'});
    remove.addEventListener('click', () => this.removeSelected());
    if (marker) {
      const label = el('input', {value: marker.label, placeholder: 'e.g. STRAY', maxLength: 60});
      label.style.width = '140px';
      const text = el('input', {value: marker.text, maxLength: 3, placeholder: '1'});
      text.style.width = '44px';
      const xInput = this.coordInput(marker.x);
      const yInput = this.coordInput(marker.y);
      const size = el('input', {type: 'range', min: 0.5, max: 2.5, step: 0.05, value: marker.size});
      const legend = el('input', {type: 'checkbox', checked: marker.legend});
      this.panel.replaceChildren(...[
        this.field('Label', label, input => { marker.label = input.value.trim().slice(0, 60); }),
        marker.icon === 'text' ? this.field('Text', text, input => { marker.text = input.value.trim().slice(0, 3); }) : null,
        this.field('X %', xInput, input => { const value = this.parseCoord(input); if (value !== null) marker.x = value; }),
        this.field('Y %', yInput, input => { const value = this.parseCoord(input); if (value !== null) marker.y = value; }),
        this.field('Size', size, input => { marker.size = Number(input.value); }),
        this.field('In legend', legend, input => { marker.legend = input.checked; }), remove].filter(Boolean));
      this.options.decorate?.(this.panel, marker);
    } else if (camera) {
      const label = el('input', {value: camera.label, maxLength: 40});
      label.style.width = '100px';
      const xInput = this.coordInput(camera.x);
      const yInput = this.coordInput(camera.y);
      const txInput = this.coordInput(camera.tx);
      const tyInput = this.coordInput(camera.ty);
      const fov = el('input', {type: 'number', min: 5, max: 170, step: 1, value: Math.round(camera.fov)});
      fov.style.width = '56px';
      const height = el('input', {type: 'number', min: 0, max: 10000, step: 0.1, value: camera.height});
      height.style.width = '60px';
      this.panel.replaceChildren(
        this.field('Label', label, input => { camera.label = input.value.trim().slice(0, 40) || 'CAMERA'; }),
        this.field('X %', xInput, input => { const value = this.parseCoord(input); if (value !== null) { camera.x = value; ensureCameraOffset(camera); } }),
        this.field('Y %', yInput, input => { const value = this.parseCoord(input); if (value !== null) { camera.y = value; ensureCameraOffset(camera); } }),
        this.field('Aim X %', txInput, input => { const value = this.parseCoord(input); if (value !== null) { camera.tx = value; ensureCameraOffset(camera); } }),
        this.field('Aim Y %', tyInput, input => { const value = this.parseCoord(input); if (value !== null) { camera.ty = value; ensureCameraOffset(camera); } }),
        this.field('Field of view °', fov, input => { const value = Number(input.value); if (value >= 5 && value <= 170) camera.fov = value; }),
        this.field('Lens height m', height, input => { const value = Number(input.value); if (value >= 0) camera.height = value; }), remove);
    } else {
      this.panel.replaceChildren(el('span', {className: 'h3csm-hint', textContent: this.layout.camera
        ? 'Select a marker or the camera to edit it.' : 'Use Place camera to add the camera, then Add marker for each character.'}));
    }
  }

  // --- pointer --------------------------------------------------------------------------------------------------

  point(event, box) {
    const view = this.frame(box);
    const x = (event.clientX - view.box.left - view.x) / view.scale, y = (event.clientY - view.box.top - view.y) / view.scale;
    return {x, y, u: Math.min(1, Math.max(0, x / view.width)), v: Math.min(1, Math.max(0, y / view.height)), view};
  }

  pointerDown(event) {
    if (event.button !== 0 || this.drag) return;
    event.preventDefault();
    event.stopPropagation();
    this.canvas.focus();
    const p = this.point(event);
    const box = p.view.box;
    const beforeLayout = JSON.parse(serializeLayout(this.layout));
    const beforeSelected = this.selected ? {...this.selected} : null;
    const pointerId = event.pointerId;
    this.moved = false;
    if (this.mode === 'marker') {
      const index = addMarker(this.layout, p.u, p.v, {icon: this.icon, color: this.color});
      if (this.options.markerId) this.layout.markers[index].id = this.options.markerId();
      this.drag = {kind: 'marker', index, box, pointerId, beforeLayout, beforeSelected};
      if (pointerId !== undefined) {
        try { this.canvas.setPointerCapture?.(pointerId); } catch {}
      }
      this.select({kind: 'marker', index});
      return;
    }
    if (this.mode === 'camera') {
      placeCamera(this.layout, p.u, p.v);
      this.drag = {kind: 'aim', x: p.u, y: p.v, box, pointerId, beforeLayout, beforeSelected};
      if (pointerId !== undefined) {
        try { this.canvas.setPointerCapture?.(pointerId); } catch {}
      }
      this.select({kind: 'camera'});
      return;
    }
    const hit = hitTest(this.layout, p.view.width, p.view.height, p.x, p.y);
    if (hit?.kind === 'camera') {
      const camera = this.layout.camera;
      this.drag = {kind: 'camera', dx: camera.x - p.u, dy: camera.y - p.v, box, pointerId, beforeLayout, beforeSelected};
    } else if (hit?.kind === 'marker') {
      const marker = this.layout.markers[hit.index];
      this.drag = {kind: 'marker', index: hit.index, dx: marker.x - p.u, dy: marker.y - p.v, box, pointerId, beforeLayout, beforeSelected};
    } else this.drag = hit ? {...hit, box, pointerId, beforeLayout, beforeSelected} : null;
    if (this.drag && pointerId !== undefined) {
      try { this.canvas.setPointerCapture?.(pointerId); } catch {}
    }
    this.select(hit);
  }

  pointerMove(event) {
    const drag = this.drag;
    if (drag && drag.pointerId !== undefined && event?.pointerId !== undefined && event.pointerId !== drag.pointerId) return;
    const p = this.point(event, drag?.box);
    if (!drag) {
      if (this.mode === 'move') this.canvas.style.cursor = hitTest(this.layout, p.view.width, p.view.height, p.x, p.y) ? 'grab' : 'default';
      return;
    }
    if (!drag.box) drag.box = p.view.box;
    event.stopPropagation();
    const clamp = value => Math.min(1, Math.max(0, value));
    const camera = this.layout.camera;
    if (drag.kind === 'marker') {
      const marker = this.layout.markers[drag.index];
      if (!marker) return;
      marker.x = clamp(p.u + (drag.dx ?? 0));
      marker.y = clamp(p.v + (drag.dy ?? 0));
    } else if (drag.kind === 'camera' && camera) {
      camera.x = clamp(p.u + drag.dx);
      camera.y = clamp(p.v + drag.dy);
      ensureCameraOffset(camera);
    } else if (drag.kind === 'target' && camera) {
      camera.tx = p.u;
      camera.ty = p.v;
      ensureCameraOffset(camera);
    } else if (drag.kind === 'aim') {
      placeCamera(this.layout, drag.x, drag.y, p.u, p.v);
    }
    this.moved = true;
    this.scheduleDraw();
  }

  pointerUp(event) {
    const drag = this.drag;
    if (!drag) return;
    if (drag.pointerId !== undefined && event?.pointerId !== undefined && event.pointerId !== drag.pointerId) return;
    event.stopPropagation();
    const pointerId = drag.pointerId ?? event?.pointerId;
    const added = drag.kind === 'marker' && this.mode === 'marker';
    const moved = this.moved;
    const pendingDraw = this.drawFrame != null;
    this.drag = null;
    this.moved = false;
    this.cancelScheduledDraw();
    if (pointerId !== undefined) {
      try { this.canvas.releasePointerCapture?.(pointerId); } catch {}
    }
    if (moved || added || this.mode === 'camera') this.commit();
    else if (pendingDraw) this.draw();
    if (moved) this.renderPanel();
    if (this.mode === 'camera') { this.mode = 'move'; this.renderTools(); }
  }

  cancelDrag(event) {
    const drag = this.drag;
    if (!drag) return;
    if (drag.pointerId !== undefined && event?.pointerId !== undefined && event.pointerId !== drag.pointerId) return;
    event?.stopPropagation?.();
    const pointerId = drag.pointerId ?? event?.pointerId;
    this.drag = null;
    this.moved = false;
    this.cancelScheduledDraw();
    if (pointerId !== undefined) {
      try { this.canvas.releasePointerCapture?.(pointerId); } catch {}
    }
    for (const key of Object.keys(this.layout)) delete this.layout[key];
    Object.assign(this.layout, drag.beforeLayout);
    this.options.onDragCancel?.();
    this.select(drag.beforeSelected);
    this.announce('Drag canceled.');
  }

  nudgeSelected(dx, dy) {
    if (!this.selected) return false;
    if (this.selected.kind === 'marker') {
      const marker = this.selectedMarker();
      if (!marker) return false;
      marker.x = clampUnit(marker.x + dx);
      marker.y = clampUnit(marker.y + dy);
      this.renderPanel();
      this.commit();
      this.announce(`${this.itemName(this.selected)} moved to ${percent(marker.x)}%, ${percent(marker.y)}%.`);
      return true;
    }
    const camera = this.layout.camera;
    if (!camera) return false;
    if (this.selected.kind === 'camera') {
      camera.x = clampUnit(camera.x + dx);
      camera.y = clampUnit(camera.y + dy);
      ensureCameraOffset(camera);
      this.renderPanel();
      this.commit();
      this.announce(`${this.itemName(this.selected)} moved to ${percent(camera.x)}%, ${percent(camera.y)}%.`);
      return true;
    }
    if (this.selected.kind === 'target') {
      camera.tx = clampUnit(camera.tx + dx);
      camera.ty = clampUnit(camera.ty + dy);
      ensureCameraOffset(camera);
      this.renderPanel();
      this.commit();
      this.announce(`${this.itemName(this.selected)} moved to ${percent(camera.tx)}%, ${percent(camera.ty)}%.`);
      return true;
    }
    return false;
  }

  cycleSelection(direction, {wrap = true} = {}) {
    const items = this.selectableItems();
    if (!items.length) return false;
    const currentValue = this.itemValue(this.selected);
    const currentIndex = items.findIndex(item => this.itemValue(item) === currentValue);
    let nextIndex;
    if (wrap) {
      if (currentIndex === -1) nextIndex = direction > 0 ? 0 : items.length - 1;
      else nextIndex = (currentIndex + direction + items.length) % items.length;
    } else if (direction > 0) {
      if (currentIndex === -1) nextIndex = 0;
      else if (currentIndex < items.length - 1) nextIndex = currentIndex + 1;
      else return false;
    } else {
      if (currentIndex <= 0) return false;
      nextIndex = currentIndex - 1;
    }
    this.select(items[nextIndex], {announce: true});
    return true;
  }

  keyDown(event) {
    if (this.drag) {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === 'Escape') this.cancelDrag(event);
      return;
    }
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      event.stopPropagation();
      this.removeSelected();
    } else if (event.key === 'Escape') {
      event.stopPropagation();
      this.select(null, {announce: true});
    } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown' || event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      if (!this.selected) return;
      event.preventDefault();
      event.stopPropagation();
      const step = event.shiftKey ? 0.005 : 0.02;
      const dx = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
      const dy = event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0;
      this.nudgeSelected(dx, dy);
    } else if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
      if (this.mode === 'marker') {
        event.preventDefault();
        event.stopPropagation();
        const index = addMarker(this.layout, 0.5, 0.5, {icon: this.icon, color: this.color});
        if (this.options.markerId) this.layout.markers[index].id = this.options.markerId();
        const hit = {kind: 'marker', index};
        this.select(hit);
        this.commit();
        this.announce(`Added ${this.itemName(hit)} at 50%, 50%.`);
      } else if (this.mode === 'camera') {
        event.preventDefault();
        event.stopPropagation();
        placeCamera(this.layout, 0.5, 0.5);
        this.mode = 'move';
        const hit = {kind: 'camera'};
        this.select(hit);
        this.commit();
        this.announce(`Placed ${this.itemName(hit)} at 50%, 50%.`);
      }
    } else if (event.key === ']' || event.key === '[') {
      event.preventDefault();
      event.stopPropagation();
      this.cycleSelection(event.key === ']' ? 1 : -1, {wrap: true});
    } else if (event.key === 'Tab') {
      if (this.cycleSelection(event.shiftKey ? -1 : 1, {wrap: false})) {
        event.preventDefault();
        event.stopPropagation();
      }
    }
  }

  destroy() {
    this.destroyed = true;
    const drag = this.drag;
    if (drag) {
      const pointerId = drag.pointerId;
      this.drag = null;
      this.moved = false;
      if (pointerId !== undefined) {
        try { this.canvas.releasePointerCapture?.(pointerId); } catch {}
      }
    }
    if (this.onWindowBlur && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('blur', this.onWindowBlur);
      this.onWindowBlur = null;
    }
    this.imagesResource?.destroy?.();
    this.cancelScheduledDraw();
    this.observer?.disconnect();
  }
}
