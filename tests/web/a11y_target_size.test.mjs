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
  assert.doesNotMatch(tl, /\.h3ct-tile-relink\s*\{[^}]*!important/i);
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

