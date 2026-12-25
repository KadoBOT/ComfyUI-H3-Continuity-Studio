// Canvas's board: the film as clip cards on a line, the joins between them, the cards plugged into them and the
// wires, on a surface that pans and zooms. On a phone the same film is a list. The view draws what boardOf() made
// and reports what the user did; it changes nothing itself.
import { BOARD_JOINS, CLIP, JOIN_HELP, JOIN_RISE, JOIN_WORDS } from './h3c_canvas_board.mjs?v=aa3e38380e00';
import { decorateIcon, icon } from './h3c_icons.mjs?v=edbca2e6dbfe';

const SVG = 'http://www.w3.org/2000/svg';
const ZOOM = {min: 0.25, max: 1.5, step: 1.2};
const DRAG_START = 5;
const STATE_ICONS = {done: 'check', outdated: 'rewrite', generating: 'sparkles'};
const CARD_ICONS = {character: 'face', place: 'image', prop: 'image', picture: 'image', video: 'video', sound: 'sound'};
const ACTIONS = {empty: ['describe', 'Describe'], ready: ['generate', 'Generate'], outdated: ['update', 'Update']};

export function el(tag, className = '', text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

export function button(text, className, action, title = '') {
  const node = el('button', className, text);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.stopPropagation?.();
    action(event);
  });
  return node;
}

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const px = (value) => `${Math.round(value * 100) / 100}px`;

// A popup list of choices under the control that opened it. One is open at a time; Escape, a choice, or a press
// anywhere else closes it and gives the focus back.
export class Menu {
  constructor() {
    this.root = el('div', 'h3cv-menu');
    this.root.hidden = true;
    this.root.setAttribute('role', 'menu');
    this.anchor = null;
    this.root.addEventListener('keydown', (event) => this.key(event));
  }

  get isOpen() { return !this.root.hidden; }

  // items: [{label, help, checked, disabled, action}], or {heading} for a line that names the items after it.
  // title: what the choice is about.
  open(anchor, {title = '', items = []} = {}) {
    this.anchor = anchor;
    const nodes = items.map((item) => {
      if (item.heading) return el('div', 'h3cv-menu-title', item.heading);
      const node = el('button');
      node.type = 'button';
      node.setAttribute('role', item.checked == null ? 'menuitem' : 'menuitemradio');
      if (item.checked != null) node.setAttribute('aria-checked', String(!!item.checked));
      const mark = item.checked ? icon('check') : el('span');
      mark.classList?.add('h3cv-menu-mark');
      node.append(mark, el('span', 'h3cv-menu-word', item.label));
      if (item.help) node.append(el('span', 'h3cv-menu-help', item.help));
      node.disabled = !!item.disabled;
      node.addEventListener('click', (event) => {
        event.stopPropagation?.();
        this.close();
        item.action();
      });
      return node;
    });
    this.items = nodes.filter((node) => node.tagName === 'BUTTON' && !node.disabled);
    this.root.replaceChildren(...(title ? [el('div', 'h3cv-menu-title', title)] : []), ...nodes);
    this.root.hidden = false;
    this.position();
    (this.items.find((node) => node.getAttribute('aria-checked') === 'true') ?? this.items[0])?.focus?.();
  }

  position() {
    const at = this.anchor?.getBoundingClientRect?.();
    if (!at) return;
    const width = this.root.offsetWidth || 240, height = this.root.offsetHeight || 200;
    const viewW = globalThis.innerWidth ?? 1280, viewH = globalThis.innerHeight ?? 800;
    const left = clamp(at.left + at.width / 2 - width / 2, 8, Math.max(8, viewW - width - 8));
    const below = at.bottom + 6, top = below + height > viewH - 8 ? Math.max(8, at.top - height - 6) : below;
    this.root.style.left = px(left);
    this.root.style.top = px(top);
  }

  close({focus = true} = {}) {
    if (this.root.hidden) return;
    this.root.hidden = true;
    this.root.replaceChildren();
    const anchor = this.anchor;
    this.anchor = null;
    if (focus && anchor?.isConnected) anchor.focus?.();
  }

  key(event) {
    const at = this.items.indexOf(document.activeElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      this.close();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const next = (at + (event.key === 'ArrowDown' ? 1 : -1) + this.items.length) % this.items.length;
      this.items[next]?.focus?.();
    } else if (event.key === 'Tab') {
      this.close();
    }
  }
}

export const joinItems = (current, choose) => BOARD_JOINS.map((kind) => (
  {label: JOIN_WORDS[kind], help: JOIN_HELP[kind], checked: current == null ? null : kind === current, action: () => choose(kind)}));

export class BoardView {
  // Every callback is optional. onSelect(index), onOpen(index), onAct(index, 'describe'|'generate'|'update'),
  // onJoin(index, kind), onAdd(kind), onMove(index, target), onDelete(index), onCard(key), onPlug(index, card),
  // onCardMove(key, {x, y}), onTidy(), onBackground(), onOpenClassic(index | null), onWriteFirst(), onWriteFilm(),
  // onBridge(index, 'add' | 'open' | 'remove').
  constructor(on = {}) {
    this.on = on;
    this.menu = new Menu();
    this.view = {x: 24, y: 24, z: 1};
    this.board = null;
    this.options = {};
    this.signature = '';
    this.homed = false;
    this.drag = null;
    this.clipNodes = new Map();

    this.root = el('div', 'h3cv-stage');
    this.world = el('div', 'h3cv-world');
    this.wires = document.createElementNS(SVG, 'svg');
    this.wires.setAttribute('class', 'h3cv-wires');
    this.wires.setAttribute('aria-hidden', 'true');
    this.layer = el('div', 'h3cv-layer');
    this.world.append(this.wires, this.layer);

    this.zoomLabel = el('span', '', '100%');
    this.tidyButton = button('Tidy', '', () => this.on.onTidy?.(), 'Put the cards you moved back where Canvas places them');
    this.zoomBar = el('div', 'h3cv-zoom');
    this.zoomBar.setAttribute('role', 'group');
    this.zoomBar.setAttribute('aria-label', 'Zoom');
    const out = button('', '', () => this.zoomBy(1 / ZOOM.step)), into = button('', '', () => this.zoomBy(ZOOM.step));
    decorateIcon(out, 'minus', 'Zoom out');
    decorateIcon(into, 'plus', 'Zoom in');
    this.zoomBar.append(out, this.zoomLabel, into,
      button('Fit', '', () => this.fit({glide: true}), 'Show the whole film'), this.tidyButton);
    this.hint = el('p', 'h3cv-hint', 'Drag the background to move around. Ctrl + scroll zooms. Drag a card onto a clip to plug it in.');

    this.list = el('div', 'h3cv-list');
    this.list.hidden = true;
    this.empty = this.emptyState();
    this.lanes = el('div', 'h3cv-lanes');
    this.lanes.hidden = true;
    this.root.append(this.world, this.zoomBar, this.hint, this.list, this.empty, this.lanes);

    this.root.addEventListener('pointerdown', (event) => this.pointerDown(event));
    this.root.addEventListener('pointermove', (event) => this.pointerMove(event));
    this.root.addEventListener('pointerup', (event) => this.pointerUp(event));
    this.root.addEventListener('pointercancel', () => this.endDrag(false));
    this.root.addEventListener('wheel', (event) => this.wheel(event), {passive: false});
    // A drag ends in a click on whatever is under the pointer; that click selects nothing.
    this.root.addEventListener('click', (event) => {
      if (!this.swallowClick) return;
      this.swallowClick = false;
      event.stopPropagation?.();
      event.preventDefault?.();
    }, true);
  }

  emptyState() {
    const box = el('div', 'h3cv-empty');
    box.hidden = true;
    const actions = el('div', 'h3cv-empty-actions');
    this.writeFirstButton = button('Write the first clip', 'h3cv-btn h3cv-primary', () => this.on.onWriteFirst?.());
    this.writeFilmButton = button('Write the film for me', 'h3cv-btn', () => this.on.onWriteFilm?.(),
      'Describe the whole idea and let the story writer split it into clips. Opens in Classic.');
    actions.append(this.writeFirstButton, this.writeFilmButton);
    box.append(el('h2', '', 'What happens first?'),
      el('p', '', 'A film here is a line of short clips. Describe the first moment in a sentence or two, generate it, then add what happens next.'),
      actions);
    return box;
  }

  // Forgets the place and zoom, so the next draw frames the film afresh.
  reset() {
    this.homed = false;
    this.signature = '';
    this.menu.close({focus: false});
  }

  // options: {selected: box id, card: card key, readOnly, phone, blank, placed: whether any card was moved}.
  draw(board, options = {}) {
    const signature = JSON.stringify([board, options]);
    if (signature === this.signature) return false;
    this.signature = signature;
    this.board = board;
    this.options = options;
    const lanes = board.notice?.kind === 'lanes', blank = !lanes && !!options.blank, list = !lanes && !blank && !!options.phone;
    this.lanes.hidden = !lanes;
    this.empty.hidden = !blank;
    this.list.hidden = !list;
    for (const node of [this.world, this.zoomBar, this.hint]) node.hidden = lanes || blank || list;
    this.writeFirstButton.disabled = this.writeFilmButton.disabled = !!options.readOnly;
    if (lanes) this.drawLanes(board.notice);
    else if (list) this.drawList(board, options);
    else if (!blank) this.drawBoard(board, options);
    return true;
  }

  drawLanes(notice) {
    this.lanes.replaceChildren(el('h2', '', 'This film is edited in Classic'), el('p', '', notice.text),
      button('Open in Classic', 'h3cv-btn h3cv-primary', () => this.on.onOpenClassic?.(null)));
  }

  // Desktop

  drawBoard(board, options) {
    const focused = this.world.contains(document.activeElement) ? document.activeElement?.dataset?.focusKey : null;
    const {width, height} = board.size;
    this.world.style.width = px(width);
    this.world.style.height = px(height);
    this.wires.setAttribute('width', String(width));
    this.wires.setAttribute('height', String(height));
    this.wires.replaceChildren(...this.paths(board, options));
    this.clipNodes = new Map();
    this.endButton = button('', 'h3cv-end', () => this.openAdd(this.endButton));
    decorateIcon(this.endButton, 'plus', 'What happens next?');
    this.endButton.setAttribute('aria-haspopup', 'menu');
    this.endButton.disabled = !!options.readOnly;
    this.endButton.style.left = px(board.end.x);
    this.endButton.style.top = px(board.end.y + JOIN_RISE - 22);
    this.layer.replaceChildren(
      ...board.clips.map((clip) => this.clip(clip, options)),
      ...board.joins.map((join) => this.join(join)),
      this.endButton,
      ...board.memory.map((wire) => {
        const label = el('span', 'h3cv-memory-label', wire.label);
        label.style.left = px((wire.x1 + wire.x2) / 2);
        label.style.top = px(wire.y1 + 42);
        return label;
      }),
      ...board.cards.map((card) => this.card(card, options)));
    this.tidyButton.hidden = !options.placed;
    if (!this.homed) this.home();
    else this.apply();
    if (focused) this.find(focused)?.focus?.();
  }

  find(focusKey, root = this.layer) {
    for (const child of root.children ?? []) {
      if (child.dataset?.focusKey === focusKey) return child;
      const inside = this.find(focusKey, child);
      if (inside) return inside;
    }
    return null;
  }

  paths(board, {selected = null, card = null} = {}) {
    const path = (d, className) => {
      const node = document.createElementNS(SVG, 'path');
      node.setAttribute('d', d);
      node.setAttribute('class', className);
      return node;
    };
    const joins = board.joins.map((join) => {
      const to = board.clips[join.index], from = board.clips[join.index - 1];
      return path(`M ${from.x + from.w} ${join.y} L ${to.x} ${join.y}`, `h3cv-wire-${join.kind}`);
    });
    const end = board.clips.length ? [path(`M ${board.end.x - 36} ${board.end.y + JOIN_RISE} L ${board.end.x} ${board.end.y + JOIN_RISE}`,
      'h3cv-wire-transition')] : [];
    const plugs = board.wires.map((wire) => {
      const bend = Math.max(24, Math.abs(wire.y2 - wire.y1) / 2) * (wire.y2 > wire.y1 ? 1 : -1);
      const lit = wire.from === card || wire.to === selected;
      return path(`M ${wire.x1} ${wire.y1} C ${wire.x1} ${wire.y1 + bend}, ${wire.x2} ${wire.y2 - bend}, ${wire.x2} ${wire.y2}`,
        `h3cv-wire-plug${lit ? ' h3cv-wire-lit' : ''}`);
    });
    const memory = board.memory.map((wire) => path(
      `M ${wire.x1} ${wire.y1} C ${wire.x1} ${wire.y1 + 56}, ${wire.x2} ${wire.y2 + 56}, ${wire.x2} ${wire.y2}`,
      `h3cv-wire-memory${wire.to === selected ? ' h3cv-wire-lit' : ''}`));
    return [...joins, ...end, ...memory, ...plugs];
  }

  thumb(clip) {
    const box = el('div', `h3cv-thumb${clip.thumb ? '' : ' h3cv-blank'}`);
    if (clip.thumb) {
      const image = el('img');
      image.alt = '';
      image.draggable = false;
      image.loading = 'lazy';
      image.src = clip.thumb;
      box.append(image);
    }
    return box;
  }

  stateLine(clip) {
    const state = el('span', `h3cv-state h3cv-state-${clip.state}`);
    if (STATE_ICONS[clip.state]) state.append(icon(STATE_ICONS[clip.state]));
    state.append(el('span', '', clip.stateLabel));
    return state;
  }

  tag(clip) {
    const [tag] = clip.tags;
    if (!tag) return null;
    if (tag.classic === false) {
      return button(tag.text, 'h3cv-tag h3cv-tag-plain', () => this.on.onOpen?.(clip.index), `This clip ${tag.what}. Open it to see and change them.`);
    }
    return button(tag.text, 'h3cv-tag', () => this.on.onOpenClassic?.(clip.index),
      `This clip has ${tag.what}, which Canvas does not show. Open it in Classic to change that.`);
  }

  action(clip, options) {
    const [kind, label] = ACTIONS[clip.state] ?? [];
    if (!kind || options.readOnly) return null;
    const act = button(label, `h3cv-btn${kind === 'describe' ? '' : ' h3cv-primary'}`, () => this.on.onAct?.(clip.index, kind));
    act.disabled = kind !== 'describe' && !!options.busy;
    return act;
  }

  clip(clip, options) {
    const node = el('div', 'h3cv-clip');
    node.tabIndex = 0;
    node.dataset.focusKey = `clip:${clip.id}`;
    node.setAttribute('role', 'group');
    node.setAttribute('aria-label', `Clip ${clip.number}${clip.join ? `, ${clip.join.label}` : ''}, ${clip.seconds} seconds, ${clip.stateLabel}`);
    if (clip.id === options.selected && !options.card) node.setAttribute('aria-current', 'true');
    Object.assign(node.style, {left: px(clip.x), top: px(clip.y), width: px(clip.w), height: px(clip.h)});
    const head = el('div', 'h3cv-clip-head');
    head.append(el('span', 'h3cv-num', String(clip.number)), el('span', 'h3cv-clip-len', `${clip.seconds} s`));
    const text = el('p', `h3cv-clip-text${clip.prompt ? '' : ' h3cv-placeholder'}`, clip.prompt || 'Nothing written yet');
    const foot = el('div', 'h3cv-clip-foot');
    foot.append(this.stateLine(clip), ...[this.action(clip, options)].filter(Boolean));
    node.append(head, this.thumb(clip), ...[this.tag(clip)].filter(Boolean), text, foot);
    node.addEventListener('click', () => this.on.onSelect?.(clip.index));
    node.addEventListener('keydown', (event) => this.clipKey(event, clip, node));
    node.addEventListener('pointerdown', (event) => this.startDrag(event, {kind: 'clip', clip, node}));
    this.clipNodes.set(clip.id, node);
    return node;
  }

  clipKey(event, clip, node) {
    if (event.target && event.target !== node) return;
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (step) {
      const target = clip.index + step;
      if (!this.board.clips[target]) return;
      event.preventDefault();
      if (event.altKey) this.on.onMove?.(clip.index, target);
      else {
        this.on.onSelect?.(target);
        this.focusClip(target, {focus: true});
      }
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      this.on.onOpen?.(clip.index);
    } else if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      this.on.onDelete?.(clip.index);
    }
  }

  // The label of a join, on the line or in the list. A bridge shows with it, marked by what it is doing.
  joinLabel(join) {
    const node = button(join.label, `h3cv-join h3cv-join-${join.editable ? join.kind : 'fixed'}${join.bridge ? ` h3cv-bridged h3cv-bridge-${join.bridge.state}` : ''}`,
      () => this.openJoin(node, join),
      [join.help, join.bridge ? `Bridge: ${join.bridge.text}` : '', join.editable ? 'Choose how this clip follows the one before.' : ''].filter(Boolean).join(' '));
    node.setAttribute('aria-haspopup', 'menu');
    node.setAttribute('aria-label', `${join.label}: how clip ${join.index + 1} follows clip ${join.index}`);
    if (join.bridge && join.bridge.key === this.options.card) node.setAttribute('aria-current', 'true');
    return node;
  }

  join(join) {
    const node = this.joinLabel(join);
    node.dataset.focusKey = `join:${join.id}`;
    node.style.left = px(join.x);
    node.style.top = px(join.y);
    return node;
  }

  // A join offers the joins it can become, and the bridge across it: to open or remove, or to add at a cut.
  openJoin(anchor, join) {
    if (this.options.readOnly || !join.editable) return;
    const act = (what) => () => this.on.onBridge?.(join.index, what);
    const items = join.choices.map((kind) => ({label: JOIN_WORDS[kind], help: JOIN_HELP[kind], checked: kind === join.kind,
      action: () => this.on.onJoin?.(join.index, kind)}));
    if (join.bridge) {
      items.push({heading: 'The bridge between them'},
        {label: 'Open the bridge', help: join.bridge.text, action: act('open')},
        {label: 'Remove the bridge', help: 'The join plays as a plain cut again.', action: act('remove')});
    } else if (join.kind === 'cut' || join.kind === 'new_scene') {
      items.push({heading: 'Between them'}, {label: 'Add a bridge', disabled: !!join.bridgeBlock, action: act('add'),
        help: join.bridgeBlock || `A short generated shot that carries the picture from clip ${join.index} into clip ${join.index + 1}.`});
    }
    items.push({heading: 'Watch it'}, {label: 'Play this join', disabled: !!join.playBlock, action: () => this.on.onPlayJoin?.(join.index),
      help: join.playBlock || `Plays the end of clip ${join.index} into clip ${join.index + 1}.`});
    this.menu.open(anchor, {title: `How clip ${join.index + 1} follows clip ${join.index}`, items});
  }

  openAdd(anchor) {
    if (this.options.readOnly) return;
    this.menu.open(anchor, {title: 'What happens next?', items: joinItems(null, (kind) => this.on.onAdd?.(kind))});
  }

  card(card, options) {
    const node = el('div', `h3cv-card${card.problem ? ' h3cv-problem' : ''}`);
    node.tabIndex = 0;
    node.dataset.focusKey = `card:${card.key}`;
    node.setAttribute('role', 'button');
    node.setAttribute('aria-label', `${card.subtitle} ${card.title}${card.clips.length ? `, plugged into ${card.clips.length} ${card.clips.length === 1 ? 'clip' : 'clips'}` : ', not plugged in'}`);
    if (card.problem) node.title = card.problem;
    if (card.key === options.card) node.setAttribute('aria-current', 'true');
    Object.assign(node.style, {left: px(card.x), top: px(card.y), width: px(card.w), height: px(card.h)});
    const picture = el('span', 'h3cv-card-pic');
    if (card.preview) {
      const image = el('img');
      image.alt = '';
      image.draggable = false;
      image.src = card.preview;
      picture.append(image);
    } else picture.append(icon(CARD_ICONS[card.kind] ?? 'image'));
    const words = el('span', 'h3cv-card-words');
    words.append(el('span', 'h3cv-card-title', card.title), el('span', 'h3cv-card-kind', card.subtitle));
    node.append(picture, words);
    node.addEventListener('click', () => this.on.onCard?.(card.key));
    node.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      this.on.onCard?.(card.key, {open: true});
    });
    node.addEventListener('pointerdown', (event) => this.startDrag(event, {kind: 'card', card, node}));
    return node;
  }

  // Place and zoom

  stageSize() {
    return {width: this.root.clientWidth || 1100, height: this.root.clientHeight || 640};
  }

  apply({glide = false} = {}) {
    const {x, y, z} = this.view;
    this.world.classList.toggle('h3cv-gliding', glide);
    this.world.style.transform = `translate(${px(x)}, ${px(y)}) scale(${Math.round(z * 1000) / 1000})`;
    this.root.style.backgroundPosition = `${px(x)} ${px(y)}`;
    this.root.style.backgroundSize = `${px(22 * z)} ${px(22 * z)}`;
    this.zoomLabel.textContent = `${Math.round(z * 100)}%`;
  }

  // The film at a readable size: all of it when it fits, else the selected clip in view.
  home() {
    const stage = this.stageSize(), {width, height} = this.board.size;
    const z = clamp(Math.min(1, (stage.height - 48) / height), 0.6, 1);
    this.view = {z, x: width * z <= stage.width - 48 ? (stage.width - width * z) / 2 : 24,
      y: Math.max(16, (stage.height - height * z) / 2)};
    this.homed = true;
    this.apply();
    const at = this.board.clips.findIndex((clip) => clip.id === this.options.selected);
    if (at > 0) this.focusClip(at, {glide: false});
  }

  fit({glide = false} = {}) {
    if (!this.board) return;
    const stage = this.stageSize(), {width, height} = this.board.size;
    const z = clamp(Math.min(1, (stage.width - 48) / width, (stage.height - 48) / height), ZOOM.min, 1);
    this.view = {z, x: Math.max(24, (stage.width - width * z) / 2), y: Math.max(16, (stage.height - height * z) / 2)};
    this.apply({glide});
  }

  setZoom(z, at = null) {
    const stage = this.stageSize(), next = clamp(z, ZOOM.min, ZOOM.max), before = this.view;
    const cx = at?.x ?? stage.width / 2, cy = at?.y ?? stage.height / 2;
    this.view = {z: next, x: cx - (cx - before.x) * next / before.z, y: cy - (cy - before.y) * next / before.z};
    this.apply();
  }

  zoomBy(factor, at = null) {
    this.setZoom(this.view.z * factor, at);
  }

  // Brings clip `index` into view when it is off to a side. focus: also move the keyboard focus to its card.
  focusClip(index, {glide = true, focus = false} = {}) {
    const clip = this.board?.clips[index];
    if (!clip || this.options.phone) return;
    const stage = this.stageSize(), {z} = this.view;
    const left = clip.x * z + this.view.x, right = left + clip.w * z;
    if (left < 16 || right > stage.width - 16) {
      this.view = {...this.view, x: clamp((stage.width - clip.w * z) / 2 - clip.x * z, stage.width - this.board.size.width * z - 24, 24)};
      if (this.board.size.width * z <= stage.width - 48) this.view.x = (stage.width - this.board.size.width * z) / 2;
      this.apply({glide});
    }
    if (focus) this.clipNodes.get(clip.id)?.focus?.({preventScroll: true});
  }

  wheel(event) {
    if (this.options.phone || !this.board || this.world.hidden) return;
    event.preventDefault();
    if (event.ctrlKey || event.metaKey) {
      const box = this.root.getBoundingClientRect?.() ?? {left: 0, top: 0};
      this.zoomBy(Math.exp(-event.deltaY * 0.0022), {x: event.clientX - box.left, y: event.clientY - box.top});
      return;
    }
    const unit = event.deltaMode === 1 ? 32 : 1;
    const dx = (event.shiftKey && !event.deltaX ? event.deltaY : event.deltaX) * unit;
    const dy = (event.shiftKey && !event.deltaX ? 0 : event.deltaY) * unit;
    this.view = {...this.view, x: this.view.x - dx, y: this.view.y - dy};
    this.apply();
  }

  // Dragging: the background pans, a clip moves along the line, a card goes where it is dropped (onto a clip plugs it in).

  pointerDown(event) {
    if (this.options.phone || this.world.hidden || this.drag) return;
    if (event.target?.closest?.('.h3cv-clip, .h3cv-card, .h3cv-zoom, .h3cv-menu, button')) return;
    if (event.button !== 0 && event.button !== 1) return;
    this.menu.close({focus: false});
    this.startDrag(event, {kind: 'pan', from: {...this.view}}, true);
  }

  startDrag(event, what, any = false) {
    if (this.options.phone || this.drag) return;
    if (!any && (event.button !== 0 || this.options.readOnly && what.kind === 'clip')) return;
    if (!any && event.target?.closest?.('button')) return;
    this.drag = {...what, id: event.pointerId, x: event.clientX, y: event.clientY, moved: false, target: null};
  }

  pointerMove(event) {
    const drag = this.drag;
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.moved) {
      if (Math.hypot(dx, dy) < DRAG_START) return;
      drag.moved = true;
      this.root.setPointerCapture?.(drag.id);
      this.root.classList.toggle('h3cv-panning', drag.kind === 'pan');
      drag.node?.classList.add('h3cv-dragging');
      this.world.classList.remove('h3cv-gliding');
    }
    const z = this.view.z;
    if (drag.kind === 'pan') {
      this.view = {...drag.from, x: drag.from.x + dx, y: drag.from.y + dy};
      this.apply();
    } else if (drag.kind === 'clip') {
      drag.node.style.transform = `translate(${px(dx / z)}, 0)`;
      const count = this.board.clips.length;
      this.mark(clamp(Math.round(drag.clip.index + dx / z / (CLIP.w + CLIP.gap)), 0, count - 1), drag.clip.index);
    } else {
      drag.node.style.transform = `translate(${px(dx / z)}, ${px(dy / z)})`;
      const box = this.root.getBoundingClientRect?.() ?? {left: 0, top: 0};
      const wx = (event.clientX - box.left - this.view.x) / z, wy = (event.clientY - box.top - this.view.y) / z;
      const over = this.board.clips.find((clip) => wx >= clip.x && wx <= clip.x + clip.w && wy >= clip.y && wy <= clip.y + clip.h);
      this.mark(over && !this.options.readOnly ? over.index : null, null);
      drag.at = {x: drag.card.x + dx / z, y: drag.card.y + dy / z};
    }
  }

  // Outlines the clip a drop would land on; `own` is the dragged clip, which is not outlined.
  mark(index, own) {
    const drag = this.drag;
    const target = index === own ? null : index;
    if (drag.target === target) return;
    if (drag.target != null) this.clipNodes.get(this.board.clips[drag.target].id)?.classList.remove('h3cv-drop');
    drag.target = target;
    if (target != null) this.clipNodes.get(this.board.clips[target].id)?.classList.add('h3cv-drop');
  }

  pointerUp(event) {
    if (!this.drag || event.pointerId !== this.drag.id) return;
    this.endDrag(true);
  }

  endDrag(done) {
    const drag = this.drag;
    if (!drag) return;
    this.drag = null;
    this.root.releasePointerCapture?.(drag.id);
    this.root.classList.remove('h3cv-panning');
    if (!drag.moved) {
      if (done && drag.kind === 'pan') this.on.onBackground?.();
      return;
    }
    this.swallowClick = drag.kind !== 'pan';
    setTimeout(() => { this.swallowClick = false; }, 0);
    if (drag.node) {
      drag.node.classList.remove('h3cv-dragging');
      drag.node.style.transform = '';
    }
    if (drag.target != null) this.clipNodes.get(this.board.clips[drag.target].id)?.classList.remove('h3cv-drop');
    if (!done) return;
    if (drag.kind === 'clip' && drag.target != null) this.on.onMove?.(drag.clip.index, drag.target);
    else if (drag.kind === 'card' && drag.target != null) this.on.onPlug?.(drag.target, drag.card);
    else if (drag.kind === 'card' && drag.at) this.on.onCardMove?.(drag.card.key, drag.at);
  }

  // Phone

  drawList(board, options) {
    const nodes = [];
    for (const row of board.rows) {
      if (row.join) {
        const pill = el('div', 'h3cv-pill-row');
        pill.append(this.joinLabel(row.join));
        nodes.push(pill);
      }
      const card = el('div', 'h3cv-rowcard');
      card.tabIndex = 0;
      card.setAttribute('role', 'button');
      card.setAttribute('aria-label', `Clip ${row.number}, ${row.seconds} seconds, ${row.stateLabel}`);
      if (row.id === options.selected) card.setAttribute('aria-current', 'true');
      const words = el('div', 'h3cv-row-words'), head = el('div', 'h3cv-row-head');
      head.append(el('span', 'h3cv-num', String(row.number)), this.stateLine(row), el('span', 'h3cv-clip-len', `${row.seconds} s`));
      words.append(head, el('p', `h3cv-row-text${row.prompt ? '' : ' h3cv-placeholder'}`, row.prompt || 'Nothing written yet'));
      card.append(this.thumb(row), words);
      if (row.chips.length || row.tags.length) {
        const chips = el('div', 'h3cv-chips');
        chips.append(...row.tags.map((tag) => el('span', 'h3cv-tag', tag.text)),
          ...row.chips.map((chip) => el('span', 'h3cv-chip', chip.title)));
        card.append(chips);
      }
      const open = () => this.on.onOpen?.(row.index);
      card.addEventListener('click', open);
      card.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
        open();
      });
      nodes.push(card);
    }
    const add = button('Add what happens next', 'h3cv-btn h3cv-list-add', () => this.openAdd(add));
    add.setAttribute('aria-haspopup', 'menu');
    add.disabled = !!options.readOnly;
    decorateIcon(add, 'plus', 'Add what happens next', {text: true});
    this.list.replaceChildren(...nodes, add);
  }
}
