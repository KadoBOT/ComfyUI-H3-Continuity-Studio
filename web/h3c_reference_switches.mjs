// Shared controls; the linked Timeline owns the saved reference selection.
import { setAccessibleLabel } from './h3c_dom.mjs?v=59dbfd6fe908';
import { decorateIcon, icon } from './h3c_icons.mjs?v=614983894ecd';
import { ensureThemeStyle } from './h3c_theme.mjs?v=51de5e61ad5a';
import { CACHED_REF_COPY, OPTIONAL_SOCKET_COPY } from './h3c_copy.mjs?v=57ebc74834cd';
import { REFERENCE_SOCKET_GROUPS, isCanvasWiredRef } from './h3c_timeline_sockets.mjs?v=ee9372d4ee7a';

const CSS = `
.h3cr-switches { min-width:0; padding:8px; border:1px solid var(--border-color,#343a46); border-radius:6px; }
.h3cr-switches > summary { cursor:pointer; font-weight:600; }
.h3cx-library .h3cr-switches > summary { display:none; }
.h3cr-hint { margin:6px 0; font-size:11px; color:#aab1bd; }
.h3cr-actions { display:flex; gap:6px; margin:8px 0; flex-wrap:wrap; }
.h3cr-actions button { min-height:var(--h3c-target-min,24px); padding:3px 8px; font:inherit; color:var(--h3b-text); background:var(--comfy-input-bg,var(--h3b-bg)); border:1px solid var(--border-color,var(--h3b-line)); border-radius:5px; cursor:pointer; }
.h3cr-actions button:hover { border-color:var(--h3c-state-active-border); }
.h3cr-reveal-more { margin-top:8px; padding-top:8px; border-top:1px solid var(--h3c-border-subtle); }
.h3cr-reveal-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px; margin:6px 0 2px; }
.h3cr-reveal-socket { min-width:0; min-height:var(--h3c-target-min,24px); padding:4px 8px; font-size:11px; line-height:1.25; text-align:center; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.h3cr-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(100%,104px),1fr)); gap:6px; }
.h3cr-card { position:relative; display:flex; flex-direction:column; min-width:0; overflow:hidden;
  border:1px solid #2c313c; border-radius:6px; background:#1a1c22; transition:border-color 120ms ease; }
.h3cr-card:hover { border-color:#5b84c9; }
.h3cr-card:has(input:checked) { border-color:#3d6bb8; }
.h3cr-card:focus-within { outline:2px solid #8fbcff; outline-offset:1px; }
.h3cr-media { position:relative; width:100%; aspect-ratio:4/3; background:#15171c; overflow:hidden; }
.h3cr-preview,
.h3cx-studio .h3cr-preview { position:relative; display:flex; width:100%; height:100%; min-height:0; padding:0 !important; border:0;
  color:inherit; align-items:center; justify-content:center; background:#15171c; cursor:pointer; }
.h3cr-kind { display:inline-flex; flex-direction:column; align-items:center; gap:3px; font-size:10px; color:#9aa3b2; }
.h3cr-kind svg { width:16px; height:16px; opacity:.75; }
.h3cr-preview img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
.h3cr-enable { position:absolute; top:4px; left:4px; z-index:2; display:inline-flex; align-items:center; justify-content:center;
  min-width:var(--h3c-target-min,24px); min-height:var(--h3c-target-min,24px); padding:3px; border-radius:999px; background:rgba(13,15,20,.82); border:1px solid rgba(255,255,255,.16);
  color:#dfe3ea; font-size:10px; line-height:1; cursor:pointer; box-sizing:border-box; }
.h3cr-enable.h3c-checkbox-target > input[type="checkbox"] { margin:-3px; color-scheme:dark; accent-color:var(--h3b-accent); cursor:pointer; }
.h3cr-card-actions { position:absolute; top:4px; right:4px; z-index:2; display:inline-flex; gap:var(--h3c-target-gap,4px);
  opacity:0; pointer-events:none; transition:opacity 120ms ease; }
.h3cr-card:hover .h3cr-card-actions,
.h3cr-card:focus-within .h3cr-card-actions { opacity:1; pointer-events:auto; }
.h3cr-card-act,
.h3cx-studio .h3cr-card-actions .h3cr-card-act.h3ci-button:not([role=tab]):has(>.h3ci-sr) {
  width:var(--h3c-target-min,24px); height:var(--h3c-target-min,24px); min-width:var(--h3c-target-min,24px); min-height:var(--h3c-target-min,24px); padding:0 !important; margin:0;
  display:inline-flex; align-items:center; justify-content:center; border-radius:50%;
  border:1px solid rgba(255,255,255,.2); background:rgba(13,15,20,.86); color:#dfe3ea; cursor:pointer;
  transition:background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.h3cr-card-act svg,
.h3cx-studio .h3cr-card-actions .h3cr-card-act.h3ci-button svg { width:11px; height:11px; flex:0 0 11px; }
.h3cr-card-act:hover:not(:disabled),
.h3cx-studio .h3cr-card-actions .h3cr-card-act.h3ci-button:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled) { background:#3d6bb8; border-color:#6b97e0; color:#fff; }
.h3cr-card-act:disabled { opacity:.35; cursor:default; }
.h3cr-group-head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; margin:8px 0 5px; }
.h3cr-group-head h3 { margin:0; font-size:12px; color:var(--h3c-text); }
.h3cr-slot { position:absolute; bottom:4px; left:4px; max-width:calc(100% - 8px); padding:1px 5px; border-radius:4px;
  background:rgba(10,13,19,.86); color:#e7edfa; font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  font-size:10px; font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; pointer-events:none; }
.h3cr-foot { display:flex; align-items:center; gap:4px; padding:4px 6px; min-width:0; background:#1a1c22; border-top:1px solid #262b36; }
.h3cr-title { flex:1 1 0; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:11px; color:#cdd4e0; }
.h3cr-replaced { flex:none; padding:0 4px; border-radius:3px; background:#252a33; border:1px solid #3a414d; font-size:9px; color:#aab1bd; }
@media (pointer: coarse) {
  .h3cr-card-actions { opacity:1; pointer-events:auto; }
}
`;

function inferUnwiredReferenceGroups(refs) {
  const wired = new Set();
  for (const ref of refs) {
    if (!isCanvasWiredRef(ref) || typeof ref.name !== 'string') continue;
    if (ref.name.startsWith('video_audio')) wired.add('video_audios');
    else if (ref.name.startsWith('video')) wired.add('videos');
    else if (ref.name.startsWith('audio')) wired.add('audios');
    else if (ref.name.startsWith('image')) wired.add('images');
  }
  return REFERENCE_SOCKET_GROUPS.filter((group) => !wired.has(group));
}

export function fillReferenceSwitches(root, refs, disabled, changed, {replace, restore, preview: showPreview, clearDescriptions, replacementProblem, revealReferences, revealSocket, unwiredGroups} = {}) {
  const element = (tag, text) => { const node = document.createElement(tag); if (text) node.textContent = text; return node; };
  ensureThemeStyle();
  if (!document.getElementById?.('h3cr-style')) {
    const style = element('style', CSS); style.id = 'h3cr-style'; document.head.append(style);
  }
  root.classList.add('h3cr-switches');
  const unique = [...new Map((refs ?? []).filter(ref => typeof ref?.name === 'string' && ref.name).map(ref => [ref.name, ref])).values()];
  const blocked = name => typeof name === 'string' && name.startsWith('video_audio') && disabled.includes(name.replace('video_audio', 'video'));
  const targetUnwiredGroups = Array.isArray(unwiredGroups)
    ? unwiredGroups.filter((group) => REFERENCE_SOCKET_GROUPS.includes(group))
    : inferUnwiredReferenceGroups(unique);
  const buildRevealGrid = (ariaLabel) => {
    const grid = element('div');
    grid.className = 'h3cr-reveal-grid';
    grid.setAttribute('role', 'group');
    grid.setAttribute('aria-label', ariaLabel);
    for (const group of targetUnwiredGroups) {
      const copy = OPTIONAL_SOCKET_COPY[group];
      if (!copy) continue;
      const revealBtn = element('button', copy.revealLabel);
      revealBtn.type = 'button';
      revealBtn.className = 'h3ct-button h3cr-reveal-socket';
      revealBtn.dataset.revealSocket = group;
      revealBtn.title = copy.revealTooltip;
      revealBtn.addEventListener('click', () => revealSocket(group));
      grid.append(revealBtn);
    }
    return grid;
  };
  root.replaceChildren(element('summary', 'References'));
  if(clearDescriptions&&unique.some(ref=>ref.name.startsWith('image'))) {
    const clear=element('button','Clear all cached descriptions');clear.type='button';clear.className='h3ct-button';
    clear.addEventListener('click',clearDescriptions);root.append(clear);
  }
  if (!unique.length) {
    const hint = element('p', 'Connect references to the linked Timeline to enable or disable them here.');
    hint.className = 'h3cr-hint';
    root.append(hint);
    if (typeof revealSocket === 'function' && targetUnwiredGroups.length) {
      root.append(buildRevealGrid('Reveal reference sockets'));
    } else if (typeof revealReferences === 'function') {
      const actions = element('div');
      actions.className = 'h3cr-actions';
      const revealBtn = element('button', 'Reveal references socket');
      revealBtn.type = 'button';
      revealBtn.className = 'h3ct-button h3cr-reveal-socket';
      revealBtn.title = 'Close Studio, expose the hidden images socket on H3C_Timeline, and center the canvas on it';
      revealBtn.addEventListener('click', () => revealReferences());
      actions.append(revealBtn);
      root.append(actions);
    }
    return;
  }
  const groups = {};
  for (const name of ['enabled', 'disabled']) {
    const group = element('section'); group.className = 'h3cr-group'; group.dataset.group = name;
    const heading = element('div'); heading.className = 'h3cr-group-head h3cr-actions';
    const button = element('button', name === 'enabled' ? 'Disable all' : 'Enable all'); button.type = 'button';
    button.className = 'h3ct-button';
    button.addEventListener('click', () => changed(unique.map(ref => ref.name), name === 'disabled'));
    heading.append(element('h3', name === 'enabled' ? 'Enabled' : 'Disabled'), button); group.append(heading);
    const grid = element('div'); grid.className = 'h3cr-grid'; group.append(grid);
    groups[name] = grid; root.append(group);
  }
  for (const ref of unique) {
    const card = element('div'); card.className = 'h3cr-card'; card.dataset.name = ref.name;
    card.title = `@${ref.name} · ${ref.refmod ? `${CACHED_REF_COPY.cardTitlePrefix} · ` : ''}${ref.title || ref.name}`;
    const media = element('div'); media.className = 'h3cr-media';
    const preview = element('button'); preview.type = 'button'; preview.className = 'h3cr-preview';
    preview.addEventListener('click', () => showPreview?.(ref));
    const kindText = ref.refmod ? CACHED_REF_COPY.cardKindLabel : ref.name.startsWith('video_audio') ? 'Video soundtrack'
      : ref.name.startsWith('video') ? 'Video' : ref.name.startsWith('audio') ? 'Audio' : 'Image';
    const kindGlyph = ref.name.startsWith('audio') || ref.name.startsWith('video_audio') ? 'audio'
      : ref.name.startsWith('video') ? 'play' : 'image';
    const kind = element('span'); kind.className = 'h3cr-kind';
    kind.append(icon(kindGlyph), element('span', kindText));
    const input = element('input'); input.type = 'checkbox'; input.checked = !disabled.includes(ref.name) && !blocked(ref.name);
    input.disabled = blocked(ref.name);
    if (input.disabled) card.title += ' · Enable its video to use this soundtrack.';
    input.setAttribute('aria-label', `Enable reference ${ref.name}`);
    input.addEventListener('change', () => changed([ref.name], input.checked));
    const slot = element('span', `@${ref.name}`); slot.className = 'h3cr-slot';
    preview.append(kind, slot);
    setAccessibleLabel(preview, { description: `Preview reference ${ref.name}` });
    if (ref.preview) {
      const image = element('img'); image.alt = '';
      image.addEventListener('load', () => kind.remove(), {once: true});
      preview.prepend(image);
      image.src = ref.preview;
    }
    const enable = element('label'); enable.className = 'h3cr-enable h3c-checkbox-target';
    enable.title = input.checked ? `Disable @${ref.name}` : `Enable @${ref.name}`;
    enable.append(input);
    media.append(preview, enable);

    if (replace || (restore && ref.replaced)) {
      const controls = element('div'); controls.className = 'h3cr-card-actions';
      for (const [label, iconName, action] of [['Replace', 'upload', replace], ['Restore', 'restore', ref.replaced && restore]]) {
        if (!action) continue;
        const control = element('button'); control.type = 'button'; control.className = 'h3cr-card-act h3c-target-24';
        decorateIcon(control, iconName, `${label} reference ${ref.name}`);
        const problem = replacementProblem?.(ref) ?? '';
        control.title = problem || `${label} @${ref.name}`;
        control.disabled = !!problem;
        control.addEventListener('click', (event) => {
          event.preventDefault?.();
          event.stopPropagation?.();
          action(ref);
        });
        controls.append(control);
      }
      media.append(controls);
    }

    const foot = element('div'); foot.className = 'h3cr-foot';
    const title = element('span', ref.title || ref.name); title.className = 'h3cr-title';
    title.title = ref.title || ref.name;
    foot.append(title);
    if (ref.replaced) {
      const marker = element('span', 'Replaced');
      marker.className = 'h3cr-replaced';
      marker.title = `Replaced${ref.replacementSource ? ` · ${ref.replacementSource}` : ''}`;
      foot.append(marker);
    }
    card.append(media, foot);
    groups[input.checked ? 'enabled' : 'disabled'].append(card);
  }
  if (typeof revealSocket === 'function' && targetUnwiredGroups.length) {
    const more = element('div');
    more.className = 'h3cr-reveal-more';
    more.append(buildRevealGrid('Reveal unwired reference sockets'));
    root.append(more);
  }
}
