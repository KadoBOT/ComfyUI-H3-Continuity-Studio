import test from 'node:test';
import assert from 'node:assert/strict';
import {editorOn, TimelineEditor} from './film_core_dom.mjs';
import {film, clip, hostOn} from '../js/film_core_helpers.mjs';
import {FilmCore, CORE_FIELDS} from '../../web/h3c_film_core.mjs?v=83e5baf236d2';
import * as model from '../../web/h3c_timeline_model.mjs';

test('an editor made without its constructor gets a core of its own on first use', () => {
  const editor = Object.create(TimelineEditor.prototype), host = {context: () => 39};
  Object.assign(editor, {state: model.parseState(film([clip('a')])), host, selected: 0});
  assert.equal(editor.core.state, editor.state);
  assert.equal(editor.core.host, host);
  editor.core.selected = 3;
  assert.equal(editor.selected, 3);
});

test('an editor given a core shares it and keeps no field of its own', () => {
  const host = hostOn(film([clip('a'), clip('b', {cut: true})]));
  const core = new FilmCore(host), editor = new TimelineEditor(host, core);
  assert.equal(editor.core, core);
  assert.equal(editor.state, core.state);
  for (const key of CORE_FIELDS) assert.equal(Object.hasOwn(editor, key), false, key);
  editor.selected = 1;
  assert.equal(core.box().id, 'b');
});

test('an editor built the old way still builds', () => {
  const {editor} = editorOn(film([clip('a')]));
  assert.equal(editor.state.boxes[0].id, 'a');
  assert.equal(editor.core instanceof FilmCore, true);
});

test('Classic draws what the core answers', () => {
  const {editor} = editorOn(film([clip('a'), clip('b', {cut: true})]));
  const same = () => {
    assert.equal(editor.summaryEl.textContent, editor.core.summary());
    assert.equal(editor.renderButton.textContent, editor.core.renderAllLabel());
    assert.equal(editor.renderButton.disabled, !editor.core.canRenderRemaining());
    assert.equal(editor.boxRenderButton.disabled, !editor.core.generateCheck().ok);
    assert.equal(editor.framesInput.max, String(editor.core.frameLimit()));
  };
  same();
  editor.setStatus({ok: true, message: 'All rendered.', boxes: [{id: 'a', status: 'done'}, {id: 'b', status: 'done'}]});
  same();
  editor.select(1);
  same();
});
