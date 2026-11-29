import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {exportedVideo} from '../../web/h3c_partial_video.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const timelineSrc = fs.readFileSync(path.join(root, 'web/h3c_timeline.js'), 'utf8');
const storyShimSrc = fs.readFileSync(path.join(root, 'web/h3c_story.js'), 'utf8');

test('exportedVideo preserves status.partial_video.clock instead of hardcoding null', () => {
  const clock = [[0, 107, 0, 1], [107, 107, 107, 1]];
  const withClock = exportedVideo({
    partial_video: {file: {filename: 'seq_partial.mp4', subfolder: 'h3_sequences/seq', type: 'output'}, rendered: 1, boxes: 2, clock},
  });
  assert.deepEqual(withClock.clock, clock);

  const withoutClock = exportedVideo({
    partial_video: {file: {filename: 'seq_partial.mp4', subfolder: 'h3_sequences/seq', type: 'output'}, rendered: 1, boxes: 2},
  });
  assert.equal(withoutClock.clock, null);
});

test('H3C_Story shim openStudio shows toast/note when unlinked or linked to multiple timelines and skips non-HTTP base_url', () => {
  assert.match(storyShimSrc, /timelines\.length === 0/);
  assert.match(storyShimSrc, /toast\?\.add\?\.\(/);
  assert.match(storyShimSrc, /this\.statusNote\.hidden = false/);
  assert.match(storyShimSrc, /validBaseUrl = \/\^https\?:\\\/\\\/\/i\.test\(base_url\)/);
});

test('TimelineHost forwards 5th layer arg in queue callback', () => {
  assert.match(timelineSrc, /queue:\s*\(count,\s*box,\s*bridge,\s*receipt,\s*layer\)\s*=>\s*this\.queue\(count,\s*box,\s*bridge,\s*receipt,\s*layer\)/);
});

test('TimelineHost fixes Studio open stale status race and legacy migration reload/schedule', () => {
  assert.match(timelineSrc, /migrateLegacyStoryOnce\([\s\S]*?this\.writeTimeline\(stringifyJSON\(doc\),\s*false,\s*true\);[\s\S]*?this\.editor\.load\(\);[\s\S]*?this\.saved\.changed\(\);[\s\S]*?this\.schedule\(0\);/);
  assert.match(timelineSrc, /_isStatusInFlightForCurrent\(\)/);
  assert.match(timelineSrc, /if \(unchanged\(\)\) \{[\s\S]*?this\.editor\.setStatus\(status\);[\s\S]*?\} else \{[\s\S]*?this\.editor\.markStale\(\);[\s\S]*?this\.schedule\(0\);[\s\S]*?\}/);
  assert.match(timelineSrc, /openStudio\([\s\S]*?ensureFreshStatus/);
});

test('TimelineHost prevents read-only selection/connection events from firing no-op disk saves', () => {
  assert.match(timelineSrc, /this\.hook\('onConnectionsChange',\s*\(\)\s*=>\s*\{[\s\S]*?this\.editor\.markStale\(\);[\s\S]*?this\.schedule\(\);[\s\S]*?this\.showProgress\(\);[\s\S]*?\}\);/);
  assert.match(timelineSrc, /canonicalJson\(last\.timeline \?\? \{\}\) === canonicalJson\(payload\.timeline \?\? \{\}\)/);
});

test('TimelineHost skips invalid non-HTTP legacy base_url preset labels during migration', () => {
  assert.match(timelineSrc, /rawAi\.base_url && !\/\^https\?:\\\/\\\/\/i\.test\(String\(rawAi\.base_url\)\.trim\(\)\)/);
  assert.match(timelineSrc, /delete rawAi\.base_url;/);
});

test('TimelineHost eliminates brand-new 404s, gates 4s poll to open Studio, and coalesces project load & still instructions', () => {
  assert.match(timelineSrc, /existingProjectId\(\)/);
  assert.match(timelineSrc, /if \(!existingId\) \{[\s\S]*?return Promise\.resolve\(\);/);
  assert.match(timelineSrc, /openStudio\([\s\S]*?this\.saved\?\.hasPersistedProject\?\.\(\)/);
  assert.match(timelineSrc, /isStudioOpenForHost\s*=\s*\(\)\s*=>/);
  assert.match(timelineSrc, /if \(!covered\) \{[\s\S]*?host\.saved\?\.syncPolling\?\.\(\)/);
  assert.match(timelineSrc, /inFlightProjectLoads = new Map\(\)/);
  assert.match(timelineSrc, /cachedStillPromptInstructions/);
  assert.match(timelineSrc, /stillPromptInstructionsPromise/);
});

test('TimelineHost sequenceName falls back to project sequence, passes project_id, and makes check cancellable with busy guard & WS listener', () => {
  assert.match(timelineSrc, /sequenceName\(\)\s*\{[\s\S]*?this\.project\?\.project\?\.sequence/);
  assert.match(timelineSrc, /get projectId\(\)/);
  assert.match(timelineSrc, /runStoryOutline\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /runStoryExpand\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /runStoryRipple\([\s\S]*?project_id:\s*this\.projectId/);
  assert.match(timelineSrc, /Boolean\(this\.checkJob\)/);
  assert.match(timelineSrc, /node\.h3cTimeline\?\.checkJob/);
  assert.match(timelineSrc, /this\.checkAbort = abort/);
  assert.match(timelineSrc, /const ids = \[this\.storyJob\?\.id, this\.checkJob\?\.id\]\.filter\(Boolean\)/);
  assert.match(timelineSrc, /showActivity\(\{text: view\?\.progress \|\| 'Checking clip continuity…', onStop\}\)/);
  assert.match(timelineSrc, /api\.addEventListener\('h3c-story'/);
});

test('TimelineHost canvas conflict actions use CSS class instead of inline display:inline-flex', () => {
  assert.doesNotMatch(timelineSrc, /choices\.style\.cssText\s*=\s*'display:inline-flex/);
  assert.match(timelineSrc, /choices\.className\s*=\s*'h3ct-conflict-actions'/);
  assert.match(timelineSrc, /keepBtn\.className\s*=\s*'h3ct-button/);
  assert.match(timelineSrc, /loadBtn\.className\s*=\s*'h3ct-button'/);
});
