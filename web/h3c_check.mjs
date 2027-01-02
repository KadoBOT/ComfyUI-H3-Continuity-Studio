// The Box page's continuity check: Check, what the last check of the box's render found, Retake, and 1-Click Join Repair.
// Plain DOM without ComfyUI imports; the editor's host starts a check through the linked Story.
import {replaceChanged, setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {JoinRepairAssistant} from './h3c_join_repair.mjs?v=ed39663bbe04';

const STYLE_ID = 'h3ck-style';
const CSS = `
.h3ck-root { display: flex; flex-direction: column; gap: 3px; padding: 6px 8px; min-width: 0;
  background: rgba(0,0,0,.12); border: 1px solid #465066; border-radius: 4px; }
.h3ck-root[hidden], .h3ck-root [hidden] { display: none; }
.h3ck-head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.h3ck-head .h3ct-button { white-space: nowrap; flex-shrink: 0; }
.h3ck-title { margin-right: auto; font-weight: 600; }
.h3ck-state { color: #c7cdd8; }
.h3ck-group { display: flex; flex-direction: column; gap: 1px; }
.h3ck-heading { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: #aab1bd; }
.h3ck-problem { padding-left: 10px; overflow-wrap: anywhere; }
.h3ck-line { overflow-wrap: anywhere; }
.h3ck-resolved { color: #8fd19e; }
.h3ck-info { color: #aab1bd; }
.h3ck-note { color: #ff8a80; overflow-wrap: anywhere; }
.h3ck-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3ck-retake { align-self: flex-start; }
.h3ck-fix-join[aria-expanded="true"] { background: #263c5e; border-color: #6ea5ff; color: #f3f8ff; }
.h3sw-body > .h3ck-root { padding: 0; background: transparent; border: 0; }
.h3sw-body > .h3ck-root .h3ck-title { display: none; }
`;
const IDLE = "Check this render against the Cast and scene with Studio's AI vision backend, and measure its drift";
const STALE = "Wait for the Timeline's status to catch up with the last edit.";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, className, onClick) {
  const node = el('button', `h3ct-button ${className}`, label);
  node.type = 'button';
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(event);
  });
  return node;
}

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = el('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

// "<what> (shot N)", the shot inside a closing stop; just "<what>" for shot 0, a problem not in one shot.
const problemText = ({what, shot}) => (shot > 0 ? what.replace(/[.!?]?$/, (end) => ` (shot ${shot})${end}`) : what);

const TAIL_GROUPS = {place: 1, join: 2, fx: 3};

const punctuate = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);

function stagePrefix(category, stageLabel) {
  if (category === 'audio') return `Audio seam (${stageLabel})`;
  if (category === 'chroma') return `Color seam (${stageLabel})`;
  return `Continuity (${stageLabel})`;
}

function extractContinuity(continuity) {
  if (!continuity || typeof continuity !== 'object') {
    return {activeWarnings: [], activeLines: [], resolvedWarnings: [], resolvedLines: [], infoLines: []};
  }
  const rawObj = continuity.raw && typeof continuity.raw === 'object' ? continuity.raw : null;
  const exportObj = continuity.export && typeof continuity.export === 'object' ? continuity.export : null;
  if (!rawObj && !exportObj) {
    const activeWarnings = (continuity.warnings ?? [])
      .filter((w) => typeof w === 'string' && w.trim())
      .map((w) => w.trim());
    return {
      activeWarnings,
      activeLines: activeWarnings.map((w) => `Continuity: ${punctuate(w)}`),
      resolvedWarnings: [],
      resolvedLines: [],
      infoLines: [],
    };
  }

  const activeWarnings = [];
  const activeLines = [];
  const seenMsg = new Set();
  const pushActive = (msg, line) => {
    const clean = String(msg ?? '').trim();
    if (!clean || seenMsg.has(clean)) return;
    seenMsg.add(clean);
    activeWarnings.push(clean);
    activeLines.push(line);
  };

  const resolvedWarnings = (exportObj?.resolved_raw_warnings ?? [])
    .filter((w) => typeof w === 'string' && w.trim())
    .map((w) => w.trim());
  const resolvedSet = new Set(resolvedWarnings);
  const resolvedLines = resolvedWarnings.map((w) => `Resolved in stitched export: ${punctuate(w)}`);

  const exportIssues = Array.isArray(exportObj?.issues) ? exportObj.issues : [];
  const exportKinds = new Set(exportIssues.map((item) => item?.kind).filter(Boolean));
  const exportActiveBefore = activeWarnings.length;

  if (exportIssues.length) {
    for (const item of exportIssues) {
      const msg = String(item?.message ?? '').trim();
      if (!msg) continue;
      pushActive(msg, `${stagePrefix(item?.category, 'stitched export')}: ${punctuate(msg)}`);
    }
  } else if (Array.isArray(exportObj?.warnings)) {
    for (const w of exportObj.warnings) {
      if (typeof w !== 'string' || !w.trim()) continue;
      pushActive(w, `Continuity (stitched export): ${punctuate(w.trim())}`);
    }
  }
  const hasExportWarnings = activeWarnings.length > exportActiveBefore;

  const rawIssues = Array.isArray(rawObj?.issues) ? rawObj.issues : [];
  if (rawIssues.length) {
    for (const item of rawIssues) {
      const msg = String(item?.message ?? '').trim();
      if (!msg || resolvedSet.has(msg)) continue;
      if (item?.kind && exportKinds.has(item.kind)) continue;
      pushActive(msg, `${stagePrefix(item?.category, 'raw clips')}: ${punctuate(msg)}`);
    }
  } else if (Array.isArray(rawObj?.warnings)) {
    for (const w of rawObj.warnings) {
      if (typeof w !== 'string' || !w.trim()) continue;
      const clean = w.trim();
      if (resolvedSet.has(clean)) continue;
      pushActive(clean, `Continuity (raw clips): ${punctuate(clean)}`);
    }
  }

  const infoLines = [];
  if (exportObj?.status === 'unavailable' && exportObj.reason) {
    infoLines.push(`Stitched export check unavailable: ${punctuate(String(exportObj.reason).trim())}`);
  } else if ((exportObj?.status === 'ok' || exportObj?.status === 'partial') && !hasExportWarnings && !resolvedLines.length) {
    infoLines.push('Stitched export verified: seams clean.');
  }

  return {activeWarnings, activeLines, resolvedWarnings, resolvedLines, infoLines};
}

export function hasCheckIssue(check) {
  if (!check || check.stale) return false;
  const {activeWarnings} = extractContinuity(check.continuity);
  return !!(check.error || check.problems?.length || check.drift?.flagged
    || check.holds?.length || activeWarnings.length);
}

// The problems of `check` under headings: the entities of `schedule` ({entities, place}, the box's) by name in its
// order, any other id (by name while `bible` has it), then Place, Join and Screen FX.
export function checkGroups(check, bible, schedule) {
  const problems = check?.problems ?? [];
  const names = new Map((bible?.entities ?? []).map((entity) => [entity.id, entity.name]));
  const others = problems.map((problem) => problem.about).filter((about) => !(about in TAIL_GROUPS));
  const order = [...new Set([...(schedule?.entities ?? []), ...others, 'place', 'join', 'fx'])];
  order.sort((a, b) => {
    const left = TAIL_GROUPS[a] ?? 0, right = TAIL_GROUPS[b] ?? 0;
    if (left || right) return left - right;
    return 0;
  });
  const heading = (about) => (about === 'place' ? 'Place' : about === 'join' ? 'Join' : about === 'fx' ? 'Screen FX'
    : names.get(about) ?? about);
  return order.map((about) => ({heading: heading(about),
    items: problems.filter((problem) => problem.about === about).map(problemText)})).filter((group) => group.items.length);
}

// The check's state line and the lines under it: "No problems found." or the error, the drift against the scene's
// first box, numbered by `numberOf(id)`, any still holds, and quantitative seam continuity warnings.
// `retake` is whether the current check found something.
export function checkState(check, numberOf = () => null) {
  if (!check) return {state: 'Not checked yet.', lines: [], continuityWarnings: [], resolvedWarnings: [], retake: false};
  if (check.stale) return {state: 'The last check was of an earlier render.', lines: [], continuityWarnings: [], resolvedWarnings: [], retake: false};
  const time = String(check.checked ?? '').slice(11, 16);
  const exportFile = check.continuity?.export?.export_file;
  const state = check.model ? `Checked at ${time} with ${check.model}.`
    : (check.export_only && check.continuity?.export)
      ? `Export verified at ${time}${exportFile ? ` (${exportFile})` : ''}.`
      : `Checked at ${time}: drift only, because the Story has no Vision model.`;
  const lines = [];
  const words = check.drift?.words;
  const holds = Array.isArray(check.holds) ? check.holds : [];
  const {activeWarnings, activeLines, resolvedWarnings, resolvedLines, infoLines} = extractContinuity(check.continuity);
  const anyIssue = !!(check.problems?.length || check.error || words || holds.length || activeWarnings.length);
  if (check.error) lines.push(check.error);
  else if (!anyIssue && Array.isArray(check.problems) && !check.problems.length) lines.push('No problems found.');
  if (words) {
    const number = numberOf(check.drift.box);
    lines.push(`Drift: ${words} than ${number == null ? "the scene's first clip" : `clip ${number}`}.`);
  }
  for (const hold of holds) {
    const where = hold.join ? 'at the join' : `at ${(hold.start_ms / 1000).toFixed(1)} s`;
    lines.push(`Holds still: ${hold.frames} frames ${where}.`);
  }
  for (const line of activeLines) lines.push(line);
  for (const line of resolvedLines) lines.push(line);
  for (const line of infoLines) lines.push(line);
  return {state, lines, continuityWarnings: activeWarnings, resolvedWarnings, retake: anyIssue};
}

import {ContinuitySheetModal} from './h3c_continuity_sheet.mjs?v=bc5f9aa7c6a0';


export class CheckPanel {
  // editor: the Timeline editor, whose host.runStoryCheck / host.check starts a check and throws why it can't.
  constructor(editor) {
    injectStyle();
    this.editor = editor;
    this.note = null;
    this.checking = false;
    this.root = el('div', 'h3ck-root');
    this.root.setAttribute('aria-label', 'Continuity check');
    this.continuitySheet = new ContinuitySheetModal(editor);
    this.sheetButton = button('Continuity sheet', 'h3ck-sheet', () => {
      if (typeof editor.openContinuitySheet === 'function') editor.openContinuitySheet(this.sheetButton);
      else this.continuitySheet.open(this.sheetButton);
    });
    this.sheetButton.title = 'Open sequence continuity contact sheet and storyboard report';
    this.sheetButton.setAttribute('aria-haspopup', 'dialog');
    this.checkButton = button('Check', '', () => this.check());
    const head = el('div', 'h3ck-head');
    head.append(el('span', 'h3ck-title', 'Continuity check'), this.sheetButton, this.checkButton);
    this.stateEl = el('div', 'h3ck-state');
    this.groupsEl = el('div', 'h3ck-groups');
    this.linesEl = el('div');
    this.noteEl = el('div', 'h3ck-note');
    this.noteEl.setAttribute('role', 'status');
    this.retakeButton = button('Retake', 'h3ck-retake', (event) =>
      editor.queueBox(1, {rebuild: !!(event?.ctrlKey || event?.metaKey)}));
    this.repairAssistant = new JoinRepairAssistant(editor, {onApplied: () => this.render()});
    this.fixJoinButton = button('Fix join…', 'h3ck-fix-join h3ct-primary', () => {
      this.repairAssistant.toggle();
      this.fixJoinButton.setAttribute('aria-expanded', String(this.repairAssistant.open));
    });
    this.fixJoinButton.hidden = true;
    this.fixJoinButton.setAttribute('aria-expanded', 'false');
    this.actionsEl = el('div', 'h3ck-actions');
    this.actionsEl.append(this.retakeButton, this.fixJoinButton);
    this.root.append(head, this.stateEl, this.groupsEl, this.linesEl, this.actionsEl, this.repairAssistant.root, this.noteEl);
  }

  async check() {
    const box = this.editor.box();
    if (!box) return;
    this.note = this.editor.stale ? {box: box.id, text: STALE} : null;
    this.render();
    if (this.note) return;
    const run = this.editor.host?.runStoryCheck ?? this.editor.host?.check;
    if (typeof run !== 'function') {
      this.note = {box: box.id, text: 'Continuity check is unavailable on this host.'};
      this.render();
      return;
    }
    this.checking = true;
    this.render();
    try {
      await run.call(this.editor.host, [box.id]);
    } catch (error) {
      this.note = {box: box.id, text: error?.message ?? String(error)};
    } finally {
      this.checking = false;
      this.render();
    }
  }

  // Why Check is off, or '' when it is on.
  blocked() {
    const editor = this.editor;
    const run = editor.host?.runStoryCheck ?? editor.host?.check;
    if (typeof run !== 'function') return 'Continuity check is unavailable on this host.';
    if (this.checking || editor.host?.storyBusy?.()) return 'Wait for the current Story job to finish.';
    if (editor.queuing) return 'Wait until the clip is queued.';
    if (editor.stale) return STALE;
    return '';
  }

  render() {
    const editor = this.editor;
    const box = editor.box();
    const status = box ? editor.statusOf(box) : null;
    const preDiagnosis = this.repairAssistant.currentDiagnosis();
    const manualRepairOpen = Boolean(this.repairAssistant.open && this.repairAssistant.forceOpen && preDiagnosis?.applicable);
    this.root.hidden = !status?.video && !manualRepairOpen;
    this.onRender?.(!this.root.hidden);
    if (this.root.hidden) return;
    const boxes = editor.state.boxes;
    const numberOf = (id) => {
      const index = boxes.findIndex((item) => item.id === id);
      return index < 0 ? null : index + 1;
    };
    const {state, lines, retake} = checkState(status?.check, numberOf);
    setText(this.stateEl, state);
    const groups = status?.check?.stale ? [] : checkGroups(status?.check, editor.state.bible, box.schedule);
    replaceChanged(this.groupsEl, groups.map(({heading, items}) => {
      const group = el('div', 'h3ck-group');
      group.append(el('div', 'h3ck-heading', heading), ...items.map((text) => el('div', 'h3ck-problem', text)));
      return group;
    }));
    replaceChanged(this.linesEl, lines.map((text) => {
      const cls = text.startsWith('Resolved in stitched export:') ? 'h3ck-line h3ck-resolved'
        : text.startsWith('Stitched export ') ? 'h3ck-line h3ck-info'
        : 'h3ck-line';
      return el('div', cls, text);
    }));
    const hasVideo = Boolean(status?.video);
    const why = hasVideo ? this.blocked() : 'Render this clip to run continuity checks.';
    // While the status catches up the button stays as the last one left it, and a press says to wait: switching it
    // off and on for every edit restyles the whole ComfyUI page twice.
    if (!hasVideo) {
      this.checkButton.disabled = true;
    } else if (why !== STALE) {
      this.checkButton.disabled = !!why;
    }
    this.checkButton.title = why || IDLE;
    if (this.note?.text === STALE && !editor.stale) this.note = null;
    this.retakeButton.hidden = !retake;
    this.retakeButton.disabled = editor.boxRenderButton.disabled;
    this.retakeButton.title = editor.boxRenderButton.title || editor.generateTitle || '';
    const diagnosis = preDiagnosis;
    const canFixJoin = Boolean(diagnosis?.applicable && diagnosis.hasDisconnection);
    const hasActiveRepair = this.repairAssistant.open
      && Boolean(this.repairAssistant.feedback && this.repairAssistant.feedback.boxId === box?.id);
    if (!canFixJoin && !hasActiveRepair && !manualRepairOpen && this.repairAssistant.open) {
      this.repairAssistant.open = false;
    }
    this.fixJoinButton.hidden = !canFixJoin && !hasActiveRepair && !manualRepairOpen;
    this.fixJoinButton.disabled = Boolean(editor.readOnly?.length);
    this.fixJoinButton.setAttribute('aria-expanded', String(this.repairAssistant.open && !this.fixJoinButton.hidden));
    setText(
      this.fixJoinButton,
      canFixJoin && diagnosis.findings.length > 0 ? `Fix join… (${diagnosis.findings.length})` : 'Fix join…',
    );
    this.fixJoinButton.title = canFixJoin
      ? `${diagnosis.summary} Open 1-click non-destructive join repair recipes`
      : 'Review join repair status';
    this.actionsEl.hidden = this.retakeButton.hidden && this.fixJoinButton.hidden;
    this.repairAssistant.render(diagnosis);
    const note = this.note?.box === box.id ? this.note.text : '';
    setText(this.noteEl, note);
    this.noteEl.hidden = !note;
  }
}
