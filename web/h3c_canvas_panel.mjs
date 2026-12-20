// Canvas's side panel: everything about the selected card, as fields. For a clip: its player and takes, what
// happens in it, how long it is, how it starts, what is plugged in, what it remembers. For a character, picture or
// sound: its few fields and the clips it is plugged into. Every change goes through the film core, or through the
// Cast functions Classic's Cast page calls.
import * as model from './h3c_timeline_model.mjs?v=1d09bac72502';
import { JOIN_HELP, JOIN_WORDS, takeFile } from './h3c_canvas_board.mjs?v=aa3e38380e00';
import { scheduleWithout } from './h3c_cast_links.mjs?v=b16c22762122';
import { MAX_TAKES } from './h3c_take_rules.mjs?v=395cc85b2f3d';
import { MAX_MOMENTS } from './h3c_film_core.mjs?v=e5b41890dfbd';
import { VideosPart, videoName } from './h3c_canvas_videos.mjs?v=fcf20f97d97c';
import { VoicePart } from './h3c_canvas_voice.mjs?v=cfe3951ffb19';
import { BridgePart } from './h3c_canvas_bridge.mjs?v=b336a9ca590d';
import { decorateIcon } from './h3c_icons.mjs?v=edbca2e6dbfe';
import { button, el } from './h3c_canvas_view.mjs?v=e55b15cd358b';

const ROLE_WORDS = {picture: 'Reference', video: 'Reference', first: 'First frame', last: 'Last frame', character: 'In this clip', place: 'Where it happens',
  sound: 'Sound'};
const MEMORY_WORDS = {off: 'Nothing', scene: 'Same scene', scene_tail: 'End of the clip before', selected: 'Moments I choose', cast: 'Cast'};
const MEMORY_HELP = {
  off: 'This clip is made without looking back at earlier clips.',
  scene_tail: 'Looks only at the end of the clip before it in this scene. Use it when people have moved or changed pose since the scene began.',
  selected: 'Looks at up to three moments you pick from earlier clips, each with a few words about what to keep.',
  cast: 'Looks at the clips that show this clip’s characters, places and props, so each keeps its look.',
};
const WHY = {
  read_only: 'This film is read-only here.',
  no_video_output: 'Connect this node’s video output in the workflow, then generate.',
  busy: 'A take is being queued.',
  bad_seed: 'The seed is not a number the model accepts.',
  too_long: 'This imported clip is too long to generate again. Trim it in Classic.',
};

function megabytes(bytes) {
  const size = Number(bytes) || 0;
  if (size < 1024 ** 2) return `${Math.round(size / 1024)} KB`;
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`;
  return `${(size / 1024 ** 3).toFixed(1)} GB`;
}

function option(value, label) {
  const node = el('option', '', label);
  node.value = value;
  return node;
}

function field(label, control, {head = null} = {}) {
  const wrap = el('div', 'h3cv-field'), caption = el('label', '', label);
  control.setAttribute('aria-label', label);
  if (head) {
    const row = el('div', 'h3cv-field-head');
    row.append(caption, head);
    wrap.append(row, control);
  } else wrap.append(caption, control);
  return wrap;
}

function setOptions(select, options, value) {
  const signature = JSON.stringify(options);
  if (select.dataset.options !== signature) {
    select.dataset.options = signature;
    select.replaceChildren(...options.map(([key, label]) => option(key, label)));
  }
  if (document.activeElement !== select || select.value !== value) select.value = value;
}

// Sets a field's value unless the user is typing in it.
function fill(input, value) {
  if (document.activeElement === input) return;
  if (input.value !== value) input.value = value;
}

export class CanvasPanel {
  // on: onBack(), onOpenClassic(page, index), onGenerate(index, {again}), onClip(index), onCard(key),
  // onMenu(anchor, {title, items}), onChanged(), onGenerateBridge(index, {again}), onBridge(index, 'remove').
  constructor(on = {}) {
    this.on = on;
    this.host = null;
    this.target = null;
    this.board = null;
    this.takes = {box: null, signature: '', found: null, loading: false};
    this.viewing = null;
    this.decide = null;
    this.sections = null;
    this.note = '';

    this.root = el('aside', 'h3cv-panel');
    this.root.setAttribute('aria-label', 'Details of the selected card');
    this.back = button('Back', 'h3cv-btn h3cv-quiet h3cv-back', () => this.on.onBack?.());
    decorateIcon(this.back, 'left', 'Back to the film', {text: true});
    this.title = el('h2');
    this.classic = button('Open in Classic', 'h3cv-btn h3cv-quiet', () => this.openClassic(),
      'Open the Classic Studio on this card, where every setting is');
    const head = el('div', 'h3cv-panel-head');
    head.append(this.back, this.title, this.classic);
    this.idle = el('p', 'h3cv-panel-idle', 'Select a clip or a card to see and change it here.');
    this.clipBody = this.buildClip();
    this.cardBody = this.buildCard();
    this.bridge = new BridgePart({onGenerate: (index, options) => this.on.onGenerateBridge?.(index, options),
      onRemove: (index) => this.on.onBridge?.(index, 'remove'), onChanged: () => this.on.onChanged?.()});
    this.body = el('div', 'h3cv-panel-body');
    this.body.append(this.idle, this.clipBody, this.cardBody, this.bridge.root);
    this.root.append(head, this.body);
  }

  get core() { return this.host?.core ?? null; }
  get cast() { return this.host?.editor?.cast ?? null; }

  attach(host) {
    if (this.host === host) return;
    this.leaveSections();
    this.host = host;
    this.target = null;
    this.takes = {box: null, signature: '', found: null, loading: false};
    this.viewing = this.decide = null;
    this.note = '';
  }

  // target: {kind: 'clip'} for the core's selected clip, {kind: 'card', key}, {kind: 'bridge', box: the id of the
  // clip the bridge leads into}, or null.
  show(target) {
    const same = JSON.stringify(target) === JSON.stringify(this.target);
    this.target = target;
    if (!same) {
      this.note = '';
      this.leaveSections();
    }
  }

  openClassic() {
    const card = this.currentCard(), bridge = this.currentBridge();
    if (bridge) this.on.onOpenClassic?.('box', bridge.index);
    else if (card) this.on.onOpenClassic?.(card.kind === 'picture' ? 'pictures' : card.kind === 'sound' || card.kind === 'video' ? 'box' : 'cast', null);
    else this.on.onOpenClassic?.('box', this.core?.selected ?? null);
  }

  currentCard() {
    return this.target?.kind === 'card' ? this.board?.cards.find((card) => card.key === this.target.key) ?? null : null;
  }

  // The join whose bridge the panel shows.
  currentBridge() {
    return this.target?.kind === 'bridge' ? this.board?.joins.find((join) => join.bridge && join.id === this.target.box) ?? null : null;
  }

  currentClip() {
    const box = this.core?.box();
    return this.target?.kind === 'clip' && box ? this.board?.clips.find((clip) => clip.id === box.id) ?? null : null;
  }

  // Building

  buildClip() {
    const body = el('div', 'h3cv-panel-part');

    this.player = el('div', 'h3cv-player');
    this.video = el('video');
    this.video.controls = true;
    this.video.loop = true;
    this.video.playsInline = true;
    this.video.preload = 'metadata';
    this.video.hidden = true;
    this.playerNote = el('span');
    this.player.append(this.video, this.playerNote);

    this.decideBox = el('div', 'h3cv-decide');
    this.decideBox.setAttribute('role', 'status');
    this.takesStrip = el('div', 'h3cv-takes');
    this.takesStrip.setAttribute('role', 'group');
    this.takesStrip.setAttribute('aria-label', 'Takes of this clip');

    this.generate = button('Generate', 'h3cv-btn h3cv-primary', () => this.runGenerate());
    this.generateHelp = el('p', 'h3cv-help');
    this.takeCount = el('select', 'h3cv-take-count');
    this.takeCount.setAttribute('aria-label', 'How many takes to make');
    this.takeCount.title = 'Make several takes at once, each with its own seed, and keep the one you like.';
    for (let count = 1; count <= MAX_TAKES; count += 1) this.takeCount.append(option(String(count), count === 1 ? '1 take' : `${count} takes`));
    this.takeCount.addEventListener('change', () => this.refresh());
    const makeRow = el('div', 'h3cv-row h3cv-make');
    makeRow.append(this.generate, this.takeCount);
    const make = el('div', 'h3cv-field');
    make.append(makeRow, this.generateHelp);

    this.prompt = el('textarea');
    this.prompt.placeholder = 'Describe what happens in this clip: who, where, what they do, how the camera moves.';
    this.prompt.spellcheck = true;
    this.prompt.addEventListener('input', () => this.edit((core) => core.setPrompt(this.prompt.value), {redraw: false}));
    this.prompt.addEventListener('change', () => this.core?.flushTyping());
    this.prompt.addEventListener('blur', () => this.core?.flushTyping());
    this.sectionsButton = button('Sections', 'h3cv-link', () => this.toggleSections(),
      'Write subjects, shots and sound in separate fields, as Classic does');
    this.sectionsButton.setAttribute('aria-pressed', 'false');
    this.promptField = field('What happens', this.prompt, {head: this.sectionsButton});
    this.formSlot = el('div', 'h3cv-form-slot');
    this.formSlot.hidden = true;
    this.promptField.append(this.formSlot);

    this.length = el('input', 'h3cv-input');
    this.length.type = 'number';
    this.length.step = '0.5';
    this.length.min = '0.5';
    this.length.inputMode = 'decimal';
    this.length.addEventListener('change', () => {
      const seconds = Number(this.length.value);
      if (Number.isFinite(seconds) && seconds > 0) this.edit((core) => core.setFrames(Math.round(seconds * model.FPS)));
      else this.refresh();
    });
    this.seed = el('input', 'h3cv-input');
    this.seed.inputMode = 'numeric';
    this.seed.placeholder = 'Chosen for you';
    this.seed.addEventListener('change', () => this.edit((core) => core.setSeed(this.seed.value.trim())));
    this.seedNote = el('p', 'h3cv-help h3cv-bad');
    const pair = el('div', 'h3cv-pair');
    pair.append(field('Length (seconds)', this.length), field('Seed', this.seed));
    this.lengthNote = el('p', 'h3cv-help');

    this.join = el('select');
    this.join.addEventListener('change', () => this.edit((core) => core.setJoinOf(core.selected, this.join.value)));
    this.joinNote = el('p', 'h3cv-help');
    this.joinField = field('How it starts', this.join);
    this.joinField.append(this.joinNote);

    this.plugs = el('ul', 'h3cv-plugs');
    this.plugButton = button('Plug in…', 'h3cv-btn', () => this.openPlugMenu());
    this.plugButton.setAttribute('aria-haspopup', 'menu');
    this.plugNone = el('p', 'h3cv-help', 'Nothing is plugged into this clip. A character or a picture keeps a face, an outfit or a place the same.');
    const plugged = this.pluggedField = el('div', 'h3cv-field');
    plugged.append(el('span', 'h3cv-label', 'Plugged in'), this.plugNone, this.plugs, this.plugButton);

    this.first = el('select');
    this.first.addEventListener('change', () => this.edit((core) => core.setGuide(core.selected, 'first', this.first.value)));
    this.last = el('select');
    this.last.addEventListener('change', () => this.edit((core) => core.setGuide(core.selected, 'last', this.last.value)));
    this.firstNote = el('p', 'h3cv-help');
    this.lastNote = el('p', 'h3cv-help');
    const frames = this.framesField = el('div', 'h3cv-pair');
    const firstField = field('Starts on picture', this.first), lastField = field('Ends on picture', this.last);
    const still = (end) => button('Generate one in Classic', 'h3cv-link', () => this.on.onStill?.(this.core.selected, end),
      'Opens Classic on this clip’s picture generator. It makes a few candidates and you choose one.');
    this.firstMake = still('first');
    this.lastMake = still('last');
    firstField.append(this.firstNote, this.firstMake);
    lastField.append(this.lastNote, this.lastMake);
    frames.append(firstField, lastField);

    this.memoryMode = el('select');
    this.memoryMode.addEventListener('change', () => this.edit((core) => core.setMemoryOf(core.selected, this.memoryMode.value)));
    this.memoryNote = el('p', 'h3cv-help');
    this.memoryTail = button('Use the end of the clip before instead', 'h3cv-link',
      () => this.edit((core) => core.setMemoryOf(core.selected, 'scene_tail')));
    const memory = field('Remembering', this.memoryMode);
    memory.append(this.memoryNote, this.memoryTail, this.buildMoments());

    this.fixMemory = button('', '', () => this.edit((core) => core.setMemoryOf(core.selected, 'scene')));
    this.fixMemory.append(el('strong', '', 'A person, their clothes or the room changed'),
      el('span', '', 'Makes this clip remember the clips before it in the same scene. Generate it again after.'));
    this.fixAgain = button('', '', () => this.on.onGenerate?.(this.core?.selected, {again: true}));
    this.fixAgain.append(el('strong', '', 'It doesn’t do what I wrote'),
      el('span', '', 'Makes another take with a new seed. The take you have is kept.'));
    const fixBody = el('div', 'h3cv-fix-body');
    fixBody.append(this.fixMemory, this.fixAgain);
    this.fix = el('details', 'h3cv-fix');
    this.fix.append(el('summary', '', 'Something’s not right'), fixBody);

    this.duplicate = button('Duplicate', 'h3cv-btn', () => {
      const made = this.core?.duplicateClip(this.core.selected);
      if (made != null) this.on.onClip?.(made);
      this.on.onChanged?.();
    });
    this.remove = button('Delete', 'h3cv-btn h3cv-danger', () => {
      this.core?.deleteClip(this.core.selected);
      this.on.onChanged?.();
    });
    const foot = this.clipFoot = el('div', 'h3cv-panel-foot');
    foot.append(this.duplicate, this.remove);
    this.videos = new VideosPart({onChanged: () => this.on.onChanged?.()});

    this.clipNote = el('p', 'h3cv-help h3cv-bad');
    this.clipNote.setAttribute('role', 'status');
    body.append(this.player, this.decideBox, this.takesStrip, make, this.promptField, pair, this.lengthNote, this.seedNote,
      this.joinField, plugged, frames, memory, this.videos.root, this.fix, this.clipNote, foot);
    return body;
  }

  buildCard() {
    const body = el('div', 'h3cv-panel-part');
    this.cardPicture = el('div', 'h3cv-player');
    this.cardKind = el('p', 'h3cv-help');
    this.cardProblem = el('p', 'h3cv-help h3cv-bad');

    this.name = el('input', 'h3cv-input');
    this.name.addEventListener('change', () => this.applyEntity((entity) => ({...entity, name: this.name.value.trim() || entity.name})));
    this.nameField = field('Name', this.name);
    this.looks = el('textarea');
    this.looks.placeholder = 'Face, hair, build, what they wear. The same words go into every clip this card is plugged into.';
    this.looks.addEventListener('change', () => this.applyEntity((entity) => ({...entity, description: this.looks.value})));
    this.looksField = field('What it looks like', this.looks);
    this.face = el('select');
    this.face.addEventListener('change', () => this.applyEntity((entity) => {
      const rest = (entity.pictures ?? []).filter((name) => name !== this.face.value);
      return {...entity, pictures: this.face.value ? [this.face.value, ...rest] : rest.slice(1)};
    }));
    this.faceField = field('Picture', this.face);
    this.faceField.append(el('p', 'h3cv-help', 'A picture of the character keeps the face the same from clip to clip. Add one with the Picture tool.'));

    this.voice = new VoicePart({apply: (change) => this.applyEntity(change), cast: () => this.cast,
      note: (text) => { this.note = text; }, changed: () => this.on.onChanged?.()});

    this.cardClips = el('ul', 'h3cv-plugs');
    const clips = el('div', 'h3cv-field');
    clips.append(el('span', 'h3cv-label', 'Clips'), this.cardClips);

    this.removeCard = button('Remove picture', 'h3cv-btn h3cv-danger', () => {
      const card = this.currentCard();
      if (card && this.core?.removePicture(card.name)) this.on.onCard?.(null);
      this.on.onChanged?.();
    });
    this.removeNote = el('p', 'h3cv-help');
    this.cardMore = button('', 'h3cv-link', () => this.openClassic());
    this.cardNote = el('p', 'h3cv-help h3cv-bad');
    this.cardNote.setAttribute('role', 'status');
    const foot = el('div', 'h3cv-panel-foot');
    foot.append(this.removeCard);
    body.append(this.cardPicture, this.cardKind, this.cardProblem, this.nameField, this.looksField, this.faceField, this.voice.root, clips,
      this.cardNote, this.removeNote, foot, this.cardMore);
    return body;
  }

  // Changing the film

  // Runs `change(core)` on the selected clip and tells the shell. A refused change redraws the fields as the film has them.
  // The moments a clip remembers: an earlier clip to watch, the time to keep, a few words, and the list so far.
  buildMoments() {
    this.moments = el('div', 'h3cv-moments');
    this.momentSource = el('select');
    this.momentSource.addEventListener('change', () => {
      Object.assign(this.draft ?? {}, {source: this.momentSource.value, frame: 0});
      this.refresh();
    });
    this.momentVideo = el('video', 'h3cv-moment-video');
    Object.assign(this.momentVideo, {controls: true, muted: true, preload: 'metadata', playsInline: true});
    const follow = () => {
      const draft = this.draft;
      if (!draft || !this.momentVideo.dataset.src) return;
      draft.frame = Math.min(draft.last, Math.max(0, Math.round(this.momentVideo.currentTime * model.FPS)));
      fill(this.momentTime, (draft.frame / model.FPS).toFixed(2));
    };
    for (const event of ['timeupdate', 'seeked']) this.momentVideo.addEventListener(event, follow);
    this.momentVideoNote = el('p', 'h3cv-help');
    this.momentTime = el('input', 'h3cv-input');
    Object.assign(this.momentTime, {type: 'number', min: '0', step: String(1 / model.FPS)});
    this.momentTime.addEventListener('change', () => {
      const draft = this.draft, frame = Math.round(Number(this.momentTime.value) * model.FPS);
      if (!draft || !Number.isFinite(frame)) return;
      draft.frame = Math.min(draft.last, Math.max(0, frame));
      this.momentTime.value = (draft.frame / model.FPS).toFixed(2);
      if (this.momentVideo.dataset.src) this.momentVideo.currentTime = draft.frame / model.FPS;
    });
    this.momentText = el('input', 'h3cv-input');
    this.momentText.type = 'text';
    this.momentText.placeholder = 'For example: red brick house, blue door';
    this.momentText.addEventListener('input', () => {
      if (this.draft) this.draft.label = this.momentText.value;
      this.readyMoment();
    });
    this.momentText.addEventListener('keydown', (event) => { if (event.key === 'Enter') this.momentAdd.click(); });
    this.momentAdd = button('Remember', 'h3cv-btn', () => {
      const draft = this.draft;
      if (!draft) return;
      const moment = {box: draft.source, frame: draft.frame, label: draft.label};
      if (!this.edit((core) => core.addMoment(core.selected, moment), {redraw: false})) return;
      draft.label = '';
      this.momentText.value = '';
      this.on.onChanged?.();
    });
    const pair = el('div', 'h3cv-pair');
    pair.append(field('Earlier clip', this.momentSource), field('At (seconds)', this.momentTime));
    const keep = field('What to keep from it', this.momentText);
    this.momentCount = el('span', 'h3cv-label');
    this.momentList = el('ul', 'h3cv-plugs h3cv-moment-list');
    this.momentNone = el('p', 'h3cv-help', 'Nothing yet. Play the earlier clip, stop where it shows what to keep, say what it is and press Remember.');
    this.moments.append(pair, this.momentVideo, this.momentVideoNote, keep, this.momentAdd, this.momentCount, this.momentNone, this.momentList);
    return this.moments;
  }

  readyMoment() {
    const box = this.core?.box(), full = (box?.memories?.length ?? 0) >= MAX_MOMENTS;
    const locked = !!this.core?.readOnly.length;
    this.momentAdd.disabled = locked || full || !this.draft?.label.trim();
    this.momentAdd.title = full ? `Remove a moment to remember another (${MAX_MOMENTS} at most)`
      : this.draft?.label.trim() ? '' : 'Say what to keep first';
  }

  refreshMoments(box, index, locked) {
    const state = this.core.state, earlier = state.boxes.slice(0, index), memories = box.memories ?? [];
    const shown = box.memory === 'selected';
    this.moments.hidden = !shown;
    if (!shown) {
      this.draft = null;
      return;
    }
    const numberOf = (id) => state.boxes.findIndex((item) => item.id === id) + 1;
    const at = (frame) => `${(frame / model.FPS).toFixed(2)} s`;
    let seek = false;
    if (earlier.length && (this.draft?.clip !== box.id || !earlier.some((item) => item.id === this.draft.source))) {
      this.draft = {clip: box.id, source: earlier.at(-1).id, frame: 0, label: ''};
      this.momentText.value = '';
      seek = true;
    } else if (!earlier.length) this.draft = null;
    const draft = this.draft, source = draft && earlier.find((item) => item.id === draft.source);
    for (const node of [this.momentSource, this.momentTime, this.momentText]) node.disabled = locked || !draft;
    this.momentVideoNote.hidden = false;
    if (!draft) {
      this.momentVideo.hidden = true;
      this.momentVideoNote.textContent = 'The first clip has no earlier clip to remember.';
    } else {
      draft.last = Math.max(0, source.frames - 1);
      draft.frame = Math.min(draft.frame, draft.last);
      setOptions(this.momentSource, earlier.map((item, i) => [item.id, `Clip ${i + 1}`]), draft.source);
      const file = takeFile(this.core.statusOf(source)), url = file ? this.core.host.viewUrl(file) : '';
      if ((this.momentVideo.dataset.src ?? '') !== url) {
        this.momentVideo.dataset.src = url;
        if (url) this.momentVideo.src = url;
        else {
          this.momentVideo.removeAttribute('src');
          this.momentVideo.load?.();
        }
        seek = true;
      }
      if (seek && url) this.momentVideo.currentTime = draft.frame / model.FPS;
      this.momentVideo.hidden = !url;
      this.momentVideoNote.hidden = !!url;
      this.momentVideoNote.textContent = url ? '' : `Generate clip ${numberOf(draft.source)} to watch it here. Until then, type the time.`;
      this.momentTime.max = String(draft.last / model.FPS);
      fill(this.momentTime, (draft.frame / model.FPS).toFixed(2));
    }
    this.readyMoment();
    this.momentCount.textContent = `Remembered (${memories.length} of ${MAX_MOMENTS})`;
    this.momentNone.hidden = !!memories.length || !draft;
    const signature = JSON.stringify([box.id, memories, locked]);
    this.momentList.hidden = !memories.length;
    if (this.momentList.dataset.signature === signature) return;
    this.momentList.dataset.signature = signature;
    this.momentList.replaceChildren(...memories.map((memory, order) => {
      const row = el('li', 'h3cv-moment'), label = el('input', 'h3cv-input h3cv-moment-text');
      label.type = 'text';
      label.value = memory.label ?? '';
      label.disabled = locked;
      label.setAttribute('aria-label', `What moment ${order + 1} keeps`);
      label.addEventListener('change', () => this.edit((core) => core.setMomentLabel(core.selected, order, label.value)));
      const show = button('Show', 'h3cv-btn', () => {
        if (!this.draft) return;
        Object.assign(this.draft, {source: memory.box, frame: memory.frame});
        this.refresh();
        if (this.momentVideo.dataset.src) this.momentVideo.currentTime = memory.frame / model.FPS;
      });
      const out = button('Remove', 'h3cv-btn', () => this.edit((core) => core.removeMoment(core.selected, order)));
      out.disabled = locked;
      row.append(el('span', 'h3cv-plug-role', `Clip ${numberOf(memory.box) || '?'} · ${at(memory.frame)}`), label, show, out);
      return row;
    }));
  }

  edit(change, {redraw = true} = {}) {
    const core = this.core;
    if (!core || !core.box() || core.readOnly.length) return this.refresh();
    const done = change(core);
    if (redraw) this.on.onChanged?.();
    return done;
  }

  async applyEntity(change) {
    const card = this.currentCard(), cast = this.cast;
    const entity = card && this.core?.state.bible?.entities?.find((item) => item.id === card.name);
    if (!entity || !cast) return;
    const done = await cast.applyEntity(change(structuredClone(entity)));
    this.note = done ? '' : cast.note ?? 'The card could not be changed.';
    this.on.onChanged?.();
  }

  // Plugs `card` into clip `index`: a picture or sound by mention, a character, place or prop through Cast.
  async plug(index, card) {
    const core = this.core, box = core?.state.boxes[index];
    if (!box || core.readOnly.length) return false;
    let done;
    if (card.kind === 'picture' || card.kind === 'sound' || card.kind === 'video') done = core.plug(index, card.name);
    else {
      if (!core.focus(index)) return false;
      done = await this.cast?.addToClip(box.id, card.name);
      this.note = done ? '' : this.cast?.note ?? 'That card could not be plugged in.';
    }
    this.on.onChanged?.();
    return !!done;
  }

  // Takes one link out: {role, name} of a card on clip `index`. False when only Classic can, which it then opens.
  unplug(index, card, role) {
    const core = this.core, box = core?.state.boxes[index];
    if (!box || core.readOnly.length) return false;
    let done = false;
    if (role === 'first' || role === 'last') done = core.setGuide(index, role, '');
    else if (role === 'picture' || role === 'sound' || role === 'video') done = core.unplug(index, card.name);
    else if (box.schedule && this.cast && core.focus(index)) {
      this.cast.saveSchedule(box.id, role === 'place' ? {...box.schedule, place: null} : scheduleWithout(box.schedule, card.name));
      done = true;
    } else {
      this.on.onOpenClassic?.('cast', index);
      return false;
    }
    this.on.onChanged?.();
    return done;
  }

  openPlugMenu() {
    const clip = this.currentClip();
    if (!clip) return;
    const items = this.board.cards.filter((card) => !card.clips.includes(clip.id) || card.kind === 'picture' && !card.links.some((link) => link.box === clip.id && link.role === 'picture'))
      .map((card) => ({label: card.title, help: card.subtitle, action: () => this.plug(clip.index, card)}));
    this.on.onMenu?.(this.plugButton, {title: items.length ? 'Plug into this clip' : 'There is nothing to plug in yet. Add a character or a picture with the tools on the left.', items});
  }

  runGenerate() {
    const clip = this.currentClip();
    if (!clip) return;
    const layer = this.core.pickedLayer();
    const made = layer ? this.core.videosOf(clip.index).find((video) => video.id === layer.id)?.state : clip.state;
    this.on.onGenerate?.(clip.index, {again: made === 'done', count: Number(this.takeCount.value) || 1, video: layer?.id ?? null});
  }

  // Deleting a saved take: the server counts what would go, the panel asks, then the files are removed.
  async askDelete(take) {
    const found = await this.core.deleteTake(take.folder);
    const kept = Number(found?.protected_by_checkpoints) > 0;
    if (!found?.ok || !found.count) {
      this.note = !found?.ok ? found?.error ?? 'Takes unavailable.'
        : kept ? `Take ${take.number} is kept: a checkpoint or another clip still uses it.` : 'There is nothing to delete.';
      return this.refresh();
    }
    this.note = '';
    this.deleting = {folder: take.folder, number: take.number, text: `Delete take ${take.number} (${megabytes(found.bytes)})? This can’t be undone.`};
    this.refresh();
  }

  async deleteNow() {
    const asked = this.deleting;
    if (!asked) return;
    this.deleting = null;
    // The player lets go of the file before it is removed.
    this.viewing = null;
    this.refresh();
    const found = await this.core.deleteTake(asked.folder, {apply: true});
    this.note = found?.ok ? '' : found?.error ?? 'That take could not be deleted.';
    this.takes.signature = '';
    this.on.onChanged?.();
  }

  // The sectioned prompt form is the editor's own; the panel borrows it and gives it back.
  toggleSections() {
    if (this.sections) return this.leaveSections(true);
    const editor = this.host?.editor, form = editor?.structureEl;
    if (!form || typeof editor.renderPanel !== 'function') return this.on.onOpenClassic?.('box', this.core?.selected ?? null);
    this.core?.flushTyping();
    this.sections = {form, parent: form.parentNode, next: form.nextSibling, raw: editor.rawPrompt};
    editor.rawPrompt = false;
    editor.renderPanel();
    this.formSlot.append(form);
    this.refresh();
  }

  leaveSections(redraw = false) {
    const held = this.sections, editor = this.host?.editor;
    if (!held) return;
    this.sections = null;
    if (editor?.promptDraftsReady?.() === false) editor.promptForm?.discardDrafts?.('Unsaved fields were discarded.');
    if (held.parent) held.parent.insertBefore(held.form, held.next?.parentNode === held.parent ? held.next : null);
    else held.form.remove();
    if (editor) {
      editor.rawPrompt = held.raw;
      editor.renderPanel?.();
    }
    if (redraw) this.refresh();
  }

  // Takes

  loadTakes(id, signature) {
    if (this.takes.box === id && this.takes.signature === signature) return;
    const ask = {box: id, signature, found: this.takes.box === id ? this.takes.found : null, loading: true};
    this.takes = ask;
    if (this.takes.found == null) this.viewing = null;
    Promise.resolve(this.core?.host.takes?.('list', {box: id})).then((found) => {
      if (this.takes !== ask) return;
      ask.loading = false;
      if (found?.aborted) return;
      ask.found = found ?? {ok: false, error: 'Takes unavailable.'};
      this.refresh();
    }, () => {
      if (this.takes === ask) ask.loading = false;
    });
  }

  // Every take of the clip, oldest first, numbered from 1; the one in use is marked.
  takeList() {
    const part = this.takes.found?.ok ? this.takes.found.box : null;
    if (!part) return [];
    const saved = (part.takes ?? []).map((take) => ({...take, inUse: false}));
    const all = part.in_use ? [...saved, {...part.in_use, inUse: true, usable: true, folder: null, video: null}] : saved;
    return all.sort((a, b) => String(a.created ?? '').localeCompare(String(b.created ?? '')))
      .map((take, at) => ({...take, number: at + 1}));
  }

  // A take has just landed for the selected clip: ask whether to keep it.
  landed(boxId) {
    this.decide = {box: boxId};
    this.viewing = null;
  }

  async useTake(take) {
    const clip = this.currentClip();
    if (!clip || !take.folder) return;
    const found = await this.core.useTake(clip.index, take);
    this.note = found?.ok ? '' : found?.error ?? 'That take could not be used.';
    this.viewing = this.decide = null;
    this.takes.signature = '';
    this.on.onChanged?.();
  }

  // Drawing

  refresh(board = this.board, flags = this.flags ?? {}) {
    this.board = board;
    this.flags = flags;
    const core = this.core, card = this.currentCard(), bridge = this.currentBridge(), clip = card || bridge ? null : this.currentClip();
    this.idle.hidden = !!(card || clip || bridge);
    this.clipBody.hidden = !clip;
    this.cardBody.hidden = !card;
    this.bridge.root.hidden = !bridge;
    this.classic.hidden = !(card || clip || bridge);
    if (!core || (!card && !clip && !bridge)) {
      this.title.textContent = 'Details';
      return;
    }
    if (bridge) {
      this.title.textContent = `Bridge into clip ${bridge.index + 1}`;
      this.bridge.draw(this.host, bridge, flags);
    } else if (clip) this.drawClip(clip, flags);
    else this.drawCard(card);
  }

  drawClip(clip, {busy = false} = {}) {
    const core = this.core, state = core.state, index = clip.index, box = state.boxes[index];
    const locked = core.readOnly.length > 0, imported = model.isImported(state, index);
    // One of the clip's other videos, when that is the one picked: its own take, words, seed and memory.
    const layer = core.pickedLayer(), video = layer ?? box;
    const shown = layer ? core.videosOf(index).find((one) => one.id === layer.id) : null;
    this.title.textContent = layer ? `Clip ${clip.number} · ${videoName(shown).toLowerCase()}` : `Clip ${clip.number}`;
    const made = !layer ? clip.state : clip.state === 'generating' ? 'generating' : !String(layer.prompt ?? '').trim() ? 'empty' : shown.state;
    const what = layer ? videoName(shown).toLowerCase() : `clip ${clip.number}`;

    // Player and takes
    const item = core.statusOf(box) ?? null;
    const signature = JSON.stringify([item?.video ?? null, item?.status ?? null]);
    this.loadTakes(box.id, signature);
    const takes = layer ? [] : this.takeList(), inUse = takes.find((take) => take.inUse) ?? null;
    const viewing = this.viewing && takes.find((take) => take.folder === this.viewing) || null;
    const file = layer ? core.videoStatusOf(box, layer.id)?.video?.file ?? null : viewing?.video ?? takeFile(item);
    const url = file ? this.core.host.viewUrl(file) : '';
    if ((this.video.dataset.src ?? '') !== url) {
      this.video.dataset.src = url;
      if (url) this.video.src = url;
      else {
        this.video.removeAttribute('src');
        this.video.load?.();
      }
    }
    this.video.hidden = !url;
    this.playerNote.hidden = !!url;
    this.playerNote.textContent = made === 'generating' ? 'Generating this clip…'
      : made === 'empty' ? 'Write what happens, then generate it to see it here.' : `Generate ${layer ? 'this video' : 'this clip'} to see it here.`;

    const strip = takes.length > 1 ? takes : [];
    const stripSignature = JSON.stringify([strip.map((take) => [take.number, take.folder, take.inUse, take.usable]), this.viewing]);
    this.takesStrip.hidden = !strip.length;
    if (this.takesStrip.dataset.signature !== stripSignature) {
      this.takesStrip.dataset.signature = stripSignature;
      this.takesStrip.replaceChildren(...strip.map((take) => {
        const shown = viewing ? take.folder === viewing.folder : take.inUse;
        const node = button(`Take ${take.number}${take.inUse ? ' · in use' : ''}`, `h3cv-take${take.inUse ? ' h3cv-in-use' : ''}`, () => {
          this.viewing = take.inUse ? null : take.folder;
          this.decide = null;
          this.refresh();
        }, take.inUse ? 'The take this clip uses' : take.video ? 'Watch this take' : 'This take has no video');
        node.setAttribute('aria-pressed', String(shown));
        node.disabled = !take.inUse && !take.video;
        return node;
      }));
    }

    if (this.decide && this.decide.box !== box.id) this.decide = null;
    // The question does not wait for the takes list: without it the take is kept by what it is, not by number.
    if (this.deleting && this.deleting.folder !== viewing?.folder) this.deleting = null;
    const asking = layer ? '' : this.deleting ? 'delete' : viewing ? 'use' : this.decide?.box === box.id && item?.video ? 'keep' : '';
    const ready = inUse ? `take ${inUse.number}` : 'this take';
    this.decideBox.hidden = !asking;
    const decideSignature = JSON.stringify([asking, this.deleting?.text ?? null, viewing?.folder ?? null, inUse?.number ?? null, viewing?.usable ?? null, locked, busy]);
    if (this.decideBox.dataset.signature !== decideSignature) {
      this.decideBox.dataset.signature = decideSignature;
      const row = el('div', 'h3cv-row');
      if (asking === 'delete') {
        const go = button('Delete', 'h3cv-btn h3cv-danger', () => this.deleteNow());
        row.append(go, button('Cancel', 'h3cv-btn', () => {
          this.deleting = null;
          this.refresh();
        }));
        this.decideBox.replaceChildren(el('strong', '', this.deleting.text), row);
      } else if (asking === 'use') {
        const use = button(`Use take ${viewing.number}`, 'h3cv-btn h3cv-primary', () => this.useTake(viewing));
        use.disabled = locked || !viewing.usable;
        row.append(use, button(`Back to take ${inUse?.number ?? ''}`.trim(), 'h3cv-btn', () => {
          this.viewing = null;
          this.refresh();
        }));
        const remove = button(`Delete take ${viewing.number}`, 'h3cv-btn', () => this.askDelete(viewing), 'Delete this take’s files. The take in use is not touched.');
        remove.disabled = locked;
        row.append(remove);
        this.decideBox.replaceChildren(el('strong', '', `Watching take ${viewing.number}`),
          el('span', '', viewing.usable ? 'The clip uses another take. You can put this one in its place.'
            : `This take can’t be used: ${viewing.why ?? 'the film has changed since it was made'}.`), row);
      } else if (asking === 'keep') {
        const again = button('Try again', 'h3cv-btn', () => {
          this.decide = null;
          this.on.onGenerate?.(index, {again: true});
        }, 'Make another take with a new seed. This one is kept in the takes list.');
        again.disabled = locked || busy;
        row.append(button(`Keep ${ready}`, 'h3cv-btn h3cv-primary', () => {
          this.decide = null;
          this.refresh();
        }), again);
        this.decideBox.replaceChildren(el('strong', '', inUse ? `Take ${inUse.number} is ready` : 'The take is ready'),
          el('span', '', 'Watch it above. Keep it, or try again for a different result.'), row);
      } else this.decideBox.replaceChildren();
    }

    // Generate
    const check = core.generateCheck();
    if (this.countFor !== box.id) {
      this.countFor = box.id;
      this.takeCount.value = '1';
    }
    const count = Number(this.takeCount.value) || 1;
    const label = made === 'generating' ? 'Generating…' : made === 'done' ? 'Try again'
      : made === 'outdated' ? `Update ${what}` : `Generate ${what}`;
    this.generate.textContent = count > 1 && made !== 'generating' ? `${label}, ${count} takes` : label;
    this.takeCount.disabled = locked || busy || made === 'generating' || made === 'empty';
    this.generate.className = `h3cv-btn${made === 'done' ? '' : ' h3cv-primary'}`;
    this.generate.disabled = locked || busy || made === 'generating' || made === 'empty' || !check?.ok && check?.why !== 'busy';
    this.generate.title = made === 'done' ? 'Make another take with a new seed. The take in use is kept.' : '';
    const why = made === 'empty' ? 'Write what happens first.'
      : check && !check.ok ? (check.why === 'problems' ? check.problems.join(' ') : WHY[check.why] ?? '') : '';
    this.generateHelp.textContent = why || (made === 'outdated' ? !layer && clip.reason || 'The film changed since this take was made.' : '');
    this.generateHelp.className = `h3cv-help${check && !check.ok && made !== 'empty' && check.why !== 'busy' ? ' h3cv-bad' : ''}`;
    this.generateHelp.hidden = !this.generateHelp.textContent;

    // What happens
    const sections = !!this.sections;
    this.prompt.hidden = sections;
    this.formSlot.hidden = !sections;
    this.sectionsButton.textContent = sections ? 'One box' : 'Sections';
    this.sectionsButton.setAttribute('aria-pressed', String(sections));
    fill(this.prompt, String(core.video()?.prompt ?? ''));
    this.prompt.disabled = locked;

    // Length and seed
    fill(this.length, model.seconds(model.visibleFrames(state, index)));
    this.length.max = model.seconds(core.frameLimit(index));
    this.length.disabled = locked || imported;
    this.lengthNote.textContent = imported ? 'An imported clip keeps the length of its file.' : `Up to ${model.seconds(core.frameLimit(index))} seconds. The length snaps to what the model can make.`;
    fill(this.seed, video?.seed == null ? '' : String(video.seed));
    this.seed.disabled = locked;
    this.seed.setAttribute('aria-invalid', String(!!core.seedError));
    this.seedNote.textContent = core.seedError ?? '';
    this.seedNote.hidden = !core.seedError;

    // How it starts
    const join = clip.join;
    this.joinField.hidden = !!layer;
    this.pluggedField.hidden = this.framesField.hidden = this.fix.hidden = this.clipFoot.hidden = !!layer;
    if (!join) {
      this.join.hidden = true;
      this.joinNote.textContent = 'The film starts with this clip.';
    } else if (!join.editable) {
      this.join.hidden = true;
      this.joinNote.textContent = `${join.label}. ${join.help}`;
    } else {
      this.join.hidden = false;
      setOptions(this.join, join.choices.map((kind) => [kind, JOIN_WORDS[kind]]), join.kind);
      this.join.disabled = locked;
      this.joinNote.textContent = `${JOIN_HELP[join.kind]}${join.bridge ? ` A bridge leads into this clip: ${join.bridge.text}` : ''}`;
    }

    // Plugged in
    const links = this.board.cards.flatMap((card) => card.links.filter((link) => link.box === box.id).map((link) => ({card, role: link.role})));
    const plugSignature = JSON.stringify([box.id, links.map(({card, role}) => [card.key, card.title, role]), locked, !!box.schedule]);
    this.plugNone.hidden = links.length > 0;
    this.plugs.hidden = !links.length;
    this.plugButton.disabled = locked;
    if (this.plugs.dataset.signature !== plugSignature) {
      this.plugs.dataset.signature = plugSignature;
      this.plugs.replaceChildren(...links.map(({card, role}) => {
        const row = el('li');
        const open = button(card.title, 'h3cv-link', () => this.on.onCard?.(card.key), `Show ${card.title}`);
        const name = el('span');
        name.append(open);
        const viaCast = (role === 'character' || role === 'place') && !box.schedule;
        const out = button(viaCast ? 'Change in Classic' : 'Unplug', 'h3cv-btn', () => this.unplug(index, card, role),
          viaCast ? 'This link comes from the clip’s words. Classic’s Cast page changes it.' : `Unplug ${card.title} from clip ${clip.number}`);
        out.disabled = locked;
        row.append(name, el('span', 'h3cv-plug-role', ROLE_WORDS[role] ?? role), out);
        return row;
      }));
    }

    // First and last picture
    const pictures = this.board.cards.filter((card) => card.kind === 'picture').map((card) => [card.name, card.title]);
    const known = (name) => (name && !pictures.some(([key]) => key === name) ? [[name, `@${name}`]] : []);
    const fresh = model.isFresh(state, index), lastOff = model.isLastFrameDisabled(state, index);
    setOptions(this.first, [['', 'None'], ...pictures, ...known(box.first)], box.first ?? '');
    setOptions(this.last, [['', 'None'], ...pictures, ...known(box.last)], box.last ?? '');
    this.first.disabled = locked || !fresh;
    this.last.disabled = locked || lastOff;
    this.firstMake.hidden = this.first.disabled;
    this.lastMake.hidden = this.last.disabled;
    this.firstNote.textContent = fresh ? '' : 'It carries on from the clip before, so it starts where that one ends.';
    this.lastNote.textContent = lastOff ? 'The next clip carries on from this one, so its ending is not fixed.' : '';
    this.firstNote.hidden = fresh;
    this.lastNote.hidden = !lastOff;

    // Remembering
    const memory = video.memory && video.memory !== 'off' ? video.memory : 'off';
    setOptions(this.memoryMode, this.core.memoryModes(index).map((mode) => [mode, MEMORY_WORDS[mode]]), memory);
    this.memoryMode.disabled = locked;
    const sources = this.board.memory.filter((wire) => wire.to === box.id).length;
    this.memoryNote.textContent = memory === 'scene'
      ? (layer ? 'Remembers the clips before it in this scene, so people and places stay the same.' : sources ? `Looks back at ${sources} earlier ${sources === 1 ? 'clip' : 'clips'} in this scene, so people and places stay the same.`
        : 'Remembers the clips before it in this scene. There are none yet.')
      : MEMORY_HELP[memory];
    this.memoryTail.hidden = locked || memory !== 'scene' || !model.sceneHasPriorContinuation(state, index);
    this.refreshMoments(video, index, locked);
    this.videos.draw(core, index);

    // Remedies
    this.fixMemory.disabled = locked || memory !== 'off';
    this.fixAgain.disabled = locked || busy || made === 'empty' || made === 'generating';
    this.duplicate.disabled = this.remove.disabled = locked;
    this.clipNote.textContent = this.note;
    this.clipNote.hidden = !this.note;
  }

  drawCard(card) {
    const core = this.core, locked = core.readOnly.length > 0;
    const entity = card.kind === 'picture' || card.kind === 'sound' || card.kind === 'video' ? null
      : core.state.bible?.entities?.find((item) => item.id === card.name) ?? null;
    this.title.textContent = card.title;
    this.cardKind.textContent = entity ? card.subtitle : `${card.subtitle} · written @${card.name} in a clip’s words`;
    this.cardProblem.textContent = card.problem;
    this.cardProblem.hidden = !card.problem;
    const pictureSignature = card.preview ?? '';
    this.cardPicture.hidden = !card.preview;
    if (this.cardPicture.dataset.signature !== pictureSignature) {
      this.cardPicture.dataset.signature = pictureSignature;
      const image = el('img');
      image.alt = '';
      if (card.preview) image.src = card.preview;
      this.cardPicture.replaceChildren(...(card.preview ? [image] : []));
    }

    this.nameField.hidden = this.looksField.hidden = this.faceField.hidden = !entity;
    if (entity) {
      fill(this.name, entity.name ?? '');
      fill(this.looks, entity.description ?? '');
      const pictures = this.board.cards.filter((item) => item.kind === 'picture').map((item) => [item.name, item.title]);
      const current = entity.pictures?.[0] ?? '';
      const owned = (core.host.connected?.()?.images ?? []).filter((ref) => !ref.refmod && !pictures.some(([name]) => name === ref.name))
        .map((ref) => [ref.name, ref.title || `@${ref.name}`]);
      setOptions(this.face, [['', 'No picture'], ...pictures, ...owned], current);
      this.name.disabled = this.looks.disabled = this.face.disabled = locked || !!this.cast?.busy;
    }

    this.voice.draw(core, entity, {locked});

    const role = card.kind === 'sound' ? 'sound' : card.kind === 'video' ? 'video' : card.kind === 'picture' ? 'picture' : card.kind === 'place' ? 'place' : 'character';
    const signature = JSON.stringify([card.key, card.links, this.board.clips.map((clip) => clip.id), locked]);
    if (this.cardClips.dataset.signature !== signature) {
      this.cardClips.dataset.signature = signature;
      this.cardClips.replaceChildren(...this.board.clips.map((clip) => {
        const row = el('li'), links = card.links.filter((link) => link.box === clip.id);
        const open = button(`Clip ${clip.number}`, 'h3cv-link', () => this.on.onClip?.(clip.index), `Show clip ${clip.number}`);
        const name = el('span');
        name.append(open);
        const linked = links.find((link) => link.role === role) ?? links[0] ?? null;
        const act = linked
          ? button('Unplug', 'h3cv-btn', () => this.unplug(clip.index, card, linked.role), `Unplug ${card.title} from clip ${clip.number}`)
          : button('Plug in', 'h3cv-btn', () => this.plug(clip.index, card), `Plug ${card.title} into clip ${clip.number}`);
        act.disabled = locked;
        row.append(name, el('span', 'h3cv-plug-role', links.map((link) => ROLE_WORDS[link.role] ?? link.role).join(', ')), act);
        return row;
      }));
    }

    this.removeCard.hidden = card.kind !== 'picture' || !card.removable;
    this.removeCard.disabled = locked || card.links.length > 0;
    this.removeNote.hidden = this.removeCard.hidden || !card.links.length;
    this.removeNote.textContent = 'Unplug this picture from every clip before removing it.';
    this.cardMore.textContent = entity ? 'Looks over time and more in Classic' : card.kind === 'picture' ? 'Crop, replace or generate pictures in Classic' : card.kind === 'video' ? 'This video is wired to the node in ComfyUI' : 'Sound settings in Classic';
    this.cardNote.textContent = this.note;
    this.cardNote.hidden = !this.note;
  }

  focusPrompt() {
    if (this.sections) return;
    this.prompt.focus?.({preventScroll: false});
  }
}
