// Unified Studio project persistence client for /h3c/projects/*.
// Uses debounced event-driven writes (zero polling timers) and non-blocking revision mismatch checks.

export class ProjectStoreClient {
  constructor({
    fetchImpl = (...args) => globalThis.fetch(...args),
    baseUrl = '/h3c/projects',
    debounceMs = 400,
    onStatus = () => {},
  } = {}) {
    this._fetch = fetchImpl;
    this._baseUrl = baseUrl.replace(/\/+$/, '');
    this._debounceMs = debounceMs;
    this._onStatus = onStatus;
    this.projectId = null;
    this.revision = null;
    this.lastLoaded = null;
    this._timer = null;
    this._pendingPayload = null;
    this._pendingResolvers = [];
  }

  _requireProjectId(id = this.projectId) {
    if (!id) throw new Error('ProjectStoreClient: no project_id bound.');
    return id;
  }

  _clearTimer() {
    if (this._timer !== null) {
      clearTimeout(this._timer);
      this._timer = null;
    }
  }

  async _request(path, {method = 'GET', body, allowConflict = false} = {}) {
    const init = {method, headers: {}};
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    const response = await this._fetch(`${this._baseUrl}${path}`, init);
    const data = await response.json();
    if (!response.ok && !(allowConflict && response.status === 409)) {
      throw new Error(data?.error || `HTTP ${response.status}`);
    }
    return data;
  }

  bind(projectId, revision = null) {
    if (this.projectId !== projectId) {
      this._clearTimer();
      this._pendingPayload = null;
      this._pendingResolvers = [];
      this.lastLoaded = null;
    }
    this.projectId = projectId || null;
    this.revision = typeof revision === 'number' ? revision : null;
    return this;
  }

  async listProjects() {
    return this._request('');
  }

  async loadProject(id = this.projectId) {
    const pid = this._requireProjectId(id);
    const data = await this._request(`/${encodeURIComponent(pid)}`);
    if (data?.project) {
      if (this.projectId === pid || this.projectId === null) {
        this.projectId = pid;
        this.revision = typeof data.project.revision === 'number' ? data.project.revision : this.revision;
        this.lastLoaded = data.project;
      }
    }
    return data;
  }

  scheduleSave(payload) {
    this._requireProjectId();
    this._pendingPayload = payload;
    this._clearTimer();
    this._onStatus('Saving…');
    return new Promise((resolve, reject) => {
      this._pendingResolvers.push({resolve, reject});
      this._timer = setTimeout(() => {
        const nextPayload = this._pendingPayload;
        const waiters = this._pendingResolvers;
        this._timer = null;
        this._pendingPayload = null;
        this._pendingResolvers = [];
        this.saveNow(nextPayload).then(
          result => waiters.forEach(w => w.resolve(result)),
          error => waiters.forEach(w => w.reject(error)),
        );
      }, this._debounceMs);
    });
  }

  async saveNow(payload) {
    const pid = this._requireProjectId();
    this._clearTimer();
    const pendingWaiters = this._pendingResolvers;
    this._pendingPayload = null;
    this._pendingResolvers = [];

    const body = {...(payload || {})};
    if (body.expected_revision === undefined && typeof this.revision === 'number' && !body.force) {
      body.expected_revision = this.revision;
    }
    delete body.force;

    this._onStatus('Saving…');
    try {
      const result = await this._request(`/${encodeURIComponent(pid)}/save`, {
        method: 'POST',
        body,
        allowConflict: true,
      });
      if (result?.conflict) {
        this._onStatus('Conflict');
      } else {
        if (typeof result?.revision === 'number') this.revision = result.revision;
        this.lastLoaded = {
          ...(this.lastLoaded || {}),
          id: pid,
          title: body.title ?? this.lastLoaded?.title,
          sequence: body.sequence ?? this.lastLoaded?.sequence,
          timeline: body.timeline ?? this.lastLoaded?.timeline,
          revision: this.revision,
          updated: result?.updated ?? this.lastLoaded?.updated,
        };
        this._onStatus('Saved');
      }
      pendingWaiters.forEach(w => w.resolve(result));
      return result;
    } catch (error) {
      this._onStatus('Save failed');
      pendingWaiters.forEach(w => w.reject(error));
      throw error;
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

    const revBehind = typeof canvasRevision === 'number' && canvasRevision < serverRevision;
    const timelineDiffers = canvasRevision == null
      && serverTimeline != null
      && JSON.stringify(canvasTimeline ?? null) !== JSON.stringify(serverTimeline);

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

  async restoreCheckpoint(cid) {
    const pid = this._requireProjectId();
    const result = await this._request(
      `/${encodeURIComponent(pid)}/checkpoints/${encodeURIComponent(cid)}/restore`,
      {method: 'POST'},
    );
    if (result?.project) {
      this.lastLoaded = result.project;
      if (typeof result.project.revision === 'number') {
        this.revision = result.project.revision;
      }
    }
    return result;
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
    const result = await this._request(`/${encodeURIComponent(pid)}`, {method: 'DELETE'});
    if (this.projectId === pid) {
      this._clearTimer();
      this.projectId = null;
      this.revision = null;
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

  async importJson(data) {
    return this._request('/import', {method: 'POST', body: data});
  }

  async migrateLegacy() {
    return this._request('/migrate-legacy', {method: 'POST'});
  }

  dispose() {
    this._clearTimer();
    this._pendingPayload = null;
    this._pendingResolvers = [];
  }
}
