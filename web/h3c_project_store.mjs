// Unified Studio project persistence client for /h3c/projects/*.
// Uses debounced event-driven writes (zero polling timers), serialized in-flight saves,
// cross-project generation guards, and non-blocking revision mismatch checks.
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=13b1a5354f5a';
import {canonicalJson} from './h3c_project_switch.mjs?v=8ccc0cb01d7c';
import {formatUserError, parseRetryAfterMs, readJsonResponseSafe} from './h3c_copy.mjs?v=57ebc74834cd';

const MAX_ERROR_REASON_LEN = 160;
// Fallback retry delays when no Retry-After header is present; when the server sends
// Retry-After: 1 (1000 ms), each retry respects that floor up to DEFAULT_MAX_RETRY_DELAY_MS
// (yielding [1000, 1000] ms across the 2 bounded retry attempts).
const DEFAULT_SAVE_RETRY_DELAYS_MS = Object.freeze([250, 750]);
const DEFAULT_MAX_RETRY_DELAY_MS = 1500;
const MIN_BACKUP_INTERVAL_MINUTES = 1;
const MAX_BACKUP_INTERVAL_MINUTES = 120;
const MIN_MAX_AUTO_BACKUPS = 1;
const MAX_MAX_AUTO_BACKUPS = 100;

export const DEFAULT_BACKUP_SETTINGS = Object.freeze({
  enabled: true,
  interval_minutes: 5,
  max_auto_backups: 10,
  pre_destructive_enabled: true,
});

export function normalizeBackupSettings(raw = null, base = DEFAULT_BACKUP_SETTINGS) {
  const current = {
    enabled: typeof base?.enabled === 'boolean' ? base.enabled : DEFAULT_BACKUP_SETTINGS.enabled,
    interval_minutes: Number.isInteger(base?.interval_minutes)
      ? Math.max(MIN_BACKUP_INTERVAL_MINUTES, Math.min(MAX_BACKUP_INTERVAL_MINUTES, base.interval_minutes))
      : DEFAULT_BACKUP_SETTINGS.interval_minutes,
    max_auto_backups: Number.isInteger(base?.max_auto_backups)
      ? Math.max(MIN_MAX_AUTO_BACKUPS, Math.min(MAX_MAX_AUTO_BACKUPS, base.max_auto_backups))
      : DEFAULT_BACKUP_SETTINGS.max_auto_backups,
    pre_destructive_enabled: typeof base?.pre_destructive_enabled === 'boolean'
      ? base.pre_destructive_enabled
      : DEFAULT_BACKUP_SETTINGS.pre_destructive_enabled,
  };
  if (!raw || typeof raw !== 'object') return current;
  if (typeof raw.enabled === 'boolean') current.enabled = raw.enabled;
  if (typeof raw.pre_destructive_enabled === 'boolean') current.pre_destructive_enabled = raw.pre_destructive_enabled;
  const rawInterval = Number(raw.interval_minutes);
  if (Number.isFinite(rawInterval) && raw.interval_minutes !== null && raw.interval_minutes !== '' && typeof raw.interval_minutes !== 'boolean') {
    current.interval_minutes = Math.max(
      MIN_BACKUP_INTERVAL_MINUTES,
      Math.min(MAX_BACKUP_INTERVAL_MINUTES, Math.round(rawInterval)),
    );
  }
  const rawMax = Number(raw.max_auto_backups);
  if (Number.isFinite(rawMax) && raw.max_auto_backups !== null && raw.max_auto_backups !== '' && typeof raw.max_auto_backups !== 'boolean') {
    current.max_auto_backups = Math.max(
      MIN_MAX_AUTO_BACKUPS,
      Math.min(MAX_MAX_AUTO_BACKUPS, Math.round(rawMax)),
    );
  }
  return current;
}

function sanitizeErrorText(raw) {
  const text = String(raw ?? '')
    .replace(/<[^>]+>/g, ' ')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line && !/^at\s+\S+/i.test(line)) ?? '';
  const compact = text.replace(/\s+/g, ' ').trim();
  if (!compact) return '';
  return compact.length > MAX_ERROR_REASON_LEN
    ? `${compact.slice(0, MAX_ERROR_REASON_LEN - 1).trimEnd()}…`
    : compact;
}

export function isProjectNotFoundError(error) {
  return Boolean(error && error.status === 404 && !error.isNetworkError);
}

export function formatPersistenceError(error) {
  if (!error) return 'Unknown error';
  const status = typeof error.status === 'number' && error.status > 0 ? error.status : 0;
  const isNetwork = Boolean(error.isNetworkError);
  const rawMessage = sanitizeErrorText(error.reason ?? error.message ?? error);

  if (isNetwork) {
    if (!rawMessage || /^failed to fetch$/i.test(rawMessage) || /^networkerror/i.test(rawMessage) || /^load failed$/i.test(rawMessage)) {
      return 'Network error (server unreachable)';
    }
    return /^network error/i.test(rawMessage) ? rawMessage : `Network error (${rawMessage})`;
  }

  if (status >= 500) {
    if (typeof error.error_code === 'string' && error.error_code.startsWith('storage_') && rawMessage) {
      return rawMessage;
    }
    if (!rawMessage || rawMessage === `HTTP ${status}` || rawMessage === `Server error ${status}`) {
      return `Server error ${status}`;
    }
    if (new RegExp(`\\b${status}\\b`).test(rawMessage)) return rawMessage;
    return `Server error ${status} (${rawMessage})`;
  }

  if (status > 0) {
    if (!rawMessage || rawMessage === `HTTP ${status}`) return `HTTP ${status}`;
    if (new RegExp(`\\b${status}\\b`).test(rawMessage)) return rawMessage;
    return `HTTP ${status} (${rawMessage})`;
  }

  return rawMessage || 'Unexpected error';
}

export function bindPersistenceUnloadGuard({
  target = globalThis.window,
  isDirty = () => false,
  hasSaveError = () => false,
  canFlushKeepalive = () => false,
  onKeepaliveFlush = () => {},
} = {}) {
  if (!target || typeof target.addEventListener !== 'function') {
    return {destroy() {}};
  }
  const onBeforeUnload = (event) => {
    if (!isDirty() && !hasSaveError()) return undefined;
    event?.preventDefault?.();
    if (event) event.returnValue = '';
    return '';
  };
  const onPageHide = () => {
    if (!canFlushKeepalive() || !isDirty()) return;
    try {
      onKeepaliveFlush();
    } catch {
      // Best-effort keepalive flush must never block page teardown.
    }
  };
  target.addEventListener('beforeunload', onBeforeUnload);
  target.addEventListener('pagehide', onPageHide);
  return {
    onBeforeUnload,
    onPageHide,
    destroy() {
      target.removeEventListener?.('beforeunload', onBeforeUnload);
      target.removeEventListener?.('pagehide', onPageHide);
    },
  };
}

export class ProjectStoreClient {
  constructor({
    fetchImpl = (...args) => globalThis.fetch(...args),
    baseUrl = '/h3c/projects',
    debounceMs = 400,
    onStatus = () => {},
    clientId = null,
    saveRetryDelaysMs = DEFAULT_SAVE_RETRY_DELAYS_MS,
    maxRetryDelayMs = null,
  } = {}) {
    this._fetch = fetchImpl;
    this._baseUrl = baseUrl.replace(/\/+$/, '');
    this._debounceMs = debounceMs;
    this._onStatus = onStatus;
    this._saveRetryDelaysMs = Array.isArray(saveRetryDelaysMs)
      ? saveRetryDelaysMs.map((ms) => Math.max(0, Number(ms) || 0))
      : [...DEFAULT_SAVE_RETRY_DELAYS_MS];
    this._maxRetryDelayMs = typeof maxRetryDelayMs === 'number' && maxRetryDelayMs >= 0
      ? maxRetryDelayMs
      : (saveRetryDelaysMs === DEFAULT_SAVE_RETRY_DELAYS_MS
        ? DEFAULT_MAX_RETRY_DELAY_MS
        : Math.max(0, ...this._saveRetryDelaysMs));
    this.clientId = clientId || (globalThis.crypto?.randomUUID?.()
      ?? `h3c_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`);
    this.projectId = null;
    this.revision = null;
    this.diskSig = null;
    this.lastLoaded = null;
    this._bindGen = 0;
    this._saveGen = 0;
    this._saveEpoch = 0;
    this._timer = null;
    this._retryTimer = null;
    this._retryCancel = null;
    this._pendingPayload = null;
    this._pendingResolvers = [];
    this._inFlightSave = false;
    this._queuedPayload = null;
    this._queuedResolvers = [];
    this._activeRestores = new Set();
    this._deferredDebouncedSave = false;
    this._backupSettings = {...DEFAULT_BACKUP_SETTINGS};
    this._backupIntervalMsOverride = null;
    this._backupGetPayload = null;
    this._onBackupCreated = null;
    this._onBackupError = null;
    this._backupDirty = false;
    this._backupEditGen = 0;
    this._backupTimer = null;
    this._backupInFlight = false;
    this._lastBackupPayload = null;
  }

  _requireProjectId(id = this.projectId) {
    if (!id) throw new Error('ProjectStoreClient: no project_id bound.');
    return id;
  }

  _clearDebounceTimer() {
    if (this._timer !== null) {
      clearTimeout(this._timer);
      this._timer = null;
    }
  }

  _clearRetryTimer() {
    if (this._retryCancel !== null) {
      const cancel = this._retryCancel;
      this._retryCancel = null;
      cancel();
    }
    if (this._retryTimer !== null) {
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
    }
  }

  _cancelPendingSaves() {
    this._clearDebounceTimer();
    this._clearRetryTimer();
    this._deferredDebouncedSave = false;
    const pending = [...this._pendingResolvers, ...this._queuedResolvers];
    this._pendingPayload = null;
    this._pendingResolvers = [];
    this._queuedPayload = null;
    this._queuedResolvers = [];
    for (const waiter of pending) waiter.resolve({cancelled: true});
  }

  _invalidateSaves() {
    this._saveEpoch += 1;
    this._cancelPendingSaves();
    this._inFlightSave = false;
  }

  _isCurrentBinding(pid, gen) {
    return this.projectId === pid && this._bindGen === gen;
  }

  _isCurrentSave(pid, gen, saveEpoch) {
    return this._isCurrentBinding(pid, gen) && this._saveEpoch === saveEpoch;
  }

  _hasRestoreInFlight(pid = this.projectId, gen = this._bindGen) {
    if (!pid) return false;
    for (const active of this._activeRestores) {
      if (active.pid === pid && active.gen === gen) {
        return true;
      }
    }
    return false;
  }

  _makeSaveEnvelope(payload, epoch = this._saveEpoch) {
    const copy = {...(payload || {})};
    const explicitExpectedRevision = copy.expected_revision !== undefined || Boolean(copy.force);
    const expectedRevision = !explicitExpectedRevision && typeof this.revision === 'number'
      ? this.revision
      : undefined;
    return {
      payload: copy,
      expectedRevision,
      explicitExpectedRevision,
      epoch,
    };
  }

  _advanceCapturedRevisions(saveEpoch) {
    if (typeof this.revision !== 'number') return;
    if (
      this._pendingPayload
      && this._pendingPayload.epoch === saveEpoch
      && !this._pendingPayload.explicitExpectedRevision
    ) {
      this._pendingPayload.expectedRevision = this.revision;
    }
    if (
      this._queuedPayload
      && this._queuedPayload.epoch === saveEpoch
      && !this._queuedPayload.explicitExpectedRevision
    ) {
      this._queuedPayload.expectedRevision = this.revision;
    }
  }

  async _fetchJson(url, {method = 'GET', body, allowConflict = false, keepalive = false} = {}) {
    const init = {method, headers: {}};
    if (keepalive) {
      init.keepalive = true;
    }
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = stringifyJSON(body);
    }
    let response;
    try {
      response = await this._fetch(url, init);
    } catch (cause) {
      const reason = sanitizeErrorText(cause?.message) || 'Network error';
      const error = new Error(reason);
      error.status = 0;
      error.isNetworkError = true;
      error.cause = cause;
      throw error;
    }
    const {data} = await readJsonResponseSafe(response, {parseJSON});
    if (!response.ok && !(allowConflict && response.status === 409)) {
      const structuredError = data && typeof data === 'object' && typeof data.error === 'string'
        ? sanitizeErrorText(data.error)
        : '';
      const detail = structuredError
        || formatUserError({status: response.status, message: ''}, `HTTP ${response.status}`);
      const error = new Error(detail);
      error.status = response.status;
      error.isNetworkError = false;
      error.error_code = data && typeof data === 'object' && typeof data.error_code === 'string' && data.error_code
        ? data.error_code
        : null;
      error.retryable = data && typeof data === 'object' && typeof data.retryable === 'boolean'
        ? data.retryable
        : (response.status === 503 && error.error_code === 'storage_busy');
      const retryAfterMs = parseRetryAfterMs(response);
      if (retryAfterMs !== undefined) {
        error.retryAfterMs = retryAfterMs;
      }
      throw error;
    }
    return data;
  }

  async _request(path, options = {}) {
    return this._fetchJson(`${this._baseUrl}${path}`, options);
  }

  cancelPendingSaves() {
    this._cancelPendingSaves();
  }

  cancelPending() {
    this._cancelPendingSaves();
  }

  bind(projectId, revision, diskSig, {cancelPending = false} = {}) {
    const nextId = projectId || null;
    if (this.projectId !== nextId) {
      this._bindGen += 1;
      this._invalidateSaves();
      this._resetAutoBackupState();
      this.projectId = nextId;
      this.lastLoaded = null;
      this.revision = typeof revision === 'number' ? revision : null;
      this.diskSig = typeof diskSig === 'string' && diskSig ? diskSig : null;
    } else {
      if (cancelPending) {
        this._invalidateSaves();
      }
      if (revision !== undefined) {
        this.revision = typeof revision === 'number' ? revision : null;
      }
      if (diskSig !== undefined) {
        this.diskSig = typeof diskSig === 'string' && diskSig ? diskSig : null;
      }
    }
    return this;
  }

  async listProjects({sequence} = {}) {
    const seq = typeof sequence === 'string' ? sequence.trim() : '';
    const query = seq ? `?${new URLSearchParams({sequence: seq})}` : '';
    return this._request(query);
  }

  async findProjectBySequence(sequence) {
    const seq = String(sequence ?? '').trim();
    if (!seq) return null;
    const data = await this.listProjects({sequence: seq});
    if (typeof data?.project_id === 'string' && data.project_id.trim()) {
      return data.project_id.trim();
    }
    const list = Array.isArray(data?.projects) ? data.projects : [];
    const match = list.find((p) => p && p.trashed_at == null && String(p.sequence ?? '').trim() === seq);
    return match?.id ? String(match.id).trim() : null;
  }

  async loadProject(id = this.projectId, {bind = true} = {}) {
    const pid = this._requireProjectId(id);
    const shouldBind = bind && (this.projectId === pid || this.projectId === null);
    const gen = this._bindGen;
    const data = await this._request(`/${encodeURIComponent(pid)}`);
    if (data?.project && shouldBind && (this._isCurrentBinding(pid, gen) || (this.projectId === null && this._bindGen === gen))) {
      this.projectId = pid;
      this.revision = typeof data.project.revision === 'number' ? data.project.revision : this.revision;
      if (typeof data.project.disk_sig === 'string' && data.project.disk_sig) {
        this.diskSig = data.project.disk_sig;
      }
      this.lastLoaded = data.project;
    }
    return data;
  }

  async pollMeta(id = this.projectId) {
    const pid = this._requireProjectId(id);
    return this._request(`/${encodeURIComponent(pid)}?meta=1`);
  }

  async checkExternalUpdate(id = this.projectId) {
    const pid = id || this.projectId;
    if (!pid) return {changed: false, missing: true, meta: null};
    const gen = this._bindGen;
    const saveGen = this._saveGen;
    const meta = await this.pollMeta(pid);
    if (!this._isCurrentBinding(pid, gen) || this._saveGen !== saveGen || this._inFlightSave) {
      return {changed: false, stale: true, meta};
    }
    const revChanged = typeof meta?.revision === 'number'
      && (this.revision === null || meta.revision > this.revision);
    const sameOrNewerRev = typeof meta?.revision !== 'number'
      || this.revision === null
      || meta.revision >= this.revision;
    const sigChanged = Boolean(
      sameOrNewerRev
      && meta?.disk_sig
      && this.diskSig !== null
      && meta.disk_sig !== this.diskSig,
    );
    if (!revChanged && !sigChanged && this.diskSig === null && typeof meta?.disk_sig === 'string' && meta.disk_sig) {
      this.diskSig = meta.disk_sig;
    }
    return {
      changed: revChanged || sigChanged,
      revChanged,
      sigChanged,
      meta,
    };
  }

  scheduleSave(payload) {
    const pid = this._requireProjectId();
    const gen = this._bindGen;
    const saveEpoch = this._saveEpoch;
    this._pendingPayload = this._makeSaveEnvelope(payload, saveEpoch);
    this._deferredDebouncedSave = false;
    this._markBackupDirty(payload);
    this._clearDebounceTimer();
    this._onStatus('Saving…');
    return new Promise((resolve, reject) => {
      this._pendingResolvers.push({resolve, reject});
      this._timer = setTimeout(() => {
        this._timer = null;
        if (this._hasRestoreInFlight() && this._isCurrentSave(pid, gen, saveEpoch)) {
          if (this._pendingPayload) {
            this._deferredDebouncedSave = true;
          }
          return;
        }
        const nextEnvelope = this._pendingPayload;
        const waiters = this._pendingResolvers;
        this._pendingPayload = null;
        this._pendingResolvers = [];
        if (!nextEnvelope || !this._isCurrentSave(pid, gen, saveEpoch)) {
          waiters.forEach(w => w.resolve({cancelled: true}));
          return;
        }
        this._saveEnvelope(nextEnvelope).then(
          result => waiters.forEach(w => w.resolve(result)),
          error => waiters.forEach(w => w.reject(error)),
        );
      }, this._debounceMs);
    });
  }

  saveNow(payload) {
    this._requireProjectId();
    this._markBackupDirty(payload);
    return this._saveEnvelope(this._makeSaveEnvelope(payload, this._saveEpoch));
  }

  _clearBackupTimer() {
    if (this._backupTimer !== null) {
      clearTimeout(this._backupTimer);
      this._backupTimer = null;
    }
  }

  _resetAutoBackupState() {
    this._clearBackupTimer();
    this._backupDirty = false;
    this._backupEditGen += 1;
    this._lastBackupPayload = null;
  }

  _backupIntervalMs() {
    if (typeof this._backupIntervalMsOverride === 'number' && this._backupIntervalMsOverride > 0) {
      return this._backupIntervalMsOverride;
    }
    return this._backupSettings.interval_minutes * 60_000;
  }

  _markBackupDirty(payload = null) {
    if (!this.projectId) return;
    this._backupDirty = true;
    this._backupEditGen += 1;
    if (payload && typeof payload === 'object') {
      this._lastBackupPayload = payload;
    }
    this._armBackupTimer();
  }

  _armBackupTimer(delayMs = null) {
    if (!this._backupSettings.enabled || !this.projectId || !this._backupDirty) {
      this._clearBackupTimer();
      return;
    }
    if (delayMs === null && this._backupTimer !== null) {
      return;
    }
    this._clearBackupTimer();
    const pid = this.projectId;
    const gen = this._bindGen;
    const waitMs = Math.max(1, Number(delayMs ?? this._backupIntervalMs()) || 60_000);
    const timer = setTimeout(() => {
      if (this._backupTimer === timer) {
        this._backupTimer = null;
      }
      this._runAutoBackup(pid, gen);
    }, waitMs);
    timer?.unref?.();
    this._backupTimer = timer;
  }

  async _runAutoBackup(pid, gen) {
    if (!this._backupSettings.enabled || !this._backupDirty || !this._isCurrentBinding(pid, gen)) {
      return null;
    }
    if (
      this._inFlightSave
      || this._timer !== null
      || this._queuedPayload !== null
      || this._pendingPayload !== null
      || this._hasRestoreInFlight()
      || this._backupInFlight
    ) {
      this._armBackupTimer(Math.min(2000, this._backupIntervalMs()));
      return null;
    }
    const editGen = this._backupEditGen;
    let payload = null;
    try {
      payload = typeof this._backupGetPayload === 'function'
        ? this._backupGetPayload()
        : this._lastBackupPayload;
    } catch {
      payload = this._lastBackupPayload;
    }
    const body = {kind: 'auto'};
    if (payload && typeof payload === 'object') {
      if (payload.timeline !== undefined) body.timeline = payload.timeline;
      if (payload.sequence !== undefined) body.sequence = payload.sequence;
    }
    const labelTime = new Date().toISOString().slice(11, 16);
    const name = `Auto backup ${labelTime}`;
    this._backupInFlight = true;
    try {
      const res = await this._request(`/${encodeURIComponent(pid)}/checkpoints`, {
        method: 'POST',
        body: {...body, name},
      });
      if (this._isCurrentBinding(pid, gen)) {
        if (this._backupEditGen === editGen) {
          this._backupDirty = false;
        } else if (this._backupDirty && this._backupSettings.enabled) {
          this._armBackupTimer();
        }
        try {
          this._onBackupCreated?.(res);
        } catch {
          // Non-blocking callback.
        }
      }
      return res;
    } catch (error) {
      console.warn('[h3c] Automatic project backup failed:', error);
      try {
        this._onBackupError?.(error);
      } catch {
        // Non-blocking callback.
      }
      if (this._isCurrentBinding(pid, gen) && this._backupDirty && this._backupSettings.enabled) {
        this._armBackupTimer();
      }
      return null;
    } finally {
      this._backupInFlight = false;
    }
  }

  configureAutoBackup({
    settings,
    enabled,
    intervalMinutes,
    maxAutoBackups,
    preDestructiveEnabled,
    intervalMs,
    getPayload,
    onBackupCreated,
    onBackupError,
  } = {}) {
    const patch = {};
    if (settings && typeof settings === 'object') Object.assign(patch, settings);
    if (typeof enabled === 'boolean') patch.enabled = enabled;
    if (intervalMinutes !== undefined) patch.interval_minutes = intervalMinutes;
    if (maxAutoBackups !== undefined) patch.max_auto_backups = maxAutoBackups;
    if (typeof preDestructiveEnabled === 'boolean') patch.pre_destructive_enabled = preDestructiveEnabled;
    if (Object.keys(patch).length > 0) {
      this._backupSettings = normalizeBackupSettings(patch, this._backupSettings);
    }
    if (intervalMs !== undefined) {
      this._backupIntervalMsOverride = (typeof intervalMs === 'number' && intervalMs > 0) ? intervalMs : null;
    }
    if (getPayload !== undefined) this._backupGetPayload = typeof getPayload === 'function' ? getPayload : null;
    if (onBackupCreated !== undefined) this._onBackupCreated = typeof onBackupCreated === 'function' ? onBackupCreated : null;
    if (onBackupError !== undefined) this._onBackupError = typeof onBackupError === 'function' ? onBackupError : null;
    if (!this._backupSettings.enabled) {
      this._clearBackupTimer();
    } else if (this._backupDirty && this.projectId) {
      this._armBackupTimer(this._backupIntervalMs());
    }
    return {...this._backupSettings};
  }

  getCachedBackupSettings() {
    return {...this._backupSettings};
  }

  isPreDestructiveEnabled() {
    return this._backupSettings.pre_destructive_enabled !== false;
  }

  stopAutoBackup() {
    this._clearBackupTimer();
  }

  async getBackupSettings() {
    const res = await this._request('/backup-settings');
    const normalized = normalizeBackupSettings(res?.settings ?? res, this._backupSettings);
    this._backupSettings = normalized;
    if (!normalized.enabled) {
      this._clearBackupTimer();
    } else if (this._backupDirty && this.projectId) {
      this._armBackupTimer(this._backupIntervalMs());
    }
    return {...normalized};
  }

  async updateBackupSettings(updates = {}) {
    const res = await this._request('/backup-settings', {
      method: 'POST',
      body: updates,
    });
    const normalized = normalizeBackupSettings(res?.settings ?? res, this._backupSettings);
    this._backupSettings = normalized;
    if (!normalized.enabled) {
      this._clearBackupTimer();
    } else if (this._backupDirty && this.projectId) {
      this._armBackupTimer(this._backupIntervalMs());
    }
    return {...normalized};
  }

  async saveSafetyCheckpoint(name, payload = {}, {force = false, throwOnError = false} = {}) {
    if (!this.projectId) return null;
    if (!force && !this.isPreDestructiveEnabled()) return null;
    const pid = this.projectId;
    const gen = this._bindGen;
    try {
      const res = await this.saveCheckpoint(name, {...payload, kind: 'pre_destructive'});
      if (this._isCurrentBinding(pid, gen)) {
        try {
          this._onBackupCreated?.(res);
        } catch {
          // Non-blocking callback.
        }
      }
      return res;
    } catch (error) {
      console.warn('[h3c] Pre-destructive safety snapshot failed:', error);
      try {
        this._onBackupError?.(error);
      } catch {
        // Non-blocking callback.
      }
      if (throwOnError) throw error;
      return null;
    }
  }

  flushKeepalive(payload) {
    const pid = this.projectId;
    if (!pid) return false;
    const envelope = this._makeSaveEnvelope(payload, this._saveEpoch);
    const body = {...(envelope?.payload || {})};
    if (body.expected_revision === undefined && !body.force && typeof envelope?.expectedRevision === 'number') {
      body.expected_revision = envelope.expectedRevision;
    }
    if (body.client_id === undefined) {
      body.client_id = this.clientId;
    }
    delete body.force;
    try {
      Promise.resolve(this._fetch(`${this._baseUrl}/${encodeURIComponent(pid)}/save`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: stringifyJSON(body),
        keepalive: true,
      })).catch(() => {});
      return true;
    } catch {
      return false;
    }
  }

  _saveEnvelope(envelope) {
    const pid = this._requireProjectId();
    const gen = this._bindGen;
    const saveEpoch = envelope.epoch;
    this._clearDebounceTimer();
    this._deferredDebouncedSave = false;
    const debouncedWaiters = this._pendingResolvers;
    this._pendingPayload = null;
    this._pendingResolvers = [];

    if (!this._isCurrentSave(pid, gen, saveEpoch)) {
      const cancelled = {cancelled: true};
      debouncedWaiters.forEach(w => w.resolve(cancelled));
      return Promise.resolve(cancelled);
    }

    if (this._inFlightSave || this._hasRestoreInFlight()) {
      // Coalesce overlapping edits into a single follow-up save that will run with the updated revision.
      this._queuedPayload = envelope;
      return new Promise((resolve, reject) => {
        this._queuedResolvers.push(...debouncedWaiters, {resolve, reject});
      });
    }

    return this._executeSave(pid, gen, saveEpoch, envelope, debouncedWaiters);
  }

  _matchesProject(body, project) {
    if (!body || !project || typeof project !== 'object') return false;
    if (body.sequence !== undefined && String(body.sequence ?? '') !== String(project.sequence ?? '')) return false;
    if (body.title !== undefined && String(body.title ?? '').trim() !== String(project.title ?? '').trim()) return false;
    if (body.timeline !== undefined) {
      let localTl = body.timeline;
      if (typeof localTl === 'string') {
        try { localTl = parseJSON(localTl || '{}'); } catch { return false; }
      }
      if (!localTl || typeof localTl !== 'object' || !project.timeline || typeof project.timeline !== 'object') return false;
      if (canonicalJson(localTl) !== canonicalJson(project.timeline)) return false;
    }
    if (
      body.story_settings !== undefined
      && canonicalJson(body.story_settings ?? {}) !== canonicalJson(project.story_settings ?? {})
    ) {
      return false;
    }
    return true;
  }

  _sleepForRetry(ms) {
    return new Promise((resolve) => {
      let settled = false;
      let timer = null;
      const cancel = () => finish(false);
      const finish = (completed) => {
        if (settled) return;
        settled = true;
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
        }
        this._retryTimer = null;
        if (this._retryCancel === cancel) {
          this._retryCancel = null;
        }
        resolve(completed);
      };
      this._retryCancel = cancel;
      timer = setTimeout(() => finish(true), ms);
      this._retryTimer = timer;
    });
  }

  _canRetrySaveError(error, attempt) {
    return Boolean(
      error
      && !error.isNetworkError
      && error.status === 503
      && error.retryable === true
      && attempt < this._saveRetryDelaysMs.length,
    );
  }

  async _executeSave(pid, gen, saveEpoch, envelope, extraWaiters = []) {
    this._inFlightSave = true;
    this._saveGen += 1;
    const body = {...(envelope?.payload || {})};
    if (body.expected_revision === undefined && !body.force && typeof envelope?.expectedRevision === 'number') {
      body.expected_revision = envelope.expectedRevision;
    }
    if (body.client_id === undefined) {
      body.client_id = this.clientId;
    }
    delete body.force;

    this._onStatus('Saving…');
    let attempt = 0;
    while (true) {
      try {
        const result = await this._request(`/${encodeURIComponent(pid)}/save`, {
          method: 'POST',
          body,
          allowConflict: true,
        });
        if (this._isCurrentSave(pid, gen, saveEpoch)) {
          if (result?.error_code === 'track_locked' || result?.code === 'track_locked') {
            this._onStatus('Track locked');
            const queuedWaiters = this._queuedResolvers;
            this._queuedPayload = null;
            this._queuedResolvers = [];
            this._inFlightSave = false;
            const lockedResult = {
              ...result,
              conflict: true,
              trackLocked: true,
            };
            extraWaiters.forEach(w => w.resolve(lockedResult));
            queuedWaiters.forEach(w => w.resolve(lockedResult));
            return lockedResult;
          }
          if (result?.conflict && result.project && this._matchesProject(body, result.project)) {
            if (typeof result.project.revision === 'number') this.revision = result.project.revision;
            else if (typeof result.revision === 'number') this.revision = result.revision;
            if (typeof result.project.disk_sig === 'string' && result.project.disk_sig) this.diskSig = result.project.disk_sig;
            else if (typeof result.disk_sig === 'string' && result.disk_sig) this.diskSig = result.disk_sig;
            this.lastLoaded = result.project;
            this._onStatus('Saved');
            this._advanceCapturedRevisions(saveEpoch);
            const absorbed = {
              ...result,
              revision: this.revision,
              updated: result.project.updated ?? result.updated,
              ...(this.diskSig ? {disk_sig: this.diskSig} : {}),
              conflict: false,
              deduped: true,
            };
            extraWaiters.forEach(w => w.resolve(absorbed));
            this._drainQueuedSave(pid, gen, saveEpoch);
            return absorbed;
          }
          if (result?.conflict) {
            this._onStatus('Conflict');
            const queuedWaiters = this._queuedResolvers;
            this._queuedPayload = null;
            this._queuedResolvers = [];
            this._inFlightSave = false;
            extraWaiters.forEach(w => w.resolve(result));
            queuedWaiters.forEach(w => w.resolve(result));
            return result;
          } else {
            if (typeof result?.revision === 'number') this.revision = result.revision;
            if (typeof result?.disk_sig === 'string' && result.disk_sig) this.diskSig = result.disk_sig;
            this.lastLoaded = {
              ...(this.lastLoaded || {}),
              id: pid,
              title: body.title ?? this.lastLoaded?.title,
              sequence: body.sequence ?? this.lastLoaded?.sequence,
              timeline: body.timeline ?? this.lastLoaded?.timeline,
              ...(body.story_settings !== undefined ? {story_settings: body.story_settings} : {}),
              revision: this.revision,
              updated: result?.updated ?? this.lastLoaded?.updated,
              ...(this.diskSig ? {disk_sig: this.diskSig} : {}),
            };
            this._onStatus('Saved');
            this._advanceCapturedRevisions(saveEpoch);
          }
        }
        extraWaiters.forEach(w => w.resolve(result));
        this._drainQueuedSave(pid, gen, saveEpoch);
        return result;
      } catch (error) {
        if (this._isCurrentSave(pid, gen, saveEpoch) && this._canRetrySaveError(error, attempt)) {
          const baseDelay = this._saveRetryDelaysMs[attempt];
          const delayMs = typeof error.retryAfterMs === 'number'
            ? Math.min(Math.max(baseDelay, error.retryAfterMs), this._maxRetryDelayMs)
            : baseDelay;
          attempt += 1;
          const completed = await this._sleepForRetry(delayMs);
          if (!completed || !this._isCurrentSave(pid, gen, saveEpoch)) {
            const cancelled = {cancelled: true};
            extraWaiters.forEach(w => w.resolve(cancelled));
            this._drainQueuedSave(pid, gen, saveEpoch);
            return cancelled;
          }
          continue;
        }
        if (this._isCurrentSave(pid, gen, saveEpoch)) {
          const reason = formatPersistenceError(error);
          this._onStatus(`Save failed: ${reason}`, {kind: 'save-error', error, reason});
        }
        extraWaiters.forEach(w => w.reject(error));
        this._drainQueuedSave(pid, gen, saveEpoch);
        throw error;
      }
    }
  }

  _drainQueuedSave(pid, gen, saveEpoch) {
    if (!this._isCurrentSave(pid, gen, saveEpoch)) {
      return;
    }
    this._inFlightSave = false;
    if (this._hasRestoreInFlight()) {
      return;
    }
    if (this._queuedPayload !== null) {
      const nextEnvelope = this._queuedPayload;
      const waiters = this._queuedResolvers;
      this._queuedPayload = null;
      this._queuedResolvers = [];
      this._executeSave(pid, gen, saveEpoch, nextEnvelope, waiters).catch(() => {});
    }
  }

  _resumeDeferredSaves(pid, gen, saveEpoch) {
    if (!this._isCurrentSave(pid, gen, saveEpoch)) {
      return;
    }
    if (!this._inFlightSave && this._queuedPayload !== null) {
      const nextEnvelope = this._queuedPayload;
      const waiters = this._queuedResolvers;
      this._queuedPayload = null;
      this._queuedResolvers = [];
      this._executeSave(pid, gen, saveEpoch, nextEnvelope, waiters).catch(() => {});
    }
    if (this._deferredDebouncedSave) {
      this._deferredDebouncedSave = false;
      const nextEnvelope = this._pendingPayload;
      const waiters = this._pendingResolvers;
      this._pendingPayload = null;
      this._pendingResolvers = [];
      if (nextEnvelope && this._isCurrentSave(pid, gen, saveEpoch)) {
        this._saveEnvelope(nextEnvelope).then(
          result => waiters.forEach(w => w.resolve(result)),
          error => waiters.forEach(w => w.reject(error)),
        );
      } else {
        waiters.forEach(w => w.resolve({cancelled: true}));
      }
    }
  }

  async saveWorkflowSnapshot(workflowUi, workflowApi) {
    const pid = this._requireProjectId();
    return this._request(`/${encodeURIComponent(pid)}/snapshot`, {
      method: 'POST',
      body: {workflow_ui: workflowUi, workflow_api: workflowApi},
    });
  }

  checkMismatch(canvasTimeline, canvasRevision, serverProject = this.lastLoaded) {
    const serverRevision = typeof serverProject?.revision === 'number'
      ? serverProject.revision
      : (typeof this.revision === 'number' ? this.revision : 0);
    const serverTimeline = serverProject?.timeline ?? null;

    if (serverRevision <= 0) {
      return {
        mismatch: false,
        canvasRevision: canvasRevision ?? null,
        serverRevision,
        actions: [],
      };
    }

    let normalizedCanvas = canvasTimeline ?? null;
    if (typeof normalizedCanvas === 'string') {
      try {
        normalizedCanvas = parseJSON(normalizedCanvas);
      } catch {
        // keep raw string if unparseable
      }
    }

    const revBehind = typeof canvasRevision === 'number' && canvasRevision < serverRevision;
    const timelineDiffers = canvasRevision == null
      && serverTimeline != null
      && canonicalJson(normalizedCanvas) !== canonicalJson(serverTimeline);

    if (revBehind || timelineDiffers) {
      return {
        mismatch: true,
        canvasRevision: canvasRevision ?? null,
        serverRevision,
        serverTimeline,
        canvasTimeline,
        actions: ['keep_saved', 'load_workflow'],
      };
    }

    return {
      mismatch: false,
      canvasRevision: canvasRevision ?? null,
      serverRevision,
      actions: [],
    };
  }

  async saveCheckpoint(name, payload = {}) {
    const pid = this._requireProjectId();
    return this._request(`/${encodeURIComponent(pid)}/checkpoints`, {
      method: 'POST',
      body: {...payload, name},
    });
  }

  async loadCheckpoint(cid) {
    const pid = this._requireProjectId();
    const cleanCid = String(cid ?? '').trim();
    if (!cleanCid) throw new Error('ProjectStoreClient: checkpoint_id is required.');
    const res = await this._request(
      `/${encodeURIComponent(pid)}?checkpoint_id=${encodeURIComponent(cleanCid)}`,
    );
    return res?.checkpoint ?? null;
  }

  async restoreCheckpoint(cid) {
    const pid = this._requireProjectId();
    const gen = this._bindGen;
    const restoreToken = {pid, gen};
    let invalidated = false;
    this._activeRestores.add(restoreToken);
    try {
      const result = await this._request(
        `/${encodeURIComponent(pid)}/checkpoints/${encodeURIComponent(cid)}/restore`,
        {method: 'POST', body: {client_id: this.clientId}},
      );
      if (this._isCurrentBinding(pid, gen) && result?.project) {
        this._invalidateSaves();
        invalidated = true;
        this._resetAutoBackupState();
        this.lastLoaded = result.project;
        if (typeof result.project.revision === 'number') {
          this.revision = result.project.revision;
        }
        if (typeof result.project.disk_sig === 'string' && result.project.disk_sig) {
          this.diskSig = result.project.disk_sig;
        }
      }
      return result;
    } finally {
      this._activeRestores.delete(restoreToken);
      if (this._isCurrentBinding(pid, gen) && !this._hasRestoreInFlight() && !invalidated) {
        this._resumeDeferredSaves(pid, gen, this._saveEpoch);
      }
    }
  }

  async deleteCheckpoint(cid) {
    const pid = this._requireProjectId();
    return this._request(
      `/${encodeURIComponent(pid)}/checkpoints/${encodeURIComponent(cid)}`,
      {method: 'DELETE'},
    );
  }

  async deleteProject(id = this.projectId) {
    const pid = this._requireProjectId(id);
    const gen = this._bindGen;
    const result = await this._request(`/${encodeURIComponent(pid)}`, {method: 'DELETE'});
    if (this._isCurrentBinding(pid, gen)) {
      this._bindGen += 1;
      this._invalidateSaves();
      this._resetAutoBackupState();
      this.projectId = null;
      this.revision = null;
      this.diskSig = null;
      this.lastLoaded = null;
    }
    return result;
  }

  async duplicate(title) {
    const pid = this._requireProjectId();
    return this._request(`/${encodeURIComponent(pid)}/duplicate`, {
      method: 'POST',
      body: title !== undefined ? {title} : {},
    });
  }

  async exportJson(id = this.projectId) {
    const pid = this._requireProjectId(id);
    return this._request(`/${encodeURIComponent(pid)}/export`);
  }

  archiveExportUrl(id = this.projectId, {includeArchivedTakes = false} = {}) {
    const pid = this._requireProjectId(id);
    const qs = `include_archived_takes=${includeArchivedTakes ? '1' : '0'}`;
    return `${this._baseUrl}/${encodeURIComponent(pid)}/export-archive?${qs}`;
  }

  async exportArchive(id = this.projectId, {includeArchivedTakes = false} = {}) {
    const pid = this._requireProjectId(id);
    const url = this.archiveExportUrl(pid, {includeArchivedTakes});
    const preflightUrl = `${url}&preflight=1`;
    let response;
    try {
      response = await this._fetch(preflightUrl, {method: 'GET'});
    } catch (cause) {
      const err = new Error(cause?.message || 'Network error');
      err.isNetworkError = true;
      throw err;
    }
    const {data} = await readJsonResponseSafe(response, {parseJSON});
    if (!response.ok) {
      const err = new Error(data?.error || `HTTP ${response.status}`);
      err.status = response.status;
      if (data?.error_code) err.error_code = data.error_code;
      throw err;
    }
    const filename = (typeof data?.filename === 'string' && data.filename.trim())
      ? data.filename.trim()
      : `${pid}.h3c-archive.zip`;
    return {url, filename};
  }

  async importArchive(file, {folder = null} = {}) {
    if (!file) throw new Error('Archive file is required.');
    const form = new FormData();
    form.append('archive', file, file.name || 'project.h3c-archive.zip');
    if (typeof folder === 'string' && folder.trim()) {
      form.append('folder', folder.trim());
    }
    let response;
    try {
      response = await this._fetch(`${this._baseUrl}/import-archive`, {
        method: 'POST',
        body: form,
      });
    } catch (cause) {
      const err = new Error(cause?.message || 'Network error');
      err.isNetworkError = true;
      throw err;
    }
    const {data} = await readJsonResponseSafe(response, {parseJSON});
    if (!response.ok) {
      const err = new Error(data?.error || `HTTP ${response.status}`);
      err.status = response.status;
      if (data?.error_code) err.error_code = data.error_code;
      throw err;
    }
    return data;
  }

  async exportDataset(options = {}) {
    const {projectId, projectIds, folder, ...body} = options || {};
    if (Array.isArray(projectIds) || (typeof folder === 'string' && folder.trim())) {
      const payload = {...body};
      if (Array.isArray(projectIds)) payload.project_ids = projectIds;
      if (typeof folder === 'string' && folder.trim()) payload.folder = folder.trim();
      const datasetsUrl = this._baseUrl.endsWith('/projects')
        ? `${this._baseUrl.slice(0, -'/projects'.length)}/datasets/export`
        : '/h3c/datasets/export';
      return this._fetchJson(datasetsUrl, {method: 'POST', body: payload});
    }
    const pid = this._requireProjectId(projectId ?? this.projectId);
    return this._request(`/${encodeURIComponent(pid)}/export-dataset`, {
      method: 'POST',
      body,
    });
  }

  async importJson(data) {
    return this._request('/import', {method: 'POST', body: data});
  }

  async migrateLegacy() {
    return this._request('/migrate-legacy', {method: 'POST'});
  }

  dispose() {
    this._bindGen += 1;
    this._invalidateSaves();
    this._resetAutoBackupState();
  }
}
