// Studio pictures: files uploaded into the Timeline itself, in slots numbered after the node's 16 wired inputs,
// with no last slot. Every picture list shows them through the host's connected(), and the node loads them with
// ComfyUI's Load Image.
import * as model from './h3c_timeline_model.mjs?v=7b0681b2664b';
import { openImageLightbox } from './h3c_reference_pictures.mjs?v=93fc0b97992c';
import { decorateIcon, icon } from './h3c_icons.mjs?v=9c4c93a4ede6';

const FIRST_SLOT = 17;
const STYLE_ID = 'h3cq-style';
const CSS = `
.h3cq-list { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.h3cq-card { display: flex; align-items: center; gap: 10px; padding: 6px; border: 1px solid #343a46; border-radius: 6px; background: #1a1c22; min-width: 0; }
.h3cq-card:hover { border-color: #465066; }
.h3cq-tile { position: relative; width: 64px; height: 64px; flex: 0 0 64px; border-radius: 6px; }
.h3cq-tile-open,
.h3cx-studio .h3cq-tile-open {
  position: relative; display: block; width: 64px; height: 64px; min-width: 64px; min-height: 64px; padding: 0 !important; margin: 0;
  border: 1px solid #343a46; border-radius: 6px; background: #15171c; color: #dfe3ea; overflow: hidden; cursor: zoom-in;
  transition: border-color 120ms ease;
}
.h3cq-tile.no-image .h3cq-tile-open,
.h3cx-studio .h3cq-tile.no-image .h3cq-tile-open { cursor: default; }
.h3cq-tile:hover .h3cq-tile-open, .h3cq-tile:focus-within .h3cq-tile-open { border-color: #5b84c9; }
.h3cq-tile-open:focus-visible { outline: 2px solid #8fbcff; outline-offset: 1px; }
.h3cq-tile-img { display: block; width: 100%; height: 100%; object-fit: cover; }
.h3cq-tile-fallback { display: flex; align-items: center; justify-content: center; width: 100%; height: 100%; padding-bottom: 12px; box-sizing: border-box; color: #8c95a4; }
.h3cq-tile-fallback svg { width: 18px; height: 18px; }
.h3cq-tile-scrim { position: absolute; inset: auto 0 0 0; padding: 10px 4px 3px;
  background: linear-gradient(to top, rgba(10, 12, 17, .92) 0%, rgba(10, 12, 17, .55) 60%, transparent 100%); pointer-events: none; }
.h3cq-tile-slot { display: block; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 10px; line-height: 1.15;
  color: #dfe6f2; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
.h3cq-tile-actions { position: absolute; top: 3px; right: 3px; z-index: 2; display: inline-flex; gap: 3px;
  opacity: 0; pointer-events: none; transition: opacity 120ms ease; }
.h3cq-tile:hover .h3cq-tile-actions, .h3cq-tile:focus-within .h3cq-tile-actions { opacity: 1; pointer-events: auto; }
.h3cq-tile-act,
.h3cx-studio .h3cq-tile-actions .h3cq-tile-act.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width: 20px; height: 20px; min-width: 20px; min-height: 20px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, .2); background: rgba(13, 15, 20, .86); color: #dfe3ea; cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cq-tile-act svg,
.h3cx-studio .h3cq-tile-actions .h3cq-tile-act.h3ci-button svg { width: 11px; height: 11px; flex: 0 0 11px; }
.h3cq-tile-act:hover:not(:disabled),
.h3cx-studio .h3cq-tile-actions .h3cq-tile-act.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background: #3d6bb8; border-color: #6b97e0; color: #fff; }
.h3cq-tile-act.is-danger:hover:not(:disabled),
.h3cx-studio .h3cq-tile-actions .h3cq-tile-act.is-danger.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background: #b93c3c; border-color: #e06c6c; color: #fff; }
.h3cq-meta { display: flex; flex-direction: column; gap: 4px; flex: 1 1 0; min-width: 0; }
.h3cq-head { display: flex; align-items: center; gap: 6px; min-width: 0; }
.h3cq-slot { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; font-weight: 600; color: #b7d0f7;
  padding: 1px 5px; border-radius: 4px; background: #212734; border: 1px solid #334057; flex: none; }
.h3cq-file { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 11px; color: #aab1bd; }
.h3ct-text.h3cq-title { width: 100%; min-width: 0; box-sizing: border-box; }
@media (pointer: coarse) {
  .h3cq-tile-actions { opacity: 1; pointer-events: auto; }
}
`;

function ensureStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, title, onClick) {
  const node = el('button', 'h3ct-button', label);
  node.type = 'button';
  node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

// A slot something still names is not free, so a new picture never takes over a removed one's mentions.
function namedSlots(state) {
  const names = new Set();
  for (const text of [state.prompt, ...state.boxes.map((box) => box.prompt)]) {
    for (const {name} of model.mentions(text)) names.add(name);
  }
  for (const box of state.boxes) for (const name of [box.first, box.last]) if (name) names.add(name);
  for (const entity of Array.isArray(state.bible?.entities) ? state.bible.entities : []) {
    if (!entity || typeof entity !== 'object') continue;
    for (const name of Array.isArray(entity.pictures) ? entity.pictures : []) names.add(name);
    for (const look of Array.isArray(entity.looks) ? entity.looks : []) for (const name of Array.isArray(look?.pictures) ? look.pictures : []) names.add(name);
  }
  return names;
}

const heldSlots = (state) => [...(state.pictures ?? []), ...(state.refmods ?? [])].map((item) => item?.slot).filter(Boolean);

// The first `count` slots from image17 up that no picture or RefMod holds and nothing in the Timeline names.
export function freeSlots(state, count = 1) {
  const used = new Set([...heldSlots(state), ...namedSlots(state)]);
  const free = [];
  for (let number = FIRST_SLOT; free.length < count; number++) {
    if (!used.has(`image${number}`)) free.push(`image${number}`);
  }
  return free;
}

// The number of the highest image slot the Timeline holds or names, or 0.
export function highestSlot(state) {
  let highest = 0;
  for (const name of [...heldSlots(state), ...namedSlots(state)]) {
    const number = /^image([1-9]\d*)$/.exec(name)?.[1];
    if (number) highest = Math.max(highest, Number(number));
  }
  return highest;
}

export function pictureRefs(state, viewUrl) {
  return (state.pictures ?? []).map((picture) => ({name: picture.slot, title: picture.title || picture.file.filename,
    file: picture.file.filename, mediaFile: picture.file, preview: viewUrl(picture.file), studio: true}));
}

export function usedBy(state, slot) {
  const numbers = state.boxes.flatMap((box, index) => box.first === slot || box.last === slot
    || model.mentions(box.prompt).some((item) => item.name === slot) ? [index + 1] : []);
  if (!numbers.length) return '';
  const last = numbers.at(-1);
  const boxes = numbers.length === 1 ? `Clip ${last}` : numbers.length === 2 ? `Clip ${numbers[0]} and clip ${last}`
    : `Clips ${numbers.slice(0, -1).join(', ')} and ${last}`;
  return `${boxes} used @${slot}.`;
}

export function addPictures(state, uploads) {
  const free = freeSlots(state, uploads.length);
  state.pictures ??= [];
  return uploads.map((upload, index) => {
    state.pictures.push({slot: free[index], file: upload.file});
    return free[index];
  });
}

export function removePicture(state, slot) {
  state.pictures = (state.pictures ?? []).filter((picture) => picture.slot !== slot);
  if (state.disabled_refs) state.disabled_refs = state.disabled_refs.filter((name) => name !== slot);
  if (state.reference_descriptions) delete state.reference_descriptions[slot];
}

export class PicturesPanel {
  constructor(editor) {
    this.editor = editor;
    this.root = el('details', 'h3ct-advanced');
    this.input = el('input');
    this.input.type = 'file';
    this.input.accept = 'image/*';
    this.input.hidden = true;
    this.input.addEventListener('change', () => {
      const files = [...(this.input.files ?? [])];
      const chosen = this.chosen;
      this.input.value = '';
      this.chosen = null;
      if (chosen && files.length) this.run(chosen, files);
    });
    this.busy = false;
    this.note = '';
    this.problem = false;
    this.root.addEventListener('dragover', (event) => {
      if (this.busy || (this.editor?.readOnly?.length ?? 0) > 0) return;
      const types = Array.from(event.dataTransfer?.types ?? []);
      if (!types.includes('application/x-h3c-media-pool-asset')) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
    });
    this.root.addEventListener('drop', (event) => {
      if (this.busy || (this.editor?.readOnly?.length ?? 0) > 0) return;
      const raw = event.dataTransfer?.getData?.('application/x-h3c-media-pool-asset');
      if (!raw) return;
      let asset = null;
      try { asset = JSON.parse(raw); } catch { asset = null; }
      if (!asset || (asset.kind !== 'still' && asset.kind !== 'cast')) return;
      const filename = String(asset.file?.filename ?? '').trim();
      if (!filename) return;
      event.preventDefault();
      event.stopPropagation();
      this.editor.host?.undoStep?.();
      const [slot] = addPictures(this.state, [{
        file: {
          filename,
          subfolder: String(asset.file?.subfolder ?? ''),
          type: String(asset.file?.type ?? 'input'),
        },
      }]);
      if (slot) {
        const pic = this.state.pictures?.find((item) => item.slot === slot);
        if (pic) {
          if (asset.label) pic.title = String(asset.label);
          if (asset.kind === 'cast' && asset.meta?.cast_id) pic.cast_asset_id = String(asset.meta.cast_id);
        }
      }
      this.note = slot ? `Added to @${slot}.` : '';
      this.problem = false;
      this.editor.commit();
      this.editor.host?.undoStep?.();
      this.editor.renderRefmods();
    });
  }

  get state() { return this.editor.state; }

  // Opens the file chooser. What `task(files)` changes lands as one Timeline edit, recorded when the upload ends,
  // unless `task` returns false because it committed the edit itself. `report(text)` hears the progress and any
  // error too, for an Upload… button on another page than this panel.
  choose(multiple, task, report) {
    if (this.busy) return;
    this.chosen = {task, report};
    this.input.multiple = multiple;
    this.input.click();
  }

  async run({task, report}, files) {
    const say = (text, problem = false) => {
      this.note = text;
      this.problem = problem;
      report?.(text, problem);
    };
    this.busy = true;
    say(files.length > 1 ? `Uploading ${files.length} pictures…` : 'Uploading the picture…');
    this.render();
    try {
      const committed = await task(files) === false;
      say('');
      if (!committed) {
        this.editor.commit();
        this.editor.host.undoStep?.();
      }
    } catch (error) {
      say(error.message, true);
    } finally {
      this.busy = false;
      this.editor.renderRefmods();
    }
  }

  async upload(files) {
    const uploads = [];
    for (const file of files) uploads.push(await this.editor.host.uploadPicture(file));
    return uploads;
  }

  // + Picture adds every chosen file, in file-name order; Upload… beside a frame adds one and passes its slot to `use`.
  add(use, report) {
    this.choose(!use, async (files) => {
      const sorted = [...files].sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
      const slots = addPictures(this.state, await this.upload(sorted));
      use?.(slots[0]);
    }, report);
  }

  // Upload… in a Cast page picker: `edit(slot)` makes the bible edit that uses the new picture and commits the picture
  // with it, resolving to whether it landed. When it didn't, the picture leaves again.
  addTo(edit, report) {
    this.choose(false, async ([file]) => {
      const [slot] = addPictures(this.state, await this.upload([file]));
      let landed = false;
      try {
        landed = await edit(slot);
      } finally {
        if (!landed) removePicture(this.state, slot);
      }
      return false;
    }, report);
  }

  replace(slot) {
    this.choose(false, async ([file]) => {
      const [upload] = await this.upload([file]);
      const picture = this.state.pictures?.find((item) => item.slot === slot);
      if (!picture) throw new Error(`@${slot} was removed while its new file was uploading.`);
      picture.file = upload.file;
    });
  }

  remove(slot) {
    const used = usedBy(this.state, slot);
    removePicture(this.state, slot);
    this.note = used ? `${used} Its mentions now show as missing; Undo brings the picture back.` : '';
    this.problem = false;
    this.editor.commit();
    this.editor.renderRefmods();
  }

  setTitle(slot, value) {
    const picture = this.state.pictures?.find((item) => item.slot === slot);
    if (!picture) return;
    if (value.trim()) picture.title = value.trim();
    else delete picture.title;
    this.editor.commit();
    this.editor.renderRefmods();
  }

  render() {
    ensureStyle();
    const pictures = this.state.pictures ?? [];
    const opened = this.root.open;
    this.root.replaceChildren(el('summary', null, `Pictures${pictures.length ? ` (${pictures.length})` : ''}`));
    this.root.open = opened;
    const add = decorateIcon(button('', '', () => this.add()), 'upload', 'Add pictures', {text: true});
    add.title = 'Upload pictures into the Timeline, each in the next free slot from @image17';
    add.disabled = this.busy;
    const actions = el('div', 'h3ct-row');
    actions.append(add, this.input);
    const hint = el('p', this.problem ? 'h3ct-hint problem' : 'h3ct-hint',
      this.note || 'Pictures saved in the Timeline work like connected ones, in any clip.');
    hint.setAttribute('role', 'status');
    this.root.append(actions, hint);
    const refs = new Map(this.editor.host.connected().images.map((ref) => [ref.name, ref]));
    const list = el('div', 'h3cq-list');
    for (const picture of pictures) {
      const ref = refs.get(picture.slot) ?? {name: picture.slot, title: picture.title || picture.file?.filename || ''};
      const previewUrl = ref.preview ?? (picture.file ? this.editor.host.viewUrl?.(picture.file) : null);
      const card = el('div', 'h3cq-card');
      card.dataset.slot = picture.slot;

      const tile = el('div', `h3cq-tile${previewUrl ? ' has-image' : ' no-image'}`);
      const openBtn = el('button', 'h3cq-tile-open');
      openBtn.type = 'button';
      const label = picture.title || picture.file?.filename || picture.slot;
      openBtn.title = previewUrl ? `@${picture.slot} · ${label} · Click to preview` : `@${picture.slot} · ${label}`;
      openBtn.setAttribute('aria-label', `Preview @${picture.slot}`);
      if (previewUrl) {
        openBtn.setAttribute('aria-haspopup', 'dialog');
        const img = el('img', 'h3cq-tile-img');
        img.src = previewUrl;
        img.alt = '';
        img.loading = 'lazy';
        img.draggable = false;
        const fallback = () => {
          const fb = el('span', 'h3cq-tile-fallback');
          fb.setAttribute('aria-hidden', 'true');
          fb.append(icon('image'));
          return fb;
        };
        img.addEventListener('error', () => img.replaceWith(fallback()));
        openBtn.append(img);
        openBtn.addEventListener('click', (event) => {
          event.preventDefault?.();
          openImageLightbox({
            src: previewUrl,
            title: `@${picture.slot} · ${label}`,
            opener: openBtn,
            mount: this.root,
          });
        });
      } else {
        const fb = el('span', 'h3cq-tile-fallback');
        fb.setAttribute('aria-hidden', 'true');
        fb.append(icon('image'));
        openBtn.append(fb);
      }
      const scrim = el('span', 'h3cq-tile-scrim');
      scrim.append(el('span', 'h3cq-tile-slot', `@${picture.slot}`));
      openBtn.append(scrim);

      const tileActions = el('span', 'h3cq-tile-actions');
      const replaceBtn = el('button', 'h3cq-tile-act');
      replaceBtn.type = 'button';
      decorateIcon(replaceBtn, 'upload', 'Replace…');
      replaceBtn.title = `Upload another file into @${picture.slot}; mentions and frames keep pointing at it`;
      replaceBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.replace(picture.slot);
      });
      const removeBtn = el('button', 'h3cq-tile-act is-danger');
      removeBtn.type = 'button';
      decorateIcon(removeBtn, 'close', 'Remove');
      removeBtn.title = `Remove @${picture.slot} from the Timeline`;
      removeBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        this.remove(picture.slot);
      });
      tileActions.append(replaceBtn, removeBtn);
      tile.append(openBtn, tileActions);

      const meta = el('div', 'h3cq-meta');
      const head = el('div', 'h3cq-head');
      head.append(el('span', 'h3cq-slot', `@${picture.slot}`));
      if (picture.file?.filename) {
        const fileEl = el('span', 'h3cq-file', picture.file.filename);
        fileEl.title = picture.file.filename;
        head.append(fileEl);
      }
      const title = el('input', 'h3ct-text h3cq-title');
      title.type = 'text';
      title.value = picture.title ?? '';
      title.placeholder = 'Title';
      title.setAttribute('aria-label', `Title of @${picture.slot}`);
      title.addEventListener('change', () => this.setTitle(picture.slot, title.value));
      meta.append(head, title);

      card.append(tile, meta);
      list.append(card);
    }
    if (pictures.length) this.root.append(list);
  }
}
