// Canvas's look. The neutral surfaces, text and accent are the Classic Studio's, so the two views read as one
// product; the wire colours name the joins (amber Extend, grey Cut, blue New scene) and what plugs in (teal), with
// green for what a clip remembers, yellow for which of a clip's videos is on screen, and blue-grey for sound.
const STYLE_ID = 'h3cv-style';

export const PHONE_QUERY = '(max-width: 899px)';

const CSS = `
.h3cv { --v-bg:#15171c; --v-surface:#1d2027; --v-raised:#252a33; --v-line:#343a46; --v-line-strong:#4b5363;
  --v-text:#dfe3ea; --v-muted:#aab1bd; --v-faint:#8b93a1; --v-accent:#5283d6; --v-accent-bg:#2a3a55;
  --v-primary:#ecebe6; --v-primary-text:#16181d; --v-extend:#e0a83a; --v-cut:#c3cad4; --v-scene:#6fa3ef;
  --v-plug:#45b8a8; --v-memory:#6fcf97; --v-switch:#f1c25b; --v-sound:#9fd3e6; --v-warn:#e0a83a; --v-bad:#ff9b8f; --v-focus:#9dbef1;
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
.h3cv-work { position:relative; flex:1 1 0; display:flex; min-width:0; min-height:0; }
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
/* Wires are faint until something is selected; then its own are lit and the rest step back. */
.h3cv-wire-plug { stroke:var(--v-plug); opacity:.34; }
.h3cv-wire-plug.h3cv-wire-dim { opacity:.14; }
.h3cv-wire-plug.h3cv-wire-lit { opacity:1; stroke-width:2.2; }

/* A clip, one of its other videos, and a bridge are the same kind of card. */
.h3cv-clip, .h3cv-video, .h3cv-bridge { position:absolute; display:flex; flex-direction:column; background:var(--v-surface); border:1px solid var(--v-line);
  border-radius:10px; box-shadow:0 6px 18px -8px #000c; cursor:pointer; overflow:hidden; }
:is(.h3cv-clip, .h3cv-video, .h3cv-bridge):hover { border-color:var(--v-line-strong); }
:is(.h3cv-clip, .h3cv-video, .h3cv-bridge)[aria-current="true"] { border-color:var(--v-primary); box-shadow:0 0 0 1px var(--v-primary), 0 10px 26px -10px #000; }
.h3cv-video .h3cv-clip-head, .h3cv-bridge .h3cv-clip-head { cursor:pointer; }
.h3cv-clip.h3cv-dragging { z-index:5; opacity:.92; cursor:grabbing; box-shadow:0 18px 36px -12px #000; }
.h3cv-clip-head { flex:none; display:flex; align-items:center; gap:8px; height:30px; padding:0 10px; cursor:grab; }
.h3cv-num { display:grid; place-items:center; min-width:18px; height:18px; padding:0 4px; border-radius:9px;
  background:#3a414d; color:var(--v-text); font-size:11px; font-weight:700; }
.h3cv-clip-title { font-weight:600; }
.h3cv-clip-len { margin-left:auto; color:var(--v-muted); font-size:12px; }
.h3cv-thumb { flex:none; position:relative; height:117px; background:#101216; display:grid; place-items:center; overflow:hidden;
  color:var(--v-faint); font-size:12px; }
.h3cv-thumb img, .h3cv-thumb video { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; pointer-events:none; }
.h3cv-onscreen { position:absolute; left:8px; right:8px; top:6px; z-index:1; height:5px; border-radius:3px; background:#000a; }
.h3cv-onscreen span { position:absolute; top:0; bottom:0; border-radius:3px; background:var(--v-switch); }
.h3cv-remembered { border-color:var(--v-memory); box-shadow:0 0 0 1px var(--v-memory), 0 6px 18px -8px #000c; }
.h3cv-remembered-mark { padding:0 7px; border:1px solid var(--v-memory); border-radius:9px; color:var(--v-memory); font-size:11px; white-space:nowrap; }
.h3cv-clip-docked { border-bottom-left-radius:0; border-bottom-right-radius:0; }
.h3cv-video .h3cv-clip-foot { min-height:28px; }
.h3cv-bridge .h3cv-clip-head { height:26px; padding:0 8px; font-size:12px; cursor:pointer; }
.h3cv-bridge .h3cv-thumb { height:84px; }
.h3cv-bridge .h3cv-clip-foot { min-height:26px; padding:2px 8px 4px; }
.h3cv-bridge.h3cv-problem { border-color:#8a4b45; }
.h3cv-chunk { position:absolute; display:flex; align-items:center; gap:6px; padding:0 8px; background:#14252c; border:1px solid #2b4a57; border-top:0;
  color:var(--v-sound); font-size:11px; white-space:nowrap; cursor:pointer; }
.h3cv-chunk:hover { background:#19313a; }
.h3cv-chunk-last { border-radius:0 0 10px 10px; }
.h3cv-chunk[aria-current="true"] { border-color:var(--v-plug); box-shadow:0 0 0 1px var(--v-plug); color:#e2f6fb; }
.h3cv-chunk > svg:first-child { flex:none; width:13px; height:13px; }
.h3cv-wave { flex:1 1 0; min-width:0; height:16px; }
.h3cv-wave path { fill:none; stroke:#4fa7c4; stroke-width:1.6; stroke-linecap:round; }
.h3cv-bracket { position:absolute; width:12px; border:2px solid var(--v-switch); border-right:0; border-radius:8px 0 0 8px; opacity:.7; pointer-events:none; }
.h3cv-swap { position:absolute; transform:translateY(-50%); min-height:22px; padding:0 9px; background:#2a2618; border:1px solid #6a5a2a; border-radius:11px;
  color:#f1dfae; font-size:11px; white-space:nowrap; cursor:pointer; }
.h3cv-swap:hover { border-color:#8a7434; }
.h3cv-swap[aria-current="true"] { border-color:var(--v-switch); box-shadow:0 0 0 1px var(--v-switch); }
.h3cv-slot { position:absolute; z-index:2; background:#000; overflow:hidden; cursor:default; }
.h3cv-slot .h3cv-player { width:100%; height:100%; aspect-ratio:auto; border-radius:0; }
/* The player's controls wait for the pointer or the keyboard, so a selected card still looks like its picture. */
@media (hover:hover) {
  .h3cv-slot video::-webkit-media-controls { opacity:0; transition:opacity .15s; }
  .h3cv-slot:hover video::-webkit-media-controls, .h3cv-slot:focus-within video::-webkit-media-controls { opacity:1; }
}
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

/* What opens around a selection: a toolbar above the card and a composer below it. The panel itself lies over the
   stage and takes no clicks. */
.h3cv-panel { position:absolute; inset:0; z-index:3; overflow:hidden; pointer-events:none; }
.h3cv-tools, .h3cv-composer { position:absolute; pointer-events:auto; background:#191d24; border:1px solid var(--v-line-strong); box-shadow:0 12px 40px -10px #000d; }
.h3cv-tools { display:flex; align-items:center; gap:2px; padding:4px; border-radius:12px; white-space:nowrap; }
.h3cv-tools h2 { max-width:220px; margin:0 8px; overflow:hidden; text-overflow:ellipsis; color:var(--v-muted); font-size:12px; font-weight:600; }
.h3cv-tool { display:inline-flex; align-items:center; gap:5px; min-height:28px; padding:0 9px; background:transparent; border:0; border-radius:8px;
  color:#d6dae2; font-size:12px; cursor:pointer; }
.h3cv-tool:hover:not(:disabled) { background:var(--v-raised); color:#fff; }
.h3cv-tool:disabled { opacity:.45; cursor:default; }
.h3cv-tool svg { flex:none; width:15px; height:15px; }
.h3cv-tools-bare { display:none; }
.h3cv-tool.h3cv-danger:hover:not(:disabled) { color:var(--v-bad); }
.h3cv-take-step { display:inline-flex; align-items:center; margin:0 4px; padding:0 3px; border-left:1px solid var(--v-line); border-right:1px solid var(--v-line); }
.h3cv-take-step .h3cv-tool { padding:0 5px; }
.h3cv-composer { display:flex; flex-direction:column; min-height:0; border-radius:16px; }
.h3cv-composer:focus-within { border-color:var(--v-muted); }
.h3cv-composer-head { flex:none; display:flex; align-items:center; gap:12px; padding:12px 14px 0; }
.h3cv-lead { flex:1 1 0; min-width:0; display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.h3cv-refs { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.h3cv-ref { display:inline-flex; align-items:center; justify-content:center; gap:6px; min-width:40px; height:40px; padding:0; background:#242a35;
  border:1px solid transparent; border-radius:8px; color:var(--v-muted); font-size:12px; overflow:hidden; cursor:pointer; }
.h3cv-ref:hover:not(:disabled) { border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-ref img { width:40px; height:40px; object-fit:cover; }
.h3cv-ref svg { flex:none; width:16px; height:16px; }
.h3cv-ref-named { max-width:170px; padding:0 10px; }
.h3cv-ref-named span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.h3cv-ref-sound { background:#14252c; color:var(--v-sound); }
.h3cv-ref-add { background:transparent; border:1px dashed var(--v-line-strong); }
.h3cv-composer-body { flex:1 1 auto; min-height:0; overflow:auto; padding:10px 14px 12px; display:flex; flex-direction:column; gap:10px;
  scrollbar-color:var(--v-line-strong) transparent; scrollbar-width:thin; }
.h3cv-panel-part { display:flex; flex-direction:column; gap:10px; }
.h3cv-words > textarea { display:block; width:100%; min-height:84px; max-height:240px; padding:2px 0; background:transparent; border:0; resize:none;
  color:var(--v-text); font:inherit; font-size:14px; line-height:1.5; caret-color:var(--v-focus); field-sizing:content; }
.h3cv-words > textarea:focus-visible { outline:none; }
.h3cv-words > textarea::placeholder { color:var(--v-faint); }
.h3cv-chips-row { display:flex; align-items:center; gap:4px; flex-wrap:wrap; }
.h3cv-chip { display:inline-flex; align-items:center; gap:5px; min-height:30px; padding:0 9px; background:transparent; border:1px solid transparent;
  border-radius:8px; color:#d6dae2; font-size:12px; white-space:nowrap; cursor:pointer; }
.h3cv-chip:hover, .h3cv-chip:focus-within { background:var(--v-raised); }
.h3cv-chip > span { color:var(--v-muted); }
.h3cv-chip select, .h3cv-chip input { min-height:28px; padding:0; background:transparent; border:0; color:var(--v-text); font:inherit; font-weight:600; cursor:pointer; }
.h3cv-chip select { field-sizing:content; max-width:190px; }
.h3cv-chip select:disabled, .h3cv-chip input:disabled { opacity:.5; cursor:default; }
.h3cv-chip select option { background:var(--v-raised); color:var(--v-text); font-weight:400; }
.h3cv-chip-length input { width:34px; text-align:right; cursor:text; appearance:textfield; }
.h3cv-chip-length input::-webkit-inner-spin-button { appearance:none; }
.h3cv-chip-seed input { width:96px; cursor:text; }
.h3cv-more svg { width:13px; height:13px; }
.h3cv-more[aria-expanded="true"] { background:var(--v-raised); }
.h3cv-more[aria-expanded="true"] svg { transform:rotate(180deg); }
.h3cv-btn.h3cv-go { margin-left:auto; min-height:34px; padding:0 16px; border-radius:17px; }
.h3cv-more-box { padding-top:12px; border-top:1px solid var(--v-line); gap:12px; }
/* On a board the take plays in its card; the sheet of a phone has no card, so it plays there. */
.h3cv-player-home { display:none; }
.h3cv-card-top { display:flex; align-items:flex-start; gap:12px; }
.h3cv-card-preview { flex:none; width:96px; aspect-ratio:1; }
.h3cv-card-preview img { object-fit:cover; }
.h3cv-card-fields { flex:1 1 0; min-width:0; display:flex; flex-direction:column; gap:8px; }
.h3cv-card-fields textarea { min-height:64px; }
.h3cv-clipchips { display:flex; gap:6px; flex-wrap:wrap; }
.h3cv-clipchip { min-width:30px; min-height:28px; padding:0 9px; background:var(--v-bg); border:1px solid var(--v-line); border-radius:8px; color:var(--v-muted);
  font-size:12px; cursor:pointer; }
.h3cv-clipchip:hover:not(:disabled) { border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-clipchip:disabled { opacity:.5; cursor:default; }
.h3cv-clipchip[aria-pressed="true"] { background:#16302c; border-color:var(--v-plug); color:#d4f3ee; font-weight:600; }
.h3cv-audio { width:100%; height:36px; }
.h3cv-sound-words { margin:0; color:#c9cfd9; line-height:1.45; }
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
.h3cv-panel-idle { margin:0; color:var(--v-muted); line-height:1.5; }
.h3cv-player { position:relative; aspect-ratio:16 / 9; background:#0c0d10; border-radius:8px; overflow:hidden; display:grid; place-items:center;
  color:var(--v-faint); font-size:12px; text-align:center; }
.h3cv-player video, .h3cv-player img { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; background:#0c0d10; }
.h3cv-decide { display:flex; flex-direction:column; gap:8px; padding:10px 12px; background:var(--v-raised); border:1px solid var(--v-line-strong); border-radius:8px; }
.h3cv-decide strong { font-size:13px; }
.h3cv-decide span { color:var(--v-muted); font-size:12px; }
.h3cv-row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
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
/* Classic's sectioned form, borrowed into the composer: its fields and buttons are drawn as Canvas draws them, and its
   section tabs are one row that scrolls sideways, fading at an edge that has more, instead of wrapping into several. */
.h3cv-form-slot :is(textarea, select, input:not([type="checkbox"])) { min-height:32px; padding:6px 8px; background:var(--v-bg); border:1px solid var(--v-line);
  border-radius:6px; color:var(--v-text); font:inherit; caret-color:var(--v-focus); }
.h3cv-form-slot textarea { max-height:240px; line-height:1.45; resize:vertical; field-sizing:content; }
.h3cv-form-slot :is(textarea, select, input:not([type="checkbox"])):hover { border-color:var(--v-line-strong); }
.h3cv-form-slot :is(textarea, input)::placeholder { color:var(--v-faint); }
.h3cv-form-slot .h3pf-error { margin:0; }
.h3cv-form-slot .h3pf-error:not(:empty) { margin:0 0 8px; }
.h3cv-form-slot .h3ct-button:not(.h3pf-icon-btn, [role="tab"]) { min-height:28px; padding:0 10px; background:var(--v-raised); border:1px solid var(--v-line);
  border-radius:6px; color:var(--v-text); filter:none; }
.h3cv-form-slot .h3ct-button:not(.h3pf-icon-btn, [role="tab"]):hover:not(:disabled) { background:#2e343f; border-color:var(--v-line-strong); }
.h3cv-form-slot .h3pf-tabs { --fade-left:0px; --fade-right:0px; flex-wrap:nowrap; gap:2px; margin-bottom:10px; overflow-x:auto; overscroll-behavior-x:contain;
  scrollbar-width:none; mask-image:linear-gradient(to right, transparent, #000 var(--fade-left), #000 calc(100% - var(--fade-right)), transparent); }
.h3cv-form-slot .h3pf-tabs::-webkit-scrollbar { display:none; }
.h3cv-form-slot .h3pf-tabs[data-more~="left"] { --fade-left:32px; }
.h3cv-form-slot .h3pf-tabs[data-more~="right"] { --fade-right:32px; }
.h3cv-form-slot .h3pf-tabs [role="tab"] { flex:none; display:inline-flex; align-items:center; gap:6px; min-height:28px; padding:0 10px; background:transparent;
  border:1px solid transparent; border-radius:6px; color:var(--v-text); white-space:nowrap; filter:none; outline-offset:-2px; }
.h3cv-form-slot .h3pf-tabs [role="tab"].empty { color:var(--v-muted); }
.h3cv-form-slot .h3pf-tabs .empty > .h3ci-caption { opacity:1; }
.h3cv-form-slot .h3pf-tabs [role="tab"]:hover { background:var(--v-raised); color:var(--v-text); }
.h3cv-form-slot .h3pf-tabs [role="tab"][aria-selected="true"] { background:var(--v-raised); border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-form-slot .h3pf-tabs [role="tab"] svg { flex:none; width:15px; height:15px; }

.h3cv-film { flex:none; display:flex; align-items:center; gap:10px; min-height:48px; padding:8px 12px; background:var(--v-surface); border-top:1px solid var(--v-line); }
.h3cv-segments { flex:1 1 0; display:flex; gap:2px; min-width:0; height:26px; }
.h3cv-segment { flex:1 1 0; min-width:14px; padding:0; background:#2a2f39; border:1px solid transparent; border-radius:4px; color:var(--v-muted); font-size:11px;
  cursor:pointer; overflow:hidden; }
.h3cv-segment:hover { border-color:var(--v-line-strong); color:var(--v-text); }
.h3cv-segment-done { background:#2b4031; color:#bfe3cc; }
.h3cv-segment-outdated { background:#4a3d1f; color:#f1dfae; }
.h3cv-segment-generating { background:#26384f; color:#cfe0fa; }
.h3cv-segment[aria-current="true"] { border-color:var(--v-primary); color:#fff; }
.h3cv-segment-bridge { min-width:6px; background:#2c3550; }
.h3cv-segment-bridge.h3cv-segment-done { background:#3b4a7a; }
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
.h3cv-chips .h3cv-chip { min-height:0; padding:2px 9px; border:1px solid var(--v-line-strong); border-radius:11px; background:var(--v-bg); color:var(--v-text); font-size:12px; cursor:default; }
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
  /* On a phone the toolbar and the composer are one sheet that fills the screen. */
  .h3cv-panel { display:flex; flex-direction:column; background:var(--v-surface); pointer-events:auto; }
  .h3cv-panel:not(.h3cv-panel-open) { display:none; }
  .h3cv-tools, .h3cv-composer { position:static; background:transparent; border:0; border-radius:0; box-shadow:none; }
  .h3cv-tools { flex:none; flex-wrap:wrap; gap:4px; padding:8px; border-bottom:1px solid var(--v-line); white-space:normal; }
  .h3cv-tools h2 { flex:1 1 0; max-width:none; color:var(--v-text); font-size:15px; }
  .h3cv-tools-bare { display:flex; }
  .h3cv-composer { flex:1 1 0; }
  .h3cv-composer-body { padding-bottom:84px; }
  .h3cv-back { display:inline-flex; }
  .h3cv-player-home { display:block; }
  .h3cv-input, .h3cv-field textarea, .h3cv-field select, .h3cv-words > textarea, .h3cv-form-slot :is(textarea, select, input:not([type="checkbox"])) { min-height:44px; font-size:16px; }
  .h3cv-words > textarea { min-height:120px; }
  .h3cv-form-slot .h3pf-tabs [role="tab"] { min-height:40px; }
  .h3cv-tool, .h3cv-chip, .h3cv-seg button, .h3cv-plugs .h3cv-btn { min-height:40px; }
  .h3cv-clipchip { min-width:40px; min-height:40px; }
  .h3cv-chip select, .h3cv-chip input { font-size:16px; }
}
@media (prefers-reduced-motion: reduce) {
  .h3cv *, .h3cv *::before, .h3cv *::after { animation:none !important; transition:none !important; }
}
@media (prefers-reduced-motion: no-preference) {
  .h3cv-clip, .h3cv-video, .h3cv-bridge, .h3cv-card, .h3cv-btn, .h3cv-join { transition:border-color .12s ease-out, background-color .12s ease-out, box-shadow .16s ease-out; }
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
