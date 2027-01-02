// Pure state machine, localStorage persistence, and sample-sequence metadata
// for the Studio First-Sequence Checklist (zero DOM dependencies for Node testing).

import {
  compilePromptSpec,
  createEmptyPromptSpec,
  normalizePromptSpec,
} from './h3c_prompt_spec.mjs?v=14ec68931b6a';

export const CHECKLIST_STORAGE_KEY = 'h3c.onboardingChecklist.v1';
export const SAMPLE_DEMO_NAME_PREFIX = 'Sample Demo ·';

export const CHECKLIST_STEP_IDS = Object.freeze([
  'checkModels',
  'clip1',
  'clip2',
  'exportVideo',
]);

export const CHECKLIST_STEP_DEFS = Object.freeze([
  Object.freeze({
    id: 'checkModels',
    number: 1,
    title: 'Check Models',
    hint: 'Verify MiniMax H3 workflow loaders before GPU renders',
    actionLabel: 'Check models',
  }),
  Object.freeze({
    id: 'clip1',
    number: 2,
    title: 'Edit or Preview Clip 1',
    hint: 'Edit Clip 1’s prompt or play its take in the viewer',
    actionLabel: 'Open Clip 1',
  }),
  Object.freeze({
    id: 'clip2',
    number: 3,
    title: 'Continue Clip 2',
    hint: 'Keep a continuing Clip 2 or inspect the Clip 1 → 2 join',
    actionLabel: 'Continue Clip 2',
    inspectActionLabel: 'Inspect join',
  }),
  Object.freeze({
    id: 'exportVideo',
    number: 4,
    title: 'Export Video',
    hint: 'Assemble and export the finished sequence',
    actionLabel: 'Export video',
  }),
]);

export const SAMPLE_SEQUENCE_CLIPS = Object.freeze([
  Object.freeze({
    label: 'Harbor twilight establishing',
    defaultId: 'sample1',
    frames: 56, // 17 * 3 + 5 (MiniMax H3 fresh clip grid)
    cut: false,
    importName: 'Sample Demo · Clip 1 (Procedural)',
    spec: Object.freeze({
      summary: 'Procedural demo: warm amber lantern drifting over a twilight harbor pier.',
      style: 'Live-action',
      shot: Object.freeze({
        style: 'Live-action',
        composition: Object.freeze({
          shot_size: 'Wide shot',
          framing: 'Balanced twilight horizon over calm dark harbor water with a glowing lantern moving gently right',
        }),
        action_chain: Object.freeze({
          primary_action: 'A warm amber lantern drifts steadily across the twilight sky while golden reflections shimmer along the dark harbor water below',
        }),
        camera_chain: Object.freeze({
          movement_id: 'move-pan',
          movement: 'Pan right',
          speed: 'slow',
        }),
        lighting: Object.freeze({
          lighting: 'Warm amber lantern glow against deep twilight indigo sky',
          atmosphere: 'Calm evening mist over rippling water',
        }),
        scene_sound: 'Gentle ambient twilight chord with soft stereo drift.',
      }),
    }),
  }),
  Object.freeze({
    label: 'Harbor lantern continuation',
    defaultId: 'sample2',
    frames: 51, // 17 * 3 (MiniMax H3 continuing clip grid)
    cut: false,
    importName: 'Sample Demo · Clip 2 (Procedural)',
    spec: Object.freeze({
      summary: 'Procedural demo: continuing pan as the amber lantern glides toward the open bay.',
      style: 'Live-action',
      shot: Object.freeze({
        style: 'Live-action',
        composition: Object.freeze({
          shot_size: 'Medium wide shot',
          framing: 'Continuing eye-level view following the warm lantern reflection across the dark water',
        }),
        action_chain: Object.freeze({
          primary_action: 'Continuing smoothly from Clip 1, the warm amber lantern glides farther right over the twilight horizon as ripples carry golden reflections across the bay',
        }),
        camera_chain: Object.freeze({
          movement_id: 'move-pan',
          movement: 'Pan right',
          speed: 'slow',
        }),
        lighting: Object.freeze({
          lighting: 'Consistent warm amber glow deepening into dusk indigo',
          atmosphere: 'Smooth atmospheric continuity across the join',
        }),
        scene_sound: 'Phase-continuous warm twilight pad fading gently out.',
      }),
    }),
  }),
]);

export function buildSampleSequenceClipSpecs() {
  return SAMPLE_SEQUENCE_CLIPS.map((clip) => {
    const base = createEmptyPromptSpec();
    const specInput = clip.spec ?? {};
    const shotInput = specInput.shot ?? {};
    const rawSpec = {
      ...base,
      summary: specInput.summary ?? '',
      style: specInput.style ?? 'Live-action',
      shots: [
        {
          ...base.shots[0],
          ...shotInput,
          composition: { ...(base.shots[0].composition ?? {}), ...(shotInput.composition ?? {}) },
          action_chain: { ...(base.shots[0].action_chain ?? {}), ...(shotInput.action_chain ?? {}) },
          camera_chain: { ...(base.shots[0].camera_chain ?? {}), ...(shotInput.camera_chain ?? {}) },
          lighting: { ...(base.shots[0].lighting ?? {}), ...(shotInput.lighting ?? {}) },
        },
      ],
    };
    const prompt_spec = normalizePromptSpec(rawSpec);
    const prompt = compilePromptSpec(prompt_spec);
    return {
      defaultId: clip.defaultId,
      label: clip.label,
      frames: clip.frames,
      cut: Boolean(clip.cut),
      imported: true,
      exact: true,
      import_name: clip.importName,
      prompt_spec,
      prompt,
    };
  });
}

export function isSampleDemoBox(box) {
  return Boolean(
    box
    && typeof box.import_name === 'string'
    && box.import_name.startsWith(SAMPLE_DEMO_NAME_PREFIX),
  );
}

export function isSampleDemoTimeline(timelineState) {
  const boxes = Array.isArray(timelineState?.boxes) ? timelineState.boxes : [];
  return boxes.length > 0 && boxes.every(isSampleDemoBox);
}

export function hasPopulatedTimelineContent(timelineState, statusOf = null) {
  if (isSampleDemoTimeline(timelineState)) return false;
  const boxes = Array.isArray(timelineState?.boxes) ? timelineState.boxes : [];
  if (boxes.length === 0) return false;
  if (boxes.length > 1) return true;
  const box = boxes[0];
  if (!box || typeof box !== 'object') return false;
  if (box.imported === true) return true;
  if (String(box.prompt || '').trim() || String(box.beat || '').trim()) return true;
  if (typeof statusOf === 'function') {
    const st = statusOf(box);
    if (st?.status === 'done' || st?.status === 'outdated' || st?.video) return true;
  }
  return false;
}

export function isCompactChecklistViewport(viewportWidth = null, viewportHeight = null) {
  const w = Number(viewportWidth);
  const h = Number(viewportHeight);
  if (Number.isFinite(w) && w > 0 && w < 900) return true;
  if (Number.isFinite(h) && h > 0 && h < 800) return true;
  return false;
}

export function shouldShowChecklistHeaderBadge(state) {
  const normalized = normalizeChecklistState(state);
  if (normalized.dismissed) return false;
  const { done, total } = countCompletedSteps(normalized);
  return done < total;
}

export function shouldAutoOpenChecklist(
  state,
  timelineState,
  { statusOf = null, viewportWidth = null, viewportHeight = null } = {},
) {
  if (!shouldShowChecklistHeaderBadge(state)) return false;
  if (isCompactChecklistViewport(viewportWidth, viewportHeight)) return false;
  if (hasPopulatedTimelineContent(timelineState, statusOf)) return false;
  return true;
}

export function createDefaultChecklistState() {
  return {
    version: 1,
    collapsed: false,
    dismissed: false,
    steps: {
      checkModels: false,
      clip1: false,
      clip2: false,
      exportVideo: false,
    },
  };
}

export function normalizeChecklistState(raw) {
  const base = createDefaultChecklistState();
  if (!raw || typeof raw !== 'object') return base;
  const rawSteps = raw.steps && typeof raw.steps === 'object' ? raw.steps : {};
  return {
    version: 1,
    collapsed: Boolean(raw.collapsed),
    dismissed: Boolean(raw.dismissed),
    steps: {
      checkModels: Boolean(rawSteps.checkModels),
      clip1: Boolean(rawSteps.clip1),
      clip2: Boolean(rawSteps.clip2),
      exportVideo: Boolean(rawSteps.exportVideo),
    },
  };
}

function getDefaultStorage() {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch {
    return null;
  }
}

export function loadChecklistState(storage = null) {
  const store = storage ?? getDefaultStorage();
  if (!store || typeof store.getItem !== 'function') return createDefaultChecklistState();
  let saved = null;
  try {
    const raw = store.getItem(CHECKLIST_STORAGE_KEY);
    saved = raw ? JSON.parse(raw) : null;
  } catch {
    saved = null;
  }
  return normalizeChecklistState(saved);
}

export function saveChecklistState(state, storage = null) {
  const store = storage ?? getDefaultStorage();
  const normalized = normalizeChecklistState(state);
  if (!store || typeof store.setItem !== 'function') return normalized;
  try {
    store.setItem(CHECKLIST_STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    /* storage may be unavailable */
  }
  return normalized;
}

export function countCompletedSteps(state) {
  const steps = state?.steps ?? {};
  let done = 0;
  for (const id of CHECKLIST_STEP_IDS) {
    if (steps[id]) done += 1;
  }
  return { done, total: CHECKLIST_STEP_IDS.length };
}

export function setChecklistCollapsed(state, collapsed) {
  const next = normalizeChecklistState(state);
  const flag = Boolean(collapsed);
  if (next.collapsed === flag) return next;
  return { ...next, collapsed: flag };
}

export function setChecklistDismissed(state, dismissed) {
  const next = normalizeChecklistState(state);
  const flag = Boolean(dismissed);
  if (next.dismissed === flag) return next;
  return { ...next, dismissed: flag };
}

export function completeChecklistStep(state, stepId) {
  if (!CHECKLIST_STEP_IDS.includes(stepId)) return normalizeChecklistState(state);
  const next = normalizeChecklistState(state);
  if (next.steps[stepId]) return next;
  return {
    ...next,
    steps: {
      ...next.steps,
      [stepId]: true,
    },
  };
}

export function hasContinuingSecondClip(timelineState) {
  const boxes = Array.isArray(timelineState?.boxes) ? timelineState.boxes : [];
  if (boxes.length < 2) return false;
  const second = boxes[1];
  if (!second || typeof second !== 'object') return false;
  return !second.cut && !second.new_scene;
}

export function applyModelPreflightToChecklist(state, report, { reason = null } = {}) {
  if (!report || typeof report !== 'object') {
    return normalizeChecklistState(state);
  }
  const checkedCount = Number(report.checkedCount ?? 0);
  if (!(checkedCount > 0)) {
    return normalizeChecklistState(state);
  }
  if (
    report.ok === true
    && !report.unavailable
    && (report.missing == null || (Array.isArray(report.missing) && report.missing.length === 0))
  ) {
    return completeChecklistStep(state, 'checkModels');
  }
  if (reason === 'resolved' && report.ok !== false && !report.unavailable) {
    return completeChecklistStep(state, 'checkModels');
  }
  return normalizeChecklistState(state);
}

export function applyTimelineToChecklist(
  state,
  timelineState,
  { clip1PromptEdited = false, clip1Played = false, joinInspected = false } = {},
) {
  let next = normalizeChecklistState(state);
  if (clip1PromptEdited || clip1Played) {
    next = completeChecklistStep(next, 'clip1');
  }
  if (joinInspected || hasContinuingSecondClip(timelineState)) {
    next = completeChecklistStep(next, 'clip2');
  }
  return next;
}

export function applyExportSuccessToChecklist(state, status = null) {
  if (
    status
    && (
      status.ok === false
      || status.export_error
      || status.video_export?.error
      || status.delivery_video?.error
    )
  ) {
    return normalizeChecklistState(state);
  }
  return completeChecklistStep(state, 'exportVideo');
}

export function resetClipStepsForNewSequence(state) {
  const next = normalizeChecklistState(state);
  return {
    ...next,
    steps: {
      checkModels: Boolean(next.steps.checkModels),
      clip1: false,
      clip2: false,
      exportVideo: false,
    },
  };
}
