import test from 'node:test';
import assert from 'node:assert/strict';
import {coreOn, film, clip} from './film_core_helpers.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

const two = () => film([clip('a'), clip('b', {cut: true})]);

test('generateCheck names why a clip cannot be generated', () => {
  assert.deepEqual((({ok, why}) => ({ok, why}))(coreOn(two()).core.generateCheck()), {ok: true, why: ''});
  assert.equal(coreOn(two(), {hasVideo: () => false}).core.generateCheck().why, 'no_video_output');
  assert.equal(coreOn(film([clip('a')], {requires: ['from-the-future-9']})).core.generateCheck().why, 'read_only');
  const busy = coreOn(two()).core;
  busy.queuing = true;
  assert.equal(busy.generateCheck().why, 'busy');
  const seed = coreOn(two()).core;
  seed.setSeed('abc');
  assert.equal(seed.generateCheck().why, 'bad_seed');
  assert.equal(coreOn(film([])).core.generateCheck(), null);
});

test('a prompt that names a missing picture blocks Generate with the model\'s own words', () => {
  const text = film([clip('a', {prompt: 'She holds @image5.'})]);
  const {core} = coreOn(text);
  const expected = model.describeBox(core.state, 0, core.connectedSets(), 39).problems;
  assert.ok(expected.length > 0, 'the fixture has a problem');
  const check = core.generateCheck();
  assert.equal(check.why, 'problems');
  assert.deepEqual(check.problems, expected);
});

test('frameLimit is the model\'s limit for the clip', () => {
  const {core} = coreOn(two());
  assert.equal(core.frameLimit(0), model.limits(model.isFresh(core.state, 0), 39, model.maxFrames(core.state)).max);
  assert.equal(core.frameLimit(1), model.limits(model.isFresh(core.state, 1), 39, model.maxFrames(core.state)).max);
});

test('the render-all label and readiness follow the status', () => {
  const {core, host} = coreOn(two());
  assert.equal(core.renderAllLabel(), 'Render 2 remaining');
  assert.equal(core.canRenderRemaining(), true);
  core.setStatus({ok: true, message: 'All rendered.', boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}]});
  assert.equal(core.renderAllLabel(), 'Re-render all');
  assert.equal(core.canRenderRemaining(), true);
  assert.match(core.summary(), /^2 clips · .* · All rendered\.$/);
  host.isManaged = () => true;
  assert.equal(core.renderAllLabel(), 'All rendered');
  assert.equal(core.canRenderRemaining(), false);
});
