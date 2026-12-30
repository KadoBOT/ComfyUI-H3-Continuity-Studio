// Reference chips, shared image lightbox, and picture pickers.
import { decorateIcon, icon } from './h3c_icons.mjs?v=e91c97b6efd3';
import { ensureFocusStyle, setAccessibleLabel } from './h3c_dom.mjs?v=59dbfd6fe908';
import { wireRadioGroup } from './h3c_a11y.mjs?v=86429c164546';
import { openAccessibleModalDialog } from './h3c_focus_trap.mjs?v=b350e23a78be';
import { ensureThemeStyle } from './h3c_theme.mjs?v=dc1eef746715';

const STYLE_ID = 'h3cp-style';
const CSS = `
.h3ci-sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.h3cp-chip { display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: 100%; font-size: 12px; line-height: 1.3; box-sizing: border-box; }
.h3ct-chip.h3cp-chip { padding: 2px 8px 2px 3px; font-size: 12px; }
.h3cp-thumb, .h3cp-mark { flex: none; width: 24px; height: 24px; border-radius: 4px; }
.h3cp-thumb { display: block; object-fit: cover; background: var(--h3c-bg); border: 1px solid var(--h3c-border); }
.h3cp-mark { display: inline-flex; align-items: center; justify-content: center; background: var(--h3b-bg); color: var(--h3b-muted); border: 1px solid var(--h3c-border); }
.h3cp-mark svg { width: 13px; height: 13px; flex: none; }
.h3cp-chip b, .h3cp-tag { font-weight: 600; white-space: nowrap; }
.h3cp-tag { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; line-height: 1.2;
  padding: 1px 5px; border-radius: 4px; background: var(--h3c-surface-elevated); border: 1px solid var(--h3b-line); color: var(--h3c-accent-text); }
.h3cp-chip.missing .h3cp-tag { background: var(--h3c-danger-surface); border-color: var(--h3c-danger-surface-border); color: var(--h3c-danger-text); }
.h3cp-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--h3b-muted); }
.h3cp-chip.missing .h3cp-title { color: var(--h3c-danger-text); }
.h3cp-image-chip.is-previewable { padding: 2px 8px 2px 3px; min-height: 30px; border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-low); color: var(--h3c-text); cursor: zoom-in; transition: border-color 120ms ease, background-color 120ms ease; }
.h3cp-image-chip.is-previewable:hover { border-color: var(--h3c-state-active-border); background: var(--h3c-surface-elevated); }
.h3cp-image-chip.is-previewable:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cp-image-chip.is-previewable .h3cp-thumb { width: 24px; height: 24px; border-radius: 4px; border-color: var(--h3b-line); }
button .h3cp-image-chip.is-previewable { padding: 0; min-height: 0; border: 0; background: transparent; cursor: inherit; }
.h3cp-audio-chip { height: 30px; padding: 2px 10px 2px 4px; border: 1px solid var(--h3c-border); border-radius: 15px;
  background: var(--h3c-surface-low); color: var(--h3c-text); transition: border-color 120ms ease, background-color 120ms ease; }
.h3cp-audio-chip:hover { border-color: var(--h3b-hover-line); background: var(--h3c-surface-elevated); }
.h3cp-audio-chip.is-playing { border-color: var(--h3b-accent-line); background: var(--h3b-pressed); }
.h3cp-audio-chip.is-playing .h3cp-tag { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3cp-audio-chip .h3cp-audio-play,
.h3cx-studio .h3cp-audio-chip .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  flex: none; width: 22px; height: 22px; min-width: 22px; min-height: 22px; padding: 0 !important; margin: 0;
  display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid var(--h3b-line); background: var(--h3b-bg); color: var(--h3c-text); cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cp-audio-chip .h3cp-audio-play svg,
.h3cx-studio .h3cp-audio-chip .h3cp-audio-play.h3ci-button svg { width: 11px; height: 11px; flex: 0 0 11px; }
.h3cp-audio-chip .h3cp-audio-play:hover:not(:disabled),
.h3cx-studio .h3cp-audio-chip .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background: var(--h3b-hover); border-color: var(--h3c-state-active-border); color: var(--h3c-text-on-accent);
}
.h3cp-audio-chip.is-playing .h3cp-audio-play,
.h3cx-studio .h3cp-audio-chip.is-playing .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr),
.h3cx-studio .h3cp-audio-chip.is-playing .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr)[aria-pressed="true"] {
  background: var(--h3b-accent); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-on-accent);
}
.h3cp-audio-chip.is-playing .h3cp-audio-play:hover:not(:disabled),
.h3cx-studio .h3cp-audio-chip.is-playing .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) {
  background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); color: var(--h3c-text-on-accent);
}
.h3cp-audio-chip .h3cp-audio-mark { width: 22px; height: 22px; border-radius: 50%; }
.h3cp-choices, .h3cp-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; min-width: 0; }
.h3cp-strip[hidden], .h3cp-filter[hidden] { display: none; }
.h3cp-picker { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.h3cp-choices { max-height: 220px; overflow-y: auto; padding: 4px; margin: -4px; }
.h3cp-filter { width: 220px; max-width: 100%; box-sizing: border-box; padding: 4px 8px; font: inherit; font-size: 13px; color: inherit;
  background: var(--h3c-surface-recessed); border: 1px solid var(--h3c-border-control); border-radius: var(--h3c-control-radius); }
.h3cp-choice { display: inline-flex; align-items: center; min-height: 30px; padding: 2px 8px 2px 3px; font: inherit; color: inherit;
  cursor: pointer; background: var(--h3c-surface-low); border: 1px solid var(--h3c-border); border-radius: var(--h3c-control-radius);
  transition: border-color 120ms ease, background-color 120ms ease; }
.h3cp-choice.none { padding: 2px 10px; }
.h3cp-choice:hover { background: var(--h3c-surface-hover); border-color: var(--h3c-state-active-border); }
.h3cp-choice[aria-checked="true"] { background: var(--h3b-pressed); border-color: var(--h3b-pressed-line); color: var(--h3c-accent-text); }
.h3cp-choice:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: 2px; }
.h3cp-choice .h3cp-thumb, .h3cp-choice .h3cp-mark { width: 30px; height: 30px; }
.h3cr-lightbox { width: fit-content; max-width: min(1200px, calc(100vw - 24px)); max-height: calc(100dvh - 24px);
  margin: auto; padding: 0; box-sizing: border-box; overflow: hidden; background: var(--h3c-surface); color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong); border-radius: var(--h3c-dialog-radius); box-shadow: var(--h3c-dialog-shadow);
  font: 13px/1.45 system-ui, sans-serif; }
.h3cr-lightbox::backdrop { background: var(--h3c-backdrop); backdrop-filter: var(--h3c-backdrop-blur); }
.h3cr-lightbox-shell { display: flex; flex-direction: column; max-height: calc(100dvh - 26px); min-width: min(280px, calc(100vw - 32px)); }
.h3cr-lightbox-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 10px 8px 12px;
  background: var(--h3c-surface); border-bottom: 1px solid var(--h3c-border-strong); }
.h3cr-lightbox-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; font-weight: 600; color: var(--h3c-text-strong); }
.h3cr-lightbox-actions { display: inline-flex; align-items: center; gap: 6px; flex: none; }
.h3cr-lightbox-action { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 26px; padding: 3px 10px;
  border: 1px solid var(--h3b-line); border-radius: 5px; background: var(--h3b-bg); color: var(--h3b-text); font: 500 12px/1.2 system-ui, sans-serif;
  cursor: pointer; transition: background-color 120ms ease, border-color 120ms ease; }
.h3cr-lightbox-action:hover { background: var(--h3b-hover); border-color: var(--h3b-hover-line); }
.h3cr-lightbox-action.is-primary { background: var(--h3b-accent); border-color: var(--h3b-accent-line); color: var(--h3c-text-on-accent); }
.h3cr-lightbox-action.is-primary:hover { background: var(--h3b-accent-hover); border-color: var(--h3b-accent-hover-line); }
.h3cr-lightbox-action svg { width: 14px; height: 14px; flex: none; }
.h3cr-lightbox-close { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; min-width: 28px; min-height: 28px;
  padding: 0; border: 1px solid transparent; border-radius: 5px; background: transparent; color: var(--h3b-muted); cursor: pointer;
  transition: background-color 120ms ease, color 120ms ease; }
.h3cr-lightbox-close:hover { background: var(--h3b-hover); color: var(--h3c-text-strong); }
.h3cr-lightbox-close:focus-visible, .h3cr-lightbox-action:focus-visible { outline: var(--h3c-focus-width) solid var(--h3c-focus-color); outline-offset: var(--h3c-focus-offset); }
.h3cr-lightbox-close svg { width: 16px; height: 16px; flex: none; }
.h3cr-lightbox-stage { display: flex; align-items: center; justify-content: center; padding: 12px; background: var(--h3c-surface-recessed);
  overflow: auto; max-height: calc(100dvh - 76px); }
.h3cr-lightbox-img { display: block; width: auto; height: auto; max-width: 100%; max-height: calc(100dvh - 104px);
  margin: auto; object-fit: contain; border-radius: 4px; }
@media (pointer: coarse) {
  .h3cp-audio-chip .h3cp-audio-play,
  .h3cx-studio .h3cp-audio-chip .h3cp-audio-play.h3ci-button:not([role=tab]):has(>.h3ci-sr) { width: 26px; height: 26px; min-width: 26px; min-height: 26px; }
  .h3cr-lightbox-close { width: 36px; height: 36px; min-width: 36px; min-height: 36px; }
}
`;

function ensureStyle() {
  ensureFocusStyle();
  ensureThemeStyle();
  if (document.getElementById?.(STYLE_ID)) return;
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

function insideButton(node) {
  for (let cur = node?.parentNode; cur; cur = cur.parentNode) {
    if (cur.tagName === 'BUTTON') return true;
  }
  return false;
}

// Shared image lightbox singleton.
let activeLightbox = null;

export function closeActiveImageLightbox() {
  const current = activeLightbox;
  activeLightbox = null;
  if (!current) return;
  current.dismiss?.({ restoreFocus: false });
}

export function openImageLightbox({
  src,
  title = '',
  opener = null,
  actions = [],
  onClose = null,
  className = '',
  mount = null,
} = {}) {
  ensureStyle();
  closeActiveImageLightbox();

  const dialog = el('dialog', ['h3cr-lightbox', className].filter(Boolean).join(' '));
  dialog.setAttribute('data-h3c-surface', '');
  dialog.setAttribute('aria-label', title ? `${title} preview` : 'Image preview');

  let finished = false;
  let controller = null;

  const finish = () => {
    if (finished) return;
    finished = true;
    if (activeLightbox?.dialog === dialog) activeLightbox = null;
    onClose?.();
  };

  const dismiss = ({ restoreFocus = true } = {}) => {
    if (controller) {
      controller.close({ restoreFocus });
    } else {
      dialog.remove?.();
      finish();
    }
  };

  const shell = el('div', 'h3cr-lightbox-shell');
  const head = el('div', 'h3cr-lightbox-head');
  const titleEl = el('strong', 'h3cr-lightbox-title', title || 'Image preview');
  const actionBar = el('div', 'h3cr-lightbox-actions');

  for (const item of actions ?? []) {
    if (!item?.label) continue;
    const btn = el('button', `h3cr-lightbox-action${item.primary ? ' is-primary' : ''}`);
    btn.type = 'button';
    if (item.icon) decorateIcon(btn, item.icon, item.label, { text: true });
    else btn.textContent = item.label;
    if (item.title) btn.title = item.title;
    btn.addEventListener('click', (event) => {
      event.preventDefault?.();
      event.stopPropagation?.();
      if (!item.keepOpen) dismiss({ restoreFocus: false });
      item.onClick?.();
    });
    actionBar.append(btn);
  }

  const closeBtn = el('button', 'h3cr-lightbox-close');
  closeBtn.type = 'button';
  decorateIcon(closeBtn, 'close', 'Close');
  closeBtn.addEventListener('click', (event) => {
    event.preventDefault?.();
    event.stopPropagation?.();
    dismiss();
  });
  actionBar.append(closeBtn);
  head.append(titleEl, actionBar);

  const stage = el('div', 'h3cr-lightbox-stage');
  const img = el('img', 'h3cr-lightbox-img');
  img.src = src ?? '';
  img.alt = title || 'Image preview';
  img.draggable = false;
  stage.append(img);

  shell.append(head, stage);
  dialog.append(shell);

  const host = (typeof document !== 'undefined' ? document.body : null) ?? mount ?? (typeof document !== 'undefined' ? document.head : null);
  activeLightbox = { dialog, dismiss };

  controller = openAccessibleModalDialog(dialog, {
    mount: host,
    previousFocus: opener,
    initialFocus: closeBtn,
    fallbackFocus: () => mount ?? (typeof document !== 'undefined' ? document.body : null),
    stopKeydownPropagation: true,
    removeOnClose: true,
    onClose: () => finish(),
  });
  return dialog;
}

// Shared lightweight audio audition player for audio reference chips.
let activeAudio = null;
const audioWatchers = new Map();

function notifyAudioKey(key, playing) {
  const watchers = audioWatchers.get(key);
  if (!watchers) return;
  for (const entry of [...watchers]) {
    if (entry.chip.isConnected === false) {
      watchers.delete(entry);
      continue;
    }
    entry.sync(playing);
  }
  if (!watchers.size) audioWatchers.delete(key);
}

export function stopReferenceAudio() {
  const current = activeAudio;
  activeAudio = null;
  if (!current) return;
  try {
    current.audio?.pause?.();
    if (typeof current.audio?.currentTime === 'number') current.audio.currentTime = 0;
  } catch { /* ignore pause errors on torn-down audio elements */ }
  notifyAudioKey(current.key, false);
}

function toggleAudioAudition(key, url) {
  if (activeAudio?.key === key) {
    stopReferenceAudio();
    return false;
  }
  stopReferenceAudio();
  if (!url || typeof globalThis.Audio !== 'function') return false;
  let audio;
  try {
    audio = new globalThis.Audio(url);
  } catch {
    return false;
  }
  const session = { key, url, audio };
  activeAudio = session;
  notifyAudioKey(key, true);
  const done = () => {
    if (activeAudio === session) stopReferenceAudio();
  };
  audio.addEventListener?.('ended', done);
  audio.addEventListener?.('error', done);
  try {
    Promise.resolve(audio.play?.()).catch(done);
  } catch {
    done();
    return false;
  }
  return true;
}

function resolveAudioUrl(ref, { audioUrl, viewUrl } = {}) {
  if (!ref || ref.missing) return null;
  if (typeof audioUrl === 'string' && audioUrl) return audioUrl;
  if (typeof ref.audioUrl === 'string' && ref.audioUrl) return ref.audioUrl;
  if (typeof ref.url === 'string' && ref.url) return ref.url;
  if (typeof ref.src === 'string' && ref.src) return ref.src;
  const media = ref.mediaFile;
  if (!media || typeof media !== 'object') return null;
  if (typeof viewUrl === 'function') return viewUrl(media);
  if (typeof media.download_url === 'string' && media.download_url) return media.download_url;
  if (typeof media.filename === 'string' && media.filename) {
    const params = new URLSearchParams({
      filename: media.filename,
      subfolder: media.subfolder ?? '',
      type: media.type ?? 'input',
    });
    if (media.v != null && media.v !== '') params.set('v', String(media.v));
    return `/view?${params.toString()}`;
  }
  return null;
}

const isAudioName = (name) => {
  const s = String(name ?? '');
  return s.startsWith('audio') || s.startsWith('video_audio');
};

const mark = (name, extraClass = '') => {
  const s = String(name ?? '');
  const node = el('span', `h3cp-mark${extraClass ? ` ${extraClass}` : ''}`);
  const glyph = isAudioName(s) ? 'audio' : s.startsWith('video') ? 'play' : 'image';
  node.append(icon(glyph));
  return node;
};

export function pictureChoices(value, refs, { none = true } = {}) {
  const choices = none ? [{ value: '', name: '', title: 'None', preview: null, missing: false }] : [];
  for (const ref of refs) {
    choices.push({ value: ref.name, name: ref.name, title: ref.title ?? '', preview: ref.preview ?? null, missing: false });
  }
  if (value && !refs.some((ref) => ref.name === value)) {
    choices.push({ value, name: value, title: 'not connected', preview: null, missing: true });
  }
  return choices;
}

export function mentionedReferences(names, refs) {
  const byName = new Map(refs.map((ref) => [ref.name, ref]));
  return [...new Set(names)].map((name) => byName.get(name) ?? { name, title: 'not connected', preview: null, missing: true });
}

export function referenceChip(ref, { onClick, title, interactive = true, audioUrl, viewUrl } = {}) {
  ensureStyle();
  const name = String(ref?.name ?? '');
  const audioRef = isAudioName(name);
  const label = ref.missing ? 'not connected' : (ref.title || ref.file || '');
  const resolvedAudio = audioRef ? resolveAudioUrl(ref, { audioUrl, viewUrl }) : null;
  const isInteractiveAudio = audioRef && !onClick && interactive !== false;
  const isPreviewableImage = !audioRef && !onClick && interactive !== false && Boolean(ref.preview) && !ref.missing;

  const chipClass = onClick
    ? 'h3ct-button h3ct-chip h3cp-chip'
    : isInteractiveAudio
      ? 'h3cp-chip h3cp-audio-chip'
      : isPreviewableImage
        ? 'h3cp-chip h3cp-image-chip is-previewable'
        : 'h3cp-chip';
  const chip = el(onClick ? 'button' : 'span', chipClass);
  chip.dataset.ref = name;
  chip.classList.toggle('missing', !!ref.missing);

  if (isInteractiveAudio) {
    const audioKey = resolvedAudio ? `${name}|${resolvedAudio}` : null;
    if (audioKey) {
      const playBtn = el('button', 'h3cp-audio-play');
      playBtn.type = 'button';
      const sync = (playing) => {
        chip.classList.toggle('is-playing', playing);
        playBtn.setAttribute('aria-pressed', String(playing));
        const actionLabel = playing ? `Pause @${name}` : `Play @${name}`;
        decorateIcon(playBtn, playing ? 'pause' : 'play', actionLabel);
        playBtn.title = playing ? `Pause ${label || `@${name}`}` : `Audition ${label || `@${name}`}`;
      };
      sync(activeAudio?.key === audioKey);
      let set = audioWatchers.get(audioKey);
      if (!set) { set = new Set(); audioWatchers.set(audioKey, set); }
      for (const existing of [...set]) {
        if (existing.chip.isConnected === false) set.delete(existing);
      }
      set.add({ chip, sync });
      playBtn.addEventListener('click', (event) => {
        event.preventDefault?.();
        event.stopPropagation?.();
        toggleAudioAudition(audioKey, resolvedAudio);
      });
      chip.append(playBtn);
    } else {
      chip.append(mark(name, 'h3cp-audio-mark'));
    }
  } else if (ref.preview) {
    const image = el('img', 'h3cp-thumb');
    image.alt = '';
    // Set before src, or the picture loads at once.
    image.loading = 'lazy';
    image.src = ref.preview;
    image.addEventListener('error', () => image.replaceWith(mark(name)));
    chip.append(image);
  } else {
    chip.append(mark(name));
  }

  chip.append(el('b', 'h3cp-tag', `@${name}`));
  if (label) {
    const titleNode = el('span', 'h3cp-title', label);
    titleNode.title = label;
    chip.append(titleNode);
  }

  if (onClick) {
    chip.type = 'button';
    chip.title = title ?? (label ? `@${name} · ${label}` : `@${name}`);
    chip.addEventListener('click', (event) => {
      event.preventDefault?.();
      onClick();
    });
  } else if (isPreviewableImage) {
    chip.setAttribute('role', 'button');
    chip.tabIndex = 0;
    chip.setAttribute('aria-haspopup', 'dialog');
    setAccessibleLabel(chip, { description: 'Preview image in lightbox' });
    chip.title = title ?? (label ? `@${name} · ${label} · Click to preview` : `@${name} · Click to preview`);
    const openPreview = (event) => {
      if (insideButton(chip)) return;
      event?.preventDefault?.();
      event?.stopPropagation?.();
      openImageLightbox({
        src: ref.preview,
        title: label ? `@${name} · ${label}` : `@${name}`,
        opener: chip,
      });
    };
    chip.addEventListener('click', openPreview);
    chip.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') openPreview(event);
    });
  } else {
    chip.title = title ?? (label ? `@${name} · ${label}` : `@${name}`);
  }
  return chip;
}

const FILTER_AFTER = 12;

// Past FILTER_AFTER pictures a filter field narrows the choices by @slot or title; None and the chosen picture stay.
// Filling the same root again keeps what the filter holds.
export function fillPicturePicker(root, { value, refs, none = true, label }, onPick) {
  ensureStyle();
  root.classList.add('h3cp-picker');
  let filter = root.querySelector?.(':scope > .h3cp-filter')
    ?? [...(root.children ?? [])].find((node) => node.classList?.contains('h3cp-filter')) ?? null;
  let list = root.querySelector?.(':scope > .h3cp-choices')
    ?? [...(root.children ?? [])].find((node) => node.classList?.contains('h3cp-choices')) ?? null;
  if (!filter || !list) {
    filter = el('input', 'h3cp-filter');
    filter.type = 'search';
    filter.placeholder = 'Filter pictures';
    filter.setAttribute('aria-label', 'Filter pictures');
    filter.addEventListener('input', () => root.h3cpShow?.());
    list = el('div', 'h3cp-choices');
    list.setAttribute('role', 'radiogroup');
    root.replaceChildren(filter, list);
    root._h3cpPool = new Map();
    root._h3cpOrderSig = '';
    root._h3cpRadioGroup?.destroy?.();
    root._h3cpRadioGroup = wireRadioGroup({
      container: list,
      getItems: () => [...(list.children ?? [])].map((radio) => ({ key: radio.dataset?.value ?? '', radio })),
      onSelect: (key) => { root._h3cpOnPick?.(key); },
    });
  } else if (!root._h3cpRadioGroup) {
    root._h3cpRadioGroup = wireRadioGroup({
      container: list,
      getItems: () => [...(list.children ?? [])].map((radio) => ({ key: radio.dataset?.value ?? '', radio })),
      onSelect: (key) => { root._h3cpOnPick?.(key); },
    });
  }
  if (label && list.getAttribute('aria-label') !== label) list.setAttribute('aria-label', label);
  filter.hidden = refs.length <= FILTER_AFTER;
  if (filter.hidden && filter.value) filter.value = '';
  root._h3cpOnPick = onPick;
  const current = value || '';
  const choices = pictureChoices(value, refs, { none });
  const pool = root._h3cpPool ?? (root._h3cpPool = new Map());
  root.h3cpShow = () => {
    const query = filter.value.trim().toLowerCase();
    const shown = choices.filter((choice) => !query || !choice.value || choice.value === current
      || `@${choice.name} ${choice.title}`.toLowerCase().includes(query));
    const shownKeys = new Set();
    let orderParts = '';
    const nextNodes = [];
    for (const choice of shown) {
      const key = choice.value;
      shownKeys.add(key);
      const chipSig = key ? `${choice.name}|${choice.title ?? ''}|${choice.preview ?? ''}|${choice.missing ? 1 : 0}` : '__none__';
      orderParts += `${key}=${chipSig}\n`;
      let entry = pool.get(key);
      if (!entry || entry.sig !== chipSig) {
        const option = entry?.option ?? el('button', key ? 'h3cp-choice' : 'h3cp-choice none');
        if (!entry) {
          option.type = 'button';
          option.dataset.value = key;
          option.setAttribute('role', 'radio');
          option.addEventListener('click', (event) => {
            event.preventDefault?.();
            root._h3cpOnPick?.(option.dataset.value);
          });
        }
        option.className = key ? 'h3cp-choice' : 'h3cp-choice none';
        option.replaceChildren(key ? referenceChip(choice, { interactive: false }) : 'None');
        entry = { option, sig: chipSig };
        pool.set(key, entry);
      }
      const option = entry.option;
      option.hidden = false;
      option.setAttribute('aria-checked', String(key === current));
      const wantTitle = key ? `@${choice.name}${choice.title ? ` · ${choice.title}` : ''}` : 'None';
      if (option.title !== wantTitle) option.title = wantTitle;
      nextNodes.push(option);
    }
    if (root._h3cpOrderSig === orderParts && list.childNodes.length === nextNodes.length
      && nextNodes.every((node, i) => list.childNodes[i] === node)) {
      root._h3cpRadioGroup?.sync(current);
      return;
    }
    // Keep unused pooled options out of the DOM only when the choice set itself changes.
    for (const key of [...pool.keys()]) {
      if (!shownKeys.has(key)) pool.delete(key);
    }
    root._h3cpOrderSig = orderParts;
    list.replaceChildren(...nextNodes);
    root._h3cpRadioGroup?.sync(current);
  };
  root.h3cpShow();
}
