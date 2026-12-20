// What Canvas's one Next button says, what Export video says, and what the film bar plays. Nothing here touches
// the page.
import * as model from './h3c_timeline_model.mjs?v=082b3a29efab';
import * as tracks from './h3c_tracks.mjs?v=b9e1a5596ac8';
import { clipState } from './h3c_canvas_board.mjs?v=99c05bbf2111';
import { exportedVideo, videoExport } from './h3c_partial_video.mjs?v=2b117a1a17ec';

// The next useful step, first match wins: write the first clip, describe a clip with no prompt, generate a clip
// with no take, update a clip that is out of date, else add what happens next. busy: {number} while a clip
// generates. `index` is the clip the step is about.
export function nextStep({state, statusOf = () => null, busy = null, readOnly = false} = {}) {
  const boxes = state?.boxes ?? [];
  if (readOnly) return {kind: 'read_only', index: null, label: 'Read-only film', disabled: true};
  if (state && tracks.enabled(state)) return {kind: 'classic', index: null, label: 'Open in Classic', disabled: false};
  if (busy) {
    return {kind: 'generating', index: Number.isInteger(busy.number) ? busy.number - 1 : null,
      label: Number.isInteger(busy.number) ? `Generating clip ${busy.number}…` : 'Generating…', disabled: true};
  }
  if (model.isStarterBlankTimeline(state, statusOf)) {
    return {kind: 'write_first', index: 0, label: 'Write the first clip', disabled: false};
  }
  const states = boxes.map((box) => clipState(box, statusOf(box) ?? null));
  const step = (kind, made, label) => {
    const index = states.indexOf(made);
    return index < 0 ? null : {kind, index, label: `${label} clip ${index + 1}`, disabled: false};
  };
  return step('describe', 'empty', 'Describe') ?? step('generate', 'ready', 'Generate') ?? step('update', 'outdated', 'Update')
    ?? {kind: 'add', index: boxes.length - 1, label: 'Add what happens next', disabled: false};
}

// Generate all: every run the film still needs, as the core counts them (`remaining`). Offered when there are two
// or more, every clip is written, and nothing is generating.
export function allStep({state, remaining = 0, busy = null, readOnly = false} = {}) {
  const boxes = state?.boxes ?? [];
  const written = boxes.every((box) => box.imported === true || String(box.prompt ?? '').trim());
  const show = !readOnly && !busy && remaining >= 2 && written && !(state && tracks.enabled(state));
  return {show, count: remaining, label: `Generate all ${remaining}`,
    title: 'Generates every clip and bridge that has no take yet, in film order. Clips that are out of date keep their take.'};
}

// What Export video does now. 'download' carries the file; 'build' asks the host for the master; 'building' waits.
// attached: the film belongs to a project another workflow owns, which exports it.
export function exportStep(status, {attached = false} = {}) {
  const info = videoExport(status), video = exportedVideo(status);
  if (attached) return {kind: 'none', label: 'Export video', title: 'This film is exported from the project it is attached to.', disabled: true, file: null};
  if (!info || (!info.can_build && !info.ready && !info.building)) {
    return {kind: 'none', label: 'Export video', title: info?.error || 'Generate a clip first. Then the film can be exported.', disabled: true, file: null};
  }
  if (info.building && (info.building_quality === 'master' || !video)) {
    return {kind: 'building', label: 'Exporting…', title: 'The video is being put together.', disabled: true, file: null};
  }
  if (info.mode === 'full' && info.ready && !info.needs_master && video?.file) {
    return {kind: 'download', label: 'Download video', title: 'Download the finished film.', disabled: false, file: video.file};
  }
  return {kind: 'build', label: 'Export video', title: info.mode === 'full'
    ? 'Put the film together at full quality, then download it.'
    : 'Put together what is generated so far, then download it.', disabled: false, file: null};
}

// What the film bar's Play plays: the finished film, or as much of it as exists. canBuild: a preview can be made.
export function filmPlay(status) {
  const video = exportedVideo(status), info = videoExport(status);
  if (video?.file) {
    return {file: video.file, canBuild: false, label: video.partial || video.preview ? 'Play the film so far' : 'Play the film',
      title: video.preview ? `Plays the first ${video.preview.boxes} of ${video.preview.total} clips, joined.`
        : video.partial ? 'Plays the clips generated so far, with the source for the rest.' : 'Plays the whole film.'};
  }
  if (info?.building) return {file: null, canBuild: false, label: 'Putting the film together…', title: 'A preview is being made.'};
  if (info?.can_build) return {file: null, canBuild: true, label: 'Play the film', title: 'Puts a quick preview together and plays it.'};
  return {file: null, canBuild: false, label: 'Play the film', title: 'Generate a clip first. Then the film can play.'};
}
