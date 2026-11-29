// Reusable dark-themed ComboField: free-text input with curated preset suggestions, full keyboard navigation,
// optional comma-separated multi-pick, and read-only/disabled guarding. Zero runtime dependencies.
import {setText} from './h3c_dom.mjs?v=584a9bf55653';

const STYLE_ID = 'h3cf-style';
const CSS = `
.h3cf { position: relative; display: flex; flex-direction: column; gap: 4px; flex: 1 1 auto; width: 100%; min-width: 0; font: 0.875rem/1.4 system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; }
.h3cf-label { font-size: 0.75rem; color: var(--h3m-ink-dim, #8C8C9E); }
.h3cf-wrap { position: relative; display: flex; align-items: center; min-width: 0; }
.h3cf-input { width: 100%; min-width: 0; min-height: 32px; box-sizing: border-box; padding: 5px 28px 5px 8px; border-radius: 6px;
  border: 1px solid rgba(234, 234, 239, .14); background: var(--h3m-surface, #1E1E22); color: var(--h3m-ink, #EAEAEF);
  caret-color: var(--h3m-signal, #2AA9A1); font: inherit; transition: border-color 120ms ease-out; }
.h3cf-input::placeholder { color: var(--h3m-ink-dim, #8C8C9E); opacity: 1; }
.h3cf-input::selection { background: rgba(42, 169, 161, .32); color: var(--h3m-ink, #EAEAEF); }
.h3cf-input:focus-visible { outline: 2px solid var(--h3m-signal, #2AA9A1); outline-offset: 1px; border-color: var(--h3m-signal, #2AA9A1); }
.h3cf.is-disabled .h3cf-input { opacity: .55; cursor: not-allowed; }
.h3cf-toggle { position: absolute; right: 2px; top: 50%; transform: translateY(-50%); display: inline-flex; align-items: center; justify-content: center;
  width: 24px; height: 24px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--h3m-ink-dim, #8C8C9E); cursor: pointer; }
.h3cf-toggle:hover:not(:disabled) { color: var(--h3m-ink, #EAEAEF); }
.h3cf-toggle:disabled { cursor: not-allowed; opacity: .45; }
.h3cf-list { position: absolute; left: 0; right: 0; top: calc(100% + 4px); z-index: 40; margin: 0; padding: 4px; list-style: none;
  max-height: 240px; overflow-y: auto; border-radius: 8px; background: var(--h3m-elevated, #28282E);
  box-shadow: 0 8px 24px rgba(0, 0, 0, .44); scrollbar-width: thin; scrollbar-color: rgba(140, 140, 158, .4) transparent; }
.h3cf-list[hidden] { display: none; }
.h3cf-item { display: flex; flex-direction: column; gap: 1px; padding: 6px 8px; border-radius: 6px; cursor: pointer; color: var(--h3m-ink, #EAEAEF); }
.h3cf-item:hover, .h3cf-item.is-active { background: rgba(42, 169, 161, .18); }
.h3cf-opt-label { font-size: 0.8125rem; font-weight: 500; color: var(--h3m-ink, #EAEAEF); }
.h3cf-opt-hint { font-size: 0.75rem; color: var(--h3m-ink-muted, #9595A3); }
.h3cf-item:hover .h3cf-opt-hint, .h3cf-item.is-active .h3cf-opt-hint { color: #C2DCD9; }
@media (max-width: 600px), (max-width: 1100px) and (max-height: 500px) {
  .h3cf-input, .h3cf-item { min-height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .h3cf-input { transition: none; }
}
`;

let nextId = 0;

function injectStyle() {
  if (typeof document === 'undefined' || !document.head || document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function chevronSvg() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M4 6l4 4 4-4');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.5');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

const normalize = (options) => (options ?? []).map((opt) => ({
  label: String(opt.label ?? opt.value ?? ''),
  hint: String(opt.hint ?? ''),
  value: String(opt.value ?? opt.label ?? ''),
}));

export class ComboField {
  constructor({label = '', value = '', placeholder = '', options = [], multi = false, disabled = false, ariaLabel, id, onChange} = {}) {
    injectStyle();
    const uid = id || `h3cf-${++nextId}`;
    this._options = normalize(options);
    this._filtered = [];
    this._multi = Boolean(multi);
    this._disabled = Boolean(disabled);
    this._onChange = onChange ?? null;
    this._open = false;
    this._filtering = false;
    this._destroyed = false;
    this._active = -1;
    this.value = value == null ? '' : String(value);

    this.root = document.createElement('div');
    this.root.className = 'h3cf';
    if (label) {
      const lbl = document.createElement('label');
      lbl.className = 'h3cf-label';
      lbl.setAttribute('for', `${uid}-input`);
      setText(lbl, label);
      this.root.append(lbl);
    }

    const wrap = document.createElement('div');
    wrap.className = 'h3cf-wrap';
    this.input = document.createElement('input');
    this.input.type = 'text';
    this.input.id = `${uid}-input`;
    this.input.className = 'h3cf-input';
    this.input.value = this.value;
    this.input.placeholder = placeholder;
    this.input.setAttribute('autocomplete', 'off');
    this.input.setAttribute('role', 'combobox');
    this.input.setAttribute('aria-autocomplete', 'list');
    this.input.setAttribute('aria-expanded', 'false');
    this.input.setAttribute('aria-controls', `${uid}-list`);
    if (ariaLabel || label) this.input.setAttribute('aria-label', ariaLabel || label);

    this._toggle = document.createElement('button');
    this._toggle.type = 'button';
    this._toggle.className = 'h3cf-toggle';
    this._toggle.tabIndex = -1;
    this._toggle.setAttribute('aria-hidden', 'true');
    this._toggle.append(chevronSvg());

    this.list = document.createElement('ul');
    this.list.id = `${uid}-list`;
    this.list.className = 'h3cf-list';
    this.list.setAttribute('role', 'listbox');
    this.list.hidden = true;

    wrap.append(this.input, this._toggle);
    this.root.append(wrap, this.list);

    this.input.addEventListener('input', () => {
      this.value = this.input.value;
      this._filtering = true;
      this._onChange?.(this.value);
      if (!this._disabled && !this._destroyed) this._show();
    });
    this.input.addEventListener('focus', () => { if (!this._disabled) this.open(); });
    this.input.addEventListener('click', () => { if (!this._disabled && !this._open) this.open(); });
    this.input.addEventListener('blur', () => this.close());
    this.input.addEventListener('keydown', (event) => this._onKeydown(event));
    this._toggle.addEventListener('mousedown', (event) => event.preventDefault());
    this._toggle.addEventListener('click', () => {
      if (this._disabled) return;
      if (this._open) this.close();
      else { this._filtering = false; this.input.focus?.(); this.open(); }
    });
    this._outsideBound = false;
    this._onOutside = (event) => { if (this._open && !this.root.contains(event.target)) this.close(); };
    this.setDisabled(this._disabled);
  }

  _bindOutside(bound) {
    if (bound && !this._outsideBound) {
      document.addEventListener?.('pointerdown', this._onOutside);
      this._outsideBound = true;
    } else if (!bound && this._outsideBound) {
      document.removeEventListener?.('pointerdown', this._onOutside);
      this._outsideBound = false;
    }
  }

  _query() {
    if (!this._filtering) return '';
    const raw = this.input.value;
    return (this._multi ? raw.split(',').at(-1) ?? '' : raw).trim().toLowerCase();
  }

  _show() {
    if (this._disabled || this._destroyed) return;
    const q = this._query();
    this._filtered = this._options.filter((opt) => !q || `${opt.label} ${opt.hint} ${opt.value}`.toLowerCase().includes(q));
    this._active = -1;
    const selectedTokens = this._multi
      ? new Set(this.input.value.split(',').map((s) => s.trim().toLowerCase()).filter(Boolean))
      : new Set([this.input.value.trim().toLowerCase()].filter(Boolean));
    this.list.replaceChildren(...this._filtered.map((opt, index) => {
      const li = document.createElement('li');
      li.id = `${this.list.id}-opt-${index}`;
      li.className = 'h3cf-item';
      li.setAttribute('role', 'option');
      const isSelected = selectedTokens.has(opt.value.toLowerCase());
      li.setAttribute('aria-selected', String(isSelected));
      const name = document.createElement('span');
      name.className = 'h3cf-opt-label';
      setText(name, opt.label);
      li.append(name);
      if (opt.hint) {
        const hint = document.createElement('span');
        hint.className = 'h3cf-opt-hint';
        setText(hint, opt.hint);
        li.append(hint);
      }
      li.addEventListener('mousedown', (event) => event.preventDefault());
      li.addEventListener('click', () => this._pick(opt));
      return li;
    }));
    const visible = this._filtered.length > 0;
    this._open = visible;
    this._bindOutside(visible);
    this.list.hidden = !visible;
    this.input.setAttribute('aria-expanded', String(visible));
    this.input.removeAttribute('aria-activedescendant');
  }

  _highlight(index) {
    this._active = index;
    const items = this.list.children;
    for (let i = 0; i < items.length; i += 1) {
      const active = i === index;
      items[i].classList.toggle('is-active', active);
      items[i].setAttribute('aria-selected', String(active));
    }
    if (index >= 0 && items[index]) {
      this.input.setAttribute('aria-activedescendant', items[index].id);
      items[index].scrollIntoView?.({block: 'nearest'});
    } else this.input.removeAttribute('aria-activedescendant');
  }

  _pick(opt) {
    let next = opt.value;
    if (this._multi) {
      const raw = this.input.value;
      const tokens = (this._filtering ? raw.split(',').slice(0, -1) : raw.split(',')).map((s) => s.trim()).filter(Boolean);
      if (!tokens.some((item) => item.toLowerCase() === opt.value.toLowerCase())) tokens.push(opt.value);
      next = tokens.join(', ');
    }
    this.value = next;
    this.input.value = next;
    this._filtering = false;
    this.close();
    this._onChange?.(next);
  }

  _onKeydown(event) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopPropagation();
      if (this._disabled) return;
      if (!this._open) this._show();
      if (!this._filtered.length) return;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const next = this._active < 0 ? (step > 0 ? 0 : this._filtered.length - 1)
        : (this._active + step + this._filtered.length) % this._filtered.length;
      this._highlight(next);
      return;
    }
    if (event.key === 'Enter' && this._open && this._active >= 0 && this._filtered[this._active]) {
      event.preventDefault();
      event.stopPropagation();
      this._pick(this._filtered[this._active]);
      return;
    }
    if (event.key === 'Escape' && this._open) {
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation?.();
      this.close();
      return;
    }
    if (!event.ctrlKey && !event.metaKey && !event.altKey && event.key !== 'Tab' && event.key !== 'Escape') {
      event.stopPropagation?.();
    }
  }

  setValue(text) {
    this.value = text == null ? '' : String(text);
    this.input.value = this.value;
    this._filtering = false;
  }

  setOptions(options) {
    this._options = normalize(options);
    if (this._open) this._show();
  }

  setDisabled(disabled) {
    this._disabled = Boolean(disabled);
    this.input.disabled = this._disabled;
    this._toggle.disabled = this._disabled;
    this.root.classList.toggle('is-disabled', this._disabled);
    if (this._disabled) this.close();
  }

  open() {
    if (this._disabled || this._destroyed) return;
    this._show();
  }

  close() {
    this._open = false;
    this._active = -1;
    this._filtering = false;
    this._bindOutside(false);
    this.list.hidden = true;
    this.input.setAttribute('aria-expanded', 'false');
    this.input.removeAttribute('aria-activedescendant');
  }

  destroy() {
    this._destroyed = true;
    this.close();
  }
}

export function createComboField(opts) {
  return new ComboField(opts);
}
