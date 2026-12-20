// Canvas: the film as a board. A full-window view of the same film the Classic Studio edits, on the same film
// core, so either can be open on a film and a switch between them loses nothing. This shell is the top bar, the
// tool rail, the board, the film bar, and the toolbar and composer that open around whatever is selected on the
// board; with nothing selected the board shows the film and nothing else. The host talks to it by the same names it
// uses for the Classic Studio. Nothing here knows the Classic Studio's code.
import { loadAudio, loaded } from './h3c_waveform.mjs?v=162256e10b5b';
import * as model from './h3c_timeline_model.mjs?v=1d09bac72502';
import { boardOf, bridgeBlockText } from './h3c_canvas_board.mjs?v=04bac312f6e8';
import { allStep, exportStep, filmPlay, nextStep } from './h3c_canvas_next.mjs?v=303c45cb2913';
import { BoardView, button, el } from './h3c_canvas_view.mjs?v=444372691882';
import { FilmSettings } from './h3c_canvas_settings.mjs?v=1e867ac99c43';
import {CanvasPanel, COMPOSER_WIDTH} from './h3c_canvas_panel.mjs?v=b78387919634';
import { ensureCanvasStyle, PHONE_QUERY } from './h3c_canvas_style.mjs?v=497204aafec4';
import { ShellNotices, interfaceSwitch, openNewProjectDialog, openProjectLibrary, showProjectErrorDialog, syncProjectName } from './h3c_shell_chrome.mjs?v=cc3431013e08';
import { decorateIcon, icon } from './h3c_icons.mjs?v=edbca2e6dbfe';
import { historyShortcut } from './h3c_history.mjs?v=5fb5b1c1368e';

const POSITIONS_KEY = 'h3c.canvas.cards';
const EDITABLE = ['INPUT', 'TEXTAREA', 'SELECT'];

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

// A stage lower than this has no room for a composer under a clip.
const SHORT_STAGE = 600;

export class Canvas {
  constructor() {
    ensureCanvasStyle();
    this.kind = 'canvas';
    this.host = null;
    this.page = null;
    this.remembered = null;
    this.openRevision = 0;
    this.cover = null;
    this.card = null;
    this.started = false;
    this.panelOpen = false;
    this.sounds = new Set();
    this.awaiting = null;
    this.wantDownload = false;
    this.wantPlay = false;
    this.wantJoin = null;
    this.stopRegion = null;
    this.allCount = 0;
    this.activity = null;
    this.unsubscribe = null;
    this.frame = null;
    this.savedHome = null;
    this.build();
  }

  get core() { return this.host?.core ?? null; }

  // Building

  build() {
    const root = this.root = el('div', 'h3cv');
    root.tabIndex = -1;
    root.hidden = true;
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'H3 Canvas');
    root.addEventListener('keydown', (event) => this.key(event));
    // A control its own click removes leaves the focus on the page, where neither Canvas nor ComfyUI hears keys.
    document.addEventListener?.('keydown', (event) => {
      if (root.hidden || this.libraryManager?.isOpen || (event.target !== document.body && event.target !== document.documentElement)) return;
      root.focus({preventScroll: true});
      this.key(event);
    }, true);
    root.addEventListener('pointerdown', (event) => {
      event.stopPropagation?.();
      if (this.view.menu.isOpen && !this.view.menu.root.contains(event.target)) this.view.menu.close({focus: false});
    });

    this.view = new BoardView({
      onSelect: (index) => this.selectClip(index),
      onOpen: (index) => this.selectClip(index, {focus: true}),
      onVideo: (index, id) => this.selectVideo(index, id),
      onSwitch: (index) => this.selectSwitch(index),
      onView: () => this.placePanel(),
      onAct: (index, kind) => (kind === 'describe' ? this.describe(index) : this.generate(index)),
      onJoin: (index, kind) => this.change(() => this.core.setJoinOf(index, kind)),
      onBridge: (index, what) => this.bridge(index, what),
      onPlayJoin: (index) => this.playFilm(index),
      onAdd: (kind) => this.addClip(kind),
      onMove: (index, target) => this.change(() => this.core.moveTo(index, target)),
      onDelete: (index) => this.change(() => this.core.deleteClip(index)),
      onCard: (key, options) => this.selectCard(key, options),
      onPlug: (index, card) => this.panel.plug(index, card),
      onCardMove: (key, at) => this.placeCard(key, at),
      onTidy: () => this.tidy(),
      onBackground: () => this.closePanel({focus: false}),
      onOpenClassic: (index) => this.openClassic(index == null ? null : 'box', index),
      onWriteFirst: () => this.writeFirst(),
      onWriteFilm: () => this.openClassic('story', null),
    });
    this.panel = new CanvasPanel({
      onBack: () => this.closePanel(),
      onOpenClassic: (page, index) => this.openClassic(page, index),
      onStill: (index, end) => this.openStill(index, end),
      onDrawn: () => { if (!this.drawing) this.settle(); },
      onWatch: (url, note) => this.watch(url, note),
      onGenerate: (index, options) => this.generate(index, options),
      onGenerateBridge: (index, options) => this.generateBridge(index, options),
      onBridge: (index, what) => this.bridge(index, what),
      onClip: (index) => this.selectClip(index),
      onCard: (key) => this.selectCard(key),
      onMenu: (anchor, spec) => this.view.menu.open(anchor, spec),
      onChanged: () => this.refresh(),
    });

    this.notices = new ShellNotices();
    this.conflictBanner = this.notices.conflictBanner;
    this.syncNoticeBanner = this.notices.syncNoticeBanner;
    this.readOnlyNotice = el('div', 'h3cv-notice');
    this.readOnlyNotice.hidden = true;
    this.activityNotice = el('div', 'h3cv-notice h3cv-activity');
    this.activityNotice.hidden = true;
    this.activityNotice.setAttribute('role', 'status');
    this.activityText = el('span');
    this.activityStop = button('Stop', 'h3cv-btn', () => this.activity?.onStop?.());
    this.activityAction = button('', 'h3cv-btn', () => this.activity?.onAction?.());
    this.activityNotice.append(this.activityText, this.activityStop, this.activityAction);

    // The board, with the toolbar and composer of the selection lying over it.
    this.work = el('div', 'h3cv-work');
    this.work.append(this.view.root, this.panel.root);
    const main = el('div', 'h3cv-main');
    main.append(this.buildRail(), this.work);
    root.append(this.buildBar(), this.conflictBanner, this.syncNoticeBanner, this.readOnlyNotice, this.activityNotice, main,
      this.buildFilmBar(), this.view.menu.root, this.buildFilmPlayer(), this.settings.dialog);

    this.phone = globalThis.matchMedia?.(PHONE_QUERY) ?? null;
    this.phone?.addEventListener?.('change', () => this.refresh());
  }

  buildBar() {
    const bar = el('header', 'h3cv-bar');
    const leave = button('Leave', 'h3cv-btn h3cv-quiet', () => this.close());
    decorateIcon(leave, 'left', 'Leave', {text: true});
    leave.title = 'Back to the ComfyUI workflow (Esc)';

    this.nameEl = el('button', 'h3cv-btn h3cv-quiet h3cv-name');
    this.nameEl.type = 'button';
    this.nameLabel = el('span');
    this.nameChevron = el('span');
    this.nameChevron.append(icon('chevron'));
    this.nameEl.append(this.nameLabel, this.nameChevron);
    this.nameEl.addEventListener('click', () => {
      if (!this.nameEl.disabled) this.openLibrary();
    });

    this.settings = new FilmSettings();
    this.settingsButton = button('', 'h3cv-btn h3cv-quiet h3cv-settings-open', () => {
      if (this.host) this.settings.open(this.host);
    });
    decorateIcon(this.settingsButton, 'settings', 'Film settings');
    this.settingsButton.title = 'Film settings: the size, what each clip carries over, and what is said before every clip';

    this.switchEl = interfaceSwitch('canvas', (which) => this.host?.switchInterface?.(which));
    this.counts = el('span', 'h3cv-counts');
    this.savedSlot = el('span', 'h3cv-saved');
    this.progress = el('span', 'h3cv-progress');
    this.progress.setAttribute('aria-live', 'polite');
    const grow = el('span', 'h3cv-grow');
    this.stopButton = button('Stop', 'h3cv-btn h3cv-danger', () => this.host?.stop?.(),
      'Stop generating and clear every pending run in ComfyUI’s queue, including runs that are not this film’s');
    this.undoButton = button('', 'h3cv-btn h3cv-quiet h3cv-history', () => this.host?.undo());
    decorateIcon(this.undoButton, 'undo', 'Undo');
    this.undoButton.title = 'Undo the last change to the film (Ctrl/Cmd+Z outside text fields)';
    this.redoButton = button('', 'h3cv-btn h3cv-quiet h3cv-history', () => this.host?.redo());
    decorateIcon(this.redoButton, 'redo', 'Redo');
    this.redoButton.title = 'Redo the change you undid (Ctrl/Cmd+Shift+Z or Ctrl+Y outside text fields)';
    this.exportButton = button('Export video', 'h3cv-btn h3cv-export', () => this.exportVideo());
    this.allButton = button('', 'h3cv-btn h3cv-all', () => this.generateAll());
    this.allButton.hidden = true;
    this.nextButton = button('', 'h3cv-btn h3cv-primary h3cv-next', () => this.next());
    bar.append(leave, this.nameEl, this.settingsButton, this.switchEl, this.counts, this.savedSlot, grow, this.progress, this.stopButton,
      this.undoButton, this.redoButton, this.exportButton, this.allButton, this.nextButton);
    return bar;
  }

  buildRail() {
    const rail = el('nav', 'h3cv-rail');
    rail.setAttribute('aria-label', 'Add to the film');
    const tool = (name, label, title, action) => {
      const node = button('', '', action, title);
      node.append(icon(name), el('span', '', label));
      node.setAttribute('aria-label', title);
      return node;
    };
    this.clipTool = tool('video', 'Clip', 'Add a clip after the last one', () => this.view.openAdd(this.clipTool));
    this.clipTool.setAttribute('aria-haspopup', 'menu');
    this.castTool = tool('face', 'Cast', 'Add a character, a place or a prop to plug into clips', () => this.view.menu.open(this.castTool, {
      title: 'Add to the Cast',
      items: [
        {label: 'Character', help: 'A person or creature whose face and outfit should stay the same.', action: () => this.addEntity('character')},
        {label: 'Place', help: 'A room or location the film comes back to.', action: () => this.addEntity('place')},
        {label: 'Prop', help: 'An object that should look the same every time.', action: () => this.addEntity('prop')},
      ]}));
    this.castTool.setAttribute('aria-haspopup', 'menu');
    this.pictureTool = tool('image', 'Picture', 'Add a picture from your computer', () => this.pictureInput.click());
    this.pictureInput = el('input');
    this.pictureInput.type = 'file';
    this.pictureInput.accept = 'image/*';
    this.pictureInput.multiple = true;
    this.pictureInput.hidden = true;
    this.pictureInput.addEventListener('change', () => {
      const files = [...(this.pictureInput.files ?? [])];
      this.pictureInput.value = '';
      this.addPictures(files);
    });
    this.musicButton = tool('sound', 'Sound', 'Add music or sound. It is placed in time on Classic’s timeline, and then shows here under the clips it plays over.',
      () => this.openClassic('timeline', null));
    rail.append(this.clipTool, this.castTool, this.pictureTool, this.musicButton, this.pictureInput);
    return rail;
  }

  buildFilmBar() {
    const bar = this.filmBar = el('footer', 'h3cv-film');
    this.playButton = button('', 'h3cv-btn', () => this.playFilm());
    decorateIcon(this.playButton, 'play', 'Play the film', {text: true});
    this.segments = el('div', 'h3cv-segments');
    this.segments.setAttribute('role', 'group');
    this.segments.setAttribute('aria-label', 'The clips of the film, in order');
    this.total = el('span', 'h3cv-total');
    this.soundtrack = button('Soundtrack', 'h3cv-tag', () => this.openClassic('timeline', null),
      'This film has music, sound or timed words placed in time. They are placed and changed on Classic’s timeline.');
    bar.append(this.playButton, this.segments, this.total, this.soundtrack);
    return bar;
  }

  buildFilmPlayer() {
    const dialog = this.filmPlayer = el('dialog', 'h3cv-film-player');
    dialog.setAttribute('aria-label', 'The film');
    this.filmVideo = el('video');
    this.filmVideo.controls = true;
    this.filmVideo.playsInline = true;
    this.filmNote = el('p', 'h3cv-help');
    const close = button('Close', 'h3cv-btn', () => dialog.close?.());
    const foot = el('div', 'h3cv-row');
    foot.append(this.filmNote, close);
    dialog.append(this.filmVideo, foot);
    dialog.addEventListener('close', () => {
      this.stopRegion?.();
      this.filmVideo.loop = false;
      this.filmVideo.pause?.();
      this.filmVideo.removeAttribute('src');
      this.filmVideo.load?.();
    });
    return dialog;
  }

  // What the host calls

  open(host) {
    this.openRevision += 1;
    if (this.host && this.host !== host) this.close();
    if (this.root.hidden) {
      this.scrollBefore = [document.documentElement, document.body].filter(Boolean).map((node) => ({node, overflow: node.style.overflow}));
      for (const {node} of this.scrollBefore) node.style.overflow = 'hidden';
      this.before = document.activeElement;
      if (!this.root.isConnected) document.body?.append(this.root);
      this.root.hidden = false;
      this.cover?.(true);
    }
    if (this.host !== host) {
      const remembered = this.remembered?.host === host ? this.remembered.snapshot : null;
      this.host = host;
      this.card = null;
      this.started = false;
      this.panelOpen = false;
      this.awaiting = null;
      this.wantDownload = this.wantPlay = false;
      this.wantJoin = null;
      this.allCount = 0;
      this.hideConflictBanner();
      this.hideSyncNotice();
      this.hideActivity();
      this.panel.attach(host);
      this.view.reset();
      this.unsubscribe = host.core?.subscribe?.(() => this.schedule()) ?? null;
      const bar = host.savedBar;
      if (bar) {
        this.savedHome = {node: bar, parent: bar.parentNode, next: bar.nextSibling};
        this.savedSlot.append(bar);
      }
      if (remembered) this.restoreSnapshot(remembered);
    }
    this.refreshProjectTrigger();
    this.refresh();
    this.root.focus?.();
  }

  close() {
    if (this.root.hidden) return;
    const host = this.host;
    this.libraryManager?.close();
    this.view.menu.close({focus: false});
    this.filmPlayer.close?.();
    this.settings.close();
    host?.core?.flushTyping?.();
    host?.history?.endGroup?.();
    this.hideConflictBanner();
    this.hideSyncNotice();
    this.hideActivity();
    this.remembered = {host, snapshot: this.snapshot()};
    this.panel.attach(null);
    this.unsubscribe?.();
    this.unsubscribe = null;
    if (this.savedHome) {
      const {node, parent, next} = this.savedHome;
      if (parent) parent.insertBefore(node, next?.parentNode === parent ? next : null);
      else node.remove();
      this.savedHome = null;
    }
    this.host = null;
    this.root.hidden = true;
    host?.saved?.syncPolling?.();
    this.cover?.(false);
    for (const {node, overflow} of this.scrollBefore ?? []) node.style.overflow = overflow;
    this.scrollBefore = null;
    const before = this.before;
    this.before = null;
    if (before?.isConnected && before !== document.body) before.focus?.();
  }

  snapshot() {
    const core = this.core;
    return {selectedBoxId: core?.box()?.id ?? null, selectedIndex: core?.selected ?? 0, card: this.card, open: this.panelOpen,
      started: this.started, view: {...this.view.view}, homed: this.view.homed};
  }

  restoreSnapshot(snapshot) {
    const core = this.core;
    if (!core || !snapshot) return;
    const byId = core.state.boxes.findIndex((box) => box.id === snapshot.selectedBoxId);
    const index = byId >= 0 ? byId : Math.min(snapshot.selectedIndex ?? 0, core.state.boxes.length - 1);
    if (index >= 0 && index !== core.selected) core.focus(index);
    this.card = snapshot.card ?? null;
    this.panelOpen = !!snapshot.open;
    this.started = !!snapshot.started;
    if (snapshot.homed && snapshot.view) {
      this.view.view = {...snapshot.view};
      this.view.homed = true;
    }
    this.refresh();
  }

  refreshHistory() {
    const history = this.host?.history;
    this.undoButton.disabled = !history?.canUndo;
    this.redoButton.disabled = !history?.canRedo;
  }

  syncSaveStatus() {}

  showConflictBanner(options) { this.notices.showConflict(options); }
  hideConflictBanner() { this.notices.hideConflict(); }
  showSyncNotice(detail, options) { this.notices.showSync(detail, options); }
  hideSyncNotice() { this.notices.hideSync(); }

  showActivity({text = '', onStop = null, actionLabel = '', onAction = null} = {}) {
    this.activity = {onStop, onAction};
    this.activityText.textContent = text;
    this.activityStop.hidden = typeof onStop !== 'function';
    this.activityAction.textContent = actionLabel;
    this.activityAction.hidden = !actionLabel || typeof onAction !== 'function';
    this.activityNotice.hidden = false;
  }

  hideActivity() {
    this.activity = null;
    this.activityNotice.hidden = true;
  }

  onProjectSwitched() {
    if (!this.host) return;
    this.hideConflictBanner();
    this.hideSyncNotice();
    this.hideActivity();
    this.card = null;
    this.started = false;
    this.panelOpen = false;
    this.awaiting = null;
    this.remembered = null;
    this.panel.show(null);
    this.view.reset();
    this.refreshProjectTrigger();
    this.refresh();
  }

  onExternalProjectSynced() {
    if (!this.host || this.root.hidden) return;
    this.hideConflictBanner();
    this.refreshProjectTrigger();
    this.refresh();
  }

  // Shared chrome

  refreshProjectTrigger() {
    syncProjectName(this.host, {button: this.nameEl, label: this.nameLabel, chevron: this.nameChevron});
  }

  openLibrary() { return openProjectLibrary(this); }
  openNewProject() { openNewProjectDialog(this); }
  showProjectError(error) { showProjectErrorDialog(this, error); }

  // Drawing

  // Core events arrive in bursts (a commit is several); one redraw follows them.
  schedule() {
    if (this.frame != null || this.root.hidden) return;
    const run = () => {
      this.frame = null;
      this.refresh();
    };
    this.frame = typeof requestAnimationFrame === 'function' ? requestAnimationFrame(run) : setTimeout(run, 16);
  }

  positionsKey() {
    const host = this.host;
    const id = (typeof host?.projectId === 'function' ? host.projectId() : host?.projectId) || host?.sequenceName?.() || 'film';
    return `${POSITIONS_KEY}:${id}`;
  }

  positions() {
    try {
      const saved = JSON.parse(storage()?.getItem(this.positionsKey()) ?? 'null');
      return saved && typeof saved === 'object' ? saved : null;
    } catch {
      return null;
    }
  }

  placeCard(key, at) {
    const next = {...(this.positions() ?? {}), [key]: {x: Math.round(at.x), y: Math.round(at.y)}};
    try {
      storage()?.setItem(this.positionsKey(), JSON.stringify(next));
    } catch {
      // A browser that refuses storage keeps the automatic places.
    }
    this.refresh();
  }

  tidy() {
    try {
      storage()?.removeItem(this.positionsKey());
    } catch {
      // Nothing was saved.
    }
    this.refresh();
  }

  isPhone() {
    return !!this.phone?.matches;
  }

  busy() {
    const watch = this.host?.watch?.() ?? null;
    if (watch?.running) return {number: this.host.runningBox?.() ?? null};
    return this.core?.isBusy() ? {number: null} : null;
  }

  refresh() {
    const host = this.host, core = this.core;
    if (this.root.hidden || !host || !core) return;
    this.refreshHistory();
    const state = core.state, statusOf = (box) => core.statusOf(box), readOnly = core.readOnly.length > 0;
    const busy = this.busy(), positions = this.positions();
    const board = this.board = boardOf({state, statusOf, connected: host.connected?.() ?? null, positions,
      generating: busy?.number ?? null, viewUrl: (file) => host.viewUrl(file), readOnly,
      bridgeOf: (id) => core.bridgeStatusOf(id), soundOf: (url) => this.soundOf(url),
      bridgeBlock: (index) => bridgeBlockText(core.bridgeCheck(index)),
      playBlock: (index) => this.joinPlayBlock(index)});
    const blank = !board.notice && !this.started && (state.boxes.length === 0 || model.isStarterBlankTimeline(state, statusOf));
    // What is selected besides a clip: a bridge, the switch between a clip's videos, or a card.
    const bridged = this.card?.startsWith('bridge:') ? this.card.slice(7) : null;
    const switched = this.card?.startsWith('switch:') ? this.card.slice(7) : null;
    if (this.card && !(bridged ? board.bridges.some((bridge) => bridge.key === this.card)
      : switched ? board.clips.some((clip) => clip.swap?.key === this.card) : board.cards.some((card) => card.key === this.card))) {
      // What was selected is gone. A switch leaves its clip selected; a card or a bridge leaves nothing.
      this.card = null;
      if (!switched) this.panelOpen = false;
    }
    const phone = this.isPhone(), showPanel = !board.notice && !blank;
    // Nothing is marked and nothing opens until the user selects something; then the selection has the board's attention.
    const open = showPanel && this.panelOpen;
    const selected = open ? core.box()?.id ?? null : null, card = open ? this.card : null;
    const picked = open && !card ? core.pickedLayer()?.id ?? null : null;
    this.view.draw(board, {selected, card, video: picked, readOnly, phone, blank, busy: !!busy,
      placed: !!positions && Object.keys(positions).length > 0});

    this.watchForTake(board);
    this.panel.root.hidden = !open;
    this.panel.root.classList.toggle('h3cv-panel-open', open);
    this.panel.show(!showPanel ? null : !this.card ? {kind: 'clip', id: core.box()?.id ?? null} : bridged ? {kind: 'bridge', box: bridged}
      : switched ? {kind: 'switch', box: switched} : {kind: 'card', key: this.card});
    this.drawing = true;
    this.panel.refresh(board, {busy: !!busy, phone, open});
    this.drawing = false;
    // On the board the selection's take plays in its own card, and its toolbar and composer lie around it.
    this.anchor = !open || phone ? null : bridged ? {kind: 'bridge', key: this.card}
      : this.card && !switched ? {kind: 'card', key: this.card} : {kind: 'clip', id: switched ?? selected};
    const plays = this.anchor && !switched && this.anchor.kind !== 'card' && this.panel.watching() ? {...this.anchor, video: picked} : null;
    this.view.placeSlot(plays);
    this.panel.mount(plays ? this.view.slot : null);
    // A clip with videos stacked under it is tall, so its composer opens beside it, and so does any on a stage too
    // short to hold a card and a composer one above the other; any other opens below.
    this.beside = !!this.anchor && (this.view.stageSize().height < SHORT_STAGE
      || this.anchor.kind === 'clip' && (board.clips.find((clip) => clip.id === this.anchor.id)?.videos.length ?? 0) > 0);
    this.settle();

    // Top bar
    const done = board.clips.filter((clip) => clip.state === 'done').length, count = board.clips.length;
    this.counts.textContent = board.notice ? '' : `${count} ${count === 1 ? 'clip' : 'clips'} · ${done} generated · ${board.total.seconds} s`;
    const text = host.progress?.() ?? '', error = core.status?.ok === false ? core.status.error ?? '' : '';
    this.progress.textContent = text || error;
    this.progress.title = text || error;
    this.progress.classList.toggle('h3cv-bad', !text && !!error);
    const watch = host.watch?.() ?? null, attached = !!host.project || core.host.projectAttached === true;
    this.stopButton.hidden = attached || !(watch?.running && !watch.turn);
    const step = this.step = nextStep({state, statusOf, busy, readOnly});
    this.nextButton.textContent = step.label;
    this.nextButton.disabled = step.disabled;
    // An edit leaves the count unknown until the film is checked again; the button keeps what it said meanwhile.
    if (!core.stale && core.status?.ok) this.allCount = core.remaining();
    const all = allStep({state, remaining: board.notice ? 0 : this.allCount, busy, readOnly});
    this.allButton.hidden = !all.show;
    this.allButton.textContent = all.label;
    this.allButton.title = all.title;
    const out = this.out = exportStep(core.status, {attached});
    this.exportButton.textContent = out.label;
    this.exportButton.title = out.title;
    this.exportButton.disabled = out.disabled || readOnly;
    if (this.wantDownload && out.kind === 'download') {
      this.wantDownload = false;
      this.download(out.file);
    } else if (this.wantDownload && out.kind === 'none') this.wantDownload = false;
    this.readOnlyNotice.hidden = !readOnly;
    if (readOnly) this.readOnlyNotice.textContent = model.readOnlyNote(core.readOnly);
    for (const tool of [this.clipTool, this.castTool, this.pictureTool, this.musicButton]) tool.disabled = readOnly || !!board.notice;

    // Film bar
    this.filmBar.hidden = !!board.notice || blank;
    const play = this.play = filmPlay(core.status);
    decorateIcon(this.playButton, 'play', play.label, {text: true});
    this.playButton.title = play.title;
    this.playButton.disabled = !play.file && !(play.canBuild && !attached);
    if (this.wantPlay && play.file) {
      const join = this.wantJoin;
      this.wantPlay = false;
      this.wantJoin = null;
      this.showFilm(play, join);
    }
    const signature = JSON.stringify([board.segments, selected, card]);
    if (this.segments.dataset.signature !== signature) {
      this.segments.dataset.signature = signature;
      this.segments.replaceChildren(...board.segments.map((segment) => {
        const bridge = segment.kind === 'bridge', index = board.clips.findIndex((clip) => clip.id === segment.id);
        const node = bridge
          ? button('', `h3cv-segment h3cv-segment-bridge h3cv-segment-${segment.state}`, () => this.bridge(index, 'open'),
            `The bridge into clip ${index + 1}, ${model.seconds(segment.frames)} s`)
          : button(String(segment.number), `h3cv-segment h3cv-segment-${segment.state}`,
            () => this.selectClip(segment.number - 1), `Clip ${segment.number}, ${model.seconds(segment.frames)} s`);
        node.style.flexGrow = String(Math.max(1, segment.frames));
        node.setAttribute('aria-label', bridge ? `Bridge into clip ${index + 1}` : `Clip ${segment.number}`);
        if (bridge ? segment.key === card : segment.id === selected && !card) node.setAttribute('aria-current', 'true');
        return node;
      }));
    }
    this.total.textContent = `${board.total.seconds} s`;
    this.soundtrack.hidden = !board.soundtrack;
  }

  // A recording as the browser decoded it, for the outline of the piece under each clip. The first ask starts the
  // decoding, as Classic's timeline does, and the board is drawn again when it is done.
  soundOf(url) {
    const found = loaded(url);
    if (!found && !this.sounds.has(url)) {
      this.sounds.add(url);
      loadAudio(url).then(() => { if (this.host) this.refresh(); }, () => { /* the saved outline stays */ });
    }
    return found;
  }

  // Makes room on the board for what is open around the selection, when the selection changes and again when the
  // composer grows, then places it. The board goes back to where the user had it when the selection is let go, and
  // a board the user moved since is left where they put it.
  settle() {
    const view = this.view, anchored = this.anchor ? JSON.stringify([this.anchor, !!this.beside]) : null;
    const same = (one, other) => one.x === other.x && one.y === other.y && one.z === other.z;
    if (this.shifted && !same(view.view, this.shifted.to)) this.shifted = null;
    const fresh = anchored !== this.revealed;
    let moved = false;
    if (fresh && this.shifted) {
      view.view = {...this.shifted.from};
      moved = true;
    }
    const rect = anchored ? view.rectOf(this.anchor) : null;
    if (rect) {
      const need = this.panel.fullHeight() + 18;
      if (fresh || need > this.roomMade) {
        const from = this.shifted?.from ?? {...view.view};
        if (view.reveal(this.anchor, this.beside ? {above: 56, below: Math.max(12, need - (rect.bottom - rect.top)), right: COMPOSER_WIDTH + 22}
          : {above: 56, below: need, right: Math.max(0, COMPOSER_WIDTH - (rect.right - rect.left)) + 8})) moved = true;
        this.shifted = same(view.view, from) ? null : {from, to: {...view.view}};
      }
      this.roomMade = fresh ? need : Math.max(need, this.roomMade);
    } else if (fresh) this.shifted = null;
    this.revealed = anchored;
    if (moved) view.apply({glide: true});
    else this.placePanel();
  }

  // Puts the toolbar and the composer around the selected card, where the board shows it now.
  placePanel() {
    const rect = this.anchor ? this.view.rectOf(this.anchor) : null;
    this.panel.place(rect, this.view.stageSize(), {beside: !!this.beside});
  }

  // A take that lands for the clip this view asked for is shown with Keep and Try again.
  watchForTake(board) {
    const wait = this.awaiting;
    if (!wait) return;
    const box = this.core.state.boxes.find((item) => item.id === wait.box);
    if (!box) {
      this.awaiting = null;
      return;
    }
    const video = JSON.stringify(this.core.statusOf(box)?.video ?? null);
    if (video === wait.video || board.clips.find((clip) => clip.id === wait.box)?.state === 'generating') return;
    this.awaiting = null;
    // The question is asked where the clip is open; a take that lands with nothing selected just shows on its card.
    if (video !== 'null' && this.panelOpen && !this.card && this.core.box()?.id === wait.box) this.panel.landed(wait.box);
  }

  // Doing

  // Runs an edit the board asked for, then redraws: a refused edit leaves the board as the film has it.
  change(edit) {
    if (!this.core) return null;
    const done = edit();
    this.refresh();
    return done;
  }

  selectClip(index, {open = false, focus = false} = {}) {
    const core = this.core;
    if (!core || !core.state.boxes[index]) return false;
    core.flushTyping();
    const done = core.focus(index);
    if (done) {
      this.card = null;
      this.panelOpen = true;
    }
    this.refresh();
    if (done) this.view.focusClip(index);
    if (done && (open || focus)) this.panel.focusPrompt();
    return done;
  }

  // Selects one of clip `index`'s other videos, the card under the clip.
  selectVideo(index, id) {
    const core = this.core;
    if (!core) return false;
    core.flushTyping();
    const done = core.pickVideo(index, id);
    if (done) {
      this.card = null;
      this.panelOpen = true;
    }
    this.refresh();
    return done;
  }

  // Selects the switch between the videos of clip `index`.
  selectSwitch(index) {
    const core = this.core, id = core?.state.boxes[index]?.id;
    if (!id) return;
    core.flushTyping();
    core.focus(index);
    this.selectCard(`switch:${id}`);
  }

  // Selects a card, a bridge ('bridge:<clip id>') or a switch ('switch:<clip id>') by its key; null selects nothing.
  selectCard(key) {
    this.core?.flushTyping();
    this.card = key;
    this.panelOpen = !!key;
    this.refresh();
  }

  // Lets go of the selection: the board shows the film and nothing else.
  closePanel({focus = true} = {}) {
    this.core?.flushTyping();
    this.panelOpen = false;
    this.card = null;
    this.refresh();
    if (focus) this.root.focus?.();
  }

  writeFirst() {
    const core = this.core;
    if (!core || core.readOnly.length) return;
    this.started = true;
    if (!core.state.boxes.length && core.addClip('continue') == null) {
      this.started = false;
      return this.refresh();
    }
    this.selectClip(core.state.boxes.length ? core.selected ?? 0 : 0, {open: true});
  }

  describe(index) {
    this.started = true;
    this.selectClip(index, {open: true});
  }

  addClip(kind) {
    const core = this.core;
    if (!core) return;
    core.flushTyping();
    const made = core.addClip(kind);
    this.started = true;
    if (made == null) return this.refresh();
    this.selectClip(made, {open: true});
  }

  async generate(index, {again = false, count = 1, video = null} = {}) {
    const core = this.core;
    if (!core || this.busy()) return null;
    core.flushTyping();
    if (!(video ? core.pickVideo(index, video) : core.focus(index))) return this.refresh();
    const box = core.box();
    this.card = null;
    this.started = true;
    const before = JSON.stringify(core.statusOf(box)?.video ?? null);
    const running = core.generate(index, {again, count, video});
    this.refresh();
    const outcome = await running;
    if (outcome?.queued > 0 && !video) this.awaiting = {box: box.id, video: before};
    if (this.host) this.refresh();
    return outcome;
  }

  // The bridge across the join into clip `index`: 'add' one and open it, 'open' it in the panel, or 'remove' it.
  bridge(index, what) {
    const core = this.core, id = core?.state.boxes[index]?.id;
    if (!id || core.readOnly.length) return;
    core.flushTyping();
    const key = `bridge:${id}`;
    if (what === 'remove') {
      core.removeBridgeOf(index);
      return this.refresh();
    }
    if (what === 'add') {
      if (!core.addBridge(index)) return this.refresh();
      this.started = true;
    } else core.focus(index);
    this.selectCard(key);
  }

  async generateBridge(index, {again = false} = {}) {
    const core = this.core;
    if (!core || this.busy()) return false;
    core.flushTyping();
    this.started = true;
    const running = core.generateBridge(index, {again});
    this.refresh();
    const queued = await running;
    if (this.host) this.refresh();
    return queued;
  }

  next() {
    const step = this.step;
    if (!step || step.disabled) return;
    if (step.kind === 'write_first') this.writeFirst();
    else if (step.kind === 'describe') this.describe(step.index);
    else if (step.kind === 'generate' || step.kind === 'update') this.generate(step.index);
    else if (step.kind === 'add') this.view.openAdd(this.nextButton);
    else if (step.kind === 'classic') this.openClassic(null, null);
  }

  // Queues every run the film still needs, in film order, as Classic's Render remaining does.
  async generateAll() {
    const core = this.core;
    if (!core || core.readOnly.length || core.isBusy()) return;
    core.flushTyping();
    await core.queue();
    if (this.host) this.refresh();
  }

  // Opens the Classic Studio on this film: on `page` when it names one, on clip `index` when that is given.
  openClassic(page, index) {
    const host = this.host, core = this.core;
    if (!host) return;
    core?.flushTyping();
    if (Number.isInteger(index)) core?.focus(index);
    host.switchInterface?.('classic', {page: page ?? undefined});
  }

  // Opens Classic on clip `index`'s picture generator, for its first or its last picture.
  openStill(index, end) {
    const host = this.host, box = this.core?.state.boxes[index];
    if (!host || !box) return;
    this.openClassic('box', index);
    host.editor?.openStillTarget?.(box.id, {kind: end});
  }

  // Adds a character, place or prop to the Cast, as Classic's Cast page does, and opens its card.
  async addEntity(kind) {
    const cast = this.host?.editor?.cast, core = this.core;
    if (!cast || !core || core.readOnly.length) return;
    core.flushTyping();
    const before = new Set((core.state.bible?.entities ?? []).map((entity) => entity.id));
    const done = await cast.addEntity(kind);
    if (!this.host) return;
    const made = done && (core.state.bible?.entities ?? []).find((entity) => !before.has(entity.id));
    this.started = true;
    if (made) this.selectCard(`entity:${made.id}`);
    else {
      this.panel.note = cast.note || 'That could not be added to the Cast.';
      this.refresh();
    }
  }

  async addPictures(files) {
    const core = this.core;
    if (!files.length || !core || core.readOnly.length) return;
    const uploads = [];
    try {
      for (const file of files) uploads.push(await core.host.uploadPicture(file));
    } catch (error) {
      this.showActivity({text: `The picture could not be added: ${error?.message ?? error}`, actionLabel: 'Dismiss', onAction: () => this.hideActivity()});
      return;
    }
    if (!this.host) return;
    const [slot] = core.addPictures(uploads);
    this.started = true;
    if (slot) this.selectCard(`picture:${slot}`);
    else this.refresh();
  }

  exportVideo() {
    const out = this.out;
    if (!out || out.disabled) return;
    if (out.kind === 'download') return this.download(out.file);
    if (out.kind === 'build') {
      this.wantDownload = true;
      Promise.resolve(this.host.buildVideo?.('master')).then((status) => {
        if (status?.ok === false) this.wantDownload = false;
        if (this.host) this.refresh();
      });
      this.exportButton.textContent = 'Exporting…';
      this.exportButton.disabled = true;
    }
  }

  download(file) {
    const link = el('a');
    link.href = this.host.viewUrl(file);
    link.download = file.filename ?? 'film.mp4';
    link.hidden = true;
    this.root.append(link);
    link.click();
    link.remove();
  }

  // Plays the film, or with `join` the few seconds around the join into that clip. A film that is not put together yet
  // is asked for first and plays when it arrives.
  playFilm(join = null) {
    const play = this.play;
    if (!play) return;
    if (play.file) return this.showFilm(play, join);
    if (!play.canBuild) return;
    this.wantPlay = true;
    this.wantJoin = join;
    Promise.resolve(this.host.buildVideo?.('draft')).then((status) => {
      if (status?.ok === false) this.wantPlay = false;
      if (this.host) this.refresh();
    });
    decorateIcon(this.playButton, 'play', 'Putting the film together…', {text: true});
    this.playButton.disabled = true;
  }

  // Why the join into clip `index` cannot play yet, or '' when it can.
  joinPlayBlock(index) {
    const play = filmPlay(this.core.status);
    const attached = !!this.host?.project || this.core.host.projectAttached === true;
    const can = play.file || (play.canBuild && !attached);
    if (can && this.core.joinRegion(index)) return '';
    return `Generate clip ${index} and clip ${index + 1} first. Then the join can play.`;
  }

  // Plays one take large, over and over: a clip's, a bridge's or one of a clip's other videos'.
  watch(url, note) {
    this.stopRegion?.();
    this.filmVideo.loop = true;
    this.filmVideo.src = url;
    this.filmNote.textContent = note;
    if (!this.filmPlayer.open) this.filmPlayer.showModal?.();
    this.filmVideo.play?.()?.catch?.(() => {});
  }

  showFilm(play, join = null) {
    const region = join == null ? null : this.core.joinRegion(join);
    this.stopRegion?.();
    this.filmVideo.loop = false;
    this.filmVideo.src = this.host.viewUrl(play.file);
    this.filmNote.textContent = region ? `The end of clip ${join} into clip ${join + 1}.` : play.title;
    if (!this.filmPlayer.open) this.filmPlayer.showModal?.();
    if (region) this.playRegion(region);
    else this.filmVideo.play?.()?.catch?.(() => {});
  }

  // Plays the film from `start` and pauses it at `end`; after that the player is the viewer's again.
  playRegion({start, end}) {
    const video = this.filmVideo;
    const begin = () => {
      video.removeEventListener('loadedmetadata', begin);
      video.currentTime = start;
      video.play?.()?.catch?.(() => {});
    };
    const onTime = () => {
      if (video.currentTime < end) return;
      video.pause?.();
      stop();
    };
    const stop = () => {
      video.removeEventListener('timeupdate', onTime);
      video.removeEventListener('loadedmetadata', begin);
      if (this.stopRegion === stop) this.stopRegion = null;
    };
    this.stopRegion = stop;
    video.addEventListener('timeupdate', onTime);
    video.addEventListener('loadedmetadata', begin);
  }

  key(event) {
    if (this.libraryManager?.isOpen) {
      event.stopPropagation();
      return;
    }
    if (this.newProjectDialog?.open || this.projectErrorDialog?.open || this.filmPlayer.open || this.settings.dialog.open) {
      event.stopPropagation();
      if (event.key === 'Escape' && this.newProjectDialog?.open) {
        event.preventDefault();
        this.newProjectDialog.close();
      }
      return;
    }
    const active = document.activeElement;
    const editable = [event.target, active].some((node) => EDITABLE.includes(node?.tagName) || node?.isContentEditable === true);
    const lower = String(event.key ?? '').toLowerCase();
    const attached = !!this.host?.project || this.core?.host.projectAttached === true;
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && lower === 'k' && !editable && !attached) {
      event.preventDefault();
      event.stopPropagation();
      this.openLibrary();
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      if (this.view.menu.isOpen) this.view.menu.close();
      else if (editable) {
        active?.blur?.();
        this.root.focus?.();
      } else if (this.panelOpen) this.closePanel();
      else this.close();
      return;
    }
    const action = historyShortcut(event);
    if (action) {
      event.preventDefault();
      event.stopPropagation();
      this.host?.[action]();
      return;
    }
    // Ctrl/Cmd+Z in a text field undoes typing there and never reaches ComfyUI's own undo.
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (lower === 'z' || lower === 'y')) {
      event.stopPropagation();
      return;
    }
    if (!event.ctrlKey && !event.metaKey && !event.altKey) event.stopPropagation();
  }
}

let shared = null;

export function canvas() {
  shared ??= new Canvas();
  return shared;
}

export function canvasIfBuilt() {
  return shared;
}
