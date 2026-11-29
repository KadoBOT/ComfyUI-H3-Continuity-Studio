// Unified Media Drawer for Magnetic Cut: consolidates wired/connected references (with Replace/Restore/Describe),
// @audioN/@videoN/@video_audioN reference text descriptions, Studio Pictures (@image17+), RefMods, and Reference Preparation.
import {setText} from './h3c_dom.mjs?v=584a9bf55653';

const STYLE_ID = 'h3md-style';
const CSS = `
.h3md-root { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.h3md-section { display: flex; flex-direction: column; gap: 6px; padding-top: 10px; border-top: 1px solid var(--h3m-hairline, rgba(234,234,239,.09)); min-width: 0; }
.h3md-section:first-child { border-top: 0; padding-top: 0; }
.h3md-heading { margin: 0; font-size: 0.8125rem; font-weight: 600; color: var(--h3m-ink, #EAEAEF); }
.h3md-desc-row { display: flex; flex-direction: column; gap: 4px; padding: 6px 8px; border-radius: 6px; background: var(--h3m-canvas, #151518); }
.h3md-desc-label { font-size: 0.75rem; font-weight: 500; color: var(--h3m-ink-muted, #9595A3); }
.h3md-root details.h3cr-switches,
.h3md-root details.h3ct-advanced { border: 0; padding: 0; background: transparent; }
.h3md-root details.h3cr-switches > summary,
.h3md-root details.h3ct-advanced > summary { display: none; }
`;

function injectStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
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

export class MediaDrawer {
  constructor() {
    injectStyle();
    this.root = el('div', 'h3md-root');
    this.refsSlot = el('div', 'h3md-slot');
    this.descList = el('div', 'h3md-descs');
    this.picturesSlot = el('div', 'h3md-slot');
    this.refmodsSlot = el('div', 'h3md-slot');
    this.prepBtn = el('button', 'h3ct-button', 'Open reference preparation sheets');
    this.prepBtn.type = 'button';
    this._onOpenPrep = null;
    this.prepBtn.addEventListener('click', (event) => {
      event.preventDefault();
      this._onOpenPrep?.();
    });

    const section = (title, ...children) => {
      const wrap = el('section', 'h3md-section');
      wrap.append(el('h3', 'h3md-heading', title), ...children);
      return wrap;
    };

    this.descSection = section('Audio & video descriptions', el('p', 'h3cx-note', 'Text notes for @audioN, @videoN and @video_audioN used by Story and prompts.'), this.descList);
    this.root.append(
      section('Connected references', this.refsSlot),
      this.descSection,
      section('Studio pictures (@image17+)', this.picturesSlot),
      section('RefMods', this.refmodsSlot),
      section('Reference preparation', el('p', 'h3cx-note', 'Generate and approve character/place reference sheets.'), this.prepBtn),
    );
  }

  mount(parent) {
    if (parent && this.root.parentNode !== parent) parent.append(this.root);
    return this.root;
  }

  render(state, ctx = {}) {
    this._state = state;
    this._ctx = ctx;
    this._onOpenPrep = ctx.openReferencePreparation ?? null;
    const regions = ctx.regions ?? {};
    if (regions.references) {
      regions.references.open = true;
      if (regions.references.parentNode !== this.refsSlot) this.refsSlot.append(regions.references);
    }
    if (regions.pictures) {
      regions.pictures.open = true;
      if (regions.pictures.parentNode !== this.picturesSlot) this.picturesSlot.append(regions.pictures);
    }
    if (regions.refmods) {
      regions.refmods.open = true;
      if (regions.refmods.parentNode !== this.refmodsSlot) this.refmodsSlot.append(regions.refmods);
    }

    // Consolidate @audioN / @videoN / @video_audioN reference text descriptions
    const connected = ctx.connected?.() ?? {audios: [], videos: [], video_audios: []};
    const slotMap = new Map();
    for (const ref of [...(connected.audios ?? []), ...(connected.videos ?? []), ...(connected.video_audios ?? [])]) {
      slotMap.set(ref.name, ref.title || ref.name);
    }
    const existingDescs = state?.reference_descriptions ?? {};
    for (const slot of Object.keys(existingDescs)) {
      if (/^(?:audio|video|video_audio)\d+$/.test(slot) && !slotMap.has(slot)) slotMap.set(slot, slot);
    }

    const activeSlot = document.activeElement?.dataset?.mediaDescSlot ?? null;
    if (activeSlot && this.descList.contains(document.activeElement)) return;

    this.descList.replaceChildren();
    if (!slotMap.size) {
      this.descList.append(el('p', 'h3cx-note', 'Connect audio or video references to add text descriptions.'));
      return;
    }
    for (const [slot, title] of slotMap) {
      const row = el('label', 'h3md-desc-row');
      const lbl = el('span', 'h3md-desc-label');
      setText(lbl, title && title !== slot ? `@${slot} — ${title}` : `@${slot}`);
      const input = el('textarea', 'h3ct-text');
      input.rows = 2;
      input.dataset.mediaDescSlot = slot;
      input.setAttribute('aria-label', `Description for @${slot}`);
      input.placeholder = `Describe @${slot} for Story & prompts`;
      const current = existingDescs[slot];
      input.value = typeof current === 'string' ? current : (current?.text ?? '');
      const applyDesc = (commitNow) => {
        const liveState = this._ctx?.editor?.state ?? this._state;
        if (!liveState) return;
        const text = input.value.trim();
        liveState.reference_descriptions ??= {};
        if (text) liveState.reference_descriptions[slot] = {text};
        else delete liveState.reference_descriptions[slot];
        if (commitNow) this._ctx?.commit?.(false);
        else this._ctx?.editor?.typed?.();
      };
      input.addEventListener('input', () => applyDesc(false));
      input.addEventListener('change', () => applyDesc(true));
      row.append(lbl, input);
      this.descList.append(row);
    }
  }
}
