// One saved film per kind of thing Classic can make. Each says what it holds, so a test can check the fixture is
// what its name says before relying on it.
import {readFileSync} from 'node:fs';
import {film, clip} from '../js/film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';
import * as tracks from '../../web/h3c_tracks.mjs';
import * as videoLayers from '../../web/h3c_layers.mjs';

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
  {name: 'newer Studio', text: film([clip('a')], {requires: ['from-the-future-9']}),
    has: state => model.unknownFeatures(state).length === 1},
];
