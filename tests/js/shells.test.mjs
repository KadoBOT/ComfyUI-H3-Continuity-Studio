import test from 'node:test';
import assert from 'node:assert/strict';
import {INTERFACE_KEY, IDLE, interfaceFor, rememberInterface, rememberedInterface, shownShell} from '../../web/h3c_shells.mjs';

const storage = (values = {}) => ({getItem: key => values[key] ?? null, setItem: (key, value) => { values[key] = value; }, values});

test('a Classic page asked for opens Classic whatever is remembered', () => {
  assert.equal(interfaceFor({page: 'story', remembered: 'canvas', blank: true}), 'classic');
  assert.equal(interfaceFor({page: 'box', remembered: 'canvas'}), 'classic');
});

test('an interface named by the caller wins over the page and the memory', () => {
  assert.equal(interfaceFor({page: 'box', asked: 'canvas', remembered: 'classic'}), 'canvas');
  assert.equal(interfaceFor({asked: 'classic', remembered: 'canvas', blank: true}), 'classic');
  assert.equal(interfaceFor({asked: 'nonsense', remembered: 'canvas'}), 'canvas');
});

test('otherwise the interface used last opens', () => {
  assert.equal(interfaceFor({remembered: 'canvas'}), 'canvas');
  assert.equal(interfaceFor({remembered: 'classic', blank: true}), 'classic');
});

test('with nothing remembered a blank film opens in Canvas and a film with content in Classic', () => {
  assert.equal(interfaceFor({blank: true}), 'canvas');
  assert.equal(interfaceFor({blank: false}), 'classic');
  assert.equal(interfaceFor(), 'classic');
});

test('the choice is kept in the browser and survives a storage that refuses', () => {
  const kept = storage();
  assert.equal(rememberedInterface(kept), null);
  rememberInterface(kept, 'canvas');
  assert.equal(kept.values[INTERFACE_KEY], 'canvas');
  assert.equal(rememberedInterface(kept), 'canvas');
  rememberInterface(kept, 'nonsense');
  assert.equal(rememberedInterface(kept), 'canvas');
  assert.equal(rememberedInterface(storage({[INTERFACE_KEY]: 'other'})), null);
  const refusing = {getItem() { throw Error('no'); }, setItem() { throw Error('no'); }};
  assert.equal(rememberedInterface(refusing), null);
  assert.doesNotThrow(() => rememberInterface(refusing, 'classic'));
  assert.equal(rememberedInterface(null), null);
});

test('the host tells Canvas while it shows, else the Classic Studio if it was built, else nothing', () => {
  const canvas = {kind: 'canvas', root: {hidden: false}}, classic = {kind: 'classic', root: {hidden: true}};
  assert.equal(shownShell({canvas, classic}), canvas);
  canvas.root.hidden = true;
  assert.equal(shownShell({canvas, classic}), classic);
  assert.equal(shownShell({canvas, classic: null}), IDLE);
  assert.equal(shownShell(), IDLE);
});

test('with no view built every notification is dropped', () => {
  assert.equal(IDLE.host, null);
  assert.equal(IDLE.root.hidden, true);
  for (const name of ['close', 'refresh', 'refreshHistory', 'restoreSnapshot', 'syncSaveStatus', 'showConflictBanner',
    'hideConflictBanner', 'showSyncNotice', 'hideSyncNotice', 'showActivity', 'hideActivity', 'onProjectSwitched',
    'onExternalProjectSynced']) assert.equal(IDLE[name](), undefined, name);
  assert.equal(IDLE.snapshot(), null);
});
