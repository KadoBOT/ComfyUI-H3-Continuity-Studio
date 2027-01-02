import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkGroups, checkState, hasCheckIssue } from '../../web/h3c_check.mjs?v=aeb3a2cfcddf';


const base = {checked: '2026-11-04T07:40:00', model: null, problems: null};

test('holds read as lines and enable Retake', () => {
  const state = checkState({...base, holds: [{start_ms: 0, frames: 3, join: true}, {start_ms: 4167, frames: 12, join: false}]});
  assert.deepEqual(state.lines, ['Holds still: 3 frames at the join.', 'Holds still: 12 frames at 4.2 s.']);
  assert.equal(state.retake, true);
});

test('texture words arrive through drift words unchanged', () => {
  const state = checkState({...base, drift: {box: 'a', words: 'warmer and 30% grainier', texture: [1.3, 1, 1]}}, () => 1);
  assert.deepEqual(state.lines, ['Drift: warmer and 30% grainier than clip 1.']);
});

test('no holds and no drift: nothing to retake', () => {
  assert.equal(checkState({...base, holds: []}).retake, false);
});

test('quantitative continuity warnings suppress false clean message and enable Retake', () => {
  const check = {
    checked: '2026-11-28T10:15:00',
    model: 'qwen-vl',
    problems: [],
    continuity: {warnings: ['exposure jumped 5.2 L* darker from box 1']},
  };
  const state = checkState(check, () => 1);
  assert.equal(state.lines.includes('No problems found.'), false);
  assert.deepEqual(state.continuityWarnings, ['exposure jumped 5.2 L* darker from box 1']);
  assert.deepEqual(state.lines, ['Continuity: exposure jumped 5.2 L* darker from box 1.']);
  assert.equal(state.retake, true);
  assert.equal(hasCheckIssue(check), true);
  assert.equal(hasCheckIssue({...check, stale: true}), false);
});

test('checkGroups maps fx problems to Screen FX after entity groups', () => {
  const groups = checkGroups(
    {problems: [
      {about: 'fx', shot: 2, what: 'Dark corner vignette.'},
      {about: 'e1', shot: 1, what: 'Wrong jacket.'},
      {about: 'place', shot: 0, what: 'Rain vanished.'},
    ]},
    {entities: [{id: 'e1', name: 'Mara'}]},
    {entities: ['e1']},
  );
  assert.deepEqual(groups.map((g) => g.heading), ['Mara', 'Place', 'Screen FX']);
  assert.deepEqual(groups[2].items, ['Dark corner vignette (shot 2).']);
});

test('raw-stage audio and color warnings are labeled as raw clips and enable Retake', () => {
  const check = {
    checked: '2026-12-27T12:00:00',
    model: 'qwen-vl',
    problems: [],
    continuity: {
      stage: 'raw',
      raw: {
        stage: 'raw',
        issues: [
          {stage: 'raw', category: 'audio', kind: 'audio_loudness', message: 'audio loudness jumped 9.4 dB louder from box 1'},
          {stage: 'raw', category: 'audio', kind: 'audio_lag', message: 'audio overlap lag +18.5 ms from box 1'},
          {stage: 'raw', category: 'chroma', kind: 'chroma_shift', message: 'color/white-balance shifted warmer (dE_ab 11.2) from box 1'},
        ],
      },
    },
  };
  const state = checkState(check, () => 1);
  assert.equal(state.retake, true);
  assert.equal(hasCheckIssue(check), true);
  assert.deepEqual(state.lines, [
    'Audio seam (raw clips): audio loudness jumped 9.4 dB louder from box 1.',
    'Audio seam (raw clips): audio overlap lag +18.5 ms from box 1.',
    'Color seam (raw clips): color/white-balance shifted warmer (dE_ab 11.2) from box 1.',
  ]);
});

test('raw exposure warning resolved by stitched export blending clears active defect and Retake', () => {
  const check = {
    checked: '2026-12-27T12:10:00',
    model: 'qwen-vl',
    problems: [],
    continuity: {
      stage: 'export',
      raw: {
        stage: 'raw',
        issues: [
          {stage: 'raw', category: 'video', kind: 'exposure_jump', message: 'exposure jumped 6.1 L* brighter from box 1'},
        ],
      },
      export: {
        stage: 'export',
        status: 'ok',
        export_file: 'seq_full.mp4',
        issues: [],
        warnings: [],
        resolved_raw_warnings: ['exposure jumped 6.1 L* brighter from box 1'],
      },
      warnings: [],
    },
  };
  const state = checkState(check, () => 1);
  assert.equal(state.retake, false);
  assert.equal(hasCheckIssue(check), false);
  assert.deepEqual(state.continuityWarnings, []);
  assert.deepEqual(state.resolvedWarnings, ['exposure jumped 6.1 L* brighter from box 1']);
  assert.equal(state.lines.includes('No problems found.'), true);
  assert.equal(
    state.lines.includes('Resolved in stitched export: exposure jumped 6.1 L* brighter from box 1.'),
    true,
  );
});

test('export-stage audio click and chroma shift defects surface as stitched export warnings', () => {
  const check = {
    checked: '2026-12-27T12:20:00',
    model: null,
    export_only: true,
    problems: null,
    continuity: {
      stage: 'export',
      export: {
        stage: 'export',
        status: 'ok',
        export_file: 'seq_full.mp4',
        issues: [
          {stage: 'export', category: 'audio', kind: 'audio_click', message: 'audio click at seam (sample jump 0.62) from box 1'},
          {stage: 'export', category: 'chroma', kind: 'chroma_shift', message: 'color/white-balance shifted cooler (dE_ab 9.5) from box 1'},
        ],
        warnings: [
          'audio click at seam (sample jump 0.62) from box 1',
          'color/white-balance shifted cooler (dE_ab 9.5) from box 1',
        ],
        resolved_raw_warnings: [],
      },
      warnings: [
        'audio click at seam (sample jump 0.62) from box 1',
        'color/white-balance shifted cooler (dE_ab 9.5) from box 1',
      ],
    },
  };
  const state = checkState(check, () => 1);
  assert.equal(state.state, 'Export verified at 12:20 (seq_full.mp4).');
  assert.equal(state.retake, true);
  assert.equal(hasCheckIssue(check), true);
  assert.deepEqual(state.lines, [
    'Audio seam (stitched export): audio click at seam (sample jump 0.62) from box 1.',
    'Color seam (stitched export): color/white-balance shifted cooler (dE_ab 9.5) from box 1.',
  ]);
});

test('unavailable stitched export check renders informational note without triggering Retake', () => {
  const check = {
    checked: '2026-12-27T12:25:00',
    model: 'qwen-vl',
    problems: [],
    continuity: {
      stage: 'raw',
      raw: {stage: 'raw', issues: [], warnings: []},
      export: {stage: 'export', status: 'unavailable', reason: 'Export file has no audio stream', issues: [], warnings: []},
      warnings: [],
    },
  };
  const state = checkState(check, () => 1);
  assert.equal(state.retake, false);
  assert.equal(hasCheckIssue(check), false);
  assert.equal(state.lines.includes('Stitched export check unavailable: Export file has no audio stream.'), true);
});
