// One saved film per kind of thing Classic can make. Each says what it holds, so a test can check the fixture is
// what its name says before relying on it.
import {readFileSync} from 'node:fs';
import {film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as videoLayers from '../../web/h3c_layers.mjs';
import {createEmptyPromptSpec, compilePromptSpec} from '../../web/h3c_prompt_spec.mjs';

function structuredPromptFilm() {
  const spec = createEmptyPromptSpec({advanced: true});
  spec.shots[0].composition.framing = 'Medium close-up';
  spec.shots[0].camera_chain.movement = 'Dolly in';
  spec.shots[0].camera_chain.secondary_movement = 'Orbit left';
  spec.shots[0].action_chain.primary_action = 'She sets the teacup down on the counter.';
  return JSON.stringify({
    version: 1,
    requires: ['structured-prompts-1'],
    boxes: [{
      id: 'a', frames: 73, exact: true, seed: 7, cut: true,
      prompt: compilePromptSpec(spec),
      prompt_spec: spec,
    }],
  });
}

function unifiedBridgesFilm() {
  return JSON.stringify({
    version: 1,
    requires: ['join-bridges-1'],
    boxes: [
      {id: 'a', frames: 73, exact: true, seed: 7, cut: true, prompt: 'Wide kitchen.'},
      {id: 'b', frames: 73, exact: true, seed: 8, cut: true, prompt: 'Close on hands.'},
      {id: 'c', frames: 73, exact: true, seed: 9, cut: true, prompt: 'Doorway.'},
    ],
    bridges: [
      {
        before: 'b', mode: 'flf2va', frames: 29, seed: 11, prompt: 'Bridge one.',
        camera: {movement: 'Push in', secondary_movement: 'Tilt up'},
        seam_mode: 'motion_blur', audio_mode: 'keep_original',
      },
      {
        before: 'c', mode: 'edit', left: 7, right: 8, seed: 12, prompt: 'In-place seam.',
        seam_mode: 'rack_focus', audio_mode: 'regenerate', bypass: false,
      },
    ],
  });
}

// The film the browser checks open: the same document as DOC in tests/browser/studio_fixture.py.
const SECOND_VIDEO = {id: 'b2v1', seed: 5101, prompt: 'Close on her hands.', first: '', last: '', previews: [],
  memory: 'off', memories: [], dialogue: 'cues'};
const SEVERAL_VIDEOS = JSON.stringify({version: 1, prompt: '', requires: ['video-layers-1'], boxes: [
  {id: 'a1', frames: 48, exact: true, prompt: 'The street.', seed: 7, cut: false},
  {id: 'b2', frames: 90, exact: true, prompt: 'Wide on the kitchen.', seed: 1, cut: true, layers: [SECOND_VIDEO],
    switch: {cuts: [{at: 27, to: 'b2v1'}], fade: 6, sound: 'screen'}},
  {id: 'c3', frames: 48, exact: true, prompt: 'The door.', seed: 2, cut: true}]});

function imported() {
  const state = model.parseState(film([clip('a')]));
  model.addImportedBox(state, {frames: 48, importName: 'x.mp4'});
  return model.serialize(state);
}

export const FILMS = [
  {name: 'plain', text: film([clip('a'), clip('b')]), has: state => state.boxes.length === 2},
  {name: 'cut and new scene',
    text: film([clip('a'), clip('b', {cut: true}), clip('c', {cut: true, new_scene: true})]),
    has: state => model.joinKind(state.boxes[2]) === 'new_scene'},
  {name: 'transition', text: film([clip('a'), clip('b', {join: {kind: 'transition', note: ''}})]),
    has: state => model.joinKind(state.boxes[1]) === 'transition'},
  {name: 'bridge',
    text: film([clip('a'), clip('b', {cut: true})], {bridges: [{before: 'b', frames: 29, seed: 7, prompt: 'Bridge.'}]}),
    has: state => model.keptBridges(state).length === 1},
  {name: 'lanes', text: readFileSync(new URL('../fixtures/timeline_tracks.json', import.meta.url), 'utf8'),
    has: state => tracks.enabled(state)},
  {name: 'several videos', text: SEVERAL_VIDEOS, has: state => videoLayers.hasLayers(state)},
  {name: 'range fix',
    text: film([clip('a', {patches: [{id: 'p1', kind: 'ai_chunk', in_frame: 30, out_frame: 80}]})]),
    has: state => model.hasClipEdits(state)},
  {name: 'trim', text: film([clip('a', {trim_in: 10, trim_out: 60})]), has: state => model.hasClipEdits(state)},
  {name: 'imported', text: imported(), has: state => model.isImported(state, 1)},
  {name: 'structured prompt and camera', text: structuredPromptFilm(),
    has: state => Boolean(state.boxes[0]?.prompt_spec?.shots?.[0]?.camera_chain?.secondary_movement)},
  {name: 'unified bridges (flf2va and edit)', text: unifiedBridgesFilm(),
    has: state => state.bridges?.length === 2 && model.isFlf2vaBridge(state.bridges[0]) && model.isEditBridge(state.bridges[1])},
  {name: 'newer Studio', text: film([clip('a')], {requires: ['from-the-future-9']}),
    has: state => model.unknownFeatures(state).length === 1},
];
