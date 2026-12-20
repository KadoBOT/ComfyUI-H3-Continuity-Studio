// What Canvas shows for the one thing that is selected, and nothing until something is. On the board it is a small
// toolbar above the selected card and a composer below it: what is plugged in, the words, a row of chips for the few
// settings that matter, and Generate. Everything else waits behind More. On a phone the same parts are one full-screen
// sheet. For a clip: its takes, what happens in it, its length, what it remembers. For a bridge, a switch between a
// clip's videos, a character, a picture or a sound: its few fields. Every change goes through the film core, or
// through the Cast functions Classic's Cast page calls.
import * as model from './h3c_timeline_model.mjs?v=1d09bac72502';
import { JOIN_HELP, JOIN_WORDS, takeFile } from './h3c_canvas_board.mjs?v=04bac312f6e8';
import { scheduleWithout } from './h3c_cast_links.mjs?v=b16c22762122';
import { MAX_TAKES } from './h3c_take_rules.mjs?v=395cc85b2f3d';
import { MAX_MOMENTS } from './h3c_film_core.mjs?v=ad5da49d8fa2';
import { VideosPart, videoName } from './h3c_canvas_videos.mjs?v=7c03634d1b5f';
import { VoicePart } from './h3c_canvas_voice.mjs?v=c8ceac5f2f6e';
import { BridgePart } from './h3c_canvas_bridge.mjs?v=743972398aae';
import { SoundPart } from './h3c_canvas_sound.mjs?v=eb8bdbddf870';
import { decorateIcon, icon } from './h3c_icons.mjs?v=edbca2e6dbfe';
import { button, el } from './h3c_canvas_view.mjs?v=d91d32a3a456';

const ROLE_WORDS = {picture: 'Reference', video: 'Reference', first: 'First frame', last: 'Last frame', character: 'In this clip', place: 'Where it happens',
  sound: 'Sound'};
const MEMORY_WORDS = {off: 'nothing', scene: 'the scene', scene_tail: 'the end of the clip before', selected: 'moments I choose', cast: 'the Cast'};
// The sections of the sectioned prompt form, by what they are about, as the section menu heads them.
const SECTION_GROUPS = [['clip', 'The clip'], ['shots', 'Its shots'], ['sound', 'Its sound'], ['rest', 'In no section']];
const REF_ICONS = {character: 'face', place: 'image', prop: 'image', picture: 'image', video: 'video', sound: 'sound'};
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const px = (value) => `${Math.round(value)}px`;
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

// How wide the composer is on a board, where the stage has the room.
export const COMPOSER_WIDTH = 580;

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

    this.more = false;
    this.steps = {list: [], at: -1, all: []};

    // On a board the root lies over the stage and takes no clicks itself: its toolbar and composer are placed around
    // the selected card. On a phone it is a sheet that fills the screen, the toolbar its first row.
    this.root = el('div', 'h3cv-panel');
    this.root.setAttribute('aria-label', 'The selected card');
    this.back = button('Back', 'h3cv-btn h3cv-quiet h3cv-back', () => this.on.onBack?.());
    decorateIcon(this.back, 'left', 'Back', {text: true});
    this.back.title = 'Back to the film';
    this.title = el('h2');
    this.classic = button('Open in Classic', 'h3cv-link', () => this.openClassic(),
      'Open the Classic Studio on this card, where every setting is');
    this.idle = el('p', 'h3cv-panel-idle', 'Select a clip or a card to see and change it here.');
    this.clipBody = this.buildClip();
    this.cardBody = this.buildCard();
    this.bridge = new BridgePart({onGenerate: (index, options) => this.on.onGenerateBridge?.(index, options),
      onRemove: (index) => this.on.onBridge?.(index, 'remove'), onChanged: () => this.on.onChanged?.()});
    this.sound = new SoundPart({onClip: (index) => this.on.onClip?.(index)});
    this.switchBody = el('div', 'h3cv-panel-part');
    this.switchBody.append(this.videos.switchBox);

    this.watch = button('', 'h3cv-tool', () => this.watchBig());
    decorateIcon(this.watch, 'viewer', 'Watch big', {text: true});
    this.watch.title = 'Watch it large, with sound';
    this.tools = el('div', 'h3cv-tools');
    this.tools.setAttribute('role', 'toolbar');
    this.tools.setAttribute('aria-label', 'The selected card');
    this.tools.append(this.back, this.title, this.takesStrip, this.videos.add, this.duplicate, this.remove, this.removeVideo,
      this.bridge.remove, this.removeCard, this.watch);

    // The composer's first row: what is plugged into a clip, or what the card is; then the doors to more.
    this.lead = el('div', 'h3cv-lead');
    this.lead.append(this.refs, this.plugButton, this.cardKind);
    const head = el('div', 'h3cv-composer-head');
    head.append(this.lead, this.sectionsButton, this.classic);
    this.body = el('div', 'h3cv-composer-body');
    this.body.append(this.idle, this.clipBody, this.cardBody, this.bridge.root, this.switchBody, this.sound.root);
    this.composer = el('div', 'h3cv-composer');
    this.composer.append(head, this.body);
    this.root.append(this.tools, this.composer);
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
    this.more = false;
  }

  // target: {kind: 'clip', id} for the core's selected clip, {kind: 'card', key}, {kind: 'bridge', box: the id of the
  // clip the bridge leads into}, {kind: 'switch', box: the id of the clip whose videos it switches between}, or null.
  show(target) {
    const same = JSON.stringify(target) === JSON.stringify(this.target);
    this.target = target;
    if (!same) {
      this.note = '';
      this.more = false;
      this.leaveSections();
    }
  }

  openClassic() {
    const card = this.currentCard(), bridge = this.currentBridge() ?? this.currentSwitch();
    if (bridge) this.on.onOpenClassic?.('box', bridge.index);
    else if (card) this.on.onOpenClassic?.(card.kind === 'picture' ? 'pictures' : card.kind === 'track' ? 'timeline' : card.kind === 'sound' || card.kind === 'video' ? 'box' : 'cast', null);
    else this.on.onOpenClassic?.('box', this.core?.selected ?? null);
  }

  currentCard() {
    return this.target?.kind === 'card' ? this.board?.cards.find((card) => card.key === this.target.key) ?? null : null;
  }

  // The join whose bridge the panel shows.
  currentBridge() {
    return this.target?.kind === 'bridge' ? this.board?.joins.find((join) => join.bridge && join.id === this.target.box) ?? null : null;
  }

  // The clip whose switch between its videos the composer shows.
  currentSwitch() {
    return this.target?.kind === 'switch' ? this.board?.clips.find((clip) => clip.swap && clip.id === this.target.box) ?? null : null;
  }

  currentClip() {
    const box = this.core?.box();
    return this.target?.kind === 'clip' && box ? this.board?.clips.find((clip) => clip.id === box.id) ?? null : null;
  }

  // Building

  buildClip() {
    const body = el('div', 'h3cv-panel-part');

    // The take plays in the clip's card on the board; where there is no board it plays here.
    this.player = el('div', 'h3cv-player');
    this.video = el('video');
    this.video.controls = true;
    this.video.loop = true;
    this.video.playsInline = true;
    this.video.preload = 'metadata';
    this.video.hidden = true;
    this.playerNote = el('span');
    this.player.append(this.video, this.playerNote);
    this.playerHome = el('div', 'h3cv-player-home');
    this.playerHome.append(this.player);

    this.decideBox = el('div', 'h3cv-decide');
    this.decideBox.setAttribute('role', 'status');

    // The takes of the clip: one step back, one forward, and the whole list behind the count.
    this.takesStrip = el('span', 'h3cv-take-step');
    this.takesStrip.setAttribute('role', 'group');
    this.takesStrip.setAttribute('aria-label', 'Takes of this clip');
    this.takePrev = button('', 'h3cv-tool', () => this.stepTake(-1));
    decorateIcon(this.takePrev, 'left', 'The take before');
    this.takeNext = button('', 'h3cv-tool', () => this.stepTake(1));
    decorateIcon(this.takeNext, 'right', 'The take after');
    this.takeLabel = button('', 'h3cv-tool', () => this.openTakes(), 'Every take of this clip');
    this.takeLabel.setAttribute('aria-haspopup', 'menu');
    this.takesStrip.append(this.takePrev, this.takeLabel, this.takeNext);

    // What is plugged into the clip, as small pictures; the rest of what can be plugged in is behind the plus.
    this.refs = el('div', 'h3cv-refs');
    this.refs.setAttribute('role', 'group');
    this.refs.setAttribute('aria-label', 'Plugged into this clip');
    this.plugButton = button('', 'h3cv-ref h3cv-ref-add', () => this.openPlugMenu());
    decorateIcon(this.plugButton, 'plus', 'Plug in');
    this.plugButton.title = 'Plug a character, a place or a picture into this clip, so it keeps its look';
    this.plugButton.setAttribute('aria-haspopup', 'menu');
    this.cardKind = el('p', 'h3cv-help h3cv-lead-text');

    this.generate = button('Generate', 'h3cv-btn h3cv-primary h3cv-go', () => this.runGenerate());
    this.generateHelp = el('p', 'h3cv-help');
    this.takeCount = el('select', 'h3cv-take-count');
    this.takeCount.setAttribute('aria-label', 'How many takes to make');
    this.takeCount.title = 'Make several takes at once, each with its own seed, and keep the one you like.';
    for (let count = 1; count <= MAX_TAKES; count += 1) this.takeCount.append(option(String(count), count === 1 ? '1 take' : `${count} takes`));
    this.takeCount.addEventListener('change', () => this.refresh());

    this.prompt = el('textarea');
    this.prompt.placeholder = 'Describe what happens in this clip: who, where, what they do, how the camera moves.';
    this.prompt.spellcheck = true;
    this.prompt.setAttribute('aria-label', 'What happens');
    this.prompt.addEventListener('input', () => this.edit((core) => core.setPrompt(this.prompt.value), {redraw: false}));
    this.prompt.addEventListener('change', () => this.core?.flushTyping());
    this.prompt.addEventListener('blur', () => this.core?.flushTyping());
    this.sectionsButton = button('Sections', 'h3cv-link', () => this.toggleSections(),
      'Write subjects, shots and sound in separate fields, as Classic does');
    this.sectionsButton.setAttribute('aria-pressed', 'false');
    this.formSlot = el('div', 'h3cv-form-slot');
    this.formSlot.hidden = true;
    this.promptField = el('div', 'h3cv-words');
    this.promptField.append(this.prompt, this.formSlot);

    // The chips: the few settings a clip is made with. Everything else is behind More.
    this.length = el('input');
    this.length.type = 'number';
    this.length.step = '0.5';
    this.length.min = '0.5';
    this.length.inputMode = 'decimal';
    this.length.setAttribute('aria-label', 'Length (seconds)');
    this.length.addEventListener('change', () => {
      const seconds = Number(this.length.value);
      if (Number.isFinite(seconds) && seconds > 0) this.edit((core) => core.setFrames(Math.round(seconds * model.FPS)));
      else this.refresh();
    });
    const lengthChip = el('label', 'h3cv-chip h3cv-chip-length');
    lengthChip.append(this.length, el('span', '', 's'));
    this.memoryMode = el('select');
    this.memoryMode.setAttribute('aria-label', 'Remembering');
    this.memoryMode.addEventListener('change', () => this.edit((core) => core.setMemoryOf(core.selected, this.memoryMode.value)));
    const memoryChip = this.memoryChip = el('label', 'h3cv-chip');
    memoryChip.append(el('span', '', 'Remembers'), this.memoryMode);
    const takeChip = el('label', 'h3cv-chip');
    takeChip.append(this.takeCount);
    this.moreButton = button('More', 'h3cv-chip h3cv-more', () => {
      this.more = !this.more;
      this.refresh();
    }, 'The seed, how the clip starts, its first and last picture, and fixes');
    this.moreButton.append(icon('chevron'));
    this.moreButton.setAttribute('aria-expanded', 'false');
    const chips = el('div', 'h3cv-chips-row');
    chips.append(lengthChip, memoryChip, takeChip, this.moreButton, el('span', 'h3cv-grow'), this.generate);

    // Behind More.
    this.seed = el('input', 'h3cv-input');
    this.seed.inputMode = 'numeric';
    this.seed.placeholder = 'Chosen for you';
    this.seed.addEventListener('change', () => this.edit((core) => core.setSeed(this.seed.value.trim())));
    this.seedNote = el('p', 'h3cv-help h3cv-bad');
    this.lengthNote = el('p', 'h3cv-help');

    this.join = el('select');
    this.join.addEventListener('change', () => this.edit((core) => core.setJoinOf(core.selected, this.join.value)));
    this.joinNote = el('p', 'h3cv-help');
    this.joinField = field('How it starts', this.join);
    this.joinField.append(this.joinNote);
    const pair = el('div', 'h3cv-pair');
    pair.append(field('Seed', this.seed), this.joinField);

    this.plugs = el('ul', 'h3cv-plugs');
    this.plugNone = el('p', 'h3cv-help', 'Nothing is plugged into this clip. A character or a picture keeps a face, an outfit or a place the same.');
    const plugged = this.pluggedField = el('div', 'h3cv-field');
    plugged.append(el('span', 'h3cv-label', 'Plugged in'), this.plugNone, this.plugs);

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

    this.memoryNote = el('p', 'h3cv-help');
    this.memoryTail = button('Use the end of the clip before instead', 'h3cv-link',
      () => this.edit((core) => core.setMemoryOf(core.selected, 'scene_tail')));
    const memory = el('div', 'h3cv-field');
    memory.append(el('span', 'h3cv-label', 'What it remembers'), this.memoryNote, this.memoryTail);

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

    // The clip's tools, which sit in the toolbar above it.
    this.duplicate = button('', 'h3cv-tool', () => {
      const made = this.core?.duplicateClip(this.core.selected);
      if (made != null) this.on.onClip?.(made);
      this.on.onChanged?.();
    });
    decorateIcon(this.duplicate, 'duplicate', 'Duplicate', {text: true});
    this.duplicate.title = 'Make a copy of this clip right after it';
    this.remove = button('', 'h3cv-tool h3cv-danger', () => {
      this.core?.deleteClip(this.core.selected);
      this.on.onChanged?.();
    });
    decorateIcon(this.remove, 'trash', 'Delete', {text: true});
    this.remove.title = 'Delete this clip. Undo brings it back.';
    this.removeVideo = button('', 'h3cv-tool h3cv-danger', () => {
      const layer = this.core?.pickedLayer();
      if (layer) this.edit((core) => core.removeVideoOf(core.selected, layer.id));
    });
    decorateIcon(this.removeVideo, 'trash', 'Remove this video', {text: true});
    this.removeVideo.title = 'Take this video and its switch out of the clip';
    this.videos = new VideosPart({onChanged: () => this.on.onChanged?.(),
      onSwitch: (index) => this.on.onCard?.(`switch:${this.core?.state.boxes[index]?.id}`)});

    this.clipNote = el('p', 'h3cv-help h3cv-bad');
    this.clipNote.setAttribute('role', 'status');
    this.moreBox = el('div', 'h3cv-panel-part h3cv-more-box');
    this.moreBox.append(pair, this.seedNote, this.lengthNote, frames, memory, plugged, this.videos.root, this.fix);
    body.append(this.playerHome, this.decideBox, this.promptField, chips, this.generateHelp, this.clipNote, this.buildMoments(), this.moreBox);
    return body;
  }

  buildCard() {
    const body = el('div', 'h3cv-panel-part');
    this.cardPicture = el('div', 'h3cv-player h3cv-card-preview');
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

    // Every clip of the film as a number: lit when the card is plugged into it, and a press plugs it in or takes it out.
    this.cardClips = el('div', 'h3cv-clipchips');
    this.cardClips.setAttribute('role', 'group');
    this.cardClips.setAttribute('aria-label', 'The clips it is plugged into');
    const clips = el('div', 'h3cv-field');
    clips.append(el('span', 'h3cv-label', 'Plugged into clips'), this.cardClips);

    this.removeCard = button('', 'h3cv-tool h3cv-danger', () => {
      const card = this.currentCard();
      if (card && this.core?.removePicture(card.name)) this.on.onCard?.(null);
      this.on.onChanged?.();
    });
    decorateIcon(this.removeCard, 'trash', 'Remove picture', {text: true});
    this.removeNote = el('p', 'h3cv-help');
    this.cardNote = el('p', 'h3cv-help h3cv-bad');
    this.cardNote.setAttribute('role', 'status');
    this.cardMoreButton = button('Picture and voice', 'h3cv-chip h3cv-more', () => {
      this.more = !this.more;
      this.refresh();
    }, 'The picture that keeps the face the same, and how the character sounds');
    this.cardMoreButton.append(icon('chevron'));
    this.cardMoreBox = el('div', 'h3cv-panel-part h3cv-more-box');
    this.cardMoreBox.append(this.faceField, this.voice.root);
    const fields = el('div', 'h3cv-card-fields');
    fields.append(this.nameField, this.looksField);
    const top = el('div', 'h3cv-card-top');
    top.append(this.cardPicture, fields);
    const row = el('div', 'h3cv-chips-row');
    row.append(this.cardMoreButton);
    body.append(this.cardProblem, top, clips, this.removeNote, this.cardNote, row, this.cardMoreBox);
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
    const items = this.board.cards.filter((card) => card.kind !== 'track'
      && (!card.clips.includes(clip.id) || card.kind === 'picture' && !card.links.some((link) => link.box === clip.id && link.role === 'picture')))
      .map((card) => ({label: card.title, help: card.subtitle, action: () => this.plug(clip.index, card)}));
    this.on.onMenu?.(this.plugButton, {title: items.length ? 'Plug into this clip' : 'There is nothing to plug in yet. Add a character or a picture with the tools on the left.', items});
  }

  // What is plugged into the clip, as small pictures in the composer's first row, and the piece of each sound it
  // hears. A press on one offers to show its card or to unplug it.
  drawRefs(clip, links, locked) {
    const box = this.core.state.boxes[clip.index];
    const signature = JSON.stringify([clip.id, links.map(({card, role}) => [card.key, card.title, card.preview, role]), clip.sounds.map((sound) => [sound.key, sound.text]),
      locked, !!box.schedule]);
    if (this.refs.dataset.signature === signature) return;
    this.refs.dataset.signature = signature;
    this.refs.replaceChildren(...links.map(({card, role}) => {
      const what = `${card.title} · ${ROLE_WORDS[role] ?? role}`;
      const viaCast = (role === 'character' || role === 'place') && !box.schedule;
      const node = button('', `h3cv-ref${card.preview ? '' : ' h3cv-ref-named'}`, () => this.on.onMenu?.(node, {title: what, items: [
        {label: `Show ${card.title}`, help: 'Select its card on the board.', action: () => this.on.onCard?.(card.key)},
        {label: viaCast ? 'Change in Classic' : 'Unplug', disabled: locked, action: () => this.unplug(clip.index, card, role),
          help: viaCast ? 'This link comes from the clip’s words. Classic’s Cast page changes it.' : `Take ${card.title} out of clip ${clip.number}.`}]}), what);
      node.setAttribute('aria-label', what);
      node.setAttribute('aria-haspopup', 'menu');
      if (card.preview) {
        const image = el('img');
        image.alt = '';
        image.src = card.preview;
        node.append(image);
      } else node.append(icon(REF_ICONS[card.kind] ?? 'image'), el('span', '', card.title));
      return node;
    }), ...clip.sounds.map((sound) => {
      const node = button('', 'h3cv-ref h3cv-ref-named h3cv-ref-sound', () => this.on.onCard?.(sound.key), `${sound.title}: this clip hears ${sound.text} of it`);
      node.append(icon('sound'), el('span', '', sound.text));
      node.setAttribute('aria-label', `${sound.title}: this clip hears ${sound.text}`);
      return node;
    }));
  }

  // The takes that can be watched, and the one that is: a step to the take before or after it.
  stepTake(by) {
    const take = this.steps.list[this.steps.at + by];
    if (!take) return;
    this.viewing = take.inUse ? null : take.folder;
    this.decide = null;
    this.refresh();
  }

  openTakes() {
    const shown = this.steps.list[this.steps.at] ?? null;
    this.on.onMenu?.(this.takeLabel, {title: 'Takes of this clip', items: this.steps.all.map((take) => ({
      label: `Take ${take.number}${take.inUse ? ' · in use' : ''}`, checked: take === shown, disabled: !take.inUse && !take.video,
      help: take.inUse ? 'The take this clip uses.' : take.video ? 'Watch it, then use it or delete it.' : 'This take has no video.',
      action: () => {
        this.viewing = take.inUse ? null : take.folder;
        this.decide = null;
        this.refresh();
      }}))});
  }

  // What the selection plays, for the large player: {url, note}, or null when it has nothing made.
  watching() {
    const bridge = this.currentBridge(), clip = bridge ? null : this.currentClip();
    const url = bridge ? this.bridge.video.dataset.src : clip ? this.video.dataset.src : '';
    return url ? {url, note: this.title.textContent} : null;
  }

  watchBig() {
    const found = this.watching();
    if (found) this.on.onWatch?.(found.url, found.note);
  }

  // Puts the player of what is selected into `slot`, the board's place over the card's picture, or back into the
  // sheet when there is none. The other player goes home.
  mount(slot) {
    const bridge = this.target?.kind === 'bridge';
    const [player, home] = bridge ? [this.bridge.player, this.bridge.playerHome] : [this.player, this.playerHome];
    const [other, otherHome] = bridge ? [this.player, this.playerHome] : [this.bridge.player, this.bridge.playerHome];
    if (other.parentNode !== otherHome) otherHome.append(other);
    const place = slot ?? home;
    if (player.parentNode !== place) place.append(player);
  }

  // Places the toolbar above and the composer below `rect`, the selected card as the stage shows it, inside a stage
  // of `stage` size; `beside` puts the composer to the card's right instead, for a card too tall to have it below.
  // Both stay on the stage when the card is moved off it. With no rect they lie where the page's
  // style puts them, as a phone's sheet.
  place(rect, stage, {beside = false} = {}) {
    // A toolbar with no tool in it says only the card's name, which the card says itself; a phone's sheet keeps it for Back.
    this.tools.classList.toggle('h3cv-tools-bare', ![...this.tools.children].some((node) => node !== this.title && node !== this.back && !node.hidden));
    if (!rect) {
      for (const node of [this.tools, this.composer]) Object.assign(node.style, {left: '', top: '', width: '', maxHeight: ''});
      return;
    }
    const toolsH = this.tools.offsetHeight || 40, toolsW = this.tools.offsetWidth || 360;
    const width = Math.min(COMPOSER_WIDTH, stage.width - 16);
    const above = rect.top - toolsH - 8 >= 4;
    const toolsTop = clamp(above ? rect.top - toolsH - 8 : rect.bottom + 8, 4, Math.max(4, stage.height - toolsH - 170));
    const under = toolsTop + toolsH + 8;
    const top = beside ? clamp(rect.top, above ? 8 : under, Math.max(under, stage.height - 170))
      : clamp(above ? rect.bottom + 10 : under, under, Math.max(under, stage.height - 170));
    Object.assign(this.tools.style, {left: px(clamp(rect.left, 8, Math.max(8, stage.width - toolsW - 8))), top: px(toolsTop)});
    Object.assign(this.composer.style, {left: px(clamp(beside ? rect.right + 14 : rect.left, 8, Math.max(8, stage.width - width - 8))), top: px(top), width: px(width),
      maxHeight: px(Math.max(160, stage.height - top - 10))});
  }

  // How tall the composer is with all of it showing, for the board to make room.
  fullHeight() {
    return (this.composer.firstElementChild?.offsetHeight || 52) + (this.body.scrollHeight || 220) + 2;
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

  // Which section of the sectioned form is shown: one button that names it, with every section behind it in a menu,
  // grouped by what it is about and marked when it has text. The form calls this each time it draws.
  sectionPicker(sections, choose) {
    const shown = sections.find((section) => section.selected) ?? sections[0];
    const pick = button('', 'h3cv-btn h3cv-section-pick', () => this.on.onMenu?.(pick, {items: SECTION_GROUPS.flatMap(([group, heading]) => {
      const inGroup = sections.filter((section) => section.group === group);
      return inGroup.length ? [{heading}, ...inGroup.map((section) => ({label: section.title, checked: section === shown,
        tone: section.written ? 'written' : 'empty', note: section.written ? 'written' : 'empty',
        action: () => {
          choose(section.key);
          this.sectionPick?.focus?.();
        }}))] : [];
    })}), 'Choose the part of the prompt to write');
    pick.append(el('span', 'h3cv-section-word', 'Section'), el('span', '', shown?.title ?? ''), icon('chevron'));
    pick.setAttribute('aria-haspopup', 'menu');
    this.sectionPick = pick;
    const node = el('span', 'h3cv-section');
    node.append(pick, el('span', 'h3cv-section-count', `${sections.filter((section) => section.written).length} of ${sections.length} written`));
    return node;
  }

  // The sectioned prompt form is the editor's own; the panel borrows it and gives it back.
  toggleSections() {
    if (this.sections) return this.leaveSections(true);
    const editor = this.host?.editor, form = editor?.structureEl;
    if (!form || typeof editor.renderPanel !== 'function') return this.on.onOpenClassic?.('box', this.core?.selected ?? null);
    this.core?.flushTyping();
    this.sections = {form, parent: form.parentNode, next: form.nextSibling, raw: editor.rawPrompt};
    editor.rawPrompt = false;
    editor.sectionPicker = (sections, choose) => this.sectionPicker(sections, choose);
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
      editor.sectionPicker = null;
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

  // Draws what is selected, then tells the shell, which places it: what the composer holds may have grown.
  refresh(board = this.board, flags = this.flags ?? {}) {
    this.draw(board, flags);
    this.on.onDrawn?.();
  }

  draw(board, flags) {
    this.board = board;
    this.flags = flags;
    const core = this.core, bridge = this.currentBridge(), swap = bridge ? null : this.currentSwitch();
    const card = bridge || swap ? null : this.currentCard(), clip = card || bridge || swap ? null : this.currentClip();
    const track = card?.kind === 'track';
    this.idle.hidden = !!(card || clip || bridge || swap);
    this.clipBody.hidden = !clip;
    this.cardBody.hidden = !card || track;
    this.sound.root.hidden = !track;
    // Nothing plays on while it is out of sight.
    if (!track) this.sound.audio.pause?.();
    if (flags.open === false || !clip) this.video.pause?.();
    if (flags.open === false || !bridge) this.bridge.video.pause?.();
    this.bridge.root.hidden = !bridge;
    this.switchBody.hidden = !swap;
    this.classic.hidden = !(card || clip || bridge || swap);
    // The first row and the toolbar show what belongs to the kind of thing selected; a clip's are set as it is drawn.
    this.refs.hidden = this.plugButton.hidden = this.sectionsButton.hidden = this.takesStrip.hidden = !clip;
    this.videos.add.hidden = this.duplicate.hidden = this.remove.hidden = this.removeVideo.hidden = !clip;
    this.cardKind.hidden = !!clip;
    this.bridge.remove.hidden = !bridge;
    this.removeCard.hidden = true;
    this.watch.hidden = true;
    this.classic.title = 'Open the Classic Studio on this, where every setting is';
    if (!core || (!card && !clip && !bridge && !swap)) {
      this.title.textContent = 'Details';
      return;
    }
    if (bridge) {
      this.title.textContent = `Bridge into clip ${bridge.index + 1}`;
      this.cardKind.textContent = `A short shot that carries the picture from clip ${bridge.index} into clip ${bridge.index + 1}.`;
      this.bridge.draw(this.host, bridge, flags);
      this.watch.hidden = !this.watching();
    } else if (swap) {
      this.title.textContent = `The switch in clip ${swap.number}`;
      this.cardKind.textContent = 'When the picture changes from one video of this clip to the next, and how.';
      this.videos.draw(core, swap.index);
    } else if (clip) this.drawClip(clip, flags);
    else if (track) {
      this.title.textContent = card.title;
      const under = card.hears.length;
      this.cardKind.textContent = `${card.subtitle}${under ? ` · a piece under ${under === this.board.clips.length ? 'every clip' : `${under} ${under === 1 ? 'clip' : 'clips'}`}` : ''}`;
      this.sound.draw(card);
    } else this.drawCard(card);
  }

  drawClip(clip, {busy = false, open = true} = {}) {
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
    // Until something is selected, nothing is asked of the server and no video is fetched.
    if (open) this.loadTakes(box.id, signature);
    const takes = layer || !open ? [] : this.takeList(), inUse = takes.find((take) => take.inUse) ?? null;
    const viewing = this.viewing && takes.find((take) => take.folder === this.viewing) || null;
    const file = layer ? core.videoStatusOf(box, layer.id)?.video?.file ?? null : viewing?.video ?? takeFile(item);
    const url = open && file ? this.core.host.viewUrl(file) : '';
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

    // The takes: shown once there is more than one, as a step either way and the list behind the count.
    const strip = takes.length > 1 ? takes : [];
    const list = strip.filter((take) => take.inUse || take.video), current = viewing ?? inUse ?? null;
    this.steps = {list, at: list.indexOf(current), all: strip};
    this.takesStrip.hidden = !strip.length;
    this.takeLabel.textContent = strip.length ? `Take ${current?.number ?? '?'} of ${strip.length}` : '';
    this.takePrev.disabled = this.steps.at <= 0;
    this.takeNext.disabled = this.steps.at < 0 || this.steps.at >= list.length - 1;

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
    this.generate.className = `h3cv-btn h3cv-go${made === 'done' ? '' : ' h3cv-primary'}`;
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
    this.length.title = this.lengthNote.textContent = imported ? 'An imported clip keeps the length of its file.' : `Up to ${model.seconds(core.frameLimit(index))} seconds. The length snaps to what the model can make.`;
    fill(this.seed, video?.seed == null ? '' : String(video.seed));
    this.seed.disabled = locked;
    this.seed.setAttribute('aria-invalid', String(!!core.seedError));
    this.seedNote.textContent = core.seedError ?? '';
    this.seedNote.hidden = !core.seedError;

    // How it starts
    const join = clip.join;
    this.joinField.hidden = !!layer;
    this.pluggedField.hidden = this.framesField.hidden = this.fix.hidden = !!layer;
    // The tools above the clip: its own when the clip's main video is shown, the way out for one of its other videos.
    this.videos.add.hidden = this.duplicate.hidden = this.remove.hidden = !!layer;
    this.removeVideo.hidden = !layer;
    this.removeVideo.disabled = locked;
    this.watch.hidden = !url;
    this.moreBox.hidden = !this.more;
    this.moreButton.setAttribute('aria-expanded', String(this.more));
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
    this.refs.hidden = this.plugButton.hidden = !!layer;
    this.drawRefs(clip, links, locked);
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
    this.classic.title = entity ? 'Looks over time and more are in Classic' : card.kind === 'picture' ? 'Crop, replace or generate pictures in Classic'
      : card.kind === 'video' ? 'This video is wired to the node in ComfyUI' : 'Sound settings are in Classic';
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

    this.nameField.hidden = this.looksField.hidden = this.cardMoreButton.hidden = !entity;
    this.cardMoreBox.hidden = !entity || !this.more;
    this.cardMoreButton.setAttribute('aria-expanded', String(!!entity && this.more));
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
        const links = card.links.filter((link) => link.box === clip.id);
        const linked = links.find((link) => link.role === role) ?? links[0] ?? null;
        const roles = links.map((link) => ROLE_WORDS[link.role] ?? link.role).join(', ');
        const chip = button(String(clip.number), 'h3cv-clipchip', () => (linked ? this.unplug(clip.index, card, linked.role) : this.plug(clip.index, card)),
          linked ? `Plugged into clip ${clip.number} (${roles}). Press to unplug.` : `Plug ${card.title} into clip ${clip.number}`);
        chip.setAttribute('aria-pressed', String(!!linked));
        chip.setAttribute('aria-label', linked ? `Clip ${clip.number}: plugged in, ${roles}` : `Clip ${clip.number}: not plugged in`);
        chip.disabled = locked;
        return chip;
      }));
    }

    this.removeCard.hidden = card.kind !== 'picture' || !card.removable;
    this.removeCard.disabled = locked || card.links.length > 0;
    this.removeCard.title = card.links.length ? 'Unplug this picture from every clip before removing it.' : 'Remove this picture from the film';
    this.removeNote.hidden = this.removeCard.hidden || !card.links.length;
    this.removeNote.textContent = 'Unplug this picture from every clip before removing it.';
    this.cardNote.textContent = this.note;
    this.cardNote.hidden = !this.note;
  }

  focusPrompt() {
    if (this.sections) return;
    this.prompt.focus?.({preventScroll: false});
  }
}
