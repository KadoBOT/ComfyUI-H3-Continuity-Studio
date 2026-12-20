// Canvas's look. The neutral surfaces, text and accent are the Classic Studio's, so the two views read as one
// product; the wire colours name the joins (amber Extend, grey Cut, blue New scene) and what plugs in (teal), with
// green for what a clip remembers.
const STYLE_ID = 'h3cv-style';

export const PHONE_QUERY = '(max-width: 899px)';

const CSS = `
.h3cv { --v-bg:#15171c; --v-surface:#1d2027; --v-raised:#252a33; --v-line:#343a46; --v-line-strong:#4b5363;
  --v-text:#dfe3ea; --v-muted:#aab1bd; --v-faint:#8b93a1; --v-accent:#5283d6; --v-accent-bg:#2a3a55;
  --v-primary:#ecebe6; --v-primary-text:#16181d; --v-extend:#e0a83a; --v-cut:#c3cad4; --v-scene:#6fa3ef;
  --v-plug:#45b8a8; --v-memory:#6fcf97; --v-warn:#e0a83a; --v-bad:#ff9b8f; --v-focus:#9dbef1;
  position:fixed; inset:0; z-index:1000; display:flex; flex-direction:column; min-height:0;
  background:var(--v-bg); color:var(--v-text); font:13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
  font-variant-numeric:tabular-nums; outline:none; accent-color:var(--v-accent); }
.h3cv[hidden], .h3cv [hidden] { display:none !important; }
.h3cv *, .h3cv *::before, .h3cv *::after { box-sizing:border-box; }
.h3cv ::selection { background:#34507f; color:#fff; }
.h3cv :focus-visible { outline:2px solid var(--v-focus); outline-offset:2px; }
.h3cv button { font:inherit; color:inherit; }
.h3cv-btn { display:inline-flex; align-items:center; justify-content:center; gap:6px; min-height:30px; padding:0 10px;
  background:var(--v-raised); border:1px solid var(--v-line); border-radius:6px; cursor:pointer; white-space:nowrap; }
.h3cv-btn:hover:not(:disabled) { background:#2e343f; border-color:var(--v-line-strong); }
.h3cv-btn:disabled { opacity:.5; cursor:default; }
.h3cv-btn svg { flex:none; width:16px; height:16px; }
.h3cv-btn.h3cv-quiet { background:transparent; border-color:transparent; color:var(--v-muted); }
.h3cv-btn.h3cv-quiet:hover:not(:disabled) { background:var(--v-raised); color:var(--v-text); }
.h3cv-btn.h3cv-primary { background:var(--v-primary); border-color:var(--v-primary); color:var(--v-primary-text); font-weight:600; }
.h3cv-btn.h3cv-primary:hover:not(:disabled) { background:#fff; border-color:#fff; }
.h3cv-btn.h3cv-danger:hover:not(:disabled) { border-color:#8a4b45; color:var(--v-bad); }
.h3cv-sr, .h3cv .h3ci-sr { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); white-space:nowrap; }

.h3cv-bar { flex:none; display:flex; align-items:center; gap:8px; min-height:48px; padding:8px 12px;
  background:var(--v-surface); border-bottom:1px solid var(--v-line); }
.h3cv-name { max-width:240px; font-weight:600; }
.h3cv-name > span { overflow:hidden; text-overflow:ellipsis; }
.h3cv-name.h3cx-name-plain { background:transparent; border-color:transparent; cursor:default; opacity:1; }
.h3cv-counts { color:var(--v-muted); white-space:nowrap; }
.h3cv-saved { display:inline-flex; align-items:center; min-width:0; color:var(--v-muted); font-size:12px; }
.h3cv-grow { flex:1 1 0; min-width:0; }
.h3cv-progress { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--v-muted); font-size:12px; }
.h3cv-progress.h3cv-bad { color:var(--v-bad); }
.h3cv-notice { flex:none; display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:8px 12px;
  background:#2a2618; border-bottom:1px solid #5a4b22; color:#f1dfae; font-size:12px; }
.h3cv-activity { background:#1d2b3c; border-bottom-color:#35527a; color:#d6e5ff; }

.h3cv-main { flex:1 1 0; display:flex; min-height:0; }
.h3cv-rail { flex:none; display:flex; flex-direction:column; gap:4px; width:64px; padding:10px 6px;
  background:var(--v-surface); border-right:1px solid var(--v-line); }
.h3cv-rail button { display:flex; flex-direction:column; align-items:center; gap:3px; padding:8px 2px; background:transparent;
  border:1px solid transparent; border-radius:8px; color:var(--v-muted); font-size:11px; cursor:pointer; }
.h3cv-rail button:hover:not(:disabled) { background:var(--v-raised); color:var(--v-text); }
.h3cv-rail button:disabled { opacity:.45; cursor:default; }
.h3cv-rail svg { width:18px; height:18px; }

.h3cv-stage { position:relative; flex:1 1 0; min-width:0; overflow:hidden; cursor:grab; touch-action:none; user-select:none; -webkit-user-select:none;
  background-color:var(--v-bg); background-image:radial-gradient(#2a2e37 1px, transparent 1px); background-size:22px 22px; }
.h3cv-stage.h3cv-panning { cursor:grabbing; }
.h3cv-world { position:absolute; left:0; top:0; transform-origin:0 0; }
.h3cv-wires { position:absolute; left:0; top:0; overflow:visible; pointer-events:none; }
.h3cv-wires path { fill:none; stroke-width:1.6; }
.h3cv-wire-continue { stroke:var(--v-extend); }
.h3cv-wire-cut { stroke:var(--v-cut); stroke-dasharray:5 5; }
.h3cv-wire-new_scene { stroke:var(--v-scene); }
.h3cv-wire-transition { stroke:var(--v-muted); stroke-dasharray:2 4; }
.h3cv-wire-plug { stroke:var(--v-plug); opacity:.8; }
.h3cv-wire-memory { stroke:var(--v-memory); stroke-dasharray:6 5; opacity:.85; }
.h3cv-wire-lit { opacity:1; stroke-width:2.4; }

.h3cv-clip { position:absolute; display:flex; flex-direction:column; background:var(--v-surface); border:1px solid var(--v-line);
  border-radius:10px; box-shadow:0 6px 18px -8px #000c; cursor:pointer; overflow:hidden; }
.h3cv-clip:hover { border-color:var(--v-line-strong); }
.h3cv-clip[aria-current="true"] { border-color:var(--v-primary); box-shadow:0 0 0 1px var(--v-primary), 0 10px 26px -10px #000; }
.h3cv-clip.h3cv-dragging { z-index:5; opacity:.92; cursor:grabbing; box-shadow:0 18px 36px -12px #000; }
.h3cv-clip-head { flex:none; display:flex; align-items:center; gap:8px; height:30px; padding:0 10px; cursor:grab; }
.h3cv-num { display:grid; place-items:center; min-width:18px; height:18px; padding:0 4px; border-radius:9px;
  background:#3a414d; color:var(--v-text); font-size:11px; font-weight:700; }
.h3cv-clip-title { font-weight:600; }
.h3cv-clip-len { margin-left:auto; color:var(--v-muted); font-size:12px; }
.h3cv-thumb { flex:none; position:relative; height:117px; background:#101216; display:grid; place-items:center; overflow:hidden;
  color:var(--v-faint); font-size:12px; }
.h3cv-thumb img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
.h3cv-thumb.h3cv-blank { background:repeating-linear-gradient(135deg, #15181d 0 10px, #191c22 10px 20px); }
.h3cv-clip-text { flex:none; margin:0; padding:8px 10px 0; overflow:hidden; display:-webkit-box;
  -webkit-line-clamp:2; -webkit-box-orient:vertical; color:#c9cfd9; font-size:12px; line-height:1.35; }
.h3cv-clip-text.h3cv-placeholder { color:var(--v-faint); font-style:italic; }
.h3cv-clip-foot { flex:none; margin-top:auto; display:flex; align-items:center; gap:6px; min-height:38px; padding:4px 8px 6px 10px; }
.h3cv-state { display:inline-flex; align-items:center; gap:5px; min-width:0; color:var(--v-muted); font-size:12px; white-space:nowrap; }
.h3cv-state svg { width:14px; height:14px; flex:none; }
.h3cv-state-done { color:#8fd3a9; }
.h3cv-state-outdated { color:var(--v-warn); }
.h3cv-state-generating { color:var(--v-scene); }
.h3cv-clip-foot .h3cv-btn { margin-left:auto; min-height:26px; padding:0 9px; font-size:12px; }
.h3cv-tag { display:inline-flex; align-items:center; gap:4px; max-width:100%; padding:1px 7px; border:1px solid #5a4b22; border-radius:9px;
  background:#2a2618; color:#f1dfae; font-size:11px; cursor:pointer; }
.h3cv-tag:hover { border-color:#8a7434; }
.h3cv-tag-plain { border-color:var(--v-line-strong); color:var(--v-text); background:#1b1f27cc; }
.h3cv-tag-plain:hover { border-color:var(--v-muted); }
.h3cv-clip .h3cv-tag { position:absolute; left:8px; top:38px; z-index:1; }
@keyframes h3cv-pulse { 50% { opacity:.45; } }
.h3cv-state-generating svg { animation:h3cv-pulse 1.4s ease-in-out infinite; }

.h3cv-join { position:absolute; transform:translate(-50%, -50%); min-height:24px; padding:0 10px; border-radius:12px;
  background:var(--v-bg); border:1px solid currentColor; font-size:12px; white-space:nowrap; cursor:pointer; }
.h3cv-join:hover { background:var(--v-raised); }
.h3cv-join-continue { color:var(--v-extend); }
.h3cv-join-cut { color:var(--v-cut); }
.h3cv-join-new_scene { color:var(--v-scene); }
.h3cv-join-transition { color:var(--v-extend); }
.h3cv-join-fixed { color:var(--v-muted); }
.h3cv-bridged::after { content:''; display:inline-block; width:7px; height:7px; margin-left:7px; border-radius:50%; background:var(--v-muted); vertical-align:middle; }
.h3cv-bridge-done::after { background:#8fd3a9; }
.h3cv-bridge-problem::after { background:var(--v-bad); }
.h3cv-join[aria-current="true"] { border-color:var(--v-primary); box-shadow:0 0 0 1px var(--v-primary); }
.h3cv-menu button:disabled { cursor:default; opacity:.6; }
.h3cv-menu button:disabled:hover { background:transparent; }
.h3cv-menu-title:not(:first-child) { margin-top:4px; padding-top:8px; border-top:1px solid var(--v-line); }
.h3cv-end { position:absolute; display:grid; place-items:center; width:44px; height:44px; border-radius:22px; background:var(--v-surface);
  border:1px dashed var(--v-line-strong); color:var(--v-muted); cursor:pointer; }
.h3cv-end:hover:not(:disabled) { border-style:solid; color:var(--v-text); background:var(--v-raised); }
.h3cv-end:disabled { opacity:.4; cursor:default; }
.h3cv-memory-label { position:absolute; transform:translate(-50%, -50%); padding:1px 8px; border:1px solid var(--v-memory); border-radius:10px;
  background:var(--v-bg); color:var(--v-memory); font-size:11px; white-space:nowrap; pointer-events:none; }

.h3cv-card { position:absolute; display:flex; align-items:center; gap:10px; padding:7px 10px 7px 7px; background:var(--v-surface);
  border:1px solid var(--v-line); border-radius:10px; box-shadow:0 6px 16px -10px #000c; cursor:grab; }
.h3cv-card:hover { border-color:var(--v-line-strong); }
.h3cv-card[aria-current="true"] { border-color:var(--v-plug); box-shadow:0 0 0 1px var(--v-plug); }
.h3cv-card.h3cv-dragging { z-index:5; cursor:grabbing; box-shadow:0 18px 36px -12px #000; }
.h3cv-card.h3cv-problem { border-color:#8a4b45; }
.h3cv-card-pic { flex:none; display:grid; place-items:center; width:40px; height:40px; border-radius:7px; background:#101216;
  color:var(--v-plug); overflow:hidden; }
.h3cv-card-pic img { width:100%; height:100%; object-fit:cover; }
.h3cv-card-pic svg { width:18px; height:18px; }
.h3cv-card-words { min-width:0; display:flex; flex-direction:column; }
.h3cv-card-title { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-weight:600; }
.h3cv-card-kind { color:var(--v-muted); font-size:11px; }
.h3cv-drop { border-color:var(--v-plug) !important; box-shadow:0 0 0 2px var(--v-plug) !important; }

.h3cv-zoom { position:absolute; left:12px; bottom:12px; display:flex; align-items:center; gap:2px; padding:2px; background:var(--v-surface);
  border:1px solid var(--v-line); border-radius:8px; cursor:default; }
.h3cv-zoom button { min-width:28px; min-height:26px; padding:0 6px; background:transparent; border:0; border-radius:6px; color:var(--v-muted); cursor:pointer; }
.h3cv-zoom button:hover { background:var(--v-raised); color:var(--v-text); }
.h3cv-zoom span { min-width:44px; text-align:center; color:var(--v-muted); font-size:12px; }
.h3cv-hint { position:absolute; right:14px; bottom:14px; max-width:260px; margin:0; color:var(--v-faint); font-size:11px; text-align:right; pointer-events:none; }

.h3cv-empty, .h3cv-lanes { position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:14px;
  padding:24px; text-align:center; cursor:default; background:var(--v-bg); }
.h3cv-empty h2, .h3cv-lanes h2 { margin:0; font-size:20px; font-weight:600; letter-spacing:-.01em; text-wrap:balance; }
.h3cv-empty p, .h3cv-lanes p { max-width:46ch; margin:0; color:var(--v-muted); font-size:14px; line-height:1.5; }
.h3cv-empty-actions { display:flex; gap:10px; flex-wrap:wrap; justify-content:center; }
.h3cv-empty .h3cv-btn, .h3cv-lanes .h3cv-btn { min-height:38px; padding:0 16px; font-size:14px; }

.h3cv-menu { position:fixed; z-index:1002; min-width:220px; max-width:300px; padding:4px; background:var(--v-raised); border:1px solid var(--v-line-strong);
  border-radius:10px; box-shadow:0 16px 40px -12px #000; }
.h3cv-menu-title { padding:6px 10px 4px; color:var(--v-muted); font-size:12px; }
.h3cv-menu button { display:grid; grid-template-columns:18px 1fr; column-gap:8px; width:100%; padding:7px 10px; background:transparent; border:0;
  border-radius:7px; text-align:left; cursor:pointer; }
.h3cv-menu button:hover, .h3cv-menu button:focus-visible { background:#323946; }
.h3cv-menu-mark { grid-row:span 2; align-self:start; margin-top:2px; width:14px; height:14px; }
.h3cv-menu-word { font-weight:600; }
.h3cv-menu-help { grid-column:2; color:var(--v-muted); font-size:12px; line-height:1.35; }

.h3cv-panel { flex:none; display:flex; flex-direction:column; width:340px; min-height:0; background:var(--v-surface); border-left:1px solid var(--v-line); }
.h3cv-panel-head { flex:none; display:flex; align-items:center; gap:8px; min-height:44px; padding:8px 12px; border-bottom:1px solid var(--v-line); }
.h3cv-panel-head h2 { flex:1 1 0; min-width:0; margin:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:15px; font-weight:600; }
.h3cv-panel-body { flex:1 1 0; min-height:0; overflow:auto; padding:12px; display:flex; flex-direction:column; gap:14px;
  scrollbar-color:var(--v-line-strong) transparent; scrollbar-width:thin; }
.h3cv-panel-part { display:flex; flex-direction:column; gap:14px; }
.h3cv-film-player { width:min(960px, calc(100vw - 32px)); padding:12px; background:var(--v-surface); color:var(--v-text); border:1px solid var(--v-line-strong);
  border-radius:12px; }
/* The page's reset takes a dialog's own margin away, which is what centres it. */
.h3cv-film-player, .h3cv-settings { position:fixed; inset:0; margin:auto; height:fit-content; }
.h3cv-film-player::backdrop, .h3cv-settings::backdrop { background:#000b; }
.h3cv-settings { width:min(440px, calc(100vw - 32px)); max-height:calc(100vh - 32px); padding:16px; background:var(--v-surface); color:var(--v-text);
  border:1px solid var(--v-line-strong); border-radius:12px; overflow:auto; }
.h3cv-settings[open] { display:flex; flex-direction:column; gap:12px; }
.h3cv-settings-title { margin:0; font-size:15px; font-weight:600; }
.h3cv-settings .h3cv-row { justify-content:flex-end; }
.h3cv-settings .h3cv-field textarea { min-height:72px; }
.h3cv-check { display:flex; align-items:center; gap:8px; min-height:28px; color:var(--v-text); font-size:13px; cursor:pointer; }
.h3cv-check input { width:16px; height:16px; accent-color:var(--v-primary); }
.h3cv-film-player video { display:block; width:100%; max-height:70vh; background:#000; border-radius:8px; }
.h3cv-film-player .h3cv-row { justify-content:space-between; margin-top:10px; }
.h3cv-panel-idle { margin:auto; max-width:30ch; color:var(--v-muted); text-align:center; line-height:1.5; }
.h3cv-player { position:relative; aspect-ratio:16 / 9; background:#0c0d10; border-radius:8px; overflow:hidden; display:grid; place-items:center;
  color:var(--v-faint); font-size:12px; text-align:center; }
.h3cv-player video, .h3cv-player img { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; background:#0c0d10; }
.h3cv-takes { display:flex; gap:6px; overflow-x:auto; padding-bottom:2px; scrollbar-width:thin; }
.h3cv-take { flex:none; min-height:28px; padding:0 9px; background:var(--v-bg); border:1px solid var(--v-line); border-radius:6px; color:var(--v-muted);
  font-size:12px; cursor:pointer; }
.h3cv-take:hover { border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-take[aria-pressed="true"] { border-color:var(--v-primary); color:var(--v-text); }
.h3cv-take.h3cv-in-use { color:#8fd3a9; }
.h3cv-decide { display:flex; flex-direction:column; gap:8px; padding:10px 12px; background:var(--v-raised); border:1px solid var(--v-line-strong); border-radius:8px; }
.h3cv-decide strong { font-size:13px; }
.h3cv-decide span { color:var(--v-muted); font-size:12px; }
.h3cv-row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
.h3cv-make .h3cv-btn { flex:1 1 auto; }
.h3cv-field select.h3cv-take-count { width:auto; flex:none; }
.h3cv-voice { display:flex; flex-direction:column; gap:12px; }
.h3cv-voice[hidden] { display:none; }
.h3cv-voice-file { flex:1 1 120px; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--v-muted); font-size:12px; }
.h3cv-field { display:flex; flex-direction:column; gap:4px; min-width:0; }
.h3cv-field > label, .h3cv-label { color:var(--v-muted); font-size:12px; }
.h3cv-field-head { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.h3cv-input, .h3cv-field textarea, .h3cv-field select { width:100%; min-height:32px; padding:6px 8px; background:var(--v-bg); border:1px solid var(--v-line);
  border-radius:6px; color:var(--v-text); font:inherit; caret-color:var(--v-focus); }
.h3cv-field textarea { min-height:104px; resize:vertical; line-height:1.45; }
.h3cv-input:hover, .h3cv-field textarea:hover, .h3cv-field select:hover { border-color:var(--v-line-strong); }
.h3cv-input[aria-invalid="true"] { border-color:#8a4b45; }
.h3cv-pair { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.h3cv-help { margin:0; color:var(--v-faint); font-size:12px; line-height:1.4; }
.h3cv-help.h3cv-bad { color:var(--v-bad); }
.h3cv-help.h3cv-warn { color:var(--v-warn); }
.h3cv-link { padding:0; background:none; border:0; color:var(--v-focus); font:inherit; font-size:12px; text-decoration:underline; text-underline-offset:2px; cursor:pointer; }
.h3cv-plugs { display:flex; flex-direction:column; gap:4px; margin:0; padding:0; list-style:none; }
.h3cv-plugs li { display:flex; align-items:center; gap:8px; min-height:30px; padding:2px 4px 2px 8px; background:var(--v-bg); border:1px solid var(--v-line); border-radius:6px; }
.h3cv-plugs li > span:first-child { flex:1 1 0; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.h3cv-plug-role { color:var(--v-muted); font-size:11px; white-space:nowrap; }
.h3cv-plugs .h3cv-btn { min-height:24px; padding:0 8px; font-size:12px; }
.h3cv-moments { display:flex; flex-direction:column; gap:8px; padding:10px; border:1px solid var(--v-line); border-radius:8px; }
.h3cv-moments[hidden] { display:none; }
.h3cv-moment-video { width:100%; max-height:180px; background:#000; border-radius:6px; }
.h3cv-moments > .h3cv-btn { align-self:flex-start; }
.h3cv-plugs li.h3cv-moment { flex-wrap:wrap; padding:6px 8px; }
.h3cv-plugs li.h3cv-moment > span:first-child { flex:1 1 100%; }
.h3cv-moment-text { flex:1 1 0; min-width:0; }
.h3cv-video-pick[aria-pressed="true"] { color:var(--v-text); font-weight:600; text-decoration:none; }
.h3cv-seg { display:inline-flex; padding:2px; background:var(--v-bg); border:1px solid var(--v-line); border-radius:8px; align-self:flex-start; }
.h3cv-seg button { min-height:26px; padding:0 10px; background:transparent; border:0; border-radius:6px; color:var(--v-muted); cursor:pointer; }
.h3cv-seg button[aria-pressed="true"] { background:var(--v-raised); color:var(--v-text); }
.h3cv-fix { border:1px solid var(--v-line); border-radius:8px; }
.h3cv-fix > summary { padding:8px 10px; cursor:pointer; color:var(--v-text); list-style-position:inside; }
.h3cv-fix[open] > summary { border-bottom:1px solid var(--v-line); }
.h3cv-fix-body { display:flex; flex-direction:column; gap:6px; padding:8px; }
.h3cv-fix-body button { display:flex; flex-direction:column; gap:2px; padding:8px 10px; background:var(--v-bg); border:1px solid var(--v-line); border-radius:6px;
  text-align:left; cursor:pointer; }
.h3cv-fix-body button:hover:not(:disabled) { border-color:var(--v-line-strong); }
.h3cv-fix-body button:disabled { opacity:.5; cursor:default; }
.h3cv-fix-body button span { color:var(--v-muted); font-size:12px; }
.h3cv-form-slot { margin:0 -4px; }
.h3cv-panel-foot { display:flex; gap:8px; flex-wrap:wrap; padding-top:4px; }

.h3cv-film { flex:none; display:flex; align-items:center; gap:10px; min-height:48px; padding:8px 12px; background:var(--v-surface); border-top:1px solid var(--v-line); }
.h3cv-segments { flex:1 1 0; display:flex; gap:2px; min-width:0; height:26px; }
.h3cv-segment { flex:1 1 0; min-width:14px; padding:0; background:#2a2f39; border:1px solid transparent; border-radius:4px; color:var(--v-muted); font-size:11px;
  cursor:pointer; overflow:hidden; }
.h3cv-segment:hover { border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-segment-done { background:#2b4031; color:#bfe3cc; }
.h3cv-segment-outdated { background:#4a3d1f; color:#f1dfae; }
.h3cv-segment-generating { background:#26384f; color:#cfe0fa; }
.h3cv-segment[aria-current="true"] { border-color:var(--v-primary); color:#fff; }
.h3cv-total { color:var(--v-muted); white-space:nowrap; }

.h3cv-list { position:absolute; inset:0; overflow:auto; padding:12px 12px 84px; display:flex; flex-direction:column; align-items:stretch; cursor:default;
  touch-action:pan-y; background:var(--v-bg); }
.h3cv-rowcard { display:grid; grid-template-columns:96px 1fr; gap:10px; padding:8px; background:var(--v-surface); border:1px solid var(--v-line); border-radius:10px;
  text-align:left; cursor:pointer; }
.h3cv-rowcard[aria-current="true"] { border-color:var(--v-primary); }
.h3cv-rowcard .h3cv-thumb { height:54px; border-radius:6px; }
.h3cv-row-words { min-width:0; display:flex; flex-direction:column; gap:3px; }
.h3cv-row-head { display:flex; align-items:center; gap:8px; }
.h3cv-row-text { margin:0; overflow:hidden; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; color:#c9cfd9; font-size:12px; line-height:1.35; }
.h3cv-chips { grid-column:1 / -1; display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
.h3cv-chip { padding:2px 9px; border:1px solid var(--v-line-strong); border-radius:11px; background:var(--v-bg); color:var(--v-text); font-size:12px; }
.h3cv-pill-row { display:flex; justify-content:center; padding:6px 0; }
.h3cv-pill-row .h3cv-join { position:static; transform:none; min-height:32px; padding:0 14px; }
.h3cv-list-add { align-self:center; margin-top:10px; min-height:44px; }
.h3cv-back { display:none; }

@media ${PHONE_QUERY} {
  .h3cv-bar { flex-wrap:wrap; gap:6px; padding:6px 8px; }
  .h3cv-counts, .h3cv-progress, .h3cv-saved, .h3cv-bar .h3cv-export, .h3cv-bar .h3cv-all, .h3cv-bar .h3cv-history { display:none; }
  .h3cv-name { max-width:38vw; }
  .h3cv-btn { min-height:44px; }
  .h3cv-rail, .h3cv-zoom, .h3cv-hint, .h3cv-film { display:none; }
  .h3cv-stage { cursor:default; touch-action:auto; background-image:none; }
  .h3cv-bar .h3cv-next { position:fixed; left:12px; right:12px; bottom:calc(12px + env(safe-area-inset-bottom)); z-index:1001; min-height:48px;
    font-size:15px; box-shadow:0 10px 30px -8px #000; }
  .h3cv-panel { position:absolute; inset:0; z-index:3; width:auto; border-left:0; }
  .h3cv-main { position:relative; }
  .h3cv-panel:not(.h3cv-panel-open) { display:none; }
  .h3cv-back { display:inline-flex; }
  .h3cv-panel-body { padding-bottom:84px; }
  .h3cv-input, .h3cv-field textarea, .h3cv-field select { min-height:44px; font-size:16px; }
  .h3cv-take, .h3cv-seg button, .h3cv-plugs .h3cv-btn { min-height:40px; }
}
@media (prefers-reduced-motion: reduce) {
  .h3cv *, .h3cv *::before, .h3cv *::after { animation:none !important; transition:none !important; }
}
@media (prefers-reduced-motion: no-preference) {
  .h3cv-clip, .h3cv-card, .h3cv-btn, .h3cv-join { transition:border-color .12s ease-out, background-color .12s ease-out, box-shadow .16s ease-out; }
  .h3cv-world.h3cv-gliding { transition:transform .28s cubic-bezier(.16, 1, .3, 1); }
}
`;

export function ensureCanvasStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}
