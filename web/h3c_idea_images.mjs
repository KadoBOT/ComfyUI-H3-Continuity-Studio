// Idea images belong to Story, independently of Timeline render references.
import {decorateIcon} from './h3c_icons.mjs?v=e91c97b6efd3';
import {openImageLightbox} from './h3c_reference_pictures.mjs?v=e2908c772d27';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function images(raw) {
  try { const value = JSON.parse(raw || '[]'); return Array.isArray(value) ? value : []; }
  catch { return []; }
}

export function ideaImagesRow(input, set) {
  if (!document.getElementById?.('h3ci-style')) {
    const style = el('style'); style.id = 'h3ci-style';
    style.textContent = `.h3ci-root{display:flex;flex-direction:column;gap:8px;min-width:0}
      .h3ci-grid{display:flex;flex-wrap:wrap;gap:8px}
      .h3ci-card{position:relative;width:96px;max-width:100%;min-width:0;border:1px solid #343a46;border-radius:6px;background:#1a1c22;overflow:hidden;transition:border-color 120ms ease}
      .h3ci-card:hover,.h3ci-card:focus-within{border-color:#5b84c9}
      .h3ci-preview,.h3cx-studio .h3ci-preview{position:relative;display:block;width:100%;height:88px;min-height:88px;padding:0!important;margin:0;border:0;background:#15171c;cursor:zoom-in;overflow:hidden}
      .h3ci-preview:focus-visible{outline:2px solid #8fbcff;outline-offset:-2px}
      .h3ci-preview img{display:block;width:100%;height:100%;object-fit:cover}
      .h3ci-actions{position:absolute;top:2px;right:2px;z-index:2;display:inline-flex;gap:var(--h3c-target-gap,4px);opacity:0;pointer-events:none;transition:opacity 120ms ease}
      .h3ci-card:hover .h3ci-actions,.h3ci-card:focus-within .h3ci-actions{opacity:1;pointer-events:auto}
      .h3ci-corner-btn,.h3cx-studio .h3ci-actions .h3ci-corner-btn.h3ci-button:not([role=tab]):has(>.h3ci-sr){position:relative;width:var(--h3c-target-min,24px);height:var(--h3c-target-min,24px);min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);padding:0!important;margin:0;
        display:inline-flex;align-items:center;justify-content:center;border-radius:50%;border:0;
        background:transparent;color:#dfe3ea;cursor:pointer;transition:color 120ms ease}
      .h3ci-corner-btn::before{content:"";position:absolute;width:20px;height:20px;border-radius:50%;border:1px solid rgba(255,255,255,.22);background:rgba(13,15,20,.86);pointer-events:none;z-index:0;transition:background-color 120ms ease,border-color 120ms ease}
      .h3ci-corner-btn svg,.h3cx-studio .h3ci-actions .h3ci-corner-btn.h3ci-button svg{position:relative;z-index:1;width:11px;height:11px;flex:0 0 11px}
      .h3ci-corner-btn:hover:not(:disabled),.h3cx-studio .h3ci-actions .h3ci-corner-btn.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled){background:transparent;border-color:transparent;color:#fff}
      .h3ci-corner-btn:hover:not(:disabled)::before{background:#3d6bb8;border-color:#6b97e0}
      .h3ci-corner-btn.is-danger:hover:not(:disabled),.h3cx-studio .h3ci-actions .h3ci-corner-btn.is-danger.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled){background:transparent;border-color:transparent;color:#fff}
      .h3ci-corner-btn.is-danger:hover:not(:disabled)::before{background:#b93c3c;border-color:#e06c6c}
      .h3ci-corner-btn:focus-visible{outline:2px solid #8fbcff;outline-offset:-1px}
      .h3ci-name{padding:4px 6px;font-size:10px;color:#cdd4e0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;border-top:1px solid #262b36}
      .h3ci-root button{cursor:pointer}.h3ci-root>.h3cx-idea-add{align-self:flex-start}.h3ci-note{font-size:11px;color:#aab1bd;overflow-wrap:anywhere}
      @media(pointer:coarse){.h3ci-actions{opacity:1;pointer-events:auto}}`;
    document.head.append(style);
  }
  const root = el('div', 'h3ci-root'), grid = el('div', 'h3ci-grid');
  const note = el('div', 'h3ci-note', 'Optional visual inspiration. Your text idea takes priority.');
  const chooser = Object.assign(el('input'), {type: 'file', accept: 'image/*', multiple: true, hidden: true});
  const add = decorateIcon(el('button', 'h3ct-button h3cx-idea-add'), 'image', 'Add idea images', {text: true}); add.type = 'button';
  let replacing = null, busy = false;
  const read = () => images(input.read ? input.read() : input.value);
  const save = (value) => { input.value = JSON.stringify(value); set(input.value); render(); };
  const pick = (index) => {
    replacing = index; chooser.multiple = index == null; chooser.value = ''; chooser.click();
  };
  add.addEventListener('click', () => pick(null));
  const render = () => {
    const blocked = busy || input.busy?.();
    grid.replaceChildren();
    read().forEach((item, index) => {
      const card = el('div', 'h3ci-card');
      const url = input.viewUrl(item.file);
      const label = item.file?.filename ? `${index + 1}. ${item.file.filename}` : `Idea image ${index + 1}`;
      const previewBtn = el('button', 'h3ci-preview');
      previewBtn.type = 'button';
      previewBtn.title = `${label} · Click to preview`;
      previewBtn.setAttribute('aria-label', `Preview ${label}`);
      previewBtn.setAttribute('aria-haspopup', 'dialog');
      const preview = Object.assign(el('img'), {src: url, alt: `Idea image ${index + 1}`, draggable: false});
      previewBtn.append(preview);
      previewBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        openImageLightbox({src: url, title: label, opener: previewBtn, mount: root});
      });

      const name = el('div', 'h3ci-name', label);
      name.title = label;

      const actions = el('div', 'h3ci-actions');
      const replace = el('button', 'h3ci-corner-btn');
      replace.type = 'button';
      decorateIcon(replace, 'upload', 'Replace');
      replace.title = `Replace ${label}`;
      replace.disabled = !!blocked;
      replace.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        pick(index);
      });

      const remove = el('button', 'h3ci-corner-btn is-danger');
      remove.type = 'button';
      decorateIcon(remove, 'close', 'Remove');
      remove.title = `Remove ${label}`;
      remove.disabled = !!blocked;
      remove.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        save(read().filter((_, position) => position !== index));
      });

      actions.append(replace, remove);
      card.append(previewBtn, actions, name);
      grid.append(card);
    });
    add.disabled = !!blocked;
  };
  chooser.addEventListener('change', async () => {
    const files = [...chooser.files];
    if (!files.length || busy) return;
    const index = replacing, before = index == null ? null : JSON.stringify(read()[index]);
    busy = true; note.textContent = 'Uploading idea images…'; render();
    try {
      const uploads = await input.upload(index == null ? files : files.slice(0, 1));
      const current = read();
      if (index == null) current.push(...uploads);
      else {
        if (JSON.stringify(current[index]) !== before) throw new Error('This idea image changed during upload. Try replacing it again.');
        current[index] = uploads[0];
      }
      save(current);
      note.textContent = 'Optional visual inspiration. Your text idea takes priority.';
    } catch (error) { note.textContent = error.message; }
    finally { busy = false; replacing = null; chooser.value = ''; chooser.multiple = true; render(); }
  });
  input.onChange?.(render);
  root.append(add, chooser, grid, note); render();
  return root;
}
