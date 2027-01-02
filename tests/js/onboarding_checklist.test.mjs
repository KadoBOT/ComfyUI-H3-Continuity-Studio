import test from 'node:test';
import assert from 'node:assert/strict';

import {
  CHECKLIST_STEP_DEFS,
  CHECKLIST_STEP_IDS,
  CHECKLIST_STORAGE_KEY,
  SAMPLE_DEMO_NAME_PREFIX,
  applyExportSuccessToChecklist,
  applyModelPreflightToChecklist,
  applyTimelineToChecklist,
  buildSampleSequenceClipSpecs,
  completeChecklistStep,
  countCompletedSteps,
  createDefaultChecklistState,
  hasContinuingSecondClip,
  hasPopulatedTimelineContent,
  isCompactChecklistViewport,
  isSampleDemoBox,
  isSampleDemoTimeline,
  loadChecklistState,
  resetClipStepsForNewSequence,
  saveChecklistState,
  setChecklistCollapsed,
  setChecklistDismissed,
  shouldAutoOpenChecklist,
  shouldShowChecklistHeaderBadge,
} from '../../web/h3c_onboarding_checklist.mjs';

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    _map: map,
  };
}

test('sample sequence clip specs follow MiniMax H3 17k+5 / 17k grid and procedural labeling', () => {
  const clips = buildSampleSequenceClipSpecs();
  assert.equal(clips.length, 2);
  assert.equal(clips[0].frames, 56);
  assert.equal(clips[0].frames % 17, 5);
  assert.equal(clips[1].frames, 51);
  assert.equal(clips[1].frames % 17, 0);
  assert.equal(clips[1].cut, false);
  for (const clip of clips) {
    assert.equal(clip.imported, true);
    assert.ok(clip.import_name.startsWith(SAMPLE_DEMO_NAME_PREFIX));
    assert.ok(clip.import_name.includes('Procedural'));
    assert.ok(clip.prompt && clip.prompt.length > 20);
    assert.equal(clip.prompt_spec?.version, 1);
    assert.equal(isSampleDemoBox(clip), true);
  }
  assert.equal(isSampleDemoTimeline({ boxes: clips }), true);
  assert.equal(isSampleDemoTimeline({ boxes: [{ id: 'a', prompt: 'Real clip' }] }), false);
  assert.equal(isSampleDemoTimeline({ boxes: [] }), false);
});

test('checklist defaults, persistence, collapse, dismiss, and corrupt-storage fallback', () => {
  const storage = makeMemoryStorage();
  const initial = loadChecklistState(storage);
  assert.deepEqual(initial, createDefaultChecklistState());
  assert.deepEqual(countCompletedSteps(initial), { done: 0, total: 4 });
  assert.equal(CHECKLIST_STEP_DEFS.length, 4);
  assert.deepEqual(CHECKLIST_STEP_IDS, ['checkModels', 'clip1', 'clip2', 'exportVideo']);

  let state = setChecklistCollapsed(initial, true);
  state = setChecklistDismissed(state, true);
  state = completeChecklistStep(state, 'checkModels');
  saveChecklistState(state, storage);

  const reloaded = loadChecklistState(storage);
  assert.equal(reloaded.collapsed, true);
  assert.equal(reloaded.dismissed, true);
  assert.equal(reloaded.steps.checkModels, true);
  assert.equal(reloaded.steps.clip1, false);
  assert.deepEqual(countCompletedSteps(reloaded), { done: 1, total: 4 });

  // Corrupt JSON falls back cleanly
  storage.setItem(CHECKLIST_STORAGE_KEY, '{not-json');
  assert.deepEqual(loadChecklistState(storage), createDefaultChecklistState());
});

test('checklist steps auto-advance on preflight, clip 1 edit/play, clip 2 continue/join, and export', () => {
  let state = createDefaultChecklistState();

  // Step 1: unavailable, missing, null, or 0-loader preflight should NOT complete checkModels
  state = applyModelPreflightToChecklist(state, { ok: false, missing: [{ nodeId: '1' }], checkedCount: 2 });
  assert.equal(state.steps.checkModels, false);
  state = applyModelPreflightToChecklist(state, { ok: true, unavailable: true, checkedCount: 0 });
  assert.equal(state.steps.checkModels, false);
  state = applyModelPreflightToChecklist(state, { ok: true, unavailable: false, missing: [], checkedCount: 0 });
  assert.equal(state.steps.checkModels, false);
  state = applyModelPreflightToChecklist(state, { ok: true, unavailable: false, missing: [], checkedCount: 0 }, { reason: 'resolved' });
  assert.equal(state.steps.checkModels, false);
  state = applyModelPreflightToChecklist(state, null, { reason: 'resolved' });
  assert.equal(state.steps.checkModels, false);

  // Valid preflight pass completes Step 1
  state = applyModelPreflightToChecklist(state, { ok: true, unavailable: false, missing: [], checkedCount: 4 });
  assert.equal(state.steps.checkModels, true);

  // 'resolved' reason completes Step 1 when checkedCount > 0
  const resolvedState = applyModelPreflightToChecklist(
    createDefaultChecklistState(),
    { ok: true, unavailable: false, missing: [], checkedCount: 2 },
    { reason: 'resolved' },
  );
  assert.equal(resolvedState.steps.checkModels, true);

  // Step 2: prompt edit OR Clip 1 playback completes clip1
  const edited = applyTimelineToChecklist(state, { boxes: [{ id: 'c1', prompt: 'Edited' }] }, { clip1PromptEdited: true });
  assert.equal(edited.steps.clip1, true);
  const played = applyTimelineToChecklist(state, { boxes: [{ id: 'c1' }] }, { clip1Played: true });
  assert.equal(played.steps.clip1, true);
  state = played;

  // Step 3: cut Clip 2 does not auto-complete, continuing Clip 2 or join inspection does
  assert.equal(hasContinuingSecondClip({ boxes: [{ id: 'c1' }, { id: 'c2', cut: true }] }), false);
  assert.equal(hasContinuingSecondClip({ boxes: [{ id: 'c1' }, { id: 'c2', cut: false }] }), true);

  const joinInspected = applyTimelineToChecklist(
    state,
    { boxes: [{ id: 'c1' }, { id: 'c2', cut: true }] },
    { joinInspected: true },
  );
  assert.equal(joinInspected.steps.clip2, true);

  state = applyTimelineToChecklist(state, { boxes: [{ id: 'c1' }, { id: 'c2', cut: false }] });
  assert.equal(state.steps.clip2, true);

  // Step 4: failed export or export_error does not complete, succeeded export does
  state = applyExportSuccessToChecklist(state, { ok: false, error: 'failed' });
  assert.equal(state.steps.exportVideo, false);
  state = applyExportSuccessToChecklist(state, { ok: true, export_error: 'mux failed' });
  assert.equal(state.steps.exportVideo, false);
  state = applyExportSuccessToChecklist(state, { ok: true, video_export: { error: 'ffmpeg failed' } });
  assert.equal(state.steps.exportVideo, false);
  state = applyExportSuccessToChecklist(state, { ok: true });
  assert.equal(state.steps.exportVideo, true);
  assert.deepEqual(countCompletedSteps(state), { done: 4, total: 4 });
});

test('resetClipStepsForNewSequence preserves checkModels and UI prefs while resetting clip steps', () => {
  let state = createDefaultChecklistState();
  state = setChecklistCollapsed(state, true);
  state = completeChecklistStep(state, 'checkModels');
  state = completeChecklistStep(state, 'clip1');
  state = completeChecklistStep(state, 'clip2');
  state = completeChecklistStep(state, 'exportVideo');

  const reset = resetClipStepsForNewSequence(state);
  assert.equal(reset.collapsed, true);
  assert.equal(reset.dismissed, false);
  assert.equal(reset.steps.checkModels, true);
  assert.equal(reset.steps.clip1, false);
  assert.equal(reset.steps.clip2, false);
  assert.equal(reset.steps.exportVideo, false);
});

test('project-aware and viewport-aware checklist visibility and auto-retiring badge helpers', () => {
  const fresh = createDefaultChecklistState();
  const sampleTimeline = { boxes: buildSampleSequenceClipSpecs() };
  const blankTimeline = { boxes: [{ id: 'b1', prompt: '', frames: 56 }] };
  const emptyTimeline = { boxes: [] };
  const populatedPromptTimeline = { boxes: [{ id: 'b1', prompt: 'A real shot', frames: 56 }] };
  const populatedMultiTimeline = { boxes: [{ id: 'b1', prompt: '' }, { id: 'b2', prompt: '' }] };
  const populatedRenderTimeline = { boxes: [{ id: 'b1', prompt: '' }] };

  assert.equal(hasPopulatedTimelineContent(emptyTimeline), false);
  assert.equal(hasPopulatedTimelineContent(blankTimeline), false);
  assert.equal(hasPopulatedTimelineContent(sampleTimeline), false);
  assert.equal(hasPopulatedTimelineContent(populatedPromptTimeline), true);
  assert.equal(hasPopulatedTimelineContent(populatedMultiTimeline), true);
  assert.equal(
    hasPopulatedTimelineContent(populatedRenderTimeline, () => ({ status: 'done', video: { file: { filename: 'a.mp4' } } })),
    true,
  );

  // Viewport compactness: width < 900 or height < 800
  assert.equal(isCompactChecklistViewport(1440, 900), false);
  assert.equal(isCompactChecklistViewport(900, 800), false);
  assert.equal(isCompactChecklistViewport(899, 900), true);
  assert.equal(isCompactChecklistViewport(1280, 720), true);
  assert.equal(isCompactChecklistViewport(1024, 768), true);
  assert.equal(isCompactChecklistViewport(390, 844), true);

  // Auto-open only on empty/blank/sample timelines with spacious viewports
  assert.equal(shouldAutoOpenChecklist(fresh, blankTimeline, { viewportWidth: 1440, viewportHeight: 900 }), true);
  assert.equal(shouldAutoOpenChecklist(fresh, sampleTimeline, { viewportWidth: 1440, viewportHeight: 900 }), true);
  assert.equal(shouldAutoOpenChecklist(fresh, populatedPromptTimeline, { viewportWidth: 1440, viewportHeight: 900 }), false);
  assert.equal(shouldAutoOpenChecklist(fresh, blankTimeline, { viewportWidth: 1280, viewportHeight: 720 }), false);
  assert.equal(shouldAutoOpenChecklist(fresh, blankTimeline, { viewportWidth: 390, viewportHeight: 844 }), false);

  // Header badge hides on dismiss or 4/4 completion
  assert.equal(shouldShowChecklistHeaderBadge(fresh), true);
  assert.equal(shouldShowChecklistHeaderBadge(setChecklistDismissed(fresh, true)), false);
  let completed = fresh;
  for (const id of CHECKLIST_STEP_IDS) completed = completeChecklistStep(completed, id);
  assert.equal(shouldShowChecklistHeaderBadge(completed), false);
  assert.equal(shouldAutoOpenChecklist(completed, blankTimeline, { viewportWidth: 1440, viewportHeight: 900 }), false);
});
