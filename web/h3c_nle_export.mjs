import {ensureThemeStyle} from './h3c_theme.mjs?v=51de5e61ad5a';
import {createModalFocusManager} from './h3c_focus_trap.mjs?v=b350e23a78be';
import {decorateIcon} from './h3c_icons.mjs?v=614983894ecd';
import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
import {stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {visibleFrames} from './h3c_timeline_model.mjs?v=4a25679faa1b';

export const NLE_EXPORT_URL = '/h3c/timeline/export-nle';
export const STYLE_ID = 'h3c-nle-export-style';

export const NLE_FORMATS = [
  {
    id: 'fcpxml',
    ext: '.fcpxml',
    title: 'DaVinci Resolve / Final Cut Pro',
    badge: 'FCPXML 1.11',
    description: 'Exact 1/24s rational source trims, multi-track video lanes, dissolves, audio windows, markers & captions.',
  },
  {
    id: 'otio',
    ext: '.otio',
    title: 'OpenTimelineIO',
    badge: 'Timeline.1 JSON',
    description: 'ASWF RationalTime interchange for DaVinci Resolve, Premiere OTIO, Nuke Studio, RV & Python pipelines.',
  },
  {
    id: 'edl',
    ext: '.edl',
    title: 'Premiere Pro / Avid CMX 3600',
    badge: '24fps NDF EDL',
    description: 'Industry-standard HH:MM:SS:FF edit decision list with cross-dissolves, reel names & marker locators.',
  },
  {
    id: 'zip',
    ext: '.zip',
    title: 'Portable NLE Bundle',
    badge: 'All-in-One ZIP',
    description: 'Self-contained package with .fcpxml + .otio + .edl + .srt subtitles + relative media/manifest.json.',
  },
];

const CSS = `
.h3cx-nle-dialog {
  background: var(--h3c-surface);
  color: var(--h3c-text);
  border: 1px solid var(--h3c-border-strong);
  border-radius: var(--h3c-dialog-radius);
  padding: 18px 20px;
  width: min(520px, calc(100vw - 32px));
  max-height: calc(100vh - 40px);
  overflow: auto;
  box-shadow: var(--h3c-dialog-shadow);
}
.h3cx-nle-dialog::backdrop {
  background: var(--h3c-backdrop);
  backdrop-filter: var(--h3c-backdrop-blur);
}
.h3cx-nle-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}
.h3cx-nle-title {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
  color: var(--h3c-text-strong);
}
.h3cx-nle-summary {
  margin: 0 0 14px;
  font-size: 12.5px;
  color: var(--h3c-text-muted);
}
.h3cx-nle-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 14px;
}
.h3cx-nle-option {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--h3c-border);
  background: var(--h3c-surface-card);
  color: inherit;
  cursor: pointer;
  width: 100%;
  transition: border-color 0.14s ease, background 0.14s ease;
}
.h3cx-nle-option:hover {
  border-color: var(--h3b-hover-line);
  background: var(--h3c-surface-hover);
}
.h3cx-nle-option[aria-checked="true"] {
  border-color: var(--h3b-accent-line);
  background: var(--h3c-accent-surface);
}
.h3cx-nle-option:focus-visible {
  outline: var(--h3c-focus-width) solid var(--h3c-focus-color);
  outline-offset: var(--h3c-focus-offset);
}
.h3cx-nle-opt-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 8px;
}
.h3cx-nle-opt-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--h3c-text-strong);
}
.h3cx-nle-opt-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--h3c-surface-elevated);
  color: var(--h3c-text-muted);
}
.h3cx-nle-option[aria-checked="true"] .h3cx-nle-opt-badge {
  background: var(--h3b-pressed);
  color: var(--h3c-accent-text);
}
.h3cx-nle-opt-desc {
  font-size: 12px;
  line-height: 1.4;
  color: var(--h3c-text-muted);
}
.h3cx-nle-media-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--h3c-text);
  margin-bottom: 14px;
  padding: 8px 10px;
  border-radius: var(--h3c-control-radius);
  background: var(--h3c-surface-recessed);
  border: 1px solid var(--h3c-border);
}
.h3cx-nle-status {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--h3c-accent-text);
}
.h3cx-nle-status.is-error {
  color: var(--h3c-danger-text);
}
.h3cx-nle-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
`;

function ensureStyles() {
  ensureThemeStyle();
  if (typeof document === 'undefined' || !document.head) return;
  if (document.getElementById?.(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function makeEl(tag, className = '', text = '') {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) setText(node, text);
  return node;
}

export function summarizeTimelineForNle(state) {
  const boxes = Array.isArray(state?.boxes) ? state.boxes : [];
  const activeBridges = (Array.isArray(state?.bridges) ? state.bridges : []).filter(
    (b) => b && !b.bypass && ['insert', 'flf2va', 'edit'].includes(b.mode ?? 'insert'),
  );
  const vTracks = Array.isArray(state?.tracks)
    ? state.tracks.filter((t) => t?.type === 'video').length || 1
    : 1;
  const markers = Array.isArray(state?.markers) ? state.markers.length : 0;
  const cueCount = (Array.isArray(state?.timed_text?.cues) && state?.timed_text?.enabled !== false
    ? state.timed_text.cues.length
    : 0)
    + (Array.isArray(state?.text_lanes)
      ? state.text_lanes.reduce((acc, l) => {
        if (!l || l.enabled === false || l.attachment?.enabled === false) return acc;
        const cues = Array.isArray(l.attachment?.cues)
          ? l.attachment.cues
          : (Array.isArray(l.cues) ? l.cues : null);
        return acc + (cues ? cues.length : 0);
      }, 0)
      : 0);
  let frames = 0;
  if (Array.isArray(state?.tracks)) {
    for (let i = 0; i < boxes.length; i += 1) {
      const start = Number(boxes[i]?.start) || 0;
      frames = Math.max(frames, start + visibleFrames(state, i));
    }
  } else {
    for (let i = 0; i < boxes.length; i += 1) frames += visibleFrames(state, i);
  }
  for (const br of activeBridges) {
    if ((br.mode ?? 'insert') !== 'edit') frames += Number(br.frames) || 0;
  }
  return {
    clips: boxes.length,
    bridges: activeBridges.length,
    videoTracks: vTracks,
    markers,
    captions: cueCount,
    frames,
    seconds: Number((frames / 24).toFixed(2)),
  };
}

export function buildNleExportPayload(host, {format = 'fcpxml', includeMedia = false, download = true} = {}) {
  const managedId = host?.project?.project?.id;
  if (managedId) {
    return {
      target: {kind: 'managed', id: String(managedId)},
      format,
      include_media: Boolean(includeMedia),
      download: Boolean(download),
    };
  }
  const req = typeof host?.requestBody === 'function'
    ? host.requestBody()
    : {
        name: host?.sequenceName?.() ?? '',
        timeline: host?.editor?.state ? stringifyJSON(host.editor.state) : '{"version":1,"prompt":"","boxes":[]}',
        settings: {},
      };
  return {
    ...req,
    format,
    include_media: Boolean(includeMedia),
    download: Boolean(download),
  };
}

function parseFilenameFromHeaders(headers, fallback) {
  const direct = headers?.get?.('x-h3c-export-filename') || headers?.get?.('X-H3C-Export-Filename');
  if (direct && String(direct).trim()) return String(direct).trim();
  const disp = headers?.get?.('content-disposition') || headers?.get?.('Content-Disposition') || '';
  const match = /filename="([^"]+)"/i.exec(disp);
  return match?.[1]?.trim() || fallback;
}

export class NleExportModal {
  constructor(studio, {fetchFn = null, onTriggerDownload = null} = {}) {
    ensureStyles();
    this.studio = studio;
    this.fetchFn = fetchFn;
    this.onTriggerDownload = onTriggerDownload;
    this.selectedFormat = 'fcpxml';
    this.includeMedia = false;
    this.busy = false;

    this.button = makeEl('button', 'h3ct-button h3cx-export-nle');
    this.button.type = 'button';
    this.button.addEventListener('click', () => this.open());
    decorateIcon(this.button, 'archive', 'Export NLE timeline (.fcpxml, .otio, .edl, .zip)');

    this._buildDialog();
  }

  _buildDialog() {
    const dialog = this.dialog = makeEl('dialog', 'h3c-dialog h3cx-nle-dialog');
    dialog.setAttribute('data-h3c-surface', '');
    dialog.tabIndex = -1;
    dialog.setAttribute('aria-label', 'Export NLE timeline');
    this._focusManager = createModalFocusManager({
      container: () => this.dialog,
      initialFocus: () => this.optionButtons.get(this.selectedFormat),
      restoreFocus: true,
    });

    const head = makeEl('div', 'h3cx-nle-head');
    const title = makeEl('h2', 'h3cx-nle-title', 'Export NLE Timeline');
    this.closeBtn = makeEl('button', 'h3ct-button', 'Close');
    this.closeBtn.type = 'button';
    this.closeBtn.title = 'Close NLE export';
    this.closeBtn.addEventListener('click', () => this.close());
    head.append(title, this.closeBtn);

    this.summaryEl = makeEl('p', 'h3cx-nle-summary', '');

    this.listEl = makeEl('div', 'h3cx-nle-list');
    this.listEl.setAttribute('role', 'radiogroup');
    this.listEl.setAttribute('aria-label', 'NLE interchange format');
    this.optionButtons = new Map();

    for (const fmt of NLE_FORMATS) {
      const opt = makeEl('button', 'h3cx-nle-option');
      opt.type = 'button';
      opt.dataset.format = fmt.id;
      opt.setAttribute('role', 'radio');
      const top = makeEl('div', 'h3cx-nle-opt-top');
      top.append(
        makeEl('span', 'h3cx-nle-opt-name', `${fmt.title} (${fmt.ext})`),
        makeEl('span', 'h3cx-nle-opt-badge', fmt.badge),
      );
      const desc = makeEl('span', 'h3cx-nle-opt-desc', fmt.description);
      opt.append(top, desc);
      opt.addEventListener('click', () => this.selectFormat(fmt.id));
      this.optionButtons.set(fmt.id, opt);
      this.listEl.append(opt);
    }

    this.mediaRow = makeEl('label', 'h3cx-nle-media-row');
    this.mediaCheckbox = makeEl('input');
    this.mediaCheckbox.type = 'checkbox';
    this.mediaCheckbox.addEventListener('change', () => {
      this.includeMedia = Boolean(this.mediaCheckbox.checked);
    });
    this.mediaLabel = makeEl('span', '', 'Bundle active rendered clip & soundtrack media files inside media/');
    this.mediaRow.append(this.mediaCheckbox, this.mediaLabel);

    this.statusEl = makeEl('p', 'h3cx-nle-status');
    this.statusEl.hidden = true;

    const foot = makeEl('div', 'h3cx-nle-foot');
    this.cancelBtn = makeEl('button', 'h3ct-button', 'Cancel');
    this.cancelBtn.type = 'button';
    this.cancelBtn.addEventListener('click', () => this.close());
    this.downloadBtn = makeEl('button', 'h3ct-button h3ct-primary h3cx-nle-submit', 'Download .fcpxml');
    this.downloadBtn.type = 'button';
    this.downloadBtn.addEventListener('click', () => this.downloadSelected());
    foot.append(this.cancelBtn, this.downloadBtn);

    dialog.append(head, this.summaryEl, this.listEl, this.mediaRow, this.statusEl, foot);

    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      this.close();
    });
    dialog.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Escape') {
        event.preventDefault();
        this.close();
      }
    });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) this.close();
    });

    this.selectFormat('fcpxml');
  }

  mount(parent) {
    if (parent && this.dialog.parentNode !== parent) {
      parent.append(this.dialog);
    }
  }

  get isOpen() {
    return Boolean(this.dialog?.open);
  }

  selectFormat(formatId) {
    if (!this.optionButtons.has(formatId)) return;
    this.selectedFormat = formatId;
    for (const [id, btn] of this.optionButtons.entries()) {
      btn.setAttribute('aria-checked', id === formatId ? 'true' : 'false');
    }
    const spec = NLE_FORMATS.find((f) => f.id === formatId) ?? NLE_FORMATS[0];
    this.mediaRow.hidden = formatId !== 'zip';
    this._syncDownloadLabel(spec);
  }

  _syncDownloadLabel(spec = NLE_FORMATS.find((f) => f.id === this.selectedFormat) ?? NLE_FORMATS[0]) {
    if (this.busy && typeof document !== 'undefined' && document.activeElement === this.downloadBtn && this.isOpen) {
      this.dialog.focus?.({preventScroll: true});
    }
    setText(this.downloadBtn, this.busy ? `Exporting ${spec.ext}…` : `Download ${spec.ext}`);
    this.downloadBtn.disabled = this.busy;
  }

  refreshSummary() {
    const state = this.studio?.host?.editor?.state;
    const stats = summarizeTimelineForNle(state);
    const parts = [
      `${stats.clips} ${stats.clips === 1 ? 'clip' : 'clips'}`,
      `${stats.seconds}s @ 24 fps`,
    ];
    if (stats.videoTracks > 1) parts.push(`${stats.videoTracks} video tracks`);
    if (stats.bridges > 0) parts.push(`${stats.bridges} ${stats.bridges === 1 ? 'bridge' : 'bridges'}`);
    if (stats.markers > 0) parts.push(`${stats.markers} ${stats.markers === 1 ? 'marker' : 'markers'}`);
    if (stats.captions > 0) parts.push(`${stats.captions} ${stats.captions === 1 ? 'caption' : 'captions'}`);
    setText(this.summaryEl, parts.join(' · '));
  }

  open() {
    if (!this.studio?.host) return;
    this.mount(this.studio.root);
    this.statusEl.hidden = true;
    this.statusEl.classList.remove('is-error');
    this.refreshSummary();
    if (typeof this.dialog.showModal === 'function') {
      if (!this.dialog.open) this.dialog.showModal();
    } else {
      this.dialog.open = true;
      this.dialog.setAttribute('open', '');
    }
    this._focusManager?.activate({focus: false});
    this.optionButtons.get(this.selectedFormat)?.focus?.();
  }

  close() {
    if (!this.dialog?.open) return;
    if (typeof this.dialog.close === 'function') {
      this.dialog.close();
    } else {
      this.dialog.open = false;
      this.dialog.removeAttribute('open');
    }
    this._focusManager?.deactivate();
  }

  async downloadSelected() {
    if (this.busy || !this.studio?.host) return null;
    const format = this.selectedFormat;
    const spec = NLE_FORMATS.find((f) => f.id === format) ?? NLE_FORMATS[0];
    const includeMedia = format === 'zip' && Boolean(this.includeMedia);
    const payload = buildNleExportPayload(this.studio.host, {format, includeMedia, download: true});

    this.busy = true;
    this.statusEl.hidden = true;
    this.statusEl.classList.remove('is-error');
    this._syncDownloadLabel(spec);

    try {
      const fetcher = this.fetchFn
        ?? (typeof this.studio.host?.exportNle === 'function' ? (url, init) => this.studio.host.exportNle(url, init) : null)
        ?? globalThis.fetch;
      if (typeof fetcher !== 'function') {
        throw new Error('Browser fetch is unavailable.');
      }
      const response = await fetcher(NLE_EXPORT_URL, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: stringifyJSON(payload),
      });
      if (!response.ok) {
        let message = `NLE export failed (HTTP ${response.status})`;
        try {
          const errJson = await response.json();
          const detail = errJson?.error;
          if (typeof detail === 'string' && detail) message = detail;
          else if (typeof detail?.message === 'string' && detail.message) message = detail.message;
        } catch {
          // ignore non-JSON error body
        }
        throw new Error(message);
      }

      const blob = await response.blob();
      const fallbackName = format === 'zip' ? `timeline_nle_bundle${spec.ext}` : `timeline${spec.ext}`;
      const filename = parseFilenameFromHeaders(response.headers, fallbackName);
      this._triggerBrowserDownload(blob, filename);

      setText(this.statusEl, `Downloaded ${filename}`);
      this.statusEl.classList.remove('is-error');
      this.statusEl.hidden = false;
      return {ok: true, filename, format, size: blob?.size ?? 0};
    } catch (error) {
      const msg = error?.message || String(error);
      setText(this.statusEl, msg);
      this.statusEl.classList.add('is-error');
      this.statusEl.hidden = false;
      return {ok: false, error: msg};
    } finally {
      this.busy = false;
      this._syncDownloadLabel(spec);
      if (this.isOpen) this.downloadBtn.focus?.({preventScroll: true});
    }
  }

  _triggerBrowserDownload(blob, filename) {
    if (typeof this.onTriggerDownload === 'function') {
      this.onTriggerDownload({blob, filename});
      return;
    }
    const urlApi = globalThis.URL;
    if (!urlApi || typeof urlApi.createObjectURL !== 'function') return;
    const objectUrl = urlApi.createObjectURL(blob);
    const link = makeEl('a');
    link.setAttribute('href', objectUrl);
    link.setAttribute('download', filename);
    link.hidden = true;
    (this.studio?.root ?? document.head)?.append?.(link);
    try {
      link.click();
    } finally {
      link.remove?.();
      setTimeout(() => urlApi.revokeObjectURL?.(objectUrl), 1000);
    }
  }
}
