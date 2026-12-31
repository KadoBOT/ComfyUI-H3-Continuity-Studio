import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

import {installDom, findAll} from './fake_dom.mjs';

installDom();
document.addEventListener ??= () => {};
document.removeEventListener ??= () => {};
globalThis.matchMedia ??= () => ({matches: false, addEventListener() {}, removeEventListener() {}});
globalThis.innerWidth ??= 1280;
globalThis.innerHeight ??= 800;
globalThis.window ??= {addEventListener() {}, removeEventListener() {}, matchMedia: globalThis.matchMedia, innerWidth: 1280, innerHeight: 800};
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.localStorage ??= {getItem: () => null, setItem() {}, removeItem() {}};
const baseCreateElement = document.createElement;
document.createElement = (tag) => {
  const node = baseCreateElement(tag);
  node.style.setProperty ??= (k, v) => { node.style[k] = v; };
  node.style.removeProperty ??= (k) => { delete node.style[k]; };
  node.focus ??= () => { document.activeElement = node; };
  node.matches ??= () => false;
  node.closest ??= () => null;
  node.querySelectorAll ??= () => [];
  node.querySelector ??= () => null;
  node.setCustomValidity ??= () => {};
  if (!('validity' in node)) node.validity = {valid: true};
  node.pause ??= () => {};
  node.load ??= () => {};
  node.play ??= () => Promise.resolve();
  node.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
  return node;
};

function clickBtn(btn) {
  btn.dispatchEvent({type: 'click', target: btn, bubbles: true, button: 0, preventDefault() {}, stopPropagation() {}});
}

const {Studio} = await import('../../web/h3c_studio.mjs');
const {openConfirmDialog, createConfirmDialog, openPromptDialog, createPromptDialog} = await import('../../web/h3c_confirm_dialog.mjs');
const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');
const {TimelineHistory} = await import('../../web/h3c_history.mjs');
const {PromptFormPanel} = await import('../../web/h3c_prompt_form.mjs');
const model = await import('../../web/h3c_timeline_model.mjs');

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

function walkFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkFiles(full));
    else if (/\.m?js$/.test(entry.name)) out.push(full);
  }
  return out;
}

function makeEditorWithHistory(initialDoc) {
  let savedText = JSON.stringify(initialDoc);
  const toasts = [];
  const undoSteps = [];
  let editor = null;
  const history = new TimelineHistory({
    identity: () => 'test-project',
    read: () => JSON.stringify({timeline: JSON.parse(savedText), box: editor?.box?.()?.id ?? null}),
    apply: (entry) => {
      const parsed = JSON.parse(entry);
      savedText = JSON.stringify(parsed.timeline);
      editor.load();
    },
    group: () => '',
    flush: () => {},
    notify: () => {},
  });
  const host = {
    read: () => savedText,
    write: (text) => { savedText = text; return true; },
    context: () => 39,
    connected: () => ({images: [], audios: []}),
    references: () => [],
    refFiles: () => [],
    voices: () => [],
    images: () => [],
    loras: () => [],
    watch: () => ({running: false}),
    title: () => 'Test Story',
    changed: () => {},
    undoStep: () => { undoSteps.push(savedText); history.capture(); },
    undo: () => { history.undo(); },
    showUndoToast: (message, options = {}) => { toasts.push({message, options}); },
  };
  editor = new TimelineEditor(host);
  editor.load();
  history.capture(true);
  return {
    editor,
    host,
    history,
    toasts,
    undoSteps,
    saved: () => JSON.parse(savedText),
    clickLastUndo: () => {
      const last = toasts.at(-1);
      assert.ok(last, 'expected an Undo toast to have been emitted');
      if (typeof last.options?.onUndo === 'function') last.options.onUndo();
      else host.undo();
    },
  };
}

test('zero direct globalThis.confirm or window.confirm calls remain across web/', () => {
  const webDir = path.join(REPO_ROOT, 'web');
  const hits = [];
  for (const file of walkFiles(webDir)) {
    const text = fs.readFileSync(file, 'utf8');
    if (/\b(?:globalThis|window)\.confirm\b/.test(text)) {
      hits.push(path.relative(REPO_ROOT, file));
    }
  }
  assert.deepEqual(hits, [], `Unexpected native confirm() calls in: ${hits.join(', ')}`);
});

test('zero direct globalThis.prompt or window.prompt calls remain across web/', () => {
  const webDir = path.join(REPO_ROOT, 'web');
  const hits = [];
  for (const file of walkFiles(webDir)) {
    const text = fs.readFileSync(file, 'utf8');
    if (/\b(?:globalThis|window)\.prompt\b/.test(text)) {
      hits.push(path.relative(REPO_ROOT, file));
    }
  }
  assert.deepEqual(hits, [], `Unexpected native prompt() calls in: ${hits.join(', ')}`);
});

test('Studio Undo toast renders inside .h3cx-toasts with polite status semantics, one-click Undo, and dismiss', () => {
  const studio = new Studio();
  let undoCalls = 0;
  let dismissCalls = 0;
  studio.host = {undo: () => { undoCalls += 1; }};

  assert.equal(studio.undoToast.parentNode, studio.toasts);
  assert.equal(studio.undoToast.getAttribute('role'), 'status');
  assert.equal(studio.undoToast.getAttribute('aria-live'), 'polite');
  assert.equal(studio.undoToast.hidden, true);

  studio.showUndoToast('Deleted clip 2 and its 2 videos', {autoHideMs: 0});
  assert.equal(studio.undoToast.hidden, false);
  assert.equal(studio.undoToastText.textContent, 'Deleted clip 2 and its 2 videos');

  clickBtn(studio.undoToastActionBtn);
  assert.equal(undoCalls, 1);
  assert.equal(studio.undoToast.hidden, true);

  let customUndo = 0;
  studio.showUndoToast('Removed Lighting from prompt', {
    autoHideMs: 0,
    onUndo: () => { customUndo += 1; },
    onDismiss: () => { dismissCalls += 1; },
  });
  clickBtn(studio.undoToastActionBtn);
  assert.equal(customUndo, 1);
  assert.equal(undoCalls, 1);
  assert.equal(dismissCalls, 0);

  studio.showUndoToast('Deleted track', {
    autoHideMs: 0,
    onDismiss: () => { dismissCalls += 1; },
  });
  clickBtn(studio.undoToastDismissBtn);
  assert.equal(studio.undoToast.hidden, true);
  assert.equal(dismissCalls, 1);
});

test('Studio Undo toast auto-hides and pauses timer on pointer hover and keyboard focus', async () => {
  const studio = new Studio();
  studio.showUndoToast('Switched clip 2 to Cut after reorder', {autoHideMs: 40});
  assert.equal(studio.undoToast.hidden, false);

  // Pause on hover
  studio.undoToast.dispatchEvent({type: 'pointerenter'});
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(studio.undoToast.hidden, false, 'toast must stay visible while hovered');

  // Resume on pointerleave -> hides after timeout
  studio.undoToast.dispatchEvent({type: 'pointerleave'});
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(studio.undoToast.hidden, true, 'toast must auto-hide after pointer leaves');

  // Pause on keyboard focus
  studio.showUndoToast('Deleted clip 2 and its 2 videos', {autoHideMs: 40});
  studio.undoToast.dispatchEvent({type: 'focusin'});
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(studio.undoToast.hidden, false, 'toast must stay visible while focused');

  // Internal focus move (Undo -> Dismiss) keeps timer paused
  studio.undoToast.dispatchEvent({type: 'focusout', relatedTarget: studio.undoToastDismissBtn});
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(studio.undoToast.hidden, false, 'internal focus move must not resume timer');

  // External focusout resumes timer
  studio.undoToast.dispatchEvent({type: 'focusout', relatedTarget: null});
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(studio.undoToast.hidden, true, 'toast must auto-hide after focus leaves');
});

test('PromptFormPanel toggleAdvanced(false) Undo toast restores video.prompt and Advanced pin without losing stashed cues', () => {
  const initialPrompt = 'integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action\nLighting: Warm window light\nGaze: Down at the floor';
  const h = makeEditorWithHistory({
    version: 1,
    prompt: '',
    boxes: [{id: 'b1', frames: 49, exact: true, prompt: initialPrompt, seed: 1, cut: true}],
  });
  const panel = new PromptFormPanel(h.editor);
  panel.render();

  const advancedSwitch = () => findAll(panel.root, (n) => n.getAttribute?.('role') === 'switch' && /^Advanced/.test(n.textContent))[0];
  assert.equal(advancedSwitch().getAttribute('aria-checked'), 'true');

  advancedSwitch().click();
  assert.equal(advancedSwitch().getAttribute('aria-checked'), 'false');
  assert.equal(h.saved().boxes[0].prompt, 'integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action');
  assert.equal(h.toasts.length, 1);
  assert.match(h.toasts[0].message, /Lighting, Gaze/);
  assert.ok(panel.advancedKept.has('b1'), 'stashed cues must be kept');

  h.clickLastUndo();
  assert.equal(h.saved().boxes[0].prompt, initialPrompt, 'Undo must restore video.prompt');
  assert.equal(advancedSwitch().getAttribute('aria-checked'), 'true', 'Undo must restore Advanced toggle pin');
  assert.equal(panel.advancedPins.get('b1'), true);
  assert.ok(panel.advancedKept.has('b1'), 'Undo must not lose stashed cues');
});

test('TimelineEditor undoable edits execute without confirm and restore cleanly with one Undo click', () => {
  const layer = {id: 'b1v1', prompt: 'Alt angle.', seed: 7, first: '', last: ''};

  // 1. detachPromptSpec
  {
    const h = makeEditorWithHistory({
      version: 1,
      prompt: '',
      requires: ['structured-prompts-1'],
      boxes: [{
        id: 'b1',
        frames: 49,
        exact: true,
        prompt: 'A quiet room.',
        prompt_spec: {
          schema: 'h3c-prompt-spec-v1',
          summary: 'A quiet room.',
          shots: [{start_ms: 0, end_ms: 2000, subject_state: {summary: 'A quiet room.'}, action_chain: {primary_action: 'Stillness.'}}],
        },
        seed: 1,
        cut: true,
      }],
    });
    assert.equal(h.editor.detachPromptSpec(), true);
    assert.equal(h.saved().boxes[0].prompt_spec, undefined);
    assert.match(h.toasts.at(-1).message, /Detached clip from Structured Prompt/);
    h.clickLastUndo();
    assert.ok(h.saved().boxes[0].prompt_spec, 'Undo must restore prompt_spec');
  }

  // 2. single-clip move before Continue clip -> Cut + Undo restores order and cut=false
  {
    const h = makeEditorWithHistory({
      version: 1,
      prompt: '',
      requires: ['video-layers-1'],
      boxes: [
        {id: 'b1', frames: 90, exact: true, prompt: 'Stack.', seed: 1, cut: false, layers: [layer], switch: {cuts: [{at: 27, to: 'b1v1'}], fade: 6, sound: 'screen'}},
        {id: 'b2', frames: 49, exact: true, prompt: 'Mid.', seed: 2, cut: true},
        {id: 'b3', frames: 49, exact: true, prompt: 'Cont.', seed: 3, cut: false},
      ],
    });
    h.editor.select(1);
    h.editor.move(1);
    assert.deepEqual(h.saved().boxes.map((b) => [b.id, !!b.cut]), [['b1', false], ['b3', true], ['b2', true]]);
    assert.match(h.toasts.at(-1).message, /Switched clip 2 to Cut after reorder/);
    h.clickLastUndo();
    assert.deepEqual(h.saved().boxes.map((b) => [b.id, !!b.cut]), [['b1', false], ['b2', true], ['b3', false]]);
  }

  // 3. deleteSelected on multi-layer clip -> Undo restores clip and its layers
  {
    const h = makeEditorWithHistory({
      version: 1,
      prompt: '',
      requires: ['video-layers-1'],
      boxes: [
        {id: 'b1', frames: 49, exact: true, prompt: 'First.', seed: 1, cut: true},
        {id: 'b2', frames: 90, exact: true, prompt: 'Stack.', seed: 2, cut: true, layers: [layer], switch: {cuts: [{at: 27, to: 'b1v1'}], fade: 6, sound: 'screen'}},
      ],
    });
    h.editor.select(1);
    assert.equal(h.editor.remove(), true);
    assert.deepEqual(h.saved().boxes.map((b) => b.id), ['b1']);
    assert.equal(h.toasts.at(-1).message, 'Deleted clip 2 and its 2 videos');
    h.clickLastUndo();
    assert.deepEqual(h.saved().boxes.map((b) => b.id), ['b1', 'b2']);
    assert.equal(h.saved().boxes[1].layers.length, 1);
  }

  // 4. addVideo before Continue clip -> Undo removes layer and restores Continue
  {
    const h = makeEditorWithHistory({
      version: 1,
      prompt: '',
      boxes: [
        {id: 'b1', frames: 49, exact: true, prompt: 'Wide.', seed: 1, cut: false},
        {id: 'b2', frames: 49, exact: true, prompt: 'Next.', seed: 2, cut: false},
      ],
    });
    h.editor.addVideo();
    assert.equal(h.saved().boxes[0].layers.length, 1);
    assert.equal(h.saved().boxes[1].cut, true);
    assert.match(h.toasts.at(-1).message, /Added video to clip 1 and switched clip 2 to Cut/);
    h.clickLastUndo();
    assert.equal(h.saved().boxes[0].layers, undefined);
    assert.equal(h.saved().boxes[1].cut, false);
  }

  // 5. toggleVideos(false) -> Undo restores removed video layers
  {
    const h = makeEditorWithHistory({
      version: 1,
      prompt: '',
      requires: ['video-layers-1'],
      boxes: [
        {id: 'b1', frames: 90, exact: true, prompt: 'Stack.', seed: 1, cut: true, layers: [layer], switch: {cuts: [{at: 27, to: 'b1v1'}], fade: 6, sound: 'screen'}},
      ],
    });
    h.editor.toggleVideos(false);
    assert.equal(h.saved().boxes[0].layers, undefined);
    assert.equal(h.toasts.at(-1).message, 'Removed 1 other video from clip 1');
    h.clickLastUndo();
    assert.equal(h.saved().boxes[0].layers.length, 1);
  }
});

test('TrackEditor removeLane deletes populated track immediately with Undo toast and restores on Undo', () => {
  const h = makeEditorWithHistory({
    version: 1,
    prompt: '',
    requires: ['timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    boxes: [
      {id: 'b1', track: 'v1', start: 0, frames: 49, exact: true, prompt: 'Main.', seed: 1, cut: true},
      {id: 'b2', track: 'v2', start: 0, frames: 49, exact: true, prompt: 'B-roll.', seed: 2, cut: true},
    ],
  });
  h.editor.trackEditor.removeLane('v2');
  assert.deepEqual(h.saved().tracks.map((t) => t.id), ['v1']);
  assert.deepEqual(h.saved().boxes.map((b) => b.id), ['b1']);
  assert.equal(h.toasts.at(-1).message, 'Deleted Video 2 and its contents');
  h.clickLastUndo();
  assert.deepEqual(h.saved().tracks.map((t) => t.id), ['v1', 'v2']);
  assert.deepEqual(h.saved().boxes.map((b) => b.id), ['b1', 'b2']);
});

test('read-only timelines remain protected against undoable edits', () => {
  const h = makeEditorWithHistory({
    version: 1,
    prompt: '',
    requires: ['future-unknown-feature-99'],
    boxes: [
      {id: 'b1', frames: 49, exact: true, prompt: 'Locked.', seed: 1, cut: true},
      {id: 'b2', frames: 49, exact: true, prompt: 'Locked 2.', seed: 2, cut: false},
    ],
  });
  assert.ok(h.editor.readOnly.length > 0);
  const before = JSON.stringify(h.saved());
  h.editor.move(1);
  h.editor.addVideo();
  h.editor.toggleVideos(false);
  h.editor.remove();
  assert.equal(JSON.stringify(h.saved()), before);
  assert.equal(h.toasts.length, 0);
});

test('openConfirmDialog renders accessible alertdialog, supports danger tone, Escape, backdrop cancel, and focus restoration', async () => {
  const container = document.createElement('div');
  const trigger = document.createElement('button');
  trigger.textContent = 'Delete story';
  container.append(trigger);
  trigger.focus();

  // 1. Escape cancels and restores focus to trigger
  const handle1 = createConfirmDialog({
    title: 'Delete saved story?',
    message: 'Delete saved story "The overpass"? This removes the story from Studio. Rendered media files on disk are kept.',
    confirmLabel: 'Delete story',
    cancelLabel: 'Cancel',
    danger: true,
    container,
    fallbackFocus: () => trigger,
  });
  const dlg = handle1.dialog;
  assert.equal(dlg.getAttribute('role'), 'alertdialog');
  assert.equal(dlg.getAttribute('aria-modal'), 'true');
  assert.ok(dlg.getAttribute('aria-labelledby'));
  assert.ok(dlg.getAttribute('aria-describedby'));
  const buttons = findAll(dlg, (n) => n.tagName === 'BUTTON');
  const cancelBtn = buttons.find((b) => b.textContent === 'Cancel');
  const confirmBtn = buttons.find((b) => b.textContent === 'Delete story');
  assert.ok(cancelBtn);
  assert.ok(confirmBtn);
  assert.equal(confirmBtn.classList.contains('h3cx-confirm-danger'), true);
  assert.equal(document.activeElement, cancelBtn, 'initial focus must land on Cancel');

  dlg.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(await handle1.promise, false);
  assert.equal(document.activeElement, trigger, 'focus must restore to triggering button on Escape');

  // 2. Backdrop click cancels
  const handle2 = createConfirmDialog({
    title: 'Return to continuous audio?',
    message: 'Box-specific gaps and audio ordering will be removed.',
    confirmLabel: 'Return to continuous audio',
    danger: true,
    container,
    fallbackFocus: () => trigger,
  });
  handle2.dialog.dispatchEvent({type: 'click', target: handle2.dialog});
  assert.equal(await handle2.promise, false);

  // 3. Confirm button resolves true
  const confirmPromise = openConfirmDialog({
    title: 'Delete saved story?',
    message: 'Paragraph 1\n\nParagraph 2',
    warnings: ['Warning item 1'],
    hint: 'Helpful hint',
    confirmLabel: 'Delete story',
    danger: true,
    container,
    fallbackFocus: () => trigger,
  });
  const openDlg = findAll(container, (n) => n.tagName === 'DIALOG')[0];
  assert.ok(openDlg);
  assert.equal(findAll(openDlg, (n) => n.tagName === 'P' && n.classList.contains('h3cx-confirm-message')).length, 2);
  assert.equal(findAll(openDlg, (n) => n.tagName === 'LI').length, 1);
  const delBtn = findAll(openDlg, (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete story')[0];
  delBtn.click();
  assert.equal(await confirmPromise, true);
});

test('Studio Delete story opens styled confirmation modal instead of globalThis.confirm', async () => {
  const studio = new Studio();
  let deleted = [];
  let removed = [];
  studio.host = {
    project: null,
    title: () => 'The overpass',
    newProjectBusy: () => '',
    saved: {cancelPending() {}},
    projectStore: {
      projectId: 'proj_overpass',
      listCheckpoints: async () => ({checkpoints: []}),
      deleteProject: async (id) => { deleted.push(id); },
    },
    handleCurrentProjectRemoved: async (ids, reason) => { removed.push({ids, reason}); },
  };
  await studio.refreshProjectActions();
  const deleteStoryBtn = findAll(studio.projectFiles, (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete story')[0];
  assert.ok(deleteStoryBtn);

  // Click Delete story -> opens modal; click Cancel -> does not delete
  clickBtn(deleteStoryBtn);
  await new Promise((r) => setTimeout(r, 0));
  const dlg1 = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cx-confirm-dialog'))[0];
  assert.ok(dlg1, 'Delete story must open styled confirmation dialog');
  assert.match(dlg1.textContent, /Delete saved story "The overpass"\?/);
  assert.match(dlg1.textContent, /Rendered media files on disk are kept\./);
  const cancelBtn = findAll(dlg1, (n) => n.tagName === 'BUTTON' && n.textContent === 'Cancel')[0];
  clickBtn(cancelBtn);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(deleted, []);

  // Click Delete story -> click Delete story in modal -> deletes story
  clickBtn(deleteStoryBtn);
  await new Promise((r) => setTimeout(r, 0));
  const dlg2 = findAll(studio.root, (n) => n.tagName === 'DIALOG' && n.classList.contains('h3cx-confirm-dialog'))[0];
  assert.ok(dlg2);
  const confirmBtn = findAll(dlg2, (n) => n.tagName === 'BUTTON' && n.textContent === 'Delete story')[0];
  assert.equal(confirmBtn.classList.contains('h3cx-confirm-danger'), true);
  clickBtn(confirmBtn);
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(deleted, ['proj_overpass']);
  assert.equal(removed.length, 1);
});

test('createPromptDialog / openPromptDialog supports prefill, blank validation, Enter submit, Escape/backdrop cancel, and focus restoration', async () => {
  const container = document.createElement('div');
  const trigger = document.createElement('button');
  trigger.textContent = 'Save checkpoint…';
  container.append(trigger);
  trigger.focus();

  // 1. Prefill, initial focus on input, blank validation, Escape cancels and restores focus
  const handle1 = createPromptDialog({
    title: 'Save checkpoint',
    label: 'Checkpoint name',
    defaultValue: 'Demo Story',
    confirmLabel: 'Save checkpoint',
    cancelLabel: 'Cancel',
    emptyError: 'Enter a checkpoint name.',
    container,
    fallbackFocus: () => trigger,
  });
  const dlg1 = handle1.dialog;
  assert.equal(dlg1.getAttribute('role'), 'dialog');
  assert.equal(dlg1.getAttribute('aria-modal'), 'true');
  assert.ok(dlg1.getAttribute('aria-labelledby'));
  assert.equal(handle1.input.value, 'Demo Story');
  assert.equal(document.activeElement, handle1.input, 'initial focus must land on the text input');

  // Blank submit is rejected inline and keeps dialog open
  handle1.input.value = '   ';
  const submitBtn1 = findAll(dlg1, (n) => n.tagName === 'BUTTON' && n.textContent === 'Save checkpoint')[0];
  clickBtn(submitBtn1);
  assert.equal(handle1.input.getAttribute('aria-invalid'), 'true');
  const errEl = findAll(dlg1, (n) => n.classList?.contains('h3cx-prompt-error'))[0];
  assert.equal(errEl.hidden, false);
  assert.equal(errEl.getAttribute('role'), 'alert');
  assert.equal(errEl.textContent, 'Enter a checkpoint name.');
  assert.equal(dlg1.open, true);

  // Typing a non-blank name clears the validation error
  handle1.input.value = 'Cut A';
  handle1.input.dispatchEvent({type: 'input', target: handle1.input});
  assert.equal(errEl.hidden, true);
  assert.equal(handle1.input.getAttribute('aria-invalid'), null);

  // Escape cancels and restores focus to trigger
  dlg1.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  assert.equal(await handle1.promise, null);
  assert.equal(document.activeElement, trigger, 'focus must restore to triggering button on Escape');

  // 2. Enter ignores IME composition (isComposing / keyCode 229) and submits trimmed value on normal Enter
  const handle2 = createPromptDialog({
    title: 'Save checkpoint',
    message: 'Enter a label for this snapshot.',
    hint: 'You can compare or restore it later.',
    label: 'Checkpoint name',
    defaultValue: '  Before edit  ',
    confirmLabel: 'Save checkpoint',
    container,
    fallbackFocus: () => trigger,
  });
  const describedByIds = (handle2.dialog.getAttribute('aria-describedby') || '').trim().split(/\s+/).filter(Boolean);
  assert.equal(describedByIds.length, 2, 'aria-describedby must include both message and hint IDs');
  assert.ok(findAll(handle2.dialog, (n) => n.id === describedByIds[0]).length === 1);
  assert.ok(findAll(handle2.dialog, (n) => n.id === describedByIds[1]).length === 1);

  handle2.input.dispatchEvent({type: 'keydown', key: 'Enter', isComposing: true, preventDefault() {}, stopPropagation() {}});
  assert.equal(handle2.dialog.open, true, 'Enter during IME composition (isComposing) must not submit');
  handle2.input.dispatchEvent({type: 'keydown', key: 'Enter', keyCode: 229, preventDefault() {}, stopPropagation() {}});
  assert.equal(handle2.dialog.open, true, 'Enter with IME keyCode 229 must not submit');

  handle2.input.dispatchEvent({type: 'keydown', key: 'Enter', isComposing: false, keyCode: 13, preventDefault() {}, stopPropagation() {}});
  assert.equal(await handle2.promise, 'Before edit');
  assert.equal(document.activeElement, trigger);

  // 3. Backdrop click cancels with null
  const promptPromise = openPromptDialog({
    title: 'Save checkpoint',
    label: 'Checkpoint name',
    defaultValue: 'Draft',
    container,
    fallbackFocus: () => trigger,
  });
  const openDlg = findAll(container, (n) => n.tagName === 'DIALOG' && n.classList?.contains('h3cx-prompt-dialog'))[0];
  assert.ok(openDlg);
  openDlg.dispatchEvent({type: 'click', target: openDlg});
  assert.equal(await promptPromise, null);
});
