// The chrome both full-window views mount: the conflict banner, the sync notice and the film's name.
import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';

installDom();
const {ShellNotices, syncProjectName} = await import('../../web/h3c_shell_chrome.mjs');

test('the conflict banner shows its words and runs the chosen answer once', () => {
  const notices = new ShellNotices(), calls = [];
  assert.equal(notices.conflictBanner.hidden, true);
  notices.showConflict({onKeepSaved: () => calls.push('keep'), onLoadWorkflow: () => calls.push('load')});
  assert.equal(notices.conflictBanner.hidden, false);
  assert.equal(notices.conflictText.textContent, 'Saved draft differs from workflow.');
  assert.deepEqual([notices.keepSavedBtn.textContent, notices.loadWorkflowBtn.textContent], ['Keep saved draft', 'Load from workflow']);
  notices.keepSavedBtn.click();
  assert.deepEqual(calls, ['keep']);
  assert.equal(notices.conflictBanner.hidden, true);
  notices.keepSavedBtn.click();
  assert.deepEqual(calls, ['keep'], 'a hidden banner has forgotten its answers');
});

test('the conflict banner takes its own words and replaces the sync notice', () => {
  const notices = new ShellNotices(), calls = [];
  notices.showSync('Synced.');
  notices.showConflict({message: 'Project changed.', keepLabel: 'Load project edits', loadLabel: 'Keep my edits',
    onLoadWorkflow: () => calls.push('load')});
  assert.equal(notices.syncNoticeBanner.hidden, true);
  assert.deepEqual([notices.conflictText.textContent, notices.keepSavedBtn.textContent, notices.loadWorkflowBtn.textContent],
    ['Project changed.', 'Load project edits', 'Keep my edits']);
  notices.loadWorkflowBtn.click();
  assert.deepEqual(calls, ['load']);
});

test('the sync notice says what was loaded, and dismissing it tells the caller', () => {
  const notices = new ShellNotices(), calls = [];
  notices.showSync({title: 'Biscuit', clipCount: 1}, {onDismiss: () => calls.push('dismissed')});
  assert.equal(notices.syncNoticeText.textContent, 'Updated externally (“Biscuit” · 1 clip) — synced.');
  assert.equal(notices.syncNoticeBanner.hidden, false);
  notices.syncNoticeDismissBtn.click();
  assert.deepEqual(calls, ['dismissed']);
  assert.equal(notices.syncNoticeBanner.hidden, true);
  notices.showSync({clipCount: 3});
  assert.equal(notices.syncNoticeText.textContent, 'Updated externally (3 clips) — synced.');
  notices.showSync('  Loaded.  ');
  assert.equal(notices.syncNoticeText.textContent, 'Loaded.');
  notices.showSync('');
  assert.equal(notices.syncNoticeBanner.hidden, true);
});

test('the film name opens the library unless the film is attached to another project', () => {
  const trigger = document.createElement('button'), label = document.createElement('span'), chevron = document.createElement('span');
  syncProjectName({title: () => 'Biscuit film', sequenceName: () => 'seq'}, {button: trigger, label, chevron});
  assert.deepEqual([label.textContent, trigger.disabled, chevron.hidden, trigger.getAttribute('aria-haspopup')],
    ['Biscuit film', false, false, 'dialog']);
  syncProjectName({title: () => 'Attached', sequenceName: () => 'seq', project: {}}, {button: trigger, label, chevron});
  assert.deepEqual([label.textContent, trigger.disabled, chevron.hidden, trigger.getAttribute('aria-haspopup'), trigger.title],
    ['Attached', true, true, null, 'seq']);
});
