// The chrome every full-window view of a film needs, written once: the conflict banner, the sync notice, the
// project library, the New project dialog, the film's name and the Canvas | Classic switch. The Classic Studio and Canvas each mount these.
import {LibraryManager} from './h3c_library_manager.mjs?v=be66eb7a3c20';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';
import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';

const STYLE_ID = 'h3cs-chrome-style';
const CSS = `
.h3cx-conflict-banner, .h3cx-sync-notice { display:flex; align-items:center; gap:8px; flex-wrap:wrap;
  padding:6px 12px; font-size:12px; border-bottom:1px solid #2c313c; }
.h3cx-conflict-banner[hidden], .h3cx-sync-notice[hidden] { display:none; }
.h3cx-conflict-banner { background:#3b2629; color:#ffd7d2; border-bottom-color:#6b3940; }
.h3cx-sync-notice { background:#1d2b3c; color:#d6e5ff; border-bottom-color:#35527a; }
.h3cx-sync-notice-text { flex:1 1 auto; min-width:0; }
.h3cx-sync-notice-dismiss { margin-left:auto; min-height:22px !important; padding:0 6px !important; }
.h3cx-new-project { max-width: min(620px, calc(100vw - 24px)); max-height: calc(100vh - 24px); overflow:auto; padding:20px; background:#1d2027; color:var(--input-text, #ddd); font:14px/1.45 system-ui,sans-serif; border:1px solid #535b6c; }
.h3cx-new-project::backdrop { background:#0009; }
.h3cx-new-project button { margin-right:8px; margin-top:8px; }
.h3cx-new-project .h3cx-title { margin:0; font-size:14px; font-weight:600; overflow-wrap:anywhere; }
.h3cx-new-project .h3cx-field { display:flex; flex-direction:column; gap:2px; margin:10px 0 6px; }
.h3cx-new-project .h3cx-label, .h3cx-new-project .h3cx-note { color:#aab1bd; }
.h3cx-new-project .h3cx-note { margin:0; }
.h3cx-new-project .h3cx-field input[type="text"] { padding:4px 6px; font:inherit; color:inherit;
  background:var(--comfy-input-bg, #14161a); border:1px solid var(--border-color, #333); border-radius:4px; }
.h3cs-switch { display:inline-flex; flex:none; padding:2px; background:#15171c; border:1px solid #343a46; border-radius:8px; }
.h3cs-switch button { min-height:24px; padding:0 10px; background:transparent; border:0; border-radius:6px; color:#aab1bd; font:inherit; font-size:12px; cursor:pointer; }
.h3cs-switch button[aria-pressed="true"] { background:#2e343f; color:#eef1f5; box-shadow:0 1px 2px #0006; cursor:default; }
.h3cs-switch button:hover:not([aria-pressed="true"]) { color:#eef1f5; }
.h3cs-switch button:focus-visible { outline:2px solid #9dbef1; outline-offset:1px; }
@media (max-width:899px) { .h3cs-switch button { min-height:36px; padding:0 12px; } }
@media (max-width:600px), (max-width:1100px) and (max-height:500px) {
 .h3cx-new-project { max-height:calc(100dvh - 24px); padding:16px; }
 .h3cx-new-project button, .h3cx-new-project input, .h3cx-new-project select { min-height:44px; font-size:16px; max-width:100%; }
}`;

function ensureStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.append(style);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(text, title, onClick, className = '') {
  const node = el('button', `h3ct-button ${className}`.trim(), text);
  node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', (event) => {
    event.preventDefault();
    onClick();
  });
  return node;
}

// The Canvas | Classic switch both top bars carry. current: the interface this bar belongs to. choose(which) is
// called for the other one.
export function interfaceSwitch(current, choose) {
  ensureStyle();
  const group = el('div', 'h3cs-switch');
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', 'Interface');
  for (const [which, label, title] of [
    ['canvas', 'Canvas', 'The film as a board of cards: the simple way to make a film'],
    ['classic', 'Classic', 'The full Studio: timeline, takes, layers, sound and every setting']]) {
    const node = el('button', '', label);
    node.type = 'button';
    node.title = title;
    node.setAttribute('aria-pressed', String(which === current));
    node.addEventListener('click', () => { if (which !== current) choose(which); });
    group.append(node);
  }
  return group;
}

// The conflict banner (the saved draft differs from the workflow) and the sync notice (the project changed
// elsewhere and was loaded). A shell appends both elements under its top bar.
export class ShellNotices {
  constructor() {
    ensureStyle();
    this.conflictCallbacks = null;
    this.syncOnDismiss = null;
    this.conflictBanner = el('div', 'h3cx-conflict-banner');
    this.conflictBanner.setAttribute('role', 'alert');
    this.conflictBanner.hidden = true;
    this.conflictText = el('span', null, '');
    this.keepSavedBtn = button('Keep saved draft', 'Keep the draft stored on disk', () => {
      const cb = this.conflictCallbacks?.onKeepSaved;
      this.hideConflict();
      cb?.();
    }, 'h3ct-primary');
    this.loadWorkflowBtn = button('Load from workflow', 'Use the timeline embedded in this workflow', () => {
      const cb = this.conflictCallbacks?.onLoadWorkflow;
      this.hideConflict();
      cb?.();
    });
    this.conflictBanner.append(this.conflictText, this.keepSavedBtn, this.loadWorkflowBtn);

    this.syncNoticeBanner = el('div', 'h3cx-sync-notice');
    this.syncNoticeBanner.setAttribute('role', 'status');
    this.syncNoticeBanner.setAttribute('aria-live', 'polite');
    this.syncNoticeBanner.hidden = true;
    this.syncNoticeText = el('span', 'h3cx-sync-notice-text', '');
    this.syncNoticeDismissBtn = button('×', 'Dismiss update notice', () => {
      const cb = this.syncOnDismiss;
      this.hideSync();
      cb?.();
    }, 'h3cx-sync-notice-dismiss');
    this.syncNoticeDismissBtn.setAttribute('aria-label', 'Dismiss update notice');
    this.syncNoticeBanner.append(this.syncNoticeText, this.syncNoticeDismissBtn);
  }

  showConflict({
    onKeepSaved,
    onLoadWorkflow,
    message = 'Saved draft differs from workflow.',
    keepLabel = 'Keep saved draft',
    loadLabel = 'Load from workflow',
  } = {}) {
    this.hideSync();
    this.conflictCallbacks = {onKeepSaved, onLoadWorkflow};
    setText(this.conflictText, message);
    setText(this.keepSavedBtn, keepLabel);
    setText(this.loadWorkflowBtn, loadLabel);
    this.conflictBanner.hidden = false;
  }

  hideConflict() {
    this.conflictCallbacks = null;
    this.conflictBanner.hidden = true;
  }

  // detail: the words to show, or {title, clipCount} of the project that was loaded.
  showSync(detail, {onDismiss = null} = {}) {
    let text = '';
    if (typeof detail === 'string') {
      text = detail.trim();
    } else if (detail && typeof detail === 'object') {
      const title = String(detail.title || '').trim();
      const parts = [];
      if (title) parts.push(`“${title}”`);
      if (Number.isFinite(detail.clipCount)) {
        parts.push(`${detail.clipCount} ${detail.clipCount === 1 ? 'clip' : 'clips'}`);
      }
      const suffix = parts.length ? ` (${parts.join(' · ')})` : '';
      text = `Updated externally${suffix} — synced.`;
    }
    if (!text) {
      this.hideSync();
      return;
    }
    setText(this.syncNoticeText, text);
    this.syncOnDismiss = onDismiss;
    this.syncNoticeBanner.hidden = false;
  }

  hideSync() {
    this.syncOnDismiss = null;
    setText(this.syncNoticeText, '');
    this.syncNoticeBanner.hidden = true;
  }
}

// The film's name as the button that opens the project library. A film attached to another workflow's project
// shows its name plainly, since that project is switched where it is owned.
export function syncProjectName(host, {button: trigger, label, chevron}) {
  if (!host || !trigger) return;
  const attached = Boolean(host.project || host.editor?.host?.projectAttached === true);
  setText(label ?? trigger, host.title());
  trigger.disabled = attached;
  trigger.classList.toggle('h3cx-name-plain', attached);
  if (chevron) chevron.hidden = attached;
  if (attached) {
    trigger.removeAttribute('aria-haspopup');
    trigger.title = host.sequenceName?.() ?? '';
  } else {
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.title = 'Open project library (Ctrl/Cmd+K)';
  }
}

// Opens the project library over `shell`: {root, host, libraryManager, openNewProject(), refreshProjectTrigger(),
// refresh()}. The manager is made once and kept on shell.libraryManager.
export function openProjectLibrary(shell) {
  if (!shell.host || shell.host.project || shell.host.editor?.host?.projectAttached === true) return;
  if (!shell.libraryManager) {
    shell.libraryManager = new LibraryManager({
      mount: shell.root,
      request: (path, body) => shell.host?.libraryRequest?.(path, body),
      currentId: () => {
        const host = shell.host;
        if (!host) return null;
        const pid = typeof host.projectId === 'function' ? host.projectId() : host.projectId;
        return pid || host.projectStore?.projectId || host.existingProjectId?.() || null;
      },
      canOpen: () => true,
      supportsDeleteMediaOption: () => true,
      openProject: async (proj) => {
        await shell.host?.switchProject?.(proj.id);
        if (shell.host && typeof proj?.folder === 'string' && proj.folder.trim()) {
          shell.host._currentFolder = proj.folder.trim();
        }
      },
      createProject: async (opts) => { shell.libraryManager?.close(); shell.openNewProject(opts); },
      onCurrentRemoved: async (ids, action) => { await shell.host?.handleCurrentProjectRemoved?.(ids, action); },
      clientId: () => shell.host?.projectStore?.clientId ?? null,
      onCurrentRenamed: async (title, updatedProject) => {
        const host = shell.host;
        if (!host || host.removed || host.project) return;
        const store = host.projectStore;
        const cleanTitle = String(updatedProject?.display_title || updatedProject?.title || title || '').trim();
        if (cleanTitle) {
          try {
            host.editor?.flushTyping?.();
            const raw = host.widget?.value ?? host.editor?.host?.read?.() ?? '{}';
            const doc = parseJSON(raw || '{}');
            if (doc && typeof doc === 'object' && !Array.isArray(doc)) {
              doc.story = {...(doc.story && typeof doc.story === 'object' ? doc.story : {}), title: cleanTitle};
              if (typeof host.writeTimeline === 'function') {
                host.writeTimeline(stringifyJSON(doc), false, true);
              } else if (host.widget) {
                host.widget.value = stringifyJSON(doc);
              }
              host.editor?.load?.();
              host.node?.setDirtyCanvas?.(true, true);
            }
          } catch {
            // ignore unparseable timeline JSON
          }
        }
        if (store) {
          let nextRev = typeof updatedProject?.revision === 'number' ? updatedProject.revision : null;
          let nextDiskSig = typeof updatedProject?.disk_sig === 'string' && updatedProject.disk_sig ? updatedProject.disk_sig : null;
          if ((nextRev == null || !nextDiskSig) && store.projectId && typeof store.pollMeta === 'function') {
            try {
              const meta = await store.pollMeta(store.projectId);
              if (typeof meta?.revision === 'number') nextRev = meta.revision;
              if (typeof meta?.disk_sig === 'string' && meta.disk_sig) nextDiskSig = meta.disk_sig;
            } catch {
              // fall back to local revision increment below
            }
          }
          if (nextRev == null && typeof store.revision === 'number') {
            nextRev = store.revision + 1;
          }
          if (nextRev != null) {
            store.revision = nextRev;
            if (host.node) {
              host.node.properties ??= {};
              host.node.properties.h3c_project_revision = nextRev;
            }
          }
          if (nextDiskSig) store.diskSig = nextDiskSig;
          if (store.lastLoaded && typeof store.lastLoaded === 'object') {
            const nextTimeline = store.lastLoaded.timeline && typeof store.lastLoaded.timeline === 'object'
              ? {
                  ...store.lastLoaded.timeline,
                  story: {
                    ...(store.lastLoaded.timeline.story && typeof store.lastLoaded.timeline.story === 'object'
                      ? store.lastLoaded.timeline.story : {}),
                    ...(cleanTitle ? {title: cleanTitle} : {}),
                  },
                }
              : store.lastLoaded.timeline;
            store.lastLoaded = {
              ...store.lastLoaded,
              ...(cleanTitle ? {title: cleanTitle} : {}),
              ...(nextRev != null ? {revision: nextRev} : {}),
              ...(nextDiskSig ? {disk_sig: nextDiskSig} : {}),
              timeline: nextTimeline,
            };
          }
        }
        shell.refreshProjectTrigger();
        shell.refresh?.();
      },
      onMutated: () => {
        shell.refreshProjectTrigger();
        shell.refresh?.();
      },
    });
  }
  return shell.libraryManager.open();
}

// Opens the New project dialog over `shell`: {root, host, newProjectDialog, showProjectError(error)}.
export function openNewProjectDialog(shell, options = {}) {
  if (!shell.host || shell.newProjectDialog?.open) return;
  ensureStyle();
  const host = shell.host;
  const dialog = shell.newProjectDialog = el('dialog', 'h3cx-new-project');
  dialog.setAttribute('aria-labelledby', 'h3cx-new-project-title');
  const titleField = el('label', 'h3cx-field');
  const titleInput = Object.assign(el('input'), {type: 'text', placeholder: 'Optional project title'});
  titleInput.setAttribute('aria-label', 'Project title (optional)');
  titleField.append(el('span', 'h3cx-label', 'Title (optional)'), titleInput);

  let defaultFolder = shell.libraryManager?.defaultFolder || 'General';
  const requestedFolder = String(options?.folder ?? '').trim();
  const currentFolder = String(host._pendingFolder || host._currentFolder || host.projectStore?.lastLoaded?.folder || '').trim();
  const initialFolder = requestedFolder || currentFolder || defaultFolder;

  const folderField = el('div', 'h3cx-field');
  const folderSelectId = 'h3cx-new-project-folder';
  const folderLabel = el('label', 'h3cx-label', 'Folder');
  folderLabel.setAttribute('for', folderSelectId);
  const folderSelect = el('select', 'h3cx-new-project-folder');
  folderSelect.id = folderSelectId;
  folderSelect.setAttribute('aria-label', 'Project folder');
  const newFolderInput = Object.assign(el('input', 'h3cx-new-folder-input'), {type: 'text', placeholder: 'New folder name'});
  newFolderInput.setAttribute('aria-label', 'New folder name');
  newFolderInput.hidden = true;

  const populateFolderOptions = (folderList, fallbackDefault, selectedValue, {preserveMissing = false} = {}) => {
    const names = [];
    const seen = new Set();
    const add = (value) => {
      const clean = String(typeof value === 'string' ? value : value?.name ?? '').trim();
      if (!clean || clean === '__new__' || seen.has(clean)) return;
      seen.add(clean);
      names.push(clean);
    };
    for (const item of folderList ?? []) add(item);
    if (!seen.has(fallbackDefault)) {
      seen.add(fallbackDefault);
      names.unshift(fallbackDefault);
    }
    if (preserveMissing && selectedValue && selectedValue !== '__new__') add(selectedValue);

    folderSelect.replaceChildren();
    for (const name of names) {
      const opt = el('option', null, name);
      opt.value = name;
      folderSelect.append(opt);
    }
    const newOpt = el('option', null, '+ New folder…');
    newOpt.value = '__new__';
    folderSelect.append(newOpt);
    folderSelect.value = selectedValue === '__new__' ? '__new__' : (seen.has(selectedValue) ? selectedValue : fallbackDefault);
  };

  const seedFolders = [
    defaultFolder,
    ...(shell.libraryManager?.folders ?? []),
    ...(shell._knownFolders ?? []),
    initialFolder,
  ];
  populateFolderOptions(seedFolders, defaultFolder, initialFolder, {preserveMissing: true});
  folderField.append(folderLabel, folderSelect, newFolderInput);

  dialog.append(Object.assign(el('h2', 'h3cx-title', 'New project'), {id:'h3cx-new-project-title'}),
    el('p', null, "Start a new blank project in this workflow. Timeline clips, Cast, generated Story results and selected references are cleared. Uploaded pictures, RefMods, connected images and audio stay available. Generated files are kept."),
    el('p', null, 'Unapplied form drafts for the old Timeline are cleared.'),
    titleField,
    folderField);
  const message = el('p', 'h3cx-note');
  message.setAttribute('aria-live', 'polite');
  const cancel = button('Cancel', 'Keep this project open', () => dialog.close());
  const reason = host.newProjectBusy?.();
  folderSelect.addEventListener('change', () => {
    const isNew = folderSelect.value === '__new__';
    newFolderInput.hidden = !isNew;
    if (!reason) message.textContent = '';
    if (isNew) newFolderInput.focus?.();
  });
  const submit = async () => {
    if (create.disabled) return;
    const isCreatingFolder = folderSelect.value === '__new__';
    const chosenFolder = isCreatingFolder
      ? newFolderInput.value.trim()
      : (String(folderSelect.value || '').trim() || defaultFolder);
    if (isCreatingFolder && !chosenFolder) {
      message.textContent = 'Enter a folder name.';
      newFolderInput.focus?.();
      return;
    }
    create.disabled = true;
    try {
      await host.newProject({
        title: titleInput.value.trim(),
        folder: chosenFolder,
        ...(isCreatingFolder ? {createFolder: true} : {}),
      });
      dialog.close();
    } catch (error) {
      dialog.close();
      dialog.remove();
      shell.newProjectDialog = null;
      shell.showProjectError(error);
    }
  };
  const create = button('Create project', 'Reset this Timeline inside the current workflow', submit, 'h3ct-primary');
  message.textContent = reason ?? '';
  create.disabled = !!reason;
  const submitOnEnter = (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      submit();
    }
  };
  titleInput.addEventListener('keydown', submitOnEnter);
  newFolderInput.addEventListener('keydown', submitOnEnter);
  dialog.append(message, cancel, create);
  dialog.addEventListener('close', () => { dialog.remove(); shell.newProjectDialog = null; });
  shell.root.append(dialog);
  dialog.showModal();
  titleInput.focus?.();

  if (typeof host.libraryRequest === 'function') {
    Promise.resolve(host.libraryRequest('/h3c/library/projects?view=active&include_projects=0'))
      .then((data) => {
        if (!dialog.open || shell.newProjectDialog !== dialog) return;
        if (!data || data.ok === false || !Array.isArray(data.folders)) return;
        const names = data.folders
          .map((f) => String(typeof f === 'string' ? f : f?.name ?? '').trim())
          .filter(Boolean);
        if (typeof data.default_folder === 'string' && data.default_folder.trim()) {
          defaultFolder = data.default_folder.trim();
        }
        shell._knownFolders = names;
        populateFolderOptions(names, defaultFolder, folderSelect.value, {preserveMissing: false});
      })
      .catch(() => {});
  }
}

// Says why a new project could not be made, over `shell`: {root, projectErrorDialog, close()}.
export function showProjectErrorDialog(shell, error) {
  ensureStyle();
  const dialog = shell.projectErrorDialog = el('dialog', 'h3cx-new-project');
  dialog.setAttribute('aria-labelledby', 'h3cx-project-error-title');
  const message = el('p', null, error?.message ?? String(error));
  message.setAttribute('role', 'alert');
  dialog.append(Object.assign(el('h2', 'h3cx-title', 'New project failed'), {id:'h3cx-project-error-title'}), message);
  dialog.append(button('Back to graph', 'Dismiss the error and return to ComfyUI’s workflow tabs', () => { shell.close(); dialog.close(); }));
  dialog.addEventListener('close', () => {
    dialog.remove();
    shell.projectErrorDialog = null;
    (shell.root.hidden ? document.querySelector('canvas') : shell.root)?.focus();
  });
  document.body.append(dialog);
  dialog.showModal();
  dialog.querySelector('button').focus();
}
