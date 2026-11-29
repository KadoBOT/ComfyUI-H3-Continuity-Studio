// Magnetic Cut visual theme tokens, layout geometry, browser surfaces, and passive <details> chevron styling.
// Offline/LAN-safe native OS font stack, WCAG AA contrast >= 4.5:1 on every text/surface pair, 4px grid.

const STYLE_ID = 'h3m-style';
const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';

export const MAGNETIC_TOKENS = Object.freeze({
  videoWell: '#0E0E10',
  canvas: '#151518',
  surface: '#1E1E22',
  elevated: '#28282E',
  ink: '#EAEAEF',
  inkMuted: '#9595A3',
  inkDim: '#8C8C9E',
  signal: '#2AA9A1',
  done: '#3B8F6A',
  warn: '#D49A3A',
  error: '#D95B57',
});

const CSS = `
:root {
  --h3m-video-well: #0E0E10;
  --h3m-canvas: #151518;
  --h3m-surface: #1E1E22;
  --h3m-elevated: #28282E;
  --h3m-ink: #EAEAEF;
  --h3m-ink-muted: #9595A3;
  --h3m-ink-dim: #8C8C9E;
  --h3m-signal: #2AA9A1;
  --h3m-signal-hover: #33BEB5;
  --h3m-signal-soft: rgba(42, 169, 161, 0.16);
  --h3m-signal-tint: #C2DCD9;
  --h3m-done: #3B8F6A;
  --h3m-warn: #D49A3A;
  --h3m-error: #D95B57;
  --h3m-hairline: rgba(234, 234, 239, 0.09);
  --h3m-hairline-strong: rgba(234, 234, 239, 0.16);
  --h3m-font: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
  --h3m-rail-w: 56px;
  --h3m-drawer-w: 300px;
  --h3m-inspector-w: 320px;
  --h3m-dock-h: 160px;
  --h3m-header-h: 44px;
  --h3m-ease: cubic-bezier(0.16, 1, 0.3, 1);
}

.h3cx-studio {
  position: fixed;
  inset: 0;
  z-index: 1500;
  display: flex;
  flex-direction: column;
  outline: none;
  overflow: hidden;
  background: var(--h3m-canvas);
  color: var(--h3m-ink);
  font: 0.875rem/1.45 var(--h3m-font);
  scrollbar-width: thin;
  scrollbar-color: rgba(149, 149, 163, 0.35) transparent;
}
.h3cx-studio * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: rgba(149, 149, 163, 0.35) transparent; }
.h3cx-studio[hidden], .h3cx-studio [hidden] { display: none !important; }
.h3cx-studio ::selection { background: rgba(42, 169, 161, 0.34); color: var(--h3m-ink); }
.h3cx-studio input, .h3cx-studio textarea { caret-color: var(--h3m-signal); }
.h3cx-studio :is(button, a, summary, input, select, textarea, [tabindex]):focus-visible {
  outline: 2px solid var(--h3m-signal);
  outline-offset: 1px;
}

/* Tabular numerals for timecodes, frames, seeds, counts */
.h3m-tabular,
.h3cx-studio .h3ct-number,
.h3cx-studio .h3ct-tick,
.h3cx-studio .h3cx-zoom output,
.h3cx-studio .h3ct-moment-at,
.h3cx-studio .h3cx-count {
  font-variant-numeric: tabular-nums;
}

/* Passive <details> disclosures: crisp chevron, never toggle pills */
.h3cx-studio details > summary,
.h3pf details > summary {
  display: flex;
  align-items: center;
  gap: 8px;
  list-style: none;
  cursor: pointer;
  padding: 6px 2px;
  font-size: 0.8125rem;
  font-weight: 500;
  color: var(--h3m-ink);
  user-select: none;
}
.h3cx-studio details > summary::-webkit-details-marker,
.h3pf details > summary::-webkit-details-marker { display: none; }
.h3cx-studio details > summary::marker,
.h3pf details > summary::marker { content: ''; }
.h3cx-studio details > summary::before,
.h3pf details > summary::before {
  content: '▸';
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  flex: 0 0 14px;
  font-size: 0.75rem;
  line-height: 1;
  color: var(--h3m-ink-muted);
  transition: transform 140ms var(--h3m-ease), color 140ms var(--h3m-ease);
}
.h3cx-studio details[open] > summary::before,
.h3pf details[open] > summary::before {
  transform: rotate(90deg);
  color: var(--h3m-signal);
}
.h3cx-studio details > summary:hover::before,
.h3pf details > summary:hover::before {
  color: var(--h3m-ink);
}

/* Sentence case across all labels & headings (no ALL-CAPS eyebrows) */
.h3cx-studio :is(.h3ct-label, .h3ct-section-heading, .h3sw-subhead, .h3ck-heading, .h3cs-heading, .h3ct-stack-title) {
  text-transform: none;
  letter-spacing: 0;
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--h3m-ink-muted);
}

/* 44px Header */
.h3cx-bar {
  flex: 0 0 var(--h3m-header-h);
  min-height: var(--h3m-header-h);
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px;
  background: var(--h3m-surface);
  border-bottom: 1px solid var(--h3m-hairline);
}
.h3cx-name {
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--h3m-ink);
  flex: 0 1 auto;
  min-width: 0;
  max-width: 240px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.h3m-project-wrap { position: relative; display: inline-flex; align-items: center; flex: 0 1 auto; min-width: 0; }
.h3cx-studio .h3ct-button.h3m-project-trigger {
  display: inline-flex;
  flex-direction: row-reverse;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  max-width: 240px;
  min-width: 0;
  min-height: 32px;
  padding: 4px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--h3m-ink);
  font-size: 0.875rem;
  font-weight: 600;
}
.h3cx-studio .h3ct-button.h3m-project-trigger:hover:not(:disabled) {
  background: var(--h3m-elevated);
  border-color: var(--h3m-hairline-strong);
}
.h3cx-studio .h3ct-button.h3m-project-trigger[aria-expanded="true"] {
  background: var(--h3m-signal-soft);
  border-color: var(--h3m-signal);
  color: var(--h3m-ink);
}
.h3m-project-trigger > .h3ci-caption {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3m-project-trigger > svg {
  width: 14px;
  height: 14px;
  flex: 0 0 14px;
  color: var(--h3m-ink-muted);
  transition: transform 140ms var(--h3m-ease), color 140ms var(--h3m-ease);
}
.h3m-project-trigger[aria-expanded="true"] > svg {
  transform: rotate(180deg);
  color: var(--h3m-signal);
}
.h3m-project-popover {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 60;
  width: min(360px, calc(100vw - 24px));
  max-height: 70vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border-radius: 10px;
  background: var(--h3m-elevated);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
}
.h3m-project-popover-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.h3m-project-new { flex: 1 1 auto; }
.h3m-project-new-form {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 8px;
  background: var(--h3m-surface);
}
.h3m-project-new-input {
  width: 100%;
  min-width: 0;
  min-height: 32px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid var(--h3m-hairline-strong);
  background: var(--h3m-canvas);
  color: var(--h3m-ink);
  font: 0.875rem/1.4 var(--h3m-font);
}
.h3m-project-new-actions { display: flex; align-items: center; justify-content: flex-end; gap: 6px; }
.h3m-project-note { margin: 0; font-size: 0.75rem; color: var(--h3m-ink-muted); }
.h3m-project-list { display: flex; flex-direction: column; gap: 4px; }
.h3m-project-row { display: flex; align-items: center; gap: 6px; min-width: 0; border-radius: 8px; padding: 2px; }
.h3m-project-row.is-active { background: var(--h3m-signal-soft); }
.h3m-project-item {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 6px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--h3m-ink);
  font: 0.8125rem/1.3 var(--h3m-font);
  text-align: left;
  cursor: pointer;
  transition: background-color 120ms var(--h3m-ease);
}
.h3m-project-item:hover:not(:disabled) { background: rgba(234, 234, 239, 0.08); }
.h3m-project-item:hover:not(:disabled) .h3m-project-item-meta { color: #B8B8C8; }
.h3m-project-row.is-active .h3m-project-item:hover:not(:disabled) { background: rgba(42, 169, 161, 0.14); }
.h3m-project-row.is-active .h3m-project-item:hover:not(:disabled) .h3m-project-item-meta { color: var(--h3m-signal-tint); }
.h3m-project-item:disabled { opacity: 0.55; cursor: default; }
.h3m-project-item-head { width: 100%; display: flex; align-items: center; gap: 6px; min-width: 0; }
.h3m-project-item-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  color: var(--h3m-ink);
}
.h3m-project-active-badge {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(42, 169, 161, 0.22);
  color: var(--h3m-signal-tint);
  font-size: 0.6875rem;
  font-weight: 600;
  line-height: 1.4;
}
.h3m-project-item-meta {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 0.75rem;
  color: var(--h3m-ink-muted);
}
.h3m-project-row.is-active .h3m-project-item-meta { color: var(--h3m-signal-tint); }
.h3m-project-meta-seq { max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3m-project-row-actions { flex: 0 0 auto; display: inline-flex; align-items: center; gap: 4px; }
.h3cx-studio .h3ct-button.h3m-project-delete { min-width: 32px; padding: 4px 6px; }
.h3cx-studio .h3ct-button.h3m-project-delete:hover:not(:disabled) {
  color: #F6A29F;
  background: rgba(217, 91, 87, 0.16);
  border-color: transparent;
}
.h3cx-studio .h3ct-button.h3m-project-delete-confirm {
  background: rgba(217, 91, 87, 0.18);
  border-color: rgba(217, 91, 87, 0.45);
  color: #F6A29F;
  padding: 4px 8px;
  font-size: 0.75rem;
}
.h3cx-studio .h3ct-button.h3m-project-delete-confirm:hover:not(:disabled) {
  background: rgba(217, 91, 87, 0.28);
  border-color: var(--h3m-error);
}
.h3cx-studio .h3ct-button.h3m-project-delete-cancel { padding: 4px 8px; font-size: 0.75rem; }
.h3m-project-empty { padding: 4px 2px; }
.h3cx-grow { flex: 1 1 auto; min-width: 4px; }
.h3cx-slot { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.h3cx-bar > .h3cx-slot { flex: 0 1 auto; min-width: 0; overflow: hidden; }
.h3cx-bar .h3ct-summary { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.75rem; color: var(--h3m-ink-muted); }
.h3cx-project-actions { display: inline-flex; align-items: center; gap: 4px; flex: 0 0 auto; }

/* Saved · Checkpoints popover */
.h3m-saved-wrap { position: relative; display: inline-flex; align-items: center; flex: 0 0 auto; }
.h3m-saved-popover {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 60;
  width: min(340px, calc(100vw - 24px));
  max-height: 70vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border-radius: 10px;
  background: var(--h3m-elevated);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
}
.h3m-saved-popover .h3cx-note { color: var(--h3m-ink-muted); font-size: 0.75rem; }
.h3m-autosave-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.75rem;
  color: var(--h3m-ink);
  cursor: pointer;
}
.h3m-autosave-row input[type="checkbox"] { width: auto; min-height: 0; margin: 0; }
.h3cx-studio .h3ct-button.h3m-saved-trigger[data-save-state="warn"] { color: #F0C674; }
.h3cx-studio .h3ct-button.h3m-saved-trigger[data-save-state="error"] { color: #F6A29F; }

/* Conditional strips: Activity, Read-only, Non-blocking Conflict Banner */
.h3cx-activity {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-height: 32px;
  padding: 4px 12px;
  background: var(--h3m-surface);
  border-bottom: 1px solid var(--h3m-hairline);
  font-size: 0.8125rem;
  color: var(--h3m-ink);
}
.h3cx-activity.h3cx-empty { display: none; }
.h3cx-notice { flex: 0 0 auto; padding: 0 12px; background: var(--h3m-surface); }
.h3cx-notice > .h3ct-hint { margin: 6px 0; }
.h3m-conflict-banner {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px;
  background: rgba(212, 154, 58, 0.14);
  border-bottom: 1px solid rgba(212, 154, 58, 0.35);
  color: var(--h3m-ink);
  font-size: 0.8125rem;
}
.h3m-conflict-banner .h3m-conflict-text { margin-right: auto; }
.h3m-sync-notice {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 12px;
  background: var(--h3m-signal-soft);
  border-bottom: 1px solid rgba(42, 169, 161, 0.42);
  color: var(--h3m-ink);
  font-size: 0.8125rem;
}
.h3m-sync-notice .h3m-sync-notice-text { margin-right: auto; }
.h3cx-studio .h3m-sync-notice .h3ct-button.h3m-sync-notice-dismiss {
  min-height: 24px;
  min-width: 24px;
  padding: 0 6px;
  border-color: transparent;
  background: transparent;
  color: var(--h3m-signal-tint);
  font-size: 1rem;
  line-height: 1;
}
.h3cx-studio .h3m-sync-notice .h3ct-button.h3m-sync-notice-dismiss:hover:not(:disabled) {
  background: rgba(42, 169, 161, 0.24);
  color: var(--h3m-ink);
  border-color: transparent;
}

/* Main Workspace Grid: 56px Rail | [Optional 300px Drawer] | Dominant Stage | 320px Inspector */
.h3cx-main {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: var(--h3m-rail-w) minmax(0, 1fr) var(--h3cx-insp);
  position: relative;
  --h3cx-insp-min: 320px;
  --h3cx-insp: clamp(var(--h3cx-insp-min), var(--h3cx-insp-w, var(--h3cx-insp-min)), 42vw);
}
.h3cx-studio.h3m-drawer-open .h3cx-main {
  grid-template-columns: var(--h3m-rail-w) var(--h3m-drawer-cur, var(--h3m-drawer-w)) minmax(0, 1fr) var(--h3cx-insp);
}
.h3cx-studio.h3m-drawer-open.h3m-drawer-expanded .h3cx-main {
  --h3m-drawer-cur: min(640px, 52vw);
}

/* 56px Left Icon Rail */
.h3m-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 8px 4px;
  background: var(--h3m-surface);
  border-right: 1px solid var(--h3m-hairline);
  overflow-y: auto;
}
.h3m-rail-btn {
  width: 48px;
  min-height: 44px;
  padding: 6px 2px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--h3m-ink-muted);
  font: 500 0.6875rem/1.1 var(--h3m-font);
  cursor: pointer;
  transition: background-color 140ms var(--h3m-ease), color 140ms var(--h3m-ease);
}
.h3m-rail-btn svg { width: 18px; height: 18px; flex: 0 0 18px; }
.h3m-rail-btn:hover { background: var(--h3m-elevated); color: var(--h3m-ink); }
.h3m-rail-btn[aria-pressed="true"] {
  background: var(--h3m-signal-soft);
  color: var(--h3m-ink);
}
.h3m-rail-btn[aria-pressed="true"] svg { color: var(--h3m-signal); }

/* 300px Contextual Side Drawer (expandable) */
.h3m-drawer {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--h3m-surface);
  border-right: 1px solid var(--h3m-hairline);
}
.h3m-drawer-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--h3m-hairline);
}
.h3m-drawer-title {
  margin: 0 auto 0 0;
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--h3m-ink);
}
.h3m-drawer-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.h3m-drawer:not(.is-expanded) .h3cr-workspace {
  grid-template-columns: minmax(0, 1fr);
}
.h3m-drawer-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-bottom: 10px;
}
.h3m-drawer-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.h3m-drawer-item {
  width: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--h3m-hairline);
  border-radius: 8px;
  background: var(--h3m-canvas);
  color: var(--h3m-ink);
  font: 0.8125rem/1.35 var(--h3m-font);
  text-align: left;
  cursor: pointer;
  transition: background-color 120ms var(--h3m-ease), border-color 120ms var(--h3m-ease);
}
.h3m-drawer-item:hover { background: var(--h3m-elevated); border-color: var(--h3m-hairline-strong); }
.h3m-drawer-item[aria-pressed="true"] { background: var(--h3m-signal-soft); border-color: var(--h3m-signal); }
.h3m-drawer-item-title {
  width: 100%;
  min-width: 0;
  font-weight: 500;
  color: var(--h3m-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h3m-drawer-item-meta {
  font-size: 0.75rem;
  color: var(--h3m-ink-muted);
}
.h3m-drawer-item[aria-pressed="true"] .h3m-drawer-item-meta { color: var(--h3m-signal-tint); }

/* Dominant Stage */
.h3cx-center {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--h3m-canvas);
}
.h3cx-player {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  min-height: 0;
  padding: 8px 12px;
  overflow: hidden;
}
.h3cx-switch {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3cx-stage {
  position: relative;
  flex: 1 1 auto;
  min-height: 140px;
  overflow: hidden;
  background: var(--h3m-video-well);
  border-radius: 8px;
}
.h3cx-screen {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--h3m-ink-muted);
}
.h3cx-screen video, .h3cx-screen img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: var(--h3m-video-well);
}
.h3cx-badge {
  position: absolute;
  top: 8px;
  left: 8px;
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 0.75rem;
  background: rgba(14, 14, 16, 0.86);
  color: var(--h3m-ink);
  pointer-events: none;
}
.h3m-frame-pick-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--h3m-signal-soft);
  color: var(--h3m-ink);
  font-size: 0.8125rem;
}
.h3m-frame-pick-bar > span { margin-right: auto; color: var(--h3m-signal-tint); }

/* Right Contextual Inspector (320px) */
.h3cx-inspector {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 12px;
  background: var(--h3m-surface);
  border-left: 1px solid var(--h3m-hairline);
}
.h3cx-inspector .h3ct-panel { border: 0; background: transparent; padding: 0; gap: 8px; }
.h3cx-inspector .h3ct-panelhead {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.h3cx-inspector .h3ct-panelhead > .h3ct-title {
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--h3m-ink);
  margin-right: auto;
}
.h3cx-inspector .h3ct-panel-tabs {
  display: flex;
  align-items: stretch;
  gap: 2px;
  padding: 2px;
  border: 0;
  border-radius: 8px;
  background: var(--h3m-canvas);
  margin-bottom: 4px;
  min-width: 0;
  overflow: hidden;
}
.h3cx-inspector .h3ct-panel-tabs [role="tab"] {
  flex: 1 1 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  min-height: 30px;
  padding: 4px 5px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--h3m-ink-muted);
  font-size: 0.72rem;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
.h3cx-studio .h3cx-inspector .h3ct-panel-tabs [role="tab"] svg {
  width: 13px;
  height: 13px;
  flex: 0 0 13px;
}
.h3cx-inspector .h3ct-panel-tabs [role="tab"]:hover {
  color: var(--h3m-ink);
  background: rgba(234, 234, 239, 0.06);
}
.h3cx-inspector .h3ct-panel-tabs [role="tab"][aria-selected="true"] {
  background: var(--h3m-elevated);
  color: var(--h3m-ink);
}
.h3cx-inspector .h3ct-panel-tabs [role="tab"][aria-selected="true"] svg { color: var(--h3m-signal); }

/* Inputs inside inspector — NEVER override .h3cf-input padding-right: 28px */
.h3cx-inspector input:not([type="checkbox"]):not(.h3cf-input),
.h3cx-inspector select,
.h3cx-inspector textarea,
.h3m-drawer input:not([type="checkbox"]):not(.h3cf-input),
.h3m-drawer select,
.h3m-drawer textarea {
  min-width: 0;
  max-width: 100%;
  width: 100%;
  min-height: 32px;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid var(--h3m-hairline-strong);
  background: var(--h3m-canvas);
  color: var(--h3m-ink);
  font: 0.875rem/1.4 var(--h3m-font);
}
.h3cx-inspector textarea, .h3m-drawer textarea { resize: vertical; line-height: 1.5; }
.h3cx-inspector .h3ct-field, .h3m-drawer .h3ct-field {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 4px 0;
  min-width: 0;
}
.h3cx-inspector .h3ct-field > .h3ct-label, .h3m-drawer .h3ct-field > .h3ct-label {
  flex: 0 0 84px;
  color: var(--h3m-ink-muted);
}
.h3cx-inspector .h3ct-field:has(textarea),
.h3cx-inspector .h3ct-field:has(.h3cf) {
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
}
.h3cx-inspector .h3ct-field:has(textarea) > .h3ct-label,
.h3cx-inspector .h3ct-field:has(.h3cf) > .h3ct-label { flex: none; }

/* Buttons (32px desktop, 44px mobile) */
.h3cx-studio :is(.h3ct-button, .h3cs-button):not([role="tab"], .h3ct-target, .h3ct-image-thumbnail, .h3ct-still, .h3m-rail-btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 10px;
  border: 1px solid var(--h3m-hairline-strong);
  border-radius: 6px;
  background: var(--h3m-elevated);
  color: var(--h3m-ink);
  font: 500 0.8125rem/1.25 var(--h3m-font);
  cursor: pointer;
  filter: none;
  transition: background-color 120ms var(--h3m-ease), border-color 120ms var(--h3m-ease), color 120ms var(--h3m-ease);
}
.h3cx-studio :is(.h3ct-button, .h3cs-button):not([role="tab"], .h3ct-target, .h3ct-image-thumbnail, .h3ct-still, .h3m-rail-btn):hover:not(:disabled) {
  background: #32323A;
  border-color: rgba(234, 234, 239, 0.24);
}
.h3cx-studio :is(.h3ct-button, .h3cs-button):disabled { opacity: 0.45; cursor: default; }
.h3cx-studio :is(.h3ct-button, .h3cs-button):not([role="tab"])[aria-pressed="true"] {
  background: var(--h3m-signal-soft);
  border-color: var(--h3m-signal);
  color: var(--h3m-ink);
}
.h3cx-studio :is(.h3ct-primary, .h3cs-primary):not(:has(> .h3ci-sr)) {
  background: var(--h3m-signal);
  border-color: var(--h3m-signal);
  color: var(--h3m-video-well);
  font-weight: 600;
}
.h3cx-studio :is(.h3ct-primary, .h3cs-primary):not(:has(> .h3ci-sr)):hover:not(:disabled) {
  background: var(--h3m-signal-hover);
  border-color: var(--h3m-signal-hover);
}
.h3cx-studio :is(.h3ct-primary, .h3cs-primary):not(:has(> .h3ci-sr)):disabled {
  opacity: 1;
  background: rgba(42, 169, 161, 0.22);
  border-color: rgba(42, 169, 161, 0.42);
  color: var(--h3m-signal-tint);
}
.h3cx-studio .h3cx-switch .h3ct-button:is([aria-pressed="true"], .is-active) {
  background: var(--h3m-signal-soft);
  border-color: var(--h3m-signal);
  color: var(--h3m-ink);
  font-weight: 600;
}
.h3cx-links {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.h3cx-studio .h3ct-link,
.h3cx-studio .h3cx-take-open,
.h3cx-studio .h3cx-take-download,
.h3cx-studio :is(.h3cx-switch, .h3m-drawer, .h3cx-inspector) a:not(.h3ct-button) {
  color: var(--h3m-signal-tint);
  text-decoration: none;
  font-size: 0.8125rem;
  font-weight: 500;
  padding: 3px 6px;
  border-radius: 5px;
  white-space: nowrap;
  transition: background-color 120ms var(--h3m-ease), color 120ms var(--h3m-ease);
}
.h3cx-studio .h3ct-link:hover,
.h3cx-studio .h3cx-take-open:hover,
.h3cx-studio .h3cx-take-download:hover,
.h3cx-studio :is(.h3cx-switch, .h3m-drawer, .h3cx-inspector) a:not(.h3ct-button):hover {
  color: var(--h3m-ink);
  background: var(--h3m-signal-soft);
  text-decoration: none;
}
.h3cx-studio .h3cr-group-head button {
  color: var(--h3m-signal-tint);
  text-decoration: none;
  padding: 2px 6px;
  border-radius: 4px;
  background: transparent;
  border: 0;
  font-size: 0.75rem;
  font-weight: 500;
  cursor: pointer;
}
.h3cx-studio .h3cr-group-head button:hover {
  color: var(--h3m-ink);
  background: var(--h3m-signal-soft);
}
.h3cx-studio .h3ci-button svg { width: 16px; height: 16px; flex: 0 0 16px; }
.h3cx-studio .h3ci-button:not([role="tab"]):has(> .h3ci-sr) {
  color: var(--h3m-ink-muted);
  background: transparent;
  border-color: transparent;
  padding: 4px 6px;
}
.h3cx-studio .h3ci-button:not([role="tab"]):has(> .h3ci-sr):hover:not(:disabled) {
  color: var(--h3m-ink);
  background: var(--h3m-elevated);
}
.h3cx-studio .h3ci-button:not([role="tab"]):has(> .h3ci-sr):is([aria-pressed="true"], [aria-expanded="true"]) {
  color: var(--h3m-signal);
  background: var(--h3m-signal-soft);
}

/* Badges & semantic hints */
.h3m-badge-warn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(212, 154, 58, 0.16);
  color: #F3CA7A;
  font-size: 0.75rem;
  font-weight: 500;
}
.h3cx-studio .h3ct-hint, .h3cx-note { color: var(--h3m-ink-muted); font-size: 0.75rem; margin: 0; }
.h3cx-studio .h3ct-hint.problem, .h3cx-studio .h3ct-mode.problem {
  color: #F6A29F;
}
.h3cx-studio .h3ct-callout {
  margin: 0;
  padding: 8px 10px;
  border: 1px solid rgba(217, 91, 87, 0.35);
  border-radius: 6px;
  background: rgba(217, 91, 87, 0.12);
  color: #F6A29F;
  font-size: 0.75rem;
}

/* Write tab layout: Beat, AI menu, compact Length/Seed rows, full-width Render CTA */
.h3ct-beat-block { display: flex; flex-direction: column; gap: 4px; }
.h3ct-beat-head { display: flex; align-items: center; gap: 6px; }
.h3ct-beat-head > .h3ct-label { margin-right: auto; }
.h3ct-revise-details { display: flex; flex-direction: column; gap: 6px; }
.h3ct-revise-body { display: flex; flex-direction: column; gap: 6px; padding: 4px 0 2px; }
.h3ct-revise-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.h3ct-revise-check { display: inline-flex; align-items: center; gap: 6px; font-size: 0.75rem; color: var(--h3m-ink-muted); cursor: pointer; }
.h3ct-revise-check input[type="checkbox"] { width: auto; min-height: 0; margin: 0; accent-color: var(--h3m-signal); }
.h3ct-ai-menu { position: relative; display: inline-flex; }
.h3ct-ai-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 45;
  min-width: 170px;
  padding: 4px;
  border-radius: 8px;
  background: var(--h3m-elevated);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3ct-ai-popover button { width: 100%; justify-content: flex-start; border: 0; background: transparent; }
.h3ct-ai-popover button:hover:not(:disabled) { background: var(--h3m-signal-soft); color: var(--h3m-ink); }
.h3cx-studio .h3ct-button.h3ct-join-chip {
  padding: 2px 8px;
  min-height: 26px;
  font-size: 0.75rem;
  border-radius: 999px;
}
.h3ct-overflow-wrap { position: relative; display: inline-flex; }
.h3ct-overflow-menu {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 45;
  min-width: 160px;
  padding: 4px;
  border-radius: 8px;
  background: var(--h3m-elevated);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3ct-overflow-menu button { width: 100%; justify-content: flex-start; border: 0; background: transparent; }
.h3ct-compact-row,
.h3cx-inspector .h3ct-compact-row { display: flex; align-items: center; gap: 6px; flex-wrap: nowrap; min-width: 0; }
.h3ct-compact-row > .h3ct-label,
.h3cx-inspector .h3ct-compact-row > .h3ct-label { flex: 0 0 46px; color: var(--h3m-ink-muted); }
.h3cx-inspector .h3ct-compact-row > input.h3ct-number { flex: 1 1 76px; width: auto; min-width: 64px; }
.h3cx-inspector .h3ct-compact-row > select.h3ct-select { flex: 0 1 104px; width: auto; min-width: 82px; }
.h3cx-inspector .h3ct-compact-row > .h3ct-field { flex: 0 0 auto; margin: 0; gap: 4px; }
.h3cx-inspector .h3ct-compact-row > .h3ct-field > .h3ct-label { flex: none; }
.h3cx-inspector .h3ct-field > input.h3ct-moment-time.h3ct-number { width: 76px; flex: 0 0 76px; }
.h3cx-inspector .h3ct-saved-controls input.h3ct-number { width: 76px; flex: 0 0 76px; }
.h3cx-inspector input.h3ct-number.h3ctk-count { width: 58px; flex: 0 0 58px; }
.h3cx-inspector input.h3ctk-tag { width: 92px; flex: 0 1 92px; }
.h3m-drawer input.h3ct-number { width: 84px; flex: 0 0 84px; }
.h3cx-studio .h3ct-button.h3ct-write-render { width: 100%; min-height: 36px; margin-top: 4px; }

/* Overflow protection & drawer/inspector polish */
.h3cx-template,
.h3cx-template-details,
.h3cx-template-folder,
.h3cx-template-folder span { min-width: 0; max-width: 100%; overflow-wrap: anywhere; word-break: break-word; }
.h3cx-template-folder { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 0.75rem; color: var(--h3m-ink-muted); margin: 4px 0 0; }
.h3m-drawer .h3ct-refmod,
.h3m-drawer .h3ct-refmod .h3ct-row { min-width: 0; max-width: 100%; }
.h3m-drawer .h3ct-refmod .h3ct-hint { min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3m-drawer .h3cp-chip { min-width: 0; max-width: 100%; overflow: hidden; }
.h3m-drawer .h3cp-title { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.h3cx-studio .h3ct-image-empty { width: 100%; }
.h3cx-studio .h3cr-tabs { background: var(--h3m-canvas); padding: 2px; border-radius: 8px; gap: 2px; }
.h3cx-studio .h3cr-tabs [role="tab"] { color: var(--h3m-ink-muted); }
.h3cx-studio .h3cr-tabs [role="tab"]:hover { color: var(--h3m-ink); background: rgba(234, 234, 239, 0.06); }
.h3cx-studio .h3cr-tabs [role="tab"][aria-selected="true"] {
  background: var(--h3m-signal-soft);
  color: var(--h3m-ink);
  box-shadow: inset 0 0 0 1px rgba(42, 169, 161, 0.55);
}
.h3cx-studio .h3cr-tabs [role="tab"][aria-selected="true"] .h3cr-tab-count {
  background: rgba(42, 169, 161, 0.25);
  color: var(--h3m-signal-tint);
}
.h3m-sheet .h3ct-shared textarea { width: 100%; min-height: 84px; }
.h3cx-studio .h3sw-section.auto > .h3sw-head { cursor: default; }
.h3cx-studio .h3sw-section.auto > .h3sw-head .h3sw-track { display: none; }
.h3cx-studio .h3sw-section.auto > .h3sw-body { padding-left: 0; }
.h3cx-studio .h3sw-body > .h3ck-root .h3ck-title { display: none; }
.h3cx-studio .h3sw-body > .h3ck-root .h3ck-head { justify-content: flex-start; }
.h3cx-studio .h3ctk-marks { display: inline-flex; align-items: center; gap: 3px; flex-wrap: wrap; }
.h3cx-studio .h3ct-button.h3ctk-star {
  min-width: 26px;
  min-height: 26px;
  padding: 2px 5px;
  font-size: 0.875rem;
  line-height: 1;
  border-color: transparent;
  background: transparent;
  color: var(--h3m-ink-muted);
}
.h3cx-studio .h3ct-button.h3ctk-star[aria-pressed="true"] {
  color: #F3CA7A;
  background: rgba(212, 154, 58, 0.14);
  border-color: rgba(212, 154, 58, 0.35);
}
.h3cx-studio .h3ct-button.h3ctk-star:hover:not(:disabled) {
  color: #F3CA7A;
  background: var(--h3m-elevated);
}

/* Bottom Timeline Dock (160px default; permanent Stills strip removed in favor of 4px clip-top guide markers) */
.h3cx-track {
  flex: 0 0 clamp(var(--h3m-dock-h), var(--h3cx-track-h, var(--h3m-dock-h)), 70vh);
  min-height: 0;
  max-height: 70vh;
  overflow: visible;
  padding: 6px 12px 8px;
  background: var(--h3m-surface);
  border-top: 1px solid var(--h3m-hairline);
}
.h3cx-studio .h3ct-stills { display: none; }
.h3cx-track-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 6px; }
.h3cx-zoom { display: inline-flex; align-items: center; gap: 4px; margin-left: auto; }
.h3cx-zoom output { min-width: 4ch; text-align: center; font-size: 0.75rem; color: var(--h3m-ink-muted); }

/* Magnetic Cut timeline track primitives: playhead, 4px guide bar, Story changed badge, trailing + Clip, + Track menu */
.h3cx-studio .h3ct-playhead { background: var(--h3m-signal); box-shadow: 0 0 6px rgba(42, 169, 161, 0.55); }
.h3cx-studio .h3ct-box.selected,
.h3cx-studio .h3ct-track-clip.selected { outline: 2px solid var(--h3m-signal); outline-offset: -2px; }
.h3cx-studio .h3ct-box.story-outdated,
.h3cx-studio .h3ct-track-clip.story-outdated { border-color: var(--h3m-warn); }
.h3cx-studio .h3ct-box:not(:first-child) .h3ct-boxlabel { padding-left: 14px; }
.h3cx-studio .h3ct-track.is-dense .h3ct-box:not(:first-child) .h3ct-boxlabel { padding-left: 5px; }
.h3cx-studio .h3ct-track-clip { padding-left: 12px; }
.h3cx-studio .h3ct-track-body.is-dense .h3ct-track-clip { padding-left: 4px; }
.h3cx-studio .h3ct-box-warn {
  position: absolute;
  left: 6px;
  bottom: 3px;
  z-index: 2;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(21, 21, 24, 0.88);
  color: #F3CA7A;
  font-size: 10px;
  line-height: 14px;
  pointer-events: none;
}
.h3cx-studio .h3ct-box:not(:first-child) .h3ct-box-warn { left: 14px; }
.h3cx-studio .h3ct-track.is-dense .h3ct-box-warn { left: 4px; }
.h3m-guide-bar {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 4px;
  min-height: 4px !important;
  padding: 0 !important;
  border: 0 !important;
  border-radius: 3px 3px 0 0;
  background: var(--h3m-signal);
  cursor: pointer;
  z-index: 2;
}
.h3m-guide-bar:hover { background: var(--h3m-signal-hover); }
.h3m-clip-story-badge {
  position: relative;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  margin-left: 4px;
  padding: 1px 6px;
  border-radius: 999px;
  background: #2D2212;
  border: 1px solid rgba(212, 154, 58, 0.65);
  color: #F3CA7A;
  font-size: 0.75rem;
  font-weight: 500;
  line-height: 1.2;
  white-space: nowrap;
}
.h3m-trailing-add {
  position: absolute;
  top: 6px;
  bottom: 6px;
  margin-left: 6px;
  padding: 0 10px !important;
  min-height: 0;
  border: 1px dashed var(--h3m-hairline-strong) !important;
  background: transparent !important;
  color: var(--h3m-ink-muted) !important;
  font-size: 0.75rem !important;
  z-index: 1;
}
.h3m-trailing-add:hover:not(:disabled) {
  border-color: var(--h3m-signal) !important;
  color: var(--h3m-ink) !important;
  background: var(--h3m-signal-soft) !important;
}
.h3m-track-add-wrap { position: relative; display: inline-flex; }
.h3m-track-menu {
  position: absolute;
  left: 0;
  bottom: calc(100% + 4px);
  z-index: 50;
  min-width: 156px;
  padding: 4px;
  border-radius: 8px;
  background: var(--h3m-elevated);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.48);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.h3m-track-menu button { width: 100%; justify-content: flex-start; border: 0 !important; background: transparent !important; }
.h3m-track-menu button:hover:not(:disabled) { background: var(--h3m-signal-soft) !important; color: var(--h3m-ink) !important; }
.h3cx-studio .h3ct-track-footer:not(:has(.h3ct-track-message:not(:empty))) { display: none; }

/* Splitters */
.h3cx-split { position: absolute; z-index: 5; background: transparent; touch-action: none; }
.h3cx-split:hover, .h3cx-split:focus-visible, .h3cx-split.h3cx-dragging { background: rgba(42, 169, 161, 0.45); outline: none; }
.h3cx-split-v { top: 0; bottom: 0; width: 6px; cursor: col-resize; }
.h3cx-split-insp { right: calc(var(--h3cx-insp) - 3px); }
.h3cx-split-h { flex: 0 0 6px; position: relative; margin: -3px 0; z-index: 5; cursor: row-resize; }

/* Dialogs & Project Settings Sheet */
.h3m-sheet, .h3cx-new-project, .h3cx-history {
  width: min(640px, calc(100vw - 24px));
  max-height: 84dvh;
  overflow: auto;
  padding: 16px;
  background: var(--h3m-surface);
  color: var(--h3m-ink);
  border: 1px solid var(--h3m-hairline-strong);
  border-radius: 12px;
  font: 0.875rem/1.45 var(--h3m-font);
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
}
.h3m-sheet::backdrop, .h3cx-new-project::backdrop, .h3cx-history::backdrop { background: rgba(14, 14, 16, 0.72); }
.h3m-sheet-head, .h3cx-history-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.h3cx-project-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 0;
  border-top: 1px solid var(--h3m-hairline);
}
.h3cx-project-section:first-child { border-top: 0; padding-top: 0; }
.h3cx-project-files { display: flex; flex-wrap: wrap; gap: 8px; }
.h3cx-project-notes { margin: 0; padding-left: 18px; color: var(--h3m-ink-muted); font-size: 0.75rem; display: flex; flex-direction: column; gap: 4px; }
.h3cx-history-list { display: flex; flex-direction: column; gap: 4px; padding: 0; list-style: none; }
.h3cx-history-list button { width: 100%; justify-content: flex-start; text-align: left; }
.h3cx-history-list [aria-current="step"] { background: var(--h3m-signal-soft); border-color: var(--h3m-signal); }

/* Mobile controls hidden on desktop */
.h3cx-mobile-nav,
.h3cx-mobile-more,
.h3cx-inspector-toggle,
.h3cx-studio .h3cx-bar .h3ct-button.h3cx-inspector-toggle { display: none; }

@media (max-width: 1150px) {
  .h3cx-bar > .h3cx-slot { display: none; }
  .h3cx-name, .h3cx-studio .h3ct-button.h3m-project-trigger { max-width: 160px; }
}

@media (max-width: 899px) {
  .h3cx-main, .h3cx-studio.h3m-drawer-open .h3cx-main {
    grid-template-columns: var(--h3m-rail-w) minmax(0, 1fr);
  }
  .h3cx-split { display: none; }
  .h3cx-inspector-toggle,
  .h3cx-studio .h3cx-bar .h3ct-button.h3cx-inspector-toggle { display: inline-flex; }
  .h3cx-inspector { display: none; }
  .h3cx-inspector-open .h3cx-inspector {
    display: flex;
    position: absolute;
    inset: 0 0 0 auto;
    width: min(320px, 100%);
    z-index: 12;
    box-shadow: -8px 0 24px rgba(0, 0, 0, 0.5);
  }
  .h3m-drawer {
    position: absolute;
    inset: 0 auto 0 var(--h3m-rail-w);
    width: min(300px, calc(100% - var(--h3m-rail-w)));
    z-index: 11;
    box-shadow: 8px 0 24px rgba(0, 0, 0, 0.5);
  }
}

@media ${MOBILE_QUERY} {
  .h3cx-studio { height: var(--h3cx-viewport-height, 100dvh); top: var(--h3cx-viewport-top, 0px); bottom: auto; padding-top: env(safe-area-inset-top); }
  .h3cx-bar { min-height: 48px; padding: 4px 10px; }
  .h3cx-bar .h3cx-inspector-toggle,
  .h3cx-studio .h3cx-bar .h3ct-button.h3cx-inspector-toggle { display: none; }
  .h3cx-studio .h3m-drawer-head .h3ct-button.h3m-drawer-expand { display: none; }
  .h3m-project-wrap { position: static; flex: 1 1 auto; min-width: 0; }
  .h3m-saved-wrap { position: static; }
  .h3cx-studio .h3ct-button.h3m-project-trigger { max-width: 100%; }
  .h3m-project-popover, .h3m-saved-popover {
    position: fixed;
    left: 10px;
    right: 10px;
    top: calc(48px + env(safe-area-inset-top) + 6px);
    width: auto;
    max-width: none;
    max-height: calc(100dvh - 120px);
  }
  .h3m-project-item { min-height: 44px; }
  .h3cx-studio .h3ct-button.h3m-project-delete { min-width: 44px; min-height: 44px; }
  .h3m-rail { display: none; }
  .h3cx-main, .h3cx-studio.h3m-drawer-open .h3cx-main { display: flex; overflow: hidden; }
  .h3cx-main > .h3cx-center, .h3cx-main > .h3m-drawer, .h3cx-main > .h3cx-inspector { display: none; }
  .h3cx-studio[data-mobile-page="viewer"] .h3cx-center { display: flex; width: 100%; }
  .h3cx-studio[data-mobile-page="media"] .h3m-drawer { display: flex; position: static; width: 100%; flex: 1; box-shadow: none; border: 0; }
  .h3cx-studio[data-mobile-page="clip"] .h3cx-inspector { display: flex; position: static; width: 100%; flex: 1; box-shadow: none; border: 0; }
  .h3cx-track { display: none; }
  .h3cx-studio[data-mobile-page="timeline"] .h3cx-main { display: none; }
  .h3cx-studio[data-mobile-page="timeline"] .h3cx-track { display: flex; flex-direction: column; flex: 1; min-height: 0; max-height: none; padding: 10px; }
  .h3cx-studio[data-mobile-page="timeline"] .h3m-track-menu { top: calc(100% + 4px); bottom: auto; }
  .h3cx-studio button:not(.h3m-guide-bar):not(.h3m-seam-pill):not(.h3cf-toggle), .h3cx-studio select, .h3cx-studio input:not([type="checkbox"]), .h3cx-studio summary { min-height: 44px !important; }
  .h3cx-mobile-nav {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    flex: 0 0 auto;
    width: 100%;
    max-width: 100%;
    overflow-x: hidden;
    gap: 2px;
    padding: 4px 4px calc(4px + env(safe-area-inset-bottom));
    background: var(--h3m-surface);
    border-top: 1px solid var(--h3m-hairline);
  }
  .h3cx-mobile-nav button {
    min-height: 44px;
    min-width: 0;
    padding: 4px 2px !important;
    flex-direction: column;
    gap: 2px;
    border: 0 !important;
    background: transparent !important;
    color: var(--h3m-ink-muted);
    font-size: 0.75rem !important;
  }
  .h3cx-mobile-nav button[aria-pressed="true"] { background: var(--h3m-signal-soft) !important; color: var(--h3m-ink); }
  .h3cx-mobile-nav button[aria-pressed="true"] svg { color: var(--h3m-signal); }
  .h3cx-mobile-more { display: flex; flex-direction: column; gap: 8px; flex: 1; min-width: 0; overflow-y: auto; overflow-x: hidden; padding: 12px; }
  .h3cx-mobile-more > button { justify-content: flex-start; text-align: left; }
  .h3cx-mobile-more .h3cx-project-actions {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid var(--h3m-hairline);
  }
  .h3cx-mobile-more .h3cx-project-actions .h3ci-sr {
    position: static;
    width: auto;
    height: auto;
    margin: 0;
    overflow: visible;
    clip-path: none;
  }
  .h3cx-mobile-more .h3cx-project-actions button {
    justify-content: flex-start;
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .h3cx-studio *, .h3cx-studio *::before, .h3cx-studio *::after {
    transition: none !important;
    animation: none !important;
  }
}
`;

export function injectMagneticTheme() {
  if (typeof document === 'undefined' || !document.head) return null;
  const existing = document.getElementById(STYLE_ID);
  if (existing) return existing;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
  return style;
}
