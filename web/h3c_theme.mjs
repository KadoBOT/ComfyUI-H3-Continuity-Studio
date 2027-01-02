// Shared Studio CSS custom properties (:root), scoped dark-mode form controls,
// and unified modal dialog shell rules (.h3c-dialog).
// Zero external dependencies so Node unit tests import directly without a browser.

export const THEME_STYLE_ID = 'h3c-theme-style';

export const THEME_CSS = `
:root {
  /* Surfaces */
  --h3c-bg: #15171c;
  --h3c-surface: #1d2027;
  --h3c-surface-low: #181c23;
  --h3c-surface-recessed: #12151b;
  --h3c-surface-hover: #252a33;
  --h3c-surface-elevated: #222630;
  --h3c-surface-card: #1b1f29;
  --h3c-surface-overlay: rgba(15, 19, 27, 0.96);
  --h3c-popover-surface: #1d212a;
  --h3c-popover-border: #4b5363;
  --h3c-composer-surface: #191d24;
  --h3c-composer-border: #444d5e;
  --h3c-media-bg: #000000;
  --h3c-media-backdrop: #0b0e14;
  --h3c-overlay-scrim: rgba(13, 15, 20, 0.86);
  --h3c-shadow-popover: 0 12px 32px rgba(0, 0, 0, 0.62);

  /* Borders, radii & elevation */
  --h3c-border: #2c313c;
  --h3c-border-subtle: #262b36;
  --h3c-border-strong: #414754;
  --h3c-border-control: #6b768c;
  --h3c-state-active-border: #5b84c9;
  --h3c-dialog-radius: 12px;
  --h3c-control-radius: 6px;
  --h3c-dialog-shadow: 0 20px 60px rgba(0, 0, 0, 0.6);
  --h3c-backdrop: rgba(10, 14, 21, 0.75);
  --h3c-backdrop-blur: blur(2px);

  /* Text & icon tokens (WCAG 2.2 AA verified on dark Studio surfaces) */
  --h3c-text: #dfe3ea;
  --h3c-text-strong: #f0f3f8;
  --h3c-text-muted: #9ca5b5;
  --h3c-text-subtle: #8e98ab;
  --h3c-icon-muted: #8892a4;
  --h3c-placeholder: #9ca5b5;
  --h3c-action-muted: #939cab;
  --h3c-accent-text: #e3edff;
  --h3c-text-on-accent: #ffffff;

  /* Buttons & canonical Studio accent blue */
  --h3b-bg: #252a33;
  --h3b-line: #3a414d;
  --h3b-hover: #2e343f;
  --h3b-hover-line: #4b5363;
  --h3b-text: #dfe3ea;
  --h3b-muted: #aab1bd;
  --h3b-accent: #3d6bb8;
  --h3b-accent-line: #5283d6;
  --h3b-accent-hover: #335ea6;
  --h3b-accent-hover-line: #6b97e0;
  --h3b-pressed: #2a3a55;
  --h3b-pressed-line: #5b84c9;

  /* Semantic status tokens (danger, warning, success) */
  --h3c-danger: #b82330;
  --h3c-danger-border: #d6404d;
  --h3c-danger-hover: #9c1b27;
  --h3c-danger-hover-border: #c2303e;
  --h3c-danger-surface: #522026;
  --h3c-danger-surface-border: #b84a4f;
  --h3c-danger-text: #ffb4ab;
  --h3c-danger-toast-surface: #351f23;
  --h3c-danger-toast-border: #a95d65;
  --h3c-danger-toast-text: #ffd8d4;
  --h3c-danger-toast-action-bg: rgba(255, 216, 212, 0.12);
  --h3c-danger-toast-action-hover-bg: rgba(255, 216, 212, 0.22);
  --h3c-danger-toast-action-hover-border: #d4868e;
  --h3c-danger-toast-action-hover-text: #fff2f0;

  --h3c-warning-surface: #3b2d15;
  --h3c-warning-border: #b58632;
  --h3c-warning-text: #f5cf82;
  --h3c-warning-accent: #ffb95f;

  --h3c-success-surface: #244838;
  --h3c-success-border: #3d7a5e;
  --h3c-success-text: #9de2be;

  /* Semantic accent, comparison, badge & sparkline tokens */
  --h3c-accent-surface: #1b283f;
  --h3c-accent-surface-hover: #243654;
  --h3c-accent-muted: #8cb7ff;
  --h3c-badge-b-surface: #352716;
  --h3c-badge-b-border: #c9923b;
  --h3c-badge-b-text: #ffd694;
  --h3c-star-active: #eab308;
  --h3c-star-hover: #facc15;
  --h3c-status-ok: #49d68e;
  --h3c-status-warn: #f2b84b;
  --h3c-status-danger: #f2645a;
  --h3c-status-info: #78a9f5;
  --h3c-purple-surface: #291f3b;
  --h3c-purple-border: #7d5cb0;
  --h3c-purple-text: #ddc7ff;
  --h3c-retime-surface: rgba(139, 92, 246, 0.24);
  --h3c-retime-surface-hover: rgba(139, 92, 246, 0.36);
  --h3c-retime-border: #a78bfa;
  --h3c-retime-border-hover: #c4b5fd;
  --h3c-retime-text: #efe7ff;
  --h3c-retime-text-strong: #f5efff;

  /* Visual memory semantic diagram tokens */
  --h3c-memory-scene: #56cc8a;
  --h3c-memory-cast: #b48ef0;
  --h3c-memory-cast-hover: #c5a4f7;
  --h3c-memory-cast-ink: #160e24;
  --h3c-memory-pin: #8ee068;
  --h3c-memory-pin-hover: #a0ea7d;
  --h3c-memory-pin-ink: #0e160d;

  /* Focus outlines & target sizes */
  --h3c-focus-color: #8fbcff;
  --h3c-focus-width: 2px;
  --h3c-focus-offset: 1px;
  --h3c-focus-offset-inset: -2px;
  --h3c-target-min: 24px;
  --h3c-target-coarse: 44px;
  --h3c-target-gap: 4px;
}

/* Scope color-scheme: dark and canonical accent-color strictly to Studio roots and dialogs
   so unrelated ComfyUI host graph widgets are not altered. */
:where(
  .h3cx-studio,
  .h3c-dialog,
  .h3cd-dialog,
  .h3cl-dialog,
  .h3cb-batch-dialog,
  .h3cx-export-dialog,
  .h3cx-new-project,
  .h3cr-replacement,
  .h3cam,
  .h3csb-dialog,
  .h3cet-root,
  .h3csm,
  [data-h3c-surface]
) {
  color-scheme: dark;
  accent-color: var(--h3b-accent);
}

:where(
  .h3cx-studio,
  .h3c-dialog,
  .h3cd-dialog,
  .h3cl-dialog,
  .h3cb-batch-dialog,
  .h3cx-export-dialog,
  .h3cx-new-project,
  .h3cr-replacement,
  .h3cam,
  .h3csb-dialog,
  .h3cet-root,
  .h3csm,
  [data-h3c-surface]
) :where(select, option) {
  color-scheme: dark;
}

:where(
  .h3cx-studio,
  .h3c-dialog,
  .h3cd-dialog,
  .h3cl-dialog,
  .h3cb-batch-dialog,
  .h3cx-export-dialog,
  .h3cx-new-project,
  .h3cr-replacement,
  .h3cam,
  .h3csb-dialog,
  .h3cet-root,
  .h3csm,
  [data-h3c-surface]
) select option {
  background: var(--h3c-surface);
  color: var(--h3c-text);
}

/* Shared modal dialog shell (.h3c-dialog) */
.h3c-dialog:not([open]) {
  display: none;
}

/* Shared inline optional-socket setup callout (.h3c-socket-callout) */
.h3c-socket-callout {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3c-surface-recessed, #12151b);
  border: 1px solid var(--h3c-border, #2c313c);
  border-left: 2px solid #ffb95f;
  color: var(--h3c-text, #dfe3ea);
  font-size: 12px;
  line-height: 1.45;
  min-width: 0;
}
.h3c-socket-callout[hidden] {
  display: none !important;
}
.h3c-socket-callout-body {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}
.h3c-socket-callout-icon {
  flex: 0 0 auto;
  color: #ffb95f;
  font-size: 14px;
  line-height: 1.3;
  user-select: none;
}
.h3c-socket-callout-text {
  margin: 0;
  color: var(--h3c-text, #dfe3ea);
  overflow-wrap: anywhere;
}
.h3c-socket-callout-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.h3c-socket-callout.is-stacked .h3c-socket-callout-actions {
  flex-direction: column;
  align-items: stretch;
}
.h3c-socket-reveal-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 30px;
  padding: 5px 12px;
  border: 1px solid var(--h3b-accent-line, #5280cc);
  border-radius: var(--h3c-control-radius, 6px);
  background: var(--h3b-accent, #294f8f);
  color: #ffffff;
  font: 600 12px/1.25 system-ui, sans-serif;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.15s, border-color 0.15s;
}
.h3c-socket-reveal-btn:hover:not(:disabled) {
  background: var(--h3b-accent-hover, #335ea6);
  border-color: var(--h3b-accent-hover-line, #6b97e0);
}
.h3c-socket-reveal-btn:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset, 2px);
}
.h3c-socket-callout.is-stacked .h3c-socket-reveal-btn {
  width: 100%;
  justify-content: center;
}
.h3c-socket-show-all-btn {
  background: transparent !important;
  border: 0 !important;
  padding: 2px 4px !important;
  min-height: 24px !important;
  color: var(--h3c-text-muted, #9ca5b5) !important;
  font-size: 11px !important;
  font-weight: 500 !important;
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
  align-self: center;
}
.h3c-socket-show-all-btn:hover:not(:disabled) {
  color: var(--h3c-focus-color, #8fbcff) !important;
  background: transparent !important;
}
.h3c-socket-show-all-btn:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset, 2px);
  border-radius: 3px;
}
.h3c-dialog[open] {
  position: fixed;
  inset: 0;
  margin: auto;
  padding: 0;
  max-width: calc(100vw - 32px);
  max-height: 86dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--h3c-surface);
  color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong);
  border-radius: var(--h3c-dialog-radius);
  font: 14px/1.45 system-ui, sans-serif;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3c-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
}
.h3c-dialog * {
  box-sizing: border-box;
}
.h3c-dialog [hidden] {
  display: none !important;
}
.h3c-dialog-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  background: var(--h3c-surface);
  border-bottom: 1px solid var(--h3c-border-strong);
}
.h3c-dialog-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3c-dialog-subtitle {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--h3b-muted);
}
.h3c-dialog-close {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 30px;
  min-height: 30px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: var(--h3c-control-radius);
  background: transparent;
  color: var(--h3b-muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  transition: background-color 0.15s, color 0.15s;
}
.h3c-dialog-close:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: transparent;
  color: var(--h3c-text-strong);
}
.h3c-dialog-close:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-dialog-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.h3c-dialog-foot {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 18px;
  background: var(--h3c-surface-low);
  border-top: 1px solid var(--h3c-border-strong);
}

/* Shared dark form controls */
.h3c-select,
.h3c-input {
  width: 100%;
  min-width: 0;
  min-height: 32px;
  padding: 6px 10px;
  background: var(--h3c-surface-recessed);
  color: var(--h3c-text);
  border: 1px solid var(--h3c-border-control, #6b768c);
  border-radius: var(--h3c-control-radius);
  font: 13px/1.3 system-ui, sans-serif;
  color-scheme: dark;
}
.h3c-select:disabled,
.h3c-input:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.h3c-select option {
  background: var(--h3c-surface);
  color: var(--h3c-text);
}
.h3c-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--h3b-line);
  border-radius: var(--h3c-control-radius);
  background: var(--h3b-bg);
  color: var(--h3b-text);
  font: 500 13px/1.25 system-ui, sans-serif;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.15s, border-color 0.15s, color 0.15s;
}
.h3c-btn:hover:not(:disabled) {
  background: var(--h3b-hover);
  border-color: var(--h3b-hover-line);
}
.h3c-btn:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3c-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
.h3c-btn-primary {
  background: var(--h3b-accent);
  border-color: var(--h3b-accent-line);
  color: #ffffff;
  font-weight: 600;
}
.h3c-btn-primary:hover:not(:disabled) {
  background: var(--h3b-accent-hover);
  border-color: var(--h3b-accent-hover-line);
}
.h3c-btn-danger {
  background: var(--h3c-danger);
  border-color: var(--h3c-danger-border);
  color: var(--h3c-text-on-accent, #ffffff);
  font-weight: 600;
}
.h3c-btn-danger:hover:not(:disabled) {
  background: var(--h3c-danger-hover);
  border-color: var(--h3c-danger-hover-border);
}

/* Shared 24px minimum pointer-target utilities (WCAG 2.2 SC 2.5.8 / C42) */
.h3c-target-24 {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: var(--h3c-target-min, 24px);
  min-height: var(--h3c-target-min, 24px);
  box-sizing: border-box;
}
.h3c-checkbox-target {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--h3c-target-gap, 4px);
  min-width: var(--h3c-target-min, 24px);
  min-height: var(--h3c-target-min, 24px);
  box-sizing: border-box;
  cursor: pointer;
}

/* Shared 24px minimum hit-target checkboxes across Studio, dialogs, standalone TimelineEditor, SceneMapEditor, and .h3c-checkbox-target */
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"],
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"],
.h3c-checkbox-target > input[type="checkbox"] {
  appearance: none;
  -webkit-appearance: none;
  box-sizing: border-box;
  width: var(--h3c-target-min, 24px);
  height: var(--h3c-target-min, 24px);
  min-width: var(--h3c-target-min, 24px);
  min-height: var(--h3c-target-min, 24px);
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  display: inline-grid;
  place-items: center;
  flex: 0 0 auto;
  cursor: pointer;
  vertical-align: middle;
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]::before,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]::before,
.h3c-checkbox-target > input[type="checkbox"]::before {
  content: "";
  width: 16px;
  height: 16px;
  box-sizing: border-box;
  border-radius: 4px;
  border: 1.5px solid var(--h3c-border-control, #6b768c);
  background: var(--h3c-surface-recessed, #12151b);
  transition: background-color 0.12s ease, border-color 0.12s ease;
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:hover:not(:disabled)::before,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:hover:not(:disabled)::before,
.h3c-checkbox-target > input[type="checkbox"]:hover:not(:disabled)::before {
  border-color: #8493ab;
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:checked::before,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:checked::before,
.h3c-checkbox-target > input[type="checkbox"]:checked::before {
  border-color: var(--h3b-accent-line, #5283d6);
  background-color: var(--h3b-accent, #3d6bb8);
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.2 6.2 4.8 8.8 9.8 3.3' fill='none' stroke='%23ffffff' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: center;
  background-size: 12px 12px;
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:indeterminate::before,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:indeterminate::before,
.h3c-checkbox-target > input[type="checkbox"]:indeterminate::before {
  border-color: var(--h3b-accent-line, #5283d6);
  background-color: var(--h3b-accent, #3d6bb8);
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 12 12'%3E%3Cpath d='M2.5 6h7' fill='none' stroke='%23ffffff' stroke-width='1.8' stroke-linecap='round'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: center;
  background-size: 12px 12px;
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:focus-visible,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:focus-visible,
.h3c-checkbox-target > input[type="checkbox"]:focus-visible {
  outline: var(--h3c-focus-width, 2px) solid var(--h3c-focus-color, #8fbcff);
  outline-offset: var(--h3c-focus-offset, 1px);
}
:is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:disabled,
:is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:disabled,
.h3c-checkbox-target > input[type="checkbox"]:disabled {
  opacity: 0.45;
  cursor: default;
}
@media (forced-colors: active) {
  :root {
    --h3c-border-control: ButtonBorder;
    --h3c-state-active-border: Highlight;
    --h3c-forced-active-bg: Highlight;
    --h3c-forced-active-text: HighlightText;
    --h3c-forced-graphic: CanvasText;
    --h3c-forced-border: ButtonBorder;
  }
  :is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"],
  :is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"],
  .h3c-checkbox-target > input[type="checkbox"] {
    appearance: auto;
    -webkit-appearance: auto;
    display: inline-block;
    padding: 4px;
    accent-color: Highlight;
  }
  :is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]::before,
  :is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]::after,
  :is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]::before,
  :is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]::after,
  .h3c-checkbox-target > input[type="checkbox"]::before,
  .h3c-checkbox-target > input[type="checkbox"]::after {
    content: none;
  }
  :is(.h3ct-root, .h3ct-bulk-panel, .h3cx-studio, .h3cx-export-dialog, .h3cb-paste-dialog, .h3csm) input[type="checkbox"]:disabled,
  :is(.h3c-dialog, [data-h3c-surface]) input[type="checkbox"]:disabled,
  .h3c-checkbox-target > input[type="checkbox"]:disabled {
    opacity: 1;
  }
}
`;

export function ensureThemeStyle() {
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(THEME_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = THEME_STYLE_ID;
  style.textContent = THEME_CSS;
  document.head.append(style);
}
