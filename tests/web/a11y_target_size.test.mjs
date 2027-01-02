import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const readWeb = (name) => fs.readFileSync(path.join(ROOT, 'web', name), 'utf8');

test('Studio defines shared 24px target-size tokens and applies them to compact buttons', () => {
  const css = readWeb('h3c_studio.mjs');
  assert.match(css, /\.h3cx-studio\{[^}]*--h3c-target-min:\s*24px/i);
  assert.match(css, /\.h3cx-studio\{[^}]*--h3c-target-coarse:\s*44px/i);
  assert.match(css, /\.h3cx-studio\{[^}]*--h3c-target-gap:\s*4px/i);

  assert.match(css, /\.h3cx-beat-cast\s+\.h3ct-button\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(css, /\.h3cx-links\.h3cx-pin-menu\s+\.h3ct-button\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(css, /\.h3cx-sync-notice-dismiss\s*\{[^}]*min-height:\s*22px\s*!important/i);
});

test('Compact controls across audited modules use --h3c-target-min with 24px fallback and no <24px !important locks', () => {
  const idea = readWeb('h3c_idea_images.mjs');
  assert.match(idea, /\.h3ci-actions\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)/i);
  assert.match(idea, /\.h3ci-corner-btn[^{]*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(idea, /\.h3ci-corner-btn::before\{[^}]*width:\s*20px[^}]*height:\s*20px/i);

  const transport = readWeb('h3c_transport.mjs');
  assert.match(transport, /\.h3c-tr-range-clear\s*\{[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(transport, /\.h3c-tr-range-clear\s*\{[^}]*!important/i);
  assert.match(transport, /@media\s*\(pointer:\s*coarse\)\s*\{[\s\S]*\.h3c-tr-range-clear\s*\{[^}]*min-width:\s*var\(--h3c-target-coarse,\s*44px\)[^}]*min-height:\s*var\(--h3c-target-coarse,\s*44px\)/i);

  const camera = readWeb('h3c_camera_picker.mjs');
  assert.match(camera, /\.h3cam-search\{[^}]*padding:\s*0\s+calc\(var\(--h3c-target-min,\s*24px\)\s*\+\s*10px\)\s+0\s+30px/i);
  assert.match(camera, /\.h3cam-search-clear\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);

  const promptForm = readWeb('h3c_prompt_form.mjs');
  assert.match(promptForm, /\.h3pf-row-actions\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)/i);
  assert.match(promptForm, /\.h3pf-icon-btn\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);

  const track = readWeb('h3c_track_editor.mjs');
  assert.match(track, /\.h3ct-track-head\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)/i);
  assert.match(track, /\.h3ct-independent\s+\.h3ct-lane-header\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)/i);
  assert.match(track, /\.h3ct-lane-action\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(track, /\.h3ct-track-clip\s+\.h3ct-handle\{[^}]*width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i);

  const expanded = readWeb('h3c_expanded_timeline.mjs');
  assert.match(expanded, /\.h3cet-hover-play-btn\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(expanded, /\.h3cet-edge-handle\s*\{[^}]*width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i);

  const sceneMap = readWeb('h3c_scene_map_editor.mjs');
  assert.match(sceneMap, /\.h3csm\s+button\.h3csm-swatch\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(sceneMap, /\.h3csm-swatch\{[^}]*!important/i);
});

test('Timeline handles and markers keep 24px outer hit boxes without clip-path or rotate on host', () => {
  const tl = readWeb('h3c_timeline_editor.mjs');

  const playheadRule = /\.h3ct-playhead-handle\s*\{[^}]*\}/.exec(tl)?.[0] ?? '';
  assert.match(playheadRule, /width:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(playheadRule, /height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(playheadRule, /clip-path:/i);
  assert.match(tl, /\.h3ct-playhead-handle::after\s*\{[^}]*clip-path:\s*polygon\(/i);

  const markerRule = /\.h3ct-marker\s*\{[^}]*\}/.exec(tl)?.[0] ?? '';
  assert.match(markerRule, /width:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(markerRule, /height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(markerRule, /transform:\s*rotate\(/i);
  assert.match(tl, /\.h3ct-marker::after\s*\{[^}]*transform:\s*translate\(-50%,\s*-50%\)\s*rotate\(45deg\)/i);

  assert.match(tl, /\.h3ct-fade-handle\s*\{[^}]*min-width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i);
  assert.match(tl, /\.h3ct-audio-handle\s*\{[^}]*width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i);
  assert.match(tl, /\.h3ct-handle\s*\{[^}]*width:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i);
  assert.match(tl, /\.h3ct-seam-handle\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(tl, /\.h3ct-tile-relink\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(tl, /\.h3ct-audio-clip\s+\.h3ct-tile-relink\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.doesNotMatch(tl, /\.h3ct-tile-relink\s*\{[^}]*!important/i);
  const et = readWeb('h3c_expanded_timeline.mjs');
  assert.match(et, /\.h3cet-audio-relink-btn\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
});

test('Shared theme checkboxes and Paste Attributes link buttons enforce 24px targets with forced-colors fallback', () => {
  const theme = readWeb('h3c_theme.mjs');
  const cbSelector = /:is\(\.h3ct-root,\s*\.h3ct-bulk-panel,\s*\.h3cx-studio,\s*\.h3cx-export-dialog,\s*\.h3cb-paste-dialog,\s*\.h3csm\)\s+input\[type="checkbox"\]/;
  assert.match(theme, new RegExp(`${cbSelector.source}(?:,[^{]*)?\\s*\\{[^}]*min-width:\\s*var\\(--h3c-target-min,\\s*24px\\)[^}]*min-height:\\s*var\\(--h3c-target-min,\\s*24px\\)`, 'i'));
  assert.match(theme, new RegExp(`${cbSelector.source}:checked::before(?:,[^{]*)?\\s*\\{`, 'i'));
  assert.match(theme, new RegExp(`${cbSelector.source}:indeterminate::before(?:,[^{]*)?\\s*\\{`, 'i'));
  assert.match(theme, /@media\s*\(forced-colors:\s*active\)\s*\{[\s\S]*appearance:\s*auto;[\s\S]*::before(?:,[^{]*)?\s*\{[^}]*content:\s*none;/i);

  const sceneMap = readWeb('h3c_scene_map_editor.mjs');
  assert.match(sceneMap, /ensureThemeStyle\(\)/);

  const bulk = readWeb('h3c_bulk_inspector.mjs');
  assert.match(bulk, /\.h3cb-paste-link\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
});

test('Shared 24px target utility classes in h3c_theme.mjs are applied to secondary Studio surfaces', () => {
  const theme = readWeb('h3c_theme.mjs');
  assert.match(theme, /\.h3c-target-24\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(theme, /\.h3c-checkbox-target\s*\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(theme, /\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\]\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(theme, /\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\]::before\s*\{[^}]*width:\s*16px;[^}]*height:\s*16px;[^}]*border:\s*1\.5px\s+solid\s+var\(--h3c-border-control,\s*#6b768c\)/i);
  assert.match(theme, /\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\]:checked::before\s*\{[^}]*data:image\/svg\+xml/i);
  assert.match(theme, /\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\]:indeterminate::before\s*\{[^}]*data:image\/svg\+xml/i);
  assert.doesNotMatch(theme, /\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\]:checked::after/i);
  assert.match(theme, /@media\s*\(forced-colors:\s*active\)\s*\{[\s\S]*\.h3c-checkbox-target\s*>\s*input\[type="checkbox"\][\s\S]*appearance:\s*auto;[\s\S]*content:\s*none;[\s\S]*opacity:\s*1;/i);

  const camera = readWeb('h3c_camera_picker.mjs');
  assert.match(camera, /el\('button',\s*'h3cam-slot-rm h3c-target-24'/);
  assert.match(camera, /el\('button',\s*'h3c-target-24',\s*'×'\)/);
  assert.match(camera, /el\('label',\s*'h3cam-overlap h3c-checkbox-target'\)/);

  const patch = readWeb('h3c_patch_inspector.mjs');
  assert.match(patch, /ensureThemeStyle\(\)/);
  assert.match(patch, /el\('label',\s*'h3cp-field-inline h3c-checkbox-target'\)/);

  const refs = readWeb('h3c_reference_switches.mjs');
  assert.match(refs, /ensureThemeStyle\(\)/);
  assert.match(refs, /enable\.className\s*=\s*'h3cr-enable h3c-checkbox-target'/);
  assert.match(refs, /control\.className\s*=\s*'h3cr-card-act h3c-target-24'/);
  assert.match(refs, /\.h3cr-card-act,[\s\S]*width:\s*var\(--h3c-target-min,\s*24px\);\s*height:\s*var\(--h3c-target-min,\s*24px\)/i);
});

test('Audio mix Mute/Solo, gain bar, and fade handles meet 24px minimum target size and WCAG 1.4.3 contrast in Compact and Expanded Timelines', () => {
  const tl = readWeb('h3c_timeline_editor.mjs');
  const expanded = readWeb('h3c_expanded_timeline.mjs');
  const studio = readWeb('h3c_studio.mjs');

  for (const [label, css] of [['Compact Timeline', tl], ['Expanded Timeline', expanded]]) {
    assert.match(css, /\.h3ct-audio-lane-btn\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)[^}]*height:\s*var\(--h3c-target-min,\s*24px\)/i, `${label} Mute/Solo >= 24x24px`);
    assert.match(css, /\.h3ct-audio-gain-bar\s*\{[^}]*left:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)[^}]*right:\s*min\(var\(--h3c-target-min,\s*24px\),\s*35%\)/i, `${label} gain bar clears 24px trim handles`);
    assert.match(css, /\.h3ct-audio-gain-bar\s*\{[^}]*height:\s*var\(--h3c-target-min,\s*24px\)/i, `${label} gain bar >= 24px tall`);
    assert.match(css, /\.h3ct-audio-gain-bar::after\s*\{[^}]*height:\s*2px/i, `${label} gain bar visual line stays 2px`);
    assert.match(css, /\.h3ct-audio-fade-handle\s*\{[^}]*width:\s*var\(--h3c-target-min,\s*24px\)[^}]*height:\s*var\(--h3c-target-min,\s*24px\)/i, `${label} fade handles >= 24x24px`);
    assert.match(css, /\.h3ct-audio-fade-handle::after\s*\{[^}]*width:\s*8px[^}]*height:\s*8px/i, `${label} fade handles keep compact 8x8px visual indicator`);
  }

  // Compact Timeline layout, isolation, multi-track delete height, and non-opacity contrast
  assert.match(tl, /\.h3ct-audio-lane\s*\{[^}]*height:\s*48px/i);
  assert.match(tl, /\.h3ct-audio-lane-head\s*\{[^}]*position:\s*sticky[^}]*left:\s*0/i);
  assert.match(tl, /\.h3ct-lane\.h3ct-has-audio-head\s*>\s*\.h3ct-track::before\s*\{[^}]*position:\s*sticky[^}]*left:\s*0/i);
  assert.match(tl, /\.h3ct-audio-clip\s*\{[^}]*isolation:\s*isolate/i);
  assert.match(tl, /\.h3ct-audio-lane-head\s+\.h3ct-lane-header\.in-audio-head\s*\{[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  const compactMutedRule = /\.h3ct-audio-clip\.disabled,\s*\.h3ct-audio-lane\.is-muted\s+\.h3ct-audio-clip,\s*\.h3ct-audio-lane\.is-dimmed\s+\.h3ct-audio-clip\s*\{[^}]*\}/.exec(tl)?.[0] ?? '';
  assert.ok(compactMutedRule, 'Compact Timeline muted/dimmed/disabled clip rule exists');
  assert.doesNotMatch(compactMutedRule, /opacity:/i);
  assert.match(compactMutedRule, /background:\s*#1f272b/i);
  assert.match(compactMutedRule, /border-color:\s*#5c7078/i);
  assert.match(compactMutedRule, /border-style:\s*dashed/i);
  assert.match(tl, /\.h3ct-audio-lane\.is-dimmed\s+\.h3ct-audio-label\s*\{[^}]*color:\s*#d7e2e6/i);

  // Expanded Timeline layout and non-opacity contrast
  assert.match(expanded, /\.h3cet-audio-lane\s*\{[^}]*height:\s*48px/i);
  assert.match(expanded, /\.h3cet-audio-lane-head\s*\{[^}]*height:\s*48px/i);
  assert.doesNotMatch(expanded, /\.h3cet-audio-lane-head\.is-muted\s+\.h3cet-audio-rail-slot[^{]*\{[^}]*opacity:/i);
  const expandedMutedRule = /\.h3cet-audio-clip\.is-disabled,\s*\.h3cet-audio-lane\.is-muted\s+\.h3cet-audio-clip,\s*\.h3cet-audio-lane\.is-dimmed\s+\.h3cet-audio-clip\s*\{[^}]*\}/.exec(expanded)?.[0] ?? '';
  assert.ok(expandedMutedRule, 'Expanded Timeline muted/dimmed/disabled clip rule exists');
  assert.doesNotMatch(expandedMutedRule, /opacity:/i);
  assert.match(expandedMutedRule, /background:\s*#1f272b/i);
  assert.match(expandedMutedRule, /border-color:\s*#5c7078/i);
  assert.match(expandedMutedRule, /border-style:\s*dashed/i);
  assert.match(expanded, /\.h3cet-audio-lane\.is-dimmed\s+\.h3cet-audio-meta\s*\{[^}]*color:\s*#d7e2e6/i);

  // Mobile Studio rules keep video track aligned with 68px audio head and prevent M/S clipping
  assert.match(studio, /\.h3cx-track\s+\.h3ct-lane\.h3ct-has-audio-head\s*>\s*\.h3ct-track\s*\{[^}]*min-width:\s*calc\(var\(--h3cx-track-width,\s*480px\)\s*-\s*var\(--h3ct-track-head,\s*68px\)\)/i);
  assert.match(studio, /\.h3cx-studio\s+\.h3ct-audio-lane-btn\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)[^}]*padding:\s*0/i);
});

test('Stage annotations and PatchInspector box chips meet WCAG 2.2 focus-visible, AA contrast, and 24px target rules', () => {
  const sa = readWeb('h3c_stage_annotations.mjs');
  assert.match(sa, /ensureThemeStyle\(\)/);
  assert.match(sa, /ensureFocusStyle\(\)/);
  assert.match(sa, /@media\s*\(forced-colors:\s*active\)\s*\{[\s\S]*\.h3csa-box\.h3csa-selected\s*\{[^}]*border-color:\s*Highlight[^}]*outline:\s*2px\s+solid\s+Highlight/i);

  const boxRule = /\.h3csa-box\s*\{[^}]*\}/.exec(sa)?.[0] ?? '';
  assert.ok(boxRule, '.h3csa-box rule exists');
  assert.doesNotMatch(boxRule, /outline:\s*none/i);

  assert.match(
    sa,
    /\.h3csa-box:focus-visible,\s*\.h3csa-handle:focus-visible,\s*\.h3csa-btn:focus-visible,\s*\.h3csa-note:focus-visible\s*\{[^}]*outline:\s*var\(--h3c-focus-width,\s*2px\)\s+solid\s+var\(--h3c-focus-color,\s*#8fbcff\)[^}]*outline-offset:\s*var\(--h3c-focus-offset,\s*1px\)[^}]*box-shadow:\s*0\s+0\s+0\s+3px\s+rgba\(16,\s*18,\s*24,\s*0\.85\)/i,
  );

  const badgeRule = /\.h3csa-badge\s*\{[^}]*\}/.exec(sa)?.[0] ?? '';
  assert.match(badgeRule, /color:\s*#0b0e14/i);

  const handleRule = /\.h3csa-handle\s*\{[^}]*\}/.exec(sa)?.[0] ?? '';
  assert.match(handleRule, /width:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(handleRule, /height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(handleRule, /background:\s*transparent/i);
  assert.match(sa, /\.h3csa-handle::after\s*\{[^}]*width:\s*10px;[^}]*height:\s*10px;/i);

  const patch = readWeb('h3c_patch_inspector.mjs');
  assert.match(patch, /\.h3cp-box-chip\s*\{[^}]*gap:\s*var\(--h3c-target-gap,\s*4px\)/i);
  assert.match(patch, /\.h3cp-box-chip-btn\s*\{[^}]*display:\s*inline-block[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)[^}]*text-overflow:\s*ellipsis/i);
  assert.match(patch, /\.h3cp-box-remove\s*\{[^}]*min-width:\s*var\(--h3c-target-min,\s*24px\)[^}]*min-height:\s*var\(--h3c-target-min,\s*24px\)/i);
  assert.match(patch, /el\('button',\s*'h3cp-box-remove h3c-target-24',\s*'×'\)/);
});
