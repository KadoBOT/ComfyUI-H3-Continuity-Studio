// Magnetic Cut Studio: 44px header, conditional Activity/Read-only/Conflict strips, collapsed 56px Left Icon Rail
// with expandable 300px contextual drawers (Media, Story, Cast, Audio, Text, Stills), always-visible dominant Stage,
// flat 4-tab Right Contextual Inspector (Clip / Join / Audio / Text / Overlap), and 160px magnetic Timeline dock.
import {decorateIcon} from './h3c_icons.mjs?v=951ac31ac8a3';
import {rememberDisclosures} from './h3c_switch_section.mjs?v=4aaa4f271bad';
import {injectMagneticTheme} from './h3c_magnetic_theme.mjs?v=b6f852e16ae0';
import {MediaDrawer} from './h3c_media_drawer.mjs?v=e89c1ee5707c';
import {StoryDrawer} from './h3c_story_drawer.mjs?v=d65046fd8049';
import {createComboField} from './h3c_combo_field.mjs?v=d97c2ea8834d';
import {VISUAL_STYLE} from './h3c_presets.mjs?v=66b78c1439bb';
import {liveBadge, progressText} from './h3c_render_watch.mjs?v=273020090d55';
import {soundtrackLine, soundtrackSlots} from './h3c_timeline_model.mjs?v=cc7e1fa1bbbb';
import {partialBadge, partialTitle, previewBadge, previewLabel, previewTitle, timelineFrame, videoSeconds} from './h3c_partial_video.mjs?v=1b3768127daa';
import {historyShortcut} from './h3c_history.mjs?v=54010043766c';
import {setText} from './h3c_dom.mjs?v=584a9bf55653';
import * as tracks from './h3c_tracks.mjs?v=7ca9b2420dfa';

const RAIL_ITEMS = [
  {key: 'media', label: 'Media', icon: 'media'},
  {key: 'story', label: 'Story', icon: 'story'},
  {key: 'cast', label: 'Cast', icon: 'cast'},
  {key: 'audio', label: 'Audio', icon: 'audio'},
  {key: 'text', label: 'Text', icon: 'text'},
  {key: 'stills', label: 'Stills', icon: 'stills'},
];
const RAIL_KEYS = RAIL_ITEMS.map((item) => item.key);
const CORE_HINT = 'For a moving preview, add KJNodes’ Model Preview Override before the sampler.';
const OLDER_TAKE = 'Outdated take: this clip changed after it rendered. It still plays in the full video; regenerate the clip to update it.';
const MOVING = 'Moving the take…';
const FPS = 24;
const LAYOUT_KEY = 'h3cx-layout';
const TRACK_MIN = 160;
const ZOOM_MAX = 16;
const MOBILE_QUERY = '(max-width:600px), (max-width:1100px) and (max-height:500px)';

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
    onClick(event);
  });
  return node;
}

function link(className, text, title) {
  const node = el('a', `h3ct-link ${className}`, text);
  node.title = title;
  return node;
}

function readBibleStyle(bible) {
  const style = bible?.style;
  if (typeof style === 'string') return style;
  return typeof style?.look === 'string' ? style.look : '';
}

function writeBibleStyle(bible, raw) {
  if (!bible || typeof bible !== 'object') return '';
  const look = String(raw ?? '').trim();
  if (look) {
    const existing = bible.style;
    bible.style = {...(typeof existing === 'object' && existing ? existing : {}), look};
  } else {
    delete bible.style;
  }
  return look;
}

function formatProjectTime(updated) {
  const sec = Number(updated);
  if (!Number.isFinite(sec) || sec <= 0) return '';
  const ms = sec > 1e12 ? sec : sec * 1000;
  const diffSec = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (diffSec < 60) return 'Just now';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  if (diffSec < 86400 * 7) return `${Math.floor(diffSec / 86400)}d ago`;
  try {
    return new Date(ms).toLocaleDateString(undefined, {month: 'short', day: 'numeric'});
  } catch {
    return '';
  }
}

export class Studio {
  constructor() {
    injectMagneticTheme();
    this.host = null;
    this.cover = null;
    this.page = 'box';
    this.activeDrawer = null;
    this.drawerExpanded = false;
    this.inspectorTarget = {kind: 'clip', box: null};
    this.view = null;
    this.bridgeBox = null;
    this.chosen = null;
    this.candidate = null;
    this.resumeAt = null;
    this.moving = false;
    this.borrowed = [];
    this.story = undefined;
    this.before = null;
    this.blob = null;
    this.blobSrc = null;
    this.trackWidth = 0;
    this._activityOverride = null;
    this._framePick = null;
    this.shuttleRate = 0;
    this._shuttleTimer = null;
    this.mobileMedia = matchMedia(MOBILE_QUERY);
    this.mobileLayout = this.mobileMedia.matches;
    this.narrowMedia = matchMedia('(max-width:899px)');
    this.mobilePage = 'viewer';
    this.layout = this.loadLayout();
    this.build();
    this.mobileMedia.addEventListener('change', () => this.layoutChanged());
    this.narrowMedia.addEventListener('change', () => this.layoutChanged());
    window.visualViewport?.addEventListener('resize', () => this.resizeViewport());
    window.visualViewport?.addEventListener('scroll', () => this.resizeViewport());
  }

  build() {
    const root = this.root = el('div', 'h3cx-studio');
    root.tabIndex = -1;
    root.hidden = true;
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'H3 Studio');
    rememberDisclosures(root);
    root.addEventListener('keydown', (event) => this.key(event));
    document.addEventListener('keydown', (event) => {
      if (root.hidden || (event.target !== document.body && event.target !== document.documentElement)) return;
      root.focus({preventScroll: true});
      this.key(event);
    }, true);
    root.addEventListener('pointerdown', (event) => {
      event.stopPropagation();
      const editor = this.host?.editor;
      const wrap = editor?.trackEditor?.addTrackWrap;
      if (wrap && !wrap.contains(event.target)) editor.trackEditor.closeTrackMenu();
      if (editor?.overflowMenu && !editor.overflowMenu.hidden && !editor.clipActions?.contains(event.target)) {
        editor.overflowMenu.hidden = true;
        editor.overflowButton?.setAttribute('aria-expanded', 'false');
      }
      if (editor?.aiPopover && !editor.aiPopover.hidden && !editor.aiMenuEl?.contains(event.target)) {
        editor.aiPopover.hidden = true;
        editor.aiTrigger?.setAttribute('aria-expanded', 'false');
      }
      if (this.pinMenu && !this.pinMenu.hidden && !this.pinMenu.contains(event.target) && !this.pinButton?.contains(event.target)) {
        this.pinMenu.hidden = true;
      }
      if (this.projectPopover && !this.projectPopover.hidden && !this.projectWrap.contains(event.target)) this.closeProjectPopover();
      if (this.savedPopover && !this.savedPopover.hidden && !this.savedWrap.contains(event.target)) this.closeSavedPopover();
    });
    root.addEventListener('pointerdown', (event) => {
      if (event.button === 0 && this.mobileMedia.matches && this.mobilePage === 'timeline'
        && event.target.closest?.('.h3ct-handle, .h3ct-audio-handle')) this.trimmingPointer = event.pointerId;
    }, true);
    for (const name of ['pointerup', 'pointercancel']) root.addEventListener(name, (event) => {
      if (event.pointerId === this.trimmingPointer) this.trimmingPointer = null;
    }, true);
    root.addEventListener('focusin', (event) => {
      this.focusedField = event.target.matches?.('input, textarea, select') ? event.target : null;
    });
    root.addEventListener('focusout', (event) => {
      this.host?.history.endGroup();
      if (this.focusedField === event.target && event.target.getClientRects?.().length) this.focusedField = null;
    });
    root.addEventListener('h3c-inspect', (event) => this.inspect(event.detail));
    root.addEventListener('h3c-show-page', (event) => this.setPage(event.detail?.page, {
      expand: event.detail?.expand,
    }));
    root.addEventListener('h3c-play-bridge', (event) => {
      this.bridgeBox = event.detail?.box ?? null;
      this.setView('bridge');
    });
    root.addEventListener('h3c-play-take', (event) => {
      this.chosen = event.detail ?? null;
      this.setView('chosen');
    });
    root.addEventListener('h3c-play-candidate', (event) => {
      this.candidate = event.detail ?? null;
      this.setView('candidate');
    });
    root.addEventListener('h3c-play-region', (event) => this.playRegion(event.detail));
    root.addEventListener('h3c-seek', (event) => this.seekTimeline(event.detail?.frame, event.detail));
    root.addEventListener('h3c-takes-listed', () => this.refresh());
    root.addEventListener('h3c-takes-changing', () => this.letGo());
    root.addEventListener('h3c-takes-changed', () => {
      this.moving = false;
      this.chosen = null;
      if (this.view === 'chosen') this.view = 'take';
      this.refresh();
    });
    root.addEventListener('h3c-pick-stage-frame', (event) => {
      const detail = event.detail ?? {};
      this.startStageFramePick(detail.onPick, detail);
    });
    root.addEventListener('h3c-story-action', (event) => {
      this._handleClipStoryAction(event.detail);
    });

    // 44px Header: [X] [project_name ▾] [Saved · Checkpoints ▾] [Undo][Redo][Hist] [Download] [⚙]
    const close = this.closeButton = button('✕', 'Close the Studio (Esc)', () => this.close(), 'h3cx-close');
    this.nameEl = button('', 'Switch story or project', () => this.toggleProjectPopover(), 'h3cx-name h3m-project-trigger');
    decorateIcon(this.nameEl, 'expand', 'Timeline', {text: true});
    this.nameLabelEl = this.nameEl.querySelector('.h3ci-caption');
    this.nameEl.setAttribute('aria-haspopup', 'menu');
    this.nameEl.setAttribute('aria-expanded', 'false');
    this.nameEl.setAttribute('aria-controls', 'h3m-project-popover');

    this.projectPopover = el('div', 'h3m-project-popover');
    this.projectPopover.id = 'h3m-project-popover';
    this.projectPopover.setAttribute('aria-label', 'Stories and projects');
    this.projectPopover.hidden = true;
    this.projectPopoverHead = el('div', 'h3m-project-popover-head');
    this.newStoryBtn = button('New story', 'Create a new empty story', () => this._toggleNewStoryForm(true), 'h3ct-primary h3m-project-new');
    decorateIcon(this.newStoryBtn, 'plus', 'New story', {text: true});
    this.importLegacyBtn = button('Import legacy', 'Import saved legacy stories into Studio', () => this._importLegacyInSwitcher(), 'h3m-project-legacy');
    this.projectPopoverHead.append(this.newStoryBtn, this.importLegacyBtn);

    this.newStoryForm = el('div', 'h3m-project-new-form');
    this.newStoryForm.hidden = true;
    this.newStoryInput = el('input', 'h3m-project-new-input');
    this.newStoryInput.type = 'text';
    this.newStoryInput.placeholder = 'Story title (optional)';
    this.newStoryInput.setAttribute('aria-label', 'New story title');
    this.newStoryInput.maxLength = 120;
    this.newStoryInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
        this._submitNewStory();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this._toggleNewStoryForm(false);
        this.newStoryBtn.focus();
      }
    });
    this.newStoryCreateBtn = button('Create', 'Create this story', () => this._submitNewStory(), 'h3ct-primary');
    this.newStoryCancelBtn = button('Cancel', 'Cancel new story', () => {
      this._toggleNewStoryForm(false);
      this.newStoryBtn.focus();
    });
    const newStoryActions = el('div', 'h3m-project-new-actions');
    newStoryActions.append(this.newStoryCreateBtn, this.newStoryCancelBtn);
    this.newStoryForm.append(this.newStoryInput, newStoryActions);

    this.projectSwitcherNote = el('p', 'h3cx-note h3m-project-note');
    this.projectSwitcherNote.setAttribute('aria-live', 'polite');
    this.projectSwitcherNote.hidden = true;
    this.projectListEl = el('div', 'h3m-project-list');
    this.projectListEl.setAttribute('role', 'menu');
    this.projectListEl.setAttribute('aria-label', 'Saved stories');
    this.projectPopover.append(this.projectPopoverHead, this.newStoryForm, this.projectSwitcherNote, this.projectListEl);
    this.projectWrap = el('div', 'h3m-project-wrap');
    this.projectWrap.append(this.nameEl, this.projectPopover);

    this.summarySlot = el('span', 'h3cx-slot');
    this.savedSlot = el('span', 'h3cx-slot');
    this.savedPopoverBtn = button('Saved · Checkpoints ▾', 'Save or restore lightweight JSON checkpoints', () => this.toggleSavedPopover(), 'h3m-saved-trigger');
    this.savedPopoverBtn.setAttribute('aria-expanded', 'false');
    this.savedPopover = el('div', 'h3m-saved-popover');
    this.savedPopover.hidden = true;
    this.autosaveInput = Object.assign(el('input'), {type: 'checkbox', checked: true});
    this.autosaveInput.setAttribute('aria-label', 'Autosave');
    this.autosaveInput.addEventListener('change', () => {
      const enabled = !!this.autosaveInput.checked;
      this.host?.setAutosave?.(enabled);
      this.syncSaveStatus();
    });
    this.autosaveRow = el('label', 'h3m-autosave-row');
    this.autosaveRow.append(this.autosaveInput, el('span', null, 'Autosave'));
    this.checkpointList = el('div');
    this.projectActionNote = el('p', 'h3cx-note');
    this.projectActionNote.setAttribute('aria-live', 'polite');
    this.saveCheckpointBtn = button('Save checkpoint…', 'Save a lightweight JSON checkpoint of this timeline and its active takes', () => this._saveCheckpointPrompt(), 'h3ct-primary');
    this.savedPopover.append(this.savedSlot, this.autosaveRow, this.saveCheckpointBtn, this.projectActionNote, this.checkpointList);
    this.savedWrap = el('div', 'h3m-saved-wrap');
    this.savedWrap.append(this.savedPopoverBtn, this.savedPopover);

    this.undoButton = button('Undo', 'Undo the last Timeline edit (Ctrl/Cmd+Z outside text fields)', () => this.host?.undo());
    this.redoButton = button('Redo', 'Redo the last undone edit (Ctrl/Cmd+Shift+Z or Ctrl+Y outside text fields)', () => this.host?.redo());
    this.historyButton = button('History', 'Jump to an earlier or later Timeline state', () => this.openHistory());
    this.downloadVideo = button('Download', 'Download the assembled video', () => {
      const download = this.host?.editor.regions().download;
      if (!this.downloadVideo.disabled) download?.click();
    }, 'h3cx-download-video');
    this.projectButton = button('Project settings', 'Shared prompt, chain settings, duplicate, export/import', () => this.openProjectSettings());
    this.inspectorVisible = innerWidth >= 900;
    this.inspectorToggle = button('Inspector', 'Show or hide Inspector', () => this.setInspectorVisible(!this.inspectorVisible), 'h3cx-inspector-toggle');
    this.inspectorToggle.setAttribute('aria-controls', 'h3cx-inspector');

    const bar = this.bar = el('header', 'h3cx-bar');
    this.projectActions = el('div', 'h3cx-project-actions');
    for (const [control, name, label] of [
      [close, 'close', 'Close the Studio'],
      [this.undoButton, 'undo', 'Undo'],
      [this.redoButton, 'redo', 'Redo'],
      [this.historyButton, 'history', 'History'],
      [this.downloadVideo, 'download', 'Download'],
      [this.projectButton, 'settings', 'Project settings'],
      [this.inspectorToggle, 'settings', 'Show inspector'],
    ]) decorateIcon(control, name, label);
    this.projectActions.append(this.undoButton, this.redoButton, this.historyButton, this.downloadVideo, this.projectButton);
    bar.append(close, this.inspectorToggle, this.projectWrap, this.savedWrap, this.summarySlot, el('span', 'h3cx-grow'), this.projectActions);

    this.buildHistory();
    this.buildProjectSettingsDialog();

    // Conditional strips: Read-only notice, Non-blocking Conflict Banner, Activity strip
    this.notice = el('div', 'h3cx-notice');
    this.conflictBanner = el('div', 'h3m-conflict-banner');
    this.conflictBanner.setAttribute('role', 'status');
    this.conflictBanner.hidden = true;
    this.conflictText = el('span', 'h3m-conflict-text', 'Saved draft differs from workflow.');
    this._conflictCallbacks = null;
    this.keepSavedBtn = button('Keep saved draft', 'Keep the auto-saved draft from disk', () => {
      const cb = this._conflictCallbacks?.onKeepSaved;
      this.hideConflictBanner();
      cb?.();
    }, 'h3ct-primary');
    this.loadWorkflowBtn = button('Load from workflow', 'Use the timeline embedded in this workflow', () => {
      const cb = this._conflictCallbacks?.onLoadWorkflow;
      this.hideConflictBanner();
      cb?.();
    });
    this.conflictBanner.append(this.conflictText, this.keepSavedBtn, this.loadWorkflowBtn);

    this.syncNoticeBanner = el('div', 'h3m-sync-notice');
    this.syncNoticeBanner.setAttribute('role', 'status');
    this.syncNoticeBanner.setAttribute('aria-live', 'polite');
    this.syncNoticeBanner.hidden = true;
    this.syncNoticeText = el('span', 'h3m-sync-notice-text', '');
    this._syncNoticeOnDismiss = null;
    this.syncNoticeDismissBtn = button('×', 'Dismiss update notice', () => {
      const cb = this._syncNoticeOnDismiss;
      this.hideSyncNotice();
      cb?.();
    }, 'h3m-sync-notice-dismiss');
    this.syncNoticeDismissBtn.setAttribute('aria-label', 'Dismiss update notice');
    this.syncNoticeBanner.append(this.syncNoticeText, this.syncNoticeDismissBtn);

    const activity = this.activity = el('div', 'h3cx-activity h3cx-empty');
    this.progressEl = el('span', 'h3cx-progress');
    this.progressEl.setAttribute('aria-live', 'polite');
    this.stopButton = button('Stop', 'Stop this render and clear every pending run in ComfyUI’s queue', () => this.host?.stop(), 'h3cx-stop');
    this.stopButton.hidden = true;
    this.activityStopBtn = button('Cancel', 'Cancel current task', () => {
      const stop = this._activityOverride?.onStop;
      stop?.();
    });
    this.activityStopBtn.hidden = true;
    this.activityActionBtn = button('', '', () => {
      const action = this._activityOverride?.onAction;
      action?.();
    });
    this.activityActionBtn.hidden = true;
    this.writerMessage = el('span', 'h3cx-writer-message');
    activity.append(this.progressEl, this.stopButton, this.writerMessage, this.activityActionBtn, this.activityStopBtn);

    // 56px Left Icon Rail: 6 icons [Media, Story, Cast, Audio, Text, Stills]
    this.rail = el('nav', 'h3m-rail');
    this.rail.setAttribute('aria-label', 'Studio drawers');
    this.railButtons = {};
    for (const item of RAIL_ITEMS) {
      const btn = el('button', 'h3m-rail-btn');
      btn.type = 'button';
      btn.dataset.rail = item.key;
      btn.setAttribute('aria-pressed', 'false');
      decorateIcon(btn, item.icon, item.label, {text: true});
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        this.openDrawer(this.activeDrawer === item.key ? null : item.key);
      });
      this.railButtons[item.key] = btn;
      this.rail.append(btn);
    }

    // 300px Contextual Side Drawer (collapsed by default; expandable)
    this.drawer = el('aside', 'h3m-drawer');
    this.drawer.hidden = true;
    this.drawer.setAttribute('aria-label', 'Drawer');
    this.drawerTitle = el('h2', 'h3m-drawer-title');
    this.drawerExpandBtn = button('Expand', 'Expand or restore drawer width', () => this.setDrawerExpanded(!this.drawerExpanded), 'h3m-drawer-expand');
    decorateIcon(this.drawerExpandBtn, 'maximize', 'Expand drawer');
    this.drawerCloseBtn = button('Close', 'Collapse drawer', () => this.openDrawer(null), 'h3m-drawer-close');
    decorateIcon(this.drawerCloseBtn, 'close', 'Close drawer');
    const drawerHead = el('div', 'h3m-drawer-head');
    drawerHead.append(this.drawerTitle, this.drawerExpandBtn, this.drawerCloseBtn);
    this.drawerBody = el('div', 'h3m-drawer-body');
    this.drawer.append(drawerHead, this.drawerBody);

    this.mediaDrawer = new MediaDrawer();
    this.storyDrawer = new StoryDrawer();
    this._storyInputs = {...this.storyDrawer.inputs};

    this.drawerPanes = {};
    for (const key of RAIL_KEYS) {
      const pane = el('div', 'h3cx-page');
      pane.dataset.drawer = key;
      pane.hidden = true;
      this.drawerPanes[key] = pane;
      this.drawerBody.append(pane);
    }
    this.mediaDrawer.mount(this.drawerPanes.media);
    this.storyDrawer.mount(this.drawerPanes.story);

    // Audio drawer: quick actions + clickable list of current audio clips
    this.audioDrawerActions = el('div', 'h3m-drawer-actions');
    this.addAudioLaneBtn = button('+ Add audio lane', 'Add an audio lane and choose a recording', () => {
      this.host?.editor?.trackEditor?.addLane('audio');
    }, 'h3ct-primary');
    this.openDialogueCuesBtn = button('Open Dialogue cues', 'Open the Dialogue cues editor in the Inspector', () => {
      this._openDialogueCues();
    });
    this.audioDrawerActions.append(this.addAudioLaneBtn, this.openDialogueCuesBtn);
    this.audioDrawerList = el('div', 'h3m-drawer-list');
    this.drawerPanes.audio.append(this.audioDrawerActions, this.audioDrawerList);

    // Text drawer: quick actions + clickable list of current timed text cues
    this.textDrawerActions = el('div', 'h3m-drawer-actions');
    this.addTextLaneBtn = button('+ Add timed text lane', 'Add a timed text lane and import Whisper JSON', () => {
      this.host?.editor?.trackEditor?.addLane('text');
    }, 'h3ct-primary');
    this.importWhisperBtn = button('Import Whisper JSON', 'Import a timed Whisper JSON transcript', () => {
      this._triggerWhisperImport();
    });
    this.textDrawerActions.append(this.addTextLaneBtn, this.importWhisperBtn);
    this.textDrawerList = el('div', 'h3m-drawer-list');
    this.drawerPanes.text.append(this.textDrawerActions, this.textDrawerList);

    this.stillsDrawerHint = el('p', 'h3cx-note', 'Prepare and manage still frame guides across all clips.');
    this.drawerPanes.stills.append(this.stillsDrawerHint);

    // Always-visible Dominant Stage: [Full video | Clip N take | Compare] [Pin] [Tab] [Download]
    const views = el('div', 'h3cx-switch');
    this.fullButton = button('Full video', 'Play the whole Timeline', () => this.setView('full'));
    this.takeButton = button('Clip take', 'Play the selected clip’s active take', () => this.setView('take'));
    this.switchButton = button('Compare', 'Compare with active take', () => this.switchTake());
    this.fullLinks = el('span', 'h3cx-links');
    this.takeOpen = link('h3cx-take-open', 'Tab', 'Open this take in a new tab');
    this.takeOpen.target = '_blank';
    this.takeOpen.rel = 'noopener';
    this.takeDownload = link('h3cx-take-download', 'Download', 'Download this take');
    this.takeDownload.hidden = true;
    this.pinButton = button('Pin', 'Remember the paused moment of this take for a character or place', () => this.togglePins(), 'h3cx-pin');
    this.takeLinks = el('span', 'h3cx-links');
    this.takeLinks.append(this.pinButton, this.takeOpen, this.takeDownload);
    this.pinMenu = el('span', 'h3cx-links h3cx-pin-menu');
    this.pinMenu.hidden = true;
    views.append(this.fullButton, this.takeButton, this.switchButton, el('span', 'h3cx-grow'), this.fullLinks, this.takeLinks, this.pinMenu);

    this.exportStatus = el('div', 'h3cx-export-status');
    this.exportStatus.setAttribute('role', 'status');
    this.exportProgress = el('progress');
    this.exportProgress.setAttribute('aria-label', 'Assembling video');
    this.exportMessage = el('span');
    this.exportStatus.append(this.exportProgress, this.exportMessage);
    this.exportStatus.hidden = true;

    this.framePickBar = el('div', 'h3m-frame-pick-bar');
    this.framePickBar.hidden = true;
    this.framePickLabel = el('span', null, 'Scrub or pause the video, then click Use current frame.');
    this.framePickConfirm = button('Use current frame', 'Capture the current Stage video frame', () => this._confirmStageFramePick(), 'h3ct-primary');
    this.framePickCancel = button('Cancel', 'Cancel frame pick', () => this._cancelStageFramePick());
    this.framePickBar.append(this.framePickLabel, this.framePickConfirm, this.framePickCancel);

    const stage = this.stage = el('div', 'h3cx-stage');
    this.screen = el('div', 'h3cx-screen');
    this.badge = el('span', 'h3cx-badge');
    stage.append(this.screen, this.badge);
    this.hint = el('p', 'h3cx-hint', CORE_HINT);
    this.pinNote = el('p', 'h3cx-hint h3cx-pin-note');
    this.pinNote.setAttribute('aria-live', 'polite');
    this.pinNoteBox = null;
    this.soundtrackNote = el('p', 'h3cx-soundtrack');

    const player = this.player = el('section', 'h3cx-player');
    player.setAttribute('aria-label', 'Stage');
    player.append(views, this.exportStatus, this.framePickBar, stage, this.hint, this.pinNote, this.soundtrackNote);

    const center = el('section', 'h3cx-center');
    center.append(player);

    // Right Contextual Inspector (320px): Clip (flat 4-tab), Join & Bridge, Audio, Timed text, Overlap
    this.pages = {};
    for (const name of ['box', 'join', 'audio', 'text', 'overlap']) {
      this.pages[name] = el('div', 'h3cx-page');
      this.pages[name].dataset.page = name;
    }
    this.audioEmptyNote = el('p', 'h3cx-note h3m-audio-empty',
      'No audio recordings yet. Add an audio lane to attach timed dialogue cues, or type dialogue in a clip’s Write tab.');
    this.audioEmptyNote.hidden = true;
    this.pages.audio.append(this.audioEmptyNote);
    this.inspector = el('section', 'h3cx-inspector');
    this.inspector.id = 'h3cx-inspector';
    this.inspector.setAttribute('aria-label', 'Inspector');
    this.inspectorTitle = el('h2', 'h3cx-title h3cx-inspector-title');
    this.clipPromptButton = button('Back to clip', 'Inspect the selected clip', () => {
      const editor = this.host?.editor;
      this.setInspectorContext('clip', {box: editor?.box()?.id ?? null});
    });
    this.clipPromptButton.setAttribute('aria-label', 'Back to selected clip');
    this.emptyInspector = el('p', 'h3cx-note h3cx-empty-inspector',
      'Start with + Clip in the Timeline, or open the Story drawer to write beats.');
    this.inspector.append(
      this.inspectorTitle,
      this.clipPromptButton,
      this.emptyInspector,
      this.pages.box,
      this.pages.join,
      this.pages.audio,
      this.pages.text,
      this.pages.overlap,
    );

    const main = el('div', 'h3cx-main');
    main.append(this.rail, this.drawer, center, this.inspector);

    // Mobile 5-tab navigation: Viewer | Clip | Media | Timeline | More
    this.mobileMore = el('section', 'h3cx-mobile-more');
    this.mobileMore.setAttribute('aria-label', 'More Studio tools');
    this.mobileMore.append(el('h2', 'h3cx-title', 'Studio tools'));
    for (const item of RAIL_ITEMS.filter((r) => r.key !== 'media')) {
      const toolBtn = button(item.label, `Open ${item.label}`, () => {
        this.openDrawer(item.key);
        this.setMobilePage('media');
      });
      decorateIcon(toolBtn, item.icon, item.label, {text: true});
      this.mobileMore.append(toolBtn);
    }
    main.append(this.mobileMore);

    this.mobileNav = el('nav', 'h3cx-mobile-nav');
    this.mobileNav.setAttribute('aria-label', 'Mobile Studio views');
    this.mobileButtons = {};
    for (const [page, label, iconName] of [
      ['viewer', 'Viewer', 'viewer'],
      ['clip', 'Clip', 'write'],
      ['media', 'Media', 'media'],
      ['timeline', 'Timeline', 'video'],
      ['more', 'More', 'more'],
    ]) {
      const control = this.mobileButtons[page] = button(label, `Open ${label}`, () => {
        if (page === 'media') {
          this.openDrawer('media');
          this.setMobilePage('media');
        } else if (page === 'clip') {
          this.setInspectorVisible(true);
          this.setMobilePage('clip');
        } else {
          this.setMobilePage(page);
        }
      });
      decorateIcon(control, iconName, label, {text: true});
      this.mobileNav.append(control);
    }

    // Bottom Timeline Dock (160px default)
    this.track = el('footer', 'h3cx-track');
    this.track.setAttribute('aria-label', 'Timeline');
    const toolbar = el('div', 'h3cx-track-toolbar');
    this.actionsSlot = el('span', 'h3cx-slot');
    this.zoomOut = button('−', 'Zoom the timeline out (Ctrl + scroll)', () => this.zoomBy(1 / 1.25), 'h3cx-zoom-out');
    this.zoomIn = button('+', 'Zoom the timeline in (Ctrl + scroll)', () => this.zoomBy(1.25), 'h3cx-zoom-in');
    this.zoomFit = button('Fit', 'Fit the whole timeline in the panel', () => this.setZoom(1), 'h3cx-zoom-fit');
    this.zoomOut.setAttribute('aria-label', 'Zoom timeline out');
    this.zoomIn.setAttribute('aria-label', 'Zoom timeline in');
    this.zoomText = el('output');
    const zoom = el('span', 'h3cx-zoom');
    zoom.setAttribute('role', 'group');
    zoom.setAttribute('aria-label', 'Timeline zoom');
    zoom.append(this.zoomOut, this.zoomText, this.zoomIn, this.zoomFit);
    toolbar.append(this.actionsSlot, zoom);
    this.track.append(toolbar);

    main.append(this.splitter('insp', 'v', 'Inspector width'));
    this.splitTrack = this.splitter('track', 'h', 'Timeline height');
    root.append(bar, this.notice, this.conflictBanner, this.syncNoticeBanner, activity, main, this.splitTrack, this.track, this.mobileNav);

    this.applyLayout();
    this.track.addEventListener('wheel', (event) => {
      const lane = this.host?.editor.laneEl;
      if (!event.ctrlKey || !lane?.contains(event.target)) return;
      event.preventDefault();
      this.zoomBy(event.deltaY < 0 ? 1.15 : 1 / 1.15, event.clientX);
    }, {passive: false});
    this.setInspectorVisible(this.inspectorVisible);
    if (typeof ResizeObserver === 'function') new ResizeObserver(() => this.trackResized()).observe(this.track);
  }

  buildProjectSettingsDialog() {
    const dialog = this.projectDialog = el('dialog', 'h3m-sheet');
    dialog.setAttribute('aria-label', 'Project settings');
    const head = el('div', 'h3m-sheet-head');
    head.append(el('h2', 'h3cx-title', 'Project settings'), button('Close', 'Close project settings', () => dialog.close()));
    const section = (title, ...children) => {
      const node = el('section', 'h3cx-project-section');
      if (title) node.append(el('h3', 'h3cx-title', title));
      node.append(...children);
      return node;
    };
    this.projectPrompt = el('div', 'h3cx-project-prompt');
    this._appliedVisualStyle = '';
    this.visualStyleCombo = createComboField({
      label: 'Visual style preset',
      placeholder: 'Choose or type a shared visual style…',
      options: VISUAL_STYLE,
      ariaLabel: 'Visual style',
      onChange: (val) => {
        const editor = this.host?.editor;
        if (!editor) return;
        if (this.visualStyleCombo._filtering) {
          if (editor.state.bible) {
            writeBibleStyle(editor.state.bible, val);
            editor.typed();
          }
          return;
        }
        this._commitVisualStyle(val);
      },
    });
    this.visualStyleCombo.input.addEventListener('change', () => {
      this._commitVisualStyle(this.visualStyleCombo.value);
    });
    this.projectChain = el('div');
    this.projectFiles = el('div', 'h3cx-project-files');
    this.projectFileNote = el('p', 'h3cx-note', 'Lightweight JSON project export (zero media duplication), duplicate, and New project.');
    this.projectStill = el('div');
    this.newProjectButton = button('New project', 'Clear the current Timeline for a new project and keep its available sources', () => {
      dialog.close();
      this.openNewProject();
    });
    const back = decorateIcon(button('', '', () => { dialog.close(); this.close(); }), 'left', 'Back to graph', {text: true});
    const notes = el('ul', 'h3cx-project-notes');
    for (const note of [
      'Each Clip is one generation box. Project JSON and backend messages keep the existing box names.',
      'AI Story settings live in the Story drawer, or wire a ComfyUI Generate Text node directly to H3C_Timeline.text_generator.',
      'Timeline name, width, height, context frames, carry audio and reference image size stay on the H3 Timeline node.',
    ]) notes.append(el('li', null, note));

    dialog.append(
      head,
      section('Shared prompt & visual style', el('p', 'h3cx-note', 'Applies to every clip.'), this.visualStyleCombo.root, this.projectPrompt),
      section('Chain settings', this.projectChain),
      section('Project files', this.projectFiles, this.projectFileNote, this.newProjectButton),
      section('', this.projectStill),
      section('Graph settings', notes, back),
    );
    dialog.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); dialog.close(); }
    });
    this.root.append(dialog);
  }

  _commitVisualStyle(raw) {
    const editor = this.host?.editor;
    if (!editor) return;
    const trimmed = String(raw ?? '').trim();
    if (editor.state.bible) {
      const existingValid = trimmed
        ? (typeof editor.state.bible.style === 'object' && editor.state.bible.style !== null && editor.state.bible.style.look === trimmed)
        : !('style' in editor.state.bible);
      if (existingValid) return;
      writeBibleStyle(editor.state.bible, trimmed);
      this._appliedVisualStyle = trimmed;
      editor.commit(false);
      return;
    }
    const prev = this._appliedVisualStyle;
    let prompt = editor.state.prompt ?? '';
    if (prev) {
      if (prompt.startsWith(`${prev}. `)) prompt = prompt.slice(prev.length + 2);
      else if (prompt === prev) prompt = '';
    }
    const next = trimmed ? (prompt ? `${trimmed}. ${prompt}` : trimmed) : prompt;
    this._appliedVisualStyle = trimmed;
    if (next === (editor.state.prompt ?? '')) return;
    editor.state.prompt = next;
    if (editor.sharedEl) editor.sharedEl.value = next;
    editor.commit(false);
  }

  openProjectSettings() {
    if (!this.host) return;
    this.refreshProjectActions();
    const currentStyle = readBibleStyle(this.host.editor?.state?.bible);
    this._appliedVisualStyle = currentStyle;
    this.visualStyleCombo.setValue(currentStyle);
    this.projectDialog.showModal();
  }

  // Public Magnetic Cut methods consumed by Task 3 & TimelineHost

  openDrawer(railKey = null, {expand = false} = {}) {
    if (railKey == null || !RAIL_KEYS.includes(railKey)) {
      this.activeDrawer = null;
      this.drawerExpanded = false;
      this.drawer.hidden = true;
      this.drawer.classList.remove('is-expanded');
      this.root.classList.remove('h3m-drawer-open', 'h3m-drawer-expanded');
      for (const btn of Object.values(this.railButtons)) btn.setAttribute('aria-pressed', 'false');
      if (this.mobileMedia.matches && this.mobilePage === 'media') this.setMobilePage('viewer');
      return;
    }
    this.activeDrawer = railKey;
    this.drawer.hidden = false;
    this.root.classList.add('h3m-drawer-open');
    this.setDrawerExpanded(expand);
    const meta = RAIL_ITEMS.find((r) => r.key === railKey);
    setText(this.drawerTitle, meta?.label ?? railKey);
    for (const [k, btn] of Object.entries(this.railButtons)) btn.setAttribute('aria-pressed', String(k === railKey));
    for (const [k, pane] of Object.entries(this.drawerPanes)) pane.hidden = k !== railKey;
    if (railKey === 'story') this.refreshNativeStory({checkpoints: false});
    if (railKey === 'media') this.refreshMediaDrawer();
    if (railKey === 'audio') this.refreshAudioDrawer();
    if (railKey === 'text') this.refreshTextDrawer();
    if (railKey === 'cast') {
      const prep = this.host?.editor.cast?.preparation;
      if (prep) {
        if (!prep.root.open) prep.root.open = true;
        else prep.refresh();
      }
      this.host?.editor.cast?.refresh({link: true});
    }
    if (this.narrowMedia.matches && !this.mobileMedia.matches) this.setInspectorVisible(false);
  }

  setDrawerExpanded(expanded) {
    this.drawerExpanded = !!expanded;
    this.drawer.classList.toggle('is-expanded', this.drawerExpanded);
    this.root.classList.toggle('h3m-drawer-expanded', this.drawerExpanded);
    this.drawerExpandBtn.setAttribute('aria-pressed', String(this.drawerExpanded));
    this.storyDrawer.setExpanded(this.drawerExpanded);
  }

  setInspectorContext(kind, target = {}) {
    if (!['clip', 'join', 'audio', 'text', 'overlap'].includes(kind)) return;
    this.inspectorTarget = {kind, ...target};
    if (kind !== 'join' && this.host?.editor && this.host.editor.selectedSeamIndex != null) {
      this.host.editor.selectedSeamIndex = null;
      this.host.editor.renderTrack();
    }
    this.host?.editor.attachBridgeTo?.(kind === 'join' ? 'join' : 'continuity');
    if (this.trimmingPointer == null) this.setInspectorVisible(true);
    this.renderNavigation();
    if (kind === 'join') this.host?.editor.renderJoinPanel();
  }

  _takeFileOf(entry) {
    return entry?.stack?.file ?? entry?.video?.file ?? (entry?.video?.filename ? entry.video : null);
  }

  startStageFramePick(onPick, opts = {}) {
    if (typeof onPick !== 'function') return;
    const editor = this.host?.editor;
    const sourceId = opts.source ?? null;
    const sourceIndex = sourceId && editor ? editor.state.boxes.findIndex((b) => b.id === sourceId) : -1;
    const startFrame = Number.isFinite(opts.startFrame)
      ? opts.startFrame
      : (sourceIndex >= 0 && editor ? tracks.startFrame(editor.state, sourceId) : 0);
    const sourceFile = sourceId && editor ? this._takeFileOf(editor.statusOf({id: sourceId})) : null;
    const hasFull = !!(editor && !editor.fullLink.hidden);
    if (editor && sourceId && !hasFull && !sourceFile) {
      this._framePick = null;
      this.framePickBar.hidden = true;
      this.showActivity({text: sourceIndex >= 0
        ? `Render Clip ${sourceIndex + 1} first to pick a frame from Stage.`
        : 'Render the source clip first.'});
      return;
    }
    const takeFallback = !!(editor && sourceId && !hasFull && sourceFile);
    this._framePick = {onPick, startFrame, source: sourceId, prevView: this.view, takeFallback};
    if (editor && sourceId) {
      if (hasFull) {
        this.setView('full');
        this.seekTimeline(startFrame);
      } else if (sourceFile) {
        this.view = 'take';
        this.showVideo(this.host.viewUrl(sourceFile), {view: 'take', box: sourceId});
      }
    }
    this.framePickBar.hidden = false;
    setText(this.framePickLabel, sourceIndex >= 0
      ? `Picking frame from Clip ${sourceIndex + 1} — scrub or pause Stage, then click Use current frame.`
      : 'Scrub or pause the Stage video, then click Use current frame.');
  }

  _confirmStageFramePick() {
    const pick = this._framePick;
    this._framePick = null;
    this.framePickBar.hidden = true;
    if (!pick) return;
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    const absFrame = video ? this.timelineFrameOf(video) : null;
    const relFrame = absFrame != null ? Math.max(0, Math.round(absFrame - pick.startFrame)) : Math.max(0, Math.round((video?.currentTime ?? 0) * FPS));
    pick.onPick(relFrame);
    if (pick.takeFallback) this.refresh();
  }

  _cancelStageFramePick() {
    const pick = this._framePick;
    this._framePick = null;
    this.framePickBar.hidden = true;
    if (pick?.takeFallback) this.refresh();
  }

  showConflictBanner({
    onKeepSaved,
    onLoadWorkflow,
    message = 'Saved draft differs from workflow.',
    keepLabel = 'Keep saved draft',
    loadLabel = 'Load from workflow',
  } = {}) {
    this.hideSyncNotice();
    this._conflictCallbacks = {onKeepSaved, onLoadWorkflow};
    setText(this.conflictText, message);
    setText(this.keepSavedBtn, keepLabel);
    setText(this.loadWorkflowBtn, loadLabel);
    this.conflictBanner.hidden = false;
  }

  hideConflictBanner() {
    this._conflictCallbacks = null;
    this.conflictBanner.hidden = true;
  }

  showSyncNotice(message, {onDismiss = null} = {}) {
    const clean = String(message ?? '').trim();
    if (!clean) {
      this.hideSyncNotice();
      return;
    }
    this._syncNoticeOnDismiss = typeof onDismiss === 'function' ? onDismiss : null;
    setText(this.syncNoticeText, clean);
    this.syncNoticeBanner.hidden = false;
  }

  hideSyncNotice() {
    this._syncNoticeOnDismiss = null;
    setText(this.syncNoticeText, '');
    this.syncNoticeBanner.hidden = true;
  }

  showActivity({text = '', onStop = null, actionLabel = '', onAction = null} = {}) {
    this._activityOverride = text ? {text, onStop, actionLabel, onAction} : null;
    setText(this.writerMessage, text);
    this.activityStopBtn.hidden = !(text && typeof onStop === 'function');
    if (text && actionLabel && typeof onAction === 'function') {
      setText(this.activityActionBtn, actionLabel);
      this.activityActionBtn.hidden = false;
    } else {
      this.activityActionBtn.hidden = true;
    }
    this._syncActivityVisibility();
  }

  hideActivity() {
    this._activityOverride = null;
    setText(this.writerMessage, '');
    this.activityStopBtn.hidden = true;
    this.activityActionBtn.hidden = true;
    this._syncActivityVisibility();
  }

  _syncActivityVisibility() {
    const empty = !this.progressEl.textContent && !this.writerMessage.textContent
      && this.stopButton.hidden && this.activityStopBtn.hidden && this.activityActionBtn.hidden;
    this.activity.classList.toggle('h3cx-empty', empty);
  }

  async _handleClipStoryAction(detail) {
    const host = this.host;
    if (!host || !detail) return;
    const {action, boxId, index} = detail;
    const num = (index ?? 0) + 1;
    const onStop = () => host.cancelStoryJob?.();
    try {
      if (action === 'expand' || action === 'rewrite') {
        this.showActivity({text: `${action === 'rewrite' ? 'Rewriting' : 'Expanding'} clip ${num}…`, onStop});
        await host.runStoryExpand?.(boxId, {
          force: action === 'rewrite',
          onProgress: (v) => this.showActivity({text: v?.progress || `Working on clip ${num}…`, onStop}),
        });
        this.showActivity({text: `Clip ${num} updated.`});
      } else if (action === 'revise') {
        const instruction = String(detail.instruction ?? '').trim();
        const updatePremise = Boolean(detail.updatePremise);
        if (!instruction) return;
        this.showActivity({text: `Revising clip ${num} with AI…`, onStop});
        await host.runStoryExpand?.(boxId, {
          force: true,
          instruction,
          updatePremise,
          onProgress: (v) => this.showActivity({text: v?.progress || `Revising clip ${num}…`, onStop}),
        });
        detail.onDone?.();
        this.showActivity({text: updatePremise ? `Clip ${num} and story premise updated.` : `Clip ${num} revised.`});
      } else if (action === 'ripple') {
        const includeProtected = Boolean(detail.includeProtected);
        this.showActivity({
          text: includeProtected ? 'Updating downstream clips (including protected)…' : 'Updating downstream clips…',
          onStop,
        });
        const result = await host.runStoryRipple?.(boxId, {
          includeProtected,
          onProgress: (v) => this.showActivity({text: v?.progress || 'Updating downstream clips…', onStop}),
        });
        const summary = this.storyDrawer.showRippleResult(result, {boxId});
        const notes = Array.isArray(result?.notes) ? result.notes.filter((n) => typeof n === 'string' && n.trim()) : [];
        const skipped = Array.isArray(result?.skipped) ? result.skipped : [];
        const activityText = notes.length ? `${summary} ${notes[0]}` : summary;
        this.showActivity({
          text: activityText,
          ...(skipped.length ? {
            actionLabel: 'Include protected clips',
            onAction: () => this._handleClipStoryAction({action: 'ripple', boxId, index, includeProtected: true}),
          } : {}),
        });
      }
      this.refreshNativeStory({checkpoints: false});
    } catch (err) {
      this.showActivity({text: err.message});
    }
  }

  // Layout & zoom persistence

  loadLayout() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? '{}') ?? {}; } catch { saved = {}; }
    const number = (value, min, max) => Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : null;
    return {
      insp: number(saved.insp, 0, 4000),
      track: number(saved.track, TRACK_MIN, 4000),
      zoom: number(saved.zoom, 1, ZOOM_MAX) ?? 1,
    };
  }

  saveLayout() {
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(this.layout)); } catch { /* ignore */ }
  }

  paneLimits(name) {
    if (name === 'track') return {min: TRACK_MIN, max: Math.max(TRACK_MIN, innerHeight * 0.7)};
    return {min: 300, max: innerWidth * 0.42};
  }

  applyLayout() {
    const style = this.root.style;
    for (const [name, prop] of [['insp', '--h3cx-insp-w'], ['track', '--h3cx-track-h']]) {
      if (this.layout[name] == null) style.removeProperty(prop);
      else style.setProperty(prop, `${this.layout[name]}px`);
    }
    this.zoomText.textContent = `${Math.round(this.layout.zoom * 100)}%`;
    this.zoomOut.disabled = this.layout.zoom <= 1;
    this.zoomFit.disabled = this.layout.zoom === 1;
    this.zoomIn.disabled = this.layout.zoom >= ZOOM_MAX;
    this.applyLaneView();
  }

  applyLaneView() {
    this.host?.editor.setLaneView({zoom: this.layout.zoom});
  }

  splitter(name, axis, label) {
    const node = el('div', `h3cx-split h3cx-split-${axis} h3cx-split-${name}`);
    node.setAttribute('role', 'separator');
    node.setAttribute('aria-orientation', axis === 'v' ? 'vertical' : 'horizontal');
    node.setAttribute('aria-label', label);
    node.title = `${label} — drag, or use the arrow keys · double-click to reset`;
    node.tabIndex = 0;
    const size = () => {
      const rect = (name === 'track' ? this.track : this.inspector).getBoundingClientRect();
      return axis === 'v' ? rect.width : rect.height;
    };
    const set = (value) => {
      const {min, max} = this.paneLimits(name);
      this.layout[name] = Math.round(Math.min(max, Math.max(min, value)));
      this.applyLayout();
    };
    node.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      node.setPointerCapture?.(event.pointerId);
      node.classList.add('h3cx-dragging');
      const start = axis === 'v' ? event.clientX : event.clientY, base = size();
      const move = (e) => set(base - ((axis === 'v' ? e.clientX : e.clientY) - start));
      const stop = () => {
        node.classList.remove('h3cx-dragging');
        node.removeEventListener('pointermove', move);
        node.removeEventListener('pointerup', stop);
        node.removeEventListener('pointercancel', stop);
        this.saveLayout();
      };
      node.addEventListener('pointermove', move);
      node.addEventListener('pointerup', stop);
      node.addEventListener('pointercancel', stop);
    });
    node.addEventListener('dblclick', () => {
      this.layout[name] = null;
      this.applyLayout();
      this.saveLayout();
    });
    node.addEventListener('keydown', (event) => {
      const grow = name === 'insp' ? 'ArrowLeft' : 'ArrowUp';
      const shrink = name === 'insp' ? 'ArrowRight' : 'ArrowDown';
      if (event.key !== grow && event.key !== shrink) return;
      event.preventDefault();
      event.stopPropagation();
      set(size() + (event.key === grow ? 24 : -24));
      this.saveLayout();
    });
    return node;
  }

  setZoom(zoom, anchorX) {
    const lane = this.host?.editor.laneEl;
    const next = Math.min(ZOOM_MAX, Math.max(1, zoom));
    if (next === this.layout.zoom) return;
    let fraction = 0, offset = 0;
    if (lane) {
      const rect = lane.getBoundingClientRect();
      offset = anchorX == null ? rect.width / 2 : anchorX - rect.left;
      fraction = (lane.scrollLeft + offset) / (lane.scrollWidth || 1);
    }
    this.layout.zoom = next;
    this.applyLayout();
    if (lane) lane.scrollLeft = fraction * lane.scrollWidth - offset;
    this.saveLayout();
  }

  zoomBy(factor, anchorX) {
    this.setZoom(this.layout.zoom * factor, anchorX);
  }

  // Project switcher, project actions & lightweight checkpoints

  _isManagedAttached(host = this.host) {
    return Boolean(host?.projectAttached === true || host?.editor?.host?.projectAttached === true);
  }

  _setProjectSwitcherNote(text) {
    const clean = String(text ?? '').trim();
    setText(this.projectSwitcherNote, clean);
    this.projectSwitcherNote.hidden = !clean;
  }

  syncSaveStatus(explicitStatus) {
    const host = this.host;
    const raw = String(explicitStatus ?? host?.saved?.statusText?.() ?? host?.savedBar?.textContent ?? '').trim();
    const autosaveOn = typeof host?.isAutosaveEnabled === 'function'
      ? host.isAutosaveEnabled() !== false
      : !/autosave off/i.test(raw);
    if (this.autosaveInput) this.autosaveInput.checked = autosaveOn;
    let label = 'Saved · Checkpoints ▾';
    let state = 'saved';
    if (host?.saved?.hasConflict || /\b(?:conflict|differs)\b/i.test(raw)) {
      label = 'Conflict · Checkpoints ▾';
      state = 'warn';
    } else if (/\bsaving\b/i.test(raw)) {
      label = 'Saving… · Checkpoints ▾';
      state = 'saving';
    } else if (/\b(?:error|failed|not saved|could not|unable|cannot)\b/i.test(raw)) {
      label = 'Save error · Checkpoints ▾';
      state = 'error';
    } else if (/\bsynced\b/i.test(raw)) {
      label = 'Synced · Checkpoints ▾';
      state = 'saved';
    } else if (!autosaveOn || /autosave off/i.test(raw)) {
      label = 'Autosave off · Checkpoints ▾';
      state = 'off';
    }
    setText(this.savedPopoverBtn, label);
    this.savedPopoverBtn.dataset.saveState = state;
    this.savedPopoverBtn.title = raw
      ? `${raw} — Save or restore lightweight JSON checkpoints`
      : 'Save or restore lightweight JSON checkpoints';
  }

  toggleSavedPopover(force) {
    const next = force !== undefined ? !!force : this.savedPopover.hidden;
    if (next) this.closeProjectPopover();
    this.savedPopover.hidden = !next;
    this.savedPopoverBtn.setAttribute('aria-expanded', String(next));
    if (next) {
      this.syncSaveStatus();
      this.refreshCheckpoints();
    }
  }

  closeSavedPopover() {
    if (!this.savedPopover || this.savedPopover.hidden) return;
    this.savedPopover.hidden = true;
    this.savedPopoverBtn.setAttribute('aria-expanded', 'false');
  }

  toggleProjectPopover(force) {
    const next = force !== undefined ? !!force : this.projectPopover.hidden;
    if (next) this.closeSavedPopover();
    this.projectPopover.hidden = !next;
    this.nameEl.setAttribute('aria-expanded', String(next));
    if (next) {
      this._toggleNewStoryForm(false);
      this.refreshProjectList();
    }
  }

  closeProjectPopover() {
    if (!this.projectPopover || this.projectPopover.hidden) return;
    this.projectPopover.hidden = true;
    this.nameEl.setAttribute('aria-expanded', 'false');
    this._toggleNewStoryForm(false);
  }

  _toggleNewStoryForm(show) {
    const open = !!show && !this._isManagedAttached();
    this.newStoryForm.hidden = !open;
    if (open) {
      this.newStoryInput.value = '';
      this.newStoryInput.focus();
    }
  }

  async _submitNewStory() {
    const host = this.host;
    if (!host || this._isManagedAttached(host)) return;
    const creator = typeof host.createNewProject === 'function'
      ? (title) => host.createNewProject(title)
      : typeof host.editor?.host?.createNewProject === 'function'
        ? (title) => host.editor.host.createNewProject(title)
        : null;
    if (!creator) {
      this._setProjectSwitcherNote('Creating stories is unavailable on this host.');
      return;
    }
    const title = this.newStoryInput.value.trim();
    this.newStoryCreateBtn.disabled = true;
    this.newStoryCancelBtn.disabled = true;
    this.newStoryInput.disabled = true;
    try {
      this._setProjectSwitcherNote('');
      await creator(title);
      this.newStoryInput.value = '';
      this.closeProjectPopover();
    } catch (err) {
      this._setProjectSwitcherNote(err?.message || 'Could not create story.');
    } finally {
      this.newStoryCreateBtn.disabled = false;
      this.newStoryCancelBtn.disabled = false;
      this.newStoryInput.disabled = false;
    }
  }

  async _importLegacyInSwitcher() {
    const host = this.host;
    if (!host?.projectStore?.migrateLegacy || this._isManagedAttached(host)) return;
    this.importLegacyBtn.disabled = true;
    try {
      const res = await host.projectStore.migrateLegacy();
      const count = res?.imported?.length ?? 0;
      const msg = count
        ? `Imported ${count} legacy ${count === 1 ? 'story' : 'stories'}.`
        : 'No new legacy stories found.';
      this._setProjectSwitcherNote(msg);
      setText(this.projectActionNote, msg);
      await this.refreshProjectList({preserveNote: true});
    } catch (err) {
      this._setProjectSwitcherNote(err?.message || 'Could not import legacy stories.');
    } finally {
      this.importLegacyBtn.disabled = false;
    }
  }

  async refreshProjectList({preserveNote = false} = {}) {
    const host = this.host;
    if (!host) return;
    const attached = this._isManagedAttached(host);
    this.projectPopoverHead.hidden = attached;
    this.newStoryForm.hidden = true;
    this.projectListEl.replaceChildren();
    if (attached) {
      this._setProjectSwitcherNote('Managed API project attached. Detach from the Timeline node to switch or create local stories.');
      return;
    }
    if (!preserveNote) this._setProjectSwitcherNote('');
    if (typeof host.projectStore?.listProjects !== 'function') {
      this.projectListEl.append(el('p', 'h3cx-note', 'Saved stories list is unavailable.'));
      return;
    }
    const reqId = (this._projectListReq = (this._projectListReq ?? 0) + 1);
    this.projectListEl.append(el('p', 'h3cx-note', 'Loading stories…'));
    try {
      const res = await host.projectStore.listProjects();
      if (host !== this.host || reqId !== this._projectListReq) return;
      const items = Array.isArray(res) ? res : (res?.projects ?? []);
      this._renderProjectList(items);
    } catch (err) {
      if (host !== this.host || reqId !== this._projectListReq) return;
      this.projectListEl.replaceChildren();
      this._setProjectSwitcherNote(err?.message || 'Could not load saved stories.');
    }
  }

  _renderProjectList(items) {
    const host = this.host;
    this.projectListEl.replaceChildren();
    if (!items.length) {
      this.projectListEl.append(el('p', 'h3cx-note h3m-project-empty', 'No saved stories yet. Start one with New story.'));
      return;
    }
    const activeId = String(host?.projectStore?.projectId ?? host?.ensureProjectId?.() ?? '');
    for (const item of items) {
      const pid = String(item.id ?? item.project_id ?? '').trim();
      if (!pid) continue;
      const isActive = Boolean(activeId && pid === activeId);
      const displayTitle = String(item.title || item.sequence || 'Untitled story').trim();
      const row = el('div', `h3m-project-row${isActive ? ' is-active' : ''}`);
      row.dataset.projectId = pid;

      const selectBtn = el('button', 'h3m-project-item');
      selectBtn.type = 'button';
      selectBtn.setAttribute('role', 'menuitem');
      if (isActive) selectBtn.setAttribute('aria-current', 'true');

      const head = el('span', 'h3m-project-item-head');
      head.append(el('span', 'h3m-project-item-title', displayTitle));
      if (isActive) head.append(el('span', 'h3m-project-active-badge', 'Active'));

      const meta = el('span', 'h3m-project-item-meta');
      if (item.sequence) meta.append(el('span', 'h3m-project-meta-seq', item.sequence));
      const clipCount = Number.isFinite(item.boxes) ? item.boxes : (Number.isFinite(item.clips) ? item.clips : null);
      if (clipCount != null) {
        meta.append(el('span', 'h3m-project-meta-clips h3m-tabular', `${clipCount} ${clipCount === 1 ? 'clip' : 'clips'}`));
      }
      const when = formatProjectTime(item.updated);
      if (when) meta.append(el('span', 'h3m-project-meta-time', when));

      selectBtn.append(head);
      if (meta.childNodes.length) selectBtn.append(meta);
      let actionSlot = null;
      const setRowActionsDisabled = (disabled) => {
        if (!actionSlot) return;
        for (const btn of actionSlot.querySelectorAll('button')) btn.disabled = disabled;
      };
      selectBtn.addEventListener('click', async (event) => {
        event.preventDefault();
        if (isActive) {
          this.closeProjectPopover();
          return;
        }
        const switcher = typeof host?.switchProject === 'function'
          ? (id) => host.switchProject(id)
          : typeof host?.editor?.host?.switchProject === 'function'
            ? (id) => host.editor.host.switchProject(id)
            : null;
        if (!switcher) {
          this._setProjectSwitcherNote('Switching stories is unavailable on this host.');
          return;
        }
        selectBtn.disabled = true;
        setRowActionsDisabled(true);
        try {
          this._setProjectSwitcherNote('');
          await switcher(pid);
          this.closeProjectPopover();
        } catch (err) {
          selectBtn.disabled = false;
          setRowActionsDisabled(false);
          this._setProjectSwitcherNote(err?.message || 'Could not switch story.');
        }
      });
      row.append(selectBtn);

      if (!isActive && typeof host?.projectStore?.deleteProject === 'function') {
        actionSlot = el('span', 'h3m-project-row-actions');
        const renderDeleteTrigger = () => {
          selectBtn.disabled = false;
          const delBtn = button('', `Delete ${displayTitle}`, () => renderDeleteConfirm(), 'h3m-project-delete');
          decorateIcon(delBtn, 'trash', `Delete ${displayTitle}`);
          actionSlot.replaceChildren(delBtn);
        };
        const renderDeleteConfirm = () => {
          selectBtn.disabled = true;
          const confirmBtn = button('Delete', `Confirm deleting ${displayTitle}`, async () => {
            confirmBtn.disabled = true;
            cancelBtn.disabled = true;
            try {
              await host.projectStore.deleteProject(pid);
              this._setProjectSwitcherNote(`Deleted “${displayTitle}”.`);
              await this.refreshProjectList({preserveNote: true});
            } catch (err) {
              this._setProjectSwitcherNote(err?.message || 'Could not delete story.');
              renderDeleteTrigger();
            }
          }, 'h3m-project-delete-confirm');
          const cancelBtn = button('Cancel', 'Keep this story', () => renderDeleteTrigger(), 'h3m-project-delete-cancel');
          actionSlot.replaceChildren(confirmBtn, cancelBtn);
          confirmBtn.focus();
        };
        renderDeleteTrigger();
        row.append(actionSlot);
      }

      this.projectListEl.append(row);
    }
  }

  _loadStorySettings(host) {
    if (!host?.storyClient?.loadSettings) return;
    const reqId = (this._settingsReq = (this._settingsReq ?? 0) + 1);
    const expectedPid = host.projectStore?.projectId ?? null;
    host.storyClient?.loadSettings?.({
      project_id: expectedPid || undefined,
      timeline_id: host.node?.id != null ? String(host.node.id) : undefined,
    }).then((res) => {
      if (host !== this.host || reqId !== this._settingsReq || (host.projectStore?.projectId ?? null) !== expectedPid) return;
      this.storyDrawer.applySettings(res);
    }).catch(() => {});
  }

  onProjectSwitched() {
    const host = this.host;
    if (!host || this.root.hidden) return;
    this.remembered = null;
    this.historySignature = null;
    this.view = this.chosen = this.candidate = this.bridgeBox = this.resumeAt = null;
    this.moving = false;
    this.pinMenu.hidden = true;
    this.pinNote.textContent = '';
    this.pinNoteBox = null;
    setText(this.projectActionNote, '');
    this.hideConflictBanner();
    this.hideSyncNotice();
    this._cancelStageFramePick();
    this.setScreen();
    const editor = host.editor;
    this._appliedVisualStyle = readBibleStyle(editor?.state?.bible);
    this.visualStyleCombo?.setValue(this._appliedVisualStyle);
    this.syncSaveStatus();
    this.inspectorTarget = {kind: 'clip', box: editor?.box()?.id ?? null};
    editor?.attachBridgeTo?.('continuity');
    this.storyDrawer.resetBackendSelection?.();
    this._loadStorySettings(host);
    this.refreshNativeStory({checkpoints: false});
    if (this.activeDrawer === 'media') this.refreshMediaDrawer();
    this.refreshCheckpoints();
    this.refresh();
  }

  onExternalProjectSynced(note = 'Synced external update', checkpoints = null) {
    const host = this.host;
    if (!host || this.root.hidden) return;
    this.hideConflictBanner();
    const editor = host.editor;
    this._appliedVisualStyle = readBibleStyle(editor?.state?.bible);
    this.visualStyleCombo?.setValue(this._appliedVisualStyle);
    const activeBoxId = editor?.box?.()?.id ?? null;
    if (this.inspectorTarget?.kind === 'clip') {
      this.inspectorTarget = {kind: 'clip', box: activeBoxId};
    } else if (this.inspectorTarget?.kind === 'join' && !editor?.state?.boxes?.some((b) => b.id === this.inspectorTarget.box)) {
      this.inspectorTarget = {kind: 'clip', box: activeBoxId};
    }
    if (note) setText(this.projectActionNote, note);
    this.syncSaveStatus(note || undefined);
    this.refreshNativeStory({checkpoints: false});
    if (this.activeDrawer === 'media') this.refreshMediaDrawer();
    if (this.activeDrawer === 'audio') this.refreshAudioDrawer();
    if (this.activeDrawer === 'text') this.refreshTextDrawer();
    this.refreshCheckpoints(checkpoints);
    this.refresh();
  }

  async _saveCheckpointPrompt() {
    const host = this.host;
    if (!host?.projectStore) return;
    const name = globalThis.prompt?.('Checkpoint name:', host.title?.() || 'Checkpoint');
    if (!name || !name.trim()) return;
    try {
      await host.saved.flush();
      await host.projectStore.saveCheckpoint(name.trim(), host.projectPayload?.() ?? {});
      setText(this.projectActionNote, `Checkpoint “${name.trim()}” saved.`);
      await this.refreshCheckpoints();
    } catch (err) {
      setText(this.projectActionNote, err.message);
    }
  }

  async refreshProjectActions() {
    const host = this.host;
    if (!host?.projectStore) return;
    this.projectFiles.replaceChildren();
    const dupBtn = button('Duplicate project', 'Create an independent copy with its own sequence folder', async () => {
      try {
        if (this._isManagedAttached(host)) throw new Error('Duplicating local projects is unavailable while attached to a Managed API project.');
        const busy = host.newProjectBusy?.();
        if (busy) throw new Error(busy);
        await host.saved?.flush?.({throwOnConflict: true});
        const res = await host.projectStore.duplicate();
        const nextProject = res?.project ?? (res?.project_id ? {id: res.project_id, ...res} : null);
        const nextId = nextProject?.id ?? nextProject?.project_id;
        if (nextId && typeof host.switchProject === 'function') {
          await host.switchProject(nextId);
        } else if (nextProject) {
          host.applyLoadedProject?.(nextProject);
        }
        if (nextProject) {
          const msg = `Duplicated into “${nextProject.title || nextProject.sequence || nextId}”${nextProject.sequence ? ` (${nextProject.sequence})` : ''}.`;
          setText(this.projectActionNote, msg);
          setText(this.projectFileNote, msg);
          await this.refreshCheckpoints();
        }
      } catch (err) {
        setText(this.projectActionNote, err.message);
        setText(this.projectFileNote, err.message);
      }
    });
    const exportBtn = button('Export JSON', 'Download a lightweight JSON archive (metadata, story settings, timeline, Cast)', async () => {
      try {
        await host.saved?.flush?.();
        const archive = await host.projectStore.exportJson();
        const blob = new Blob([JSON.stringify(archive, null, 2)], {type: 'application/json'});
        const url = URL.createObjectURL(blob);
        const dl = Object.assign(document.createElement('a'), {href: url, download: `${host.sequenceName?.() || 'project'}.h3c-project.json`});
        document.body.append(dl); dl.click(); dl.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        setText(this.projectActionNote, 'Exported lightweight project JSON.');
        setText(this.projectFileNote, 'Exported lightweight project JSON.');
      } catch (err) {
        setText(this.projectActionNote, err.message);
        setText(this.projectFileNote, err.message);
      }
    });
    const importBtn = button('Import JSON', 'Import a project JSON archive as a new project', () => {
      const picker = Object.assign(document.createElement('input'), {type: 'file', accept: '.json,application/json'});
      picker.onchange = async () => {
        const file = picker.files?.[0];
        if (!file) return;
        try {
          if (this._isManagedAttached(host)) throw new Error('Importing local projects is unavailable while attached to a Managed API project.');
          const busy = host.newProjectBusy?.();
          if (busy) throw new Error(busy);
          const parsed = JSON.parse(await file.text());
          const res = await host.projectStore.importJson(parsed);
          const nextProject = res?.project ?? (res?.project_id ? {id: res.project_id, ...res} : null);
          const nextId = nextProject?.id ?? nextProject?.project_id;
          if (nextId && typeof host.switchProject === 'function') {
            await host.switchProject(nextId);
          } else if (nextProject) {
            host.applyLoadedProject?.(nextProject);
          }
          if (nextProject) {
            const msg = `Imported “${nextProject.title || nextProject.sequence || nextId}”.`;
            setText(this.projectActionNote, msg);
            setText(this.projectFileNote, msg);
            await this.refreshCheckpoints();
          }
        } catch (err) {
          setText(this.projectActionNote, err.message);
          setText(this.projectFileNote, err.message);
        }
      };
      picker.click();
    });
    const migrateBtn = button('Import legacy stories', 'Read-only import of legacy h3c_state entries', async () => {
      try {
        const res = await host.projectStore.migrateLegacy();
        const count = res?.imported?.length ?? 0;
        const msg = count
          ? `Imported ${count} legacy ${count === 1 ? 'story' : 'stories'}.`
          : 'No new legacy stories found.';
        setText(this.projectActionNote, msg);
        setText(this.projectFileNote, msg);
        if (!this.projectPopover.hidden) await this.refreshProjectList({preserveNote: true});
      } catch (err) {
        setText(this.projectActionNote, err.message);
        setText(this.projectFileNote, err.message);
      }
    });
    this.projectFiles.append(dupBtn, exportBtn, importBtn, migrateBtn);
    await this.refreshCheckpoints();
  }

  async refreshCheckpoints(preloaded = null) {
    const host = this.host;
    const reqId = (this._checkpointsReq = (this._checkpointsReq ?? 0) + 1);
    const expectedPid = host?.projectStore?.projectId ?? null;
    if (!expectedPid) {
      this.checkpointList.replaceChildren();
      return;
    }
    try {
      const list = Array.isArray(preloaded)
        ? preloaded
        : ((await host.projectStore.loadProject(expectedPid, {bind: false}))?.checkpoints ?? []);
      if (host !== this.host || reqId !== this._checkpointsReq || (host.projectStore?.projectId ?? null) !== expectedPid) return;
      this.checkpointList.replaceChildren();
      if (!list.length) {
        this.checkpointList.append(el('p', 'h3cx-note', 'No checkpoints saved yet.'));
        return;
      }
      for (const cp of list) {
        const row = el('div', 'h3ct-row');
        row.append(el('span', null, `${cp.name} (${cp.boxes} clips)`));
        row.append(button('Restore', 'Restore this checkpoint (auto-saves a safety checkpoint first)', async () => {
          if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return;
          try {
            const res = await host.projectStore.restoreCheckpoint(cp.id);
            if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return;
            if (res?.project) host.applyLoadedProject?.(res.project);
            setText(this.projectActionNote, `Restored “${cp.name}” (safety checkpoint saved).`);
            await this.refreshCheckpoints();
          } catch (err) { setText(this.projectActionNote, err.message); }
        }));
        row.append(button('Delete', 'Delete this checkpoint', async () => {
          if (host !== this.host || (host.projectStore?.projectId ?? null) !== expectedPid) return;
          try {
            await host.projectStore.deleteCheckpoint(cp.id);
            await this.refreshCheckpoints();
          } catch (err) { setText(this.projectActionNote, err.message); }
        }));
        this.checkpointList.append(row);
      }
    } catch {
      if (host !== this.host || reqId !== this._checkpointsReq || (host.projectStore?.projectId ?? null) !== expectedPid) return;
      this.checkpointList.replaceChildren();
    }
  }

  openNewProject() {
    if (!this.host || this.newProjectDialog?.open) return;
    const host = this.host;
    const dialog = this.newProjectDialog = el('dialog', 'h3cx-new-project');
    dialog.setAttribute('aria-labelledby', 'h3cx-new-project-title');
    dialog.append(
      Object.assign(el('h2', 'h3cx-title', 'New project'), {id: 'h3cx-new-project-title'}),
      el('p', null, 'Start a new project in this workflow. Timeline clips, Cast, and selected references are cleared; uploaded pictures and connected sources stay available. Generated files are kept.'),
      el('p', null, 'Unapplied form drafts for the old Timeline are cleared.'),
    );
    const message = el('p', 'h3cx-note');
    message.setAttribute('aria-live', 'polite');
    const cancel = button('Cancel', 'Keep this project open', () => dialog.close());
    const create = button('Create project', 'Reset this Timeline inside the current workflow', async () => {
      create.disabled = true;
      try {
        await host.newProject();
        dialog.close();
      } catch (error) {
        dialog.close();
        dialog.remove();
        this.newProjectDialog = null;
        this.showProjectError(error);
      }
    }, 'h3ct-primary');
    const reason = host.newProjectBusy?.();
    message.textContent = reason ?? '';
    create.disabled = !!reason;
    dialog.append(message, cancel, create);
    dialog.addEventListener('close', () => { dialog.remove(); this.newProjectDialog = null; });
    this.root.append(dialog);
    dialog.showModal();
    cancel.focus();
  }

  showProjectError(error) {
    const dialog = this.projectErrorDialog = el('dialog', 'h3cx-new-project');
    dialog.setAttribute('aria-labelledby', 'h3cx-project-error-title');
    const message = el('p', null, error?.message ?? String(error));
    message.setAttribute('role', 'alert');
    dialog.append(Object.assign(el('h2', 'h3cx-title', 'New project failed'), {id: 'h3cx-project-error-title'}), message);
    dialog.append(button('Back to graph', 'Dismiss the error and return to ComfyUI’s workflow tabs', () => { this.close(); dialog.close(); }));
    dialog.addEventListener('close', () => {
      dialog.remove();
      this.projectErrorDialog = null;
      (this.root.hidden ? document.querySelector('canvas') : this.root)?.focus();
    });
    document.body.append(dialog);
    dialog.showModal();
    dialog.querySelector('button')?.focus();
  }

  // Open / close / snapshot

  open(host, page, {link = true} = {}) {
    this.openRevision = (this.openRevision ?? 0) + 1;
    if (this.host && this.host !== host) this.close();
    const opening = this.root.hidden;
    const remembered = this.remembered?.host === host ? this.remembered.snapshot : null;
    if (this.root.hidden) {
      this.scrollBefore = [document.documentElement, document.body].map((node) => ({node, overflow: node.style.overflow}));
      for (const {node} of this.scrollBefore) node.style.overflow = 'hidden';
      this.before = document.activeElement;
      if (!this.root.isConnected) document.body.append(this.root);
      this.root.hidden = false;
      this.cover?.(true);
    }
    if (this.host !== host) {
      this.giveBack();
      this.host = host;
      this.historySignature = null;
      this.activeDrawer = null;
      this.drawerExpanded = false;
      this.mobilePage = 'viewer';
      this.inspectorTarget = {kind: 'clip', box: host.editor.box()?.id ?? null};
      this.view = this.chosen = this.candidate = this.bridgeBox = this.resumeAt = null;
      this.moving = false;
      this.pinMenu.hidden = true;
      this.closeProjectPopover();
      this.closeSavedPopover();
      this.pinNote.textContent = '';
      this.pinNoteBox = null;
      this.hideConflictBanner();
      this.hideSyncNotice();
      this.hideActivity();
      this._cancelStageFramePick();
      this.borrow();
      this.openDrawer(null);
      if (remembered) this.restoreSnapshot(remembered, {link: false});
    }
    if (page != null) this.setPage(page, {link});
    if (opening && !remembered) this.setInspectorVisible(innerWidth >= 900);
    this.host.editor.cast?.refresh({link: page == null && remembered ? false : link});
    this.refresh();
    this.root.focus();
  }

  snapshot() {
    const editor = this.host?.editor;
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    return {
      activeDrawer: this.activeDrawer,
      drawerExpanded: this.drawerExpanded,
      inspectorTarget: {...this.inspectorTarget},
      inspectorVisible: this.inspectorVisible,
      mobilePage: this.mobilePage,
      tab: editor?.activeTab ?? 'write',
      selectedBoxId: editor?.box()?.id ?? null,
      selectedIndex: editor?.selected ?? 0,
      view: this.view,
      chosen: this.chosen ? {...this.chosen, video: {...this.chosen.video}} : null,
      candidate: this.candidate ? {...this.candidate, file: {...this.candidate.file}} : null,
      bridgeBox: this.bridgeBox,
      resumeAt: video ? video.currentTime : this.resumeAt?.time ?? null,
    };
  }

  restoreSnapshot(snapshot, {link = false} = {}) {
    if (!this.host || !snapshot) return;
    const editor = this.host.editor, boxes = editor.state.boxes;
    const byId = boxes.findIndex((box) => box.id === snapshot.selectedBoxId);
    const index = byId >= 0 ? byId : Math.max(0, Math.min(boxes.length - 1, Number.isInteger(snapshot.selectedIndex) ? snapshot.selectedIndex : 0));
    editor.select(index);
    editor.setTab(snapshot.tab ?? 'write');
    const box = editor.box(), fallback = {kind: 'clip', box: box?.id ?? null};
    const target = snapshot.inspectorTarget;
    if (target?.kind === 'audio' && editor.audioLanes.clips.some((clip) => clip.slot === target.slot)) {
      editor.audioLanes.selectAudio(target.slot);
      this.inspectorTarget = {...target};
    } else if (target?.kind === 'overlap' && boxes.some((b) => b.id === target.from) && boxes.some((b) => b.id === target.to)) {
      editor.trackEditor.overlap.show(target.from, target.to);
      this.inspectorTarget = {...target};
    } else if (target?.kind === 'text' && (editor.state.timed_text || editor.state.text_lanes?.some((l) => l.track === target.track))) {
      editor.audioLanes.selectedTextTrack = target.track;
      editor.audioLanes.renderText();
      editor.audioLanes.selectText();
      this.inspectorTarget = {kind: 'text'};
    } else if (target?.kind === 'join' && box) {
      this.inspectorTarget = {kind: 'join', box: box.id, index};
    } else {
      this.inspectorTarget = fallback;
    }
    this.openDrawer(snapshot.activeDrawer ?? null, {expand: !!snapshot.drawerExpanded});
    this.setInspectorVisible(snapshot.inspectorVisible ?? innerWidth >= 900);
    this.setMobilePage(snapshot.mobilePage ?? 'viewer');
    const bridge = snapshot.bridgeBox;
    this.bridgeBox = box?.id === bridge && editor.state.bridges?.some((item) => item.before === bridge)
      && (editor.status == null || editor.bridgeStatusOf(bridge)?.video) ? bridge : null;
    const chosen = snapshot.chosen;
    this.chosen = chosen?.box === box?.id && this.chosenAvailable(chosen) ? chosen : null;
    const candidate = snapshot.candidate;
    this.candidate = candidate?.box === box?.id && this.candidateAvailable(candidate) ? candidate : null;
    this.view = ['full', 'take', 'chosen', 'bridge', 'candidate'].includes(snapshot.view) ? snapshot.view : null;
    if ((this.view === 'chosen' && !this.chosen) || (this.view === 'bridge' && !this.bridgeBox)
      || (this.view === 'candidate' && !this.candidate)) this.view = 'take';
    const mediaValid = this.view === snapshot.view && (this.view === 'full' ? !editor.fullLink.hidden : this.view === 'chosen' ? !!this.chosen
      : this.view === 'bridge' ? !!this.bridgeBox : this.view === 'candidate' ? !!this.candidate
      : box?.id === snapshot.selectedBoxId && !!editor.statusOf(box)?.video);
    this.resumeAt = mediaValid && Number.isFinite(snapshot.resumeAt) && snapshot.resumeAt >= 0
      ? {time: snapshot.resumeAt, playing: false} : null;
    editor.cast?.refresh({link});
    this.refresh();
  }

  buildHistory() {
    const dialog = this.historyDialog = el('dialog', 'h3cx-history');
    dialog.setAttribute('aria-label', 'Timeline history');
    const head = el('div', 'h3cx-history-head');
    head.append(el('h2', 'h3cx-title', 'History'), button('Close', 'Close history', () => dialog.close()));
    this.historyList = el('ol', 'h3cx-history-list');
    dialog.append(head, el('p', 'h3cx-note',
      'Choose a state to restore it. Editing after a jump replaces the later steps. The latest 100 edits are kept for this session.'),
      this.historyList);
    dialog.addEventListener('keydown', (event) => {
      event.stopPropagation();
      const action = historyShortcut(event);
      if (action) { event.preventDefault(); this.host?.[action](); }
    });
    this.root.append(dialog);
  }

  openHistory() {
    if (!this.host) return;
    document.activeElement?.blur?.();
    this.host.history.endGroup();
    this.historyDialog.showModal();
    this.refreshHistory();
    this.historyList.querySelector('[aria-current="step"]')?.focus();
  }

  refreshHistory() {
    const history = this.host?.history;
    this.undoButton.disabled = !history?.canUndo;
    this.redoButton.disabled = !history?.canRedo;
    if (!this.historyDialog.open) return;
    const signature = JSON.stringify([history.index, history.entries.map(({label, time}) => [label, time])]);
    if (signature === this.historySignature) return;
    this.historySignature = signature;
    const focused = this.historyList.contains(document.activeElement);
    this.historyList.replaceChildren(...history.entries.map((entry, index) => {
      const item = el('li', index > history.index ? 'h3cx-future' : '');
      const current = index === history.index;
      const control = button(`${index}. ${entry.label}${current ? ' · Current' : ''}`,
        new Date(entry.time).toLocaleTimeString(), () => {
          this.host.jumpHistory(index);
          this.historyList.querySelector('[aria-current="step"]')?.focus();
        });
      if (current) control.setAttribute('aria-current', 'step');
      item.append(control);
      return item;
    }));
    if (focused) this.historyList.querySelector('[aria-current="step"]')?.focus();
  }

  close() {
    if (this.root.hidden) return;
    this._stopShuttle();
    this.historyDialog.close();
    this.projectDialog.close();
    this.closeProjectPopover();
    this.closeSavedPopover();
    this.host?.editor?.trackEditor?.closeTrackMenu?.();
    this.host?.history.endGroup();
    this.trimmingPointer = null;
    this.focusedField = null;
    this.remembered = {host: this.host, snapshot: this.snapshot()};
    this.giveBack();
    this.root.hidden = true;
    this.cover?.(false);
    for (const {node, overflow} of this.scrollBefore ?? []) node.style.overflow = overflow;
    this.scrollBefore = null;
    this.moving = false;
    const before = this.before;
    this.before = null;
    if (before?.isConnected && before !== document.body) before.focus();
  }

  setInspectorVisible(visible) {
    this.inspectorVisible = !!visible;
    this.root.classList.toggle('h3cx-inspector-open', this.inspectorVisible);
    this.inspectorToggle.setAttribute('aria-expanded', String(this.inspectorVisible));
    if (visible && this.narrowMedia.matches && !this.mobileMedia.matches && this.activeDrawer) this.openDrawer(null);
    if (this.mobileMedia.matches && visible) this.setMobilePage('clip');
    else if (this.mobilePage === 'clip' && !visible) this.setMobilePage('viewer');
  }

  setMobilePage(page) {
    if (!['viewer', 'clip', 'media', 'timeline', 'more'].includes(page)) return;
    if (page !== this.mobilePage) this.focusedField = null;
    this.mobilePage = page;
    this.renderMobile();
  }

  layoutChanged() {
    const field = this.focusedField ?? document.activeElement;
    const enteringMobile = this.mobileMedia.matches && !this.mobileLayout;
    this.mobileLayout = this.mobileMedia.matches;
    if (enteringMobile) {
      const editing = field?.matches?.('input, textarea, select');
      this.mobilePage = editing && this.inspector.contains(field) ? 'clip'
        : editing && this.drawer.contains(field) ? 'media' : 'viewer';
    }
    this.renderMobile();
    if (this.mobileMedia.matches && field?.isConnected && field.getClientRects?.().length && this.root.contains(field)
      && field.matches?.('input, textarea, select')) {
      field.focus({preventScroll: true});
      this.resizeViewport();
    }
    this.trackResized();
  }

  renderMobile() {
    if (!this.mobileNav) return;
    const mobile = this.mobileMedia.matches;
    this.root.dataset.mobilePage = this.mobilePage;
    this.mobileMore.hidden = !mobile || this.mobilePage !== 'more';
    if (this.drawerExpandBtn) this.drawerExpandBtn.hidden = mobile;
    this._syncActivityVisibility();
    const actionParent = mobile ? this.mobileMore : this.bar;
    if (this.projectActions.parentNode !== actionParent) actionParent.append(this.projectActions);
    const activeNav = this.mobilePage === 'media' && this.activeDrawer && this.activeDrawer !== 'media'
      ? 'more'
      : this.mobilePage;
    for (const [page, control] of Object.entries(this.mobileButtons)) {
      control.setAttribute('aria-pressed', String(page === activeNav));
    }
    this.root.style.setProperty('--h3cx-track-width', `${Math.max(480, (this.host?.editor.state.boxes.length ?? 0) * 96)}px`);
    const editor = this.host?.editor;
    if (editor) {
      editor.touchPan = mobile;
      editor.renderHint();
    }
    this.resizeViewport();
  }

  resizeViewport() {
    const viewport = window.visualViewport;
    if (!viewport || !this.mobileMedia.matches) return;
    this.root.style.setProperty('--h3cx-viewport-height', `${viewport.height}px`);
    this.root.style.setProperty('--h3cx-viewport-top', `${viewport.offsetTop}px`);
    const field = document.activeElement;
    if (this.root.contains(field) && field.matches?.('input, textarea, select')) field.scrollIntoView?.({block: 'nearest'});
  }

  inspect(target) {
    if (!target) return;
    this.setInspectorContext(target.kind, target);
    this.refresh();
  }

  setPage(page, {link = true, expand} = {}) {
    if (page === 'project') { this.openProjectSettings(); return; }
    if (page === 'story' || page === 'cast' || page === 'audio' || page === 'text' || page === 'stills') {
      const keepExpanded = expand !== undefined ? !!expand : (this.activeDrawer === page && this.drawerExpanded);
      this.openDrawer(page, {expand: keepExpanded});
      return;
    }
    if (page === 'assets' || page === 'pictures' || page === 'refmods' || page === 'references' || page === 'media') {
      const keepExpanded = expand !== undefined ? !!expand : (this.activeDrawer === 'media' && this.drawerExpanded);
      this.openDrawer('media', {expand: keepExpanded});
      return;
    }
    this.setInspectorContext('clip', {box: this.host?.editor.box()?.id ?? null});
    this.host?.editor.cast?.refresh({link});
  }

  renderNavigation() {
    this.player.hidden = false;
    this.inspector.hidden = false;
    const target = this.inspectorTarget.kind;
    this.pages.box.hidden = target !== 'clip';
    this.pages.join.hidden = target !== 'join';
    this.pages.audio.hidden = target !== 'audio';
    this.pages.text.hidden = target !== 'text';
    this.pages.overlap.hidden = target !== 'overlap';
    const editor = this.host?.editor;
    this.clipPromptButton.hidden = target === 'clip' || !editor?.box();
    this.emptyInspector.hidden = target !== 'clip' || !!editor?.box();
    const hasAudioClips = (editor?.audioLanes?.clips?.length ?? 0) > 0;
    if (this.audioEmptyNote) this.audioEmptyNote.hidden = target !== 'audio' || hasAudioClips;
    this.inspectorTitle.hidden = target === 'clip' && !!editor?.box();
    setText(this.inspectorTitle, target === 'join' ? `Join before clip ${(editor?.selected ?? 0) + 1}`
      : target === 'audio' ? (hasAudioClips ? `Audio @${this.inspectorTarget.slot}` : 'Audio & dialogue')
      : target === 'overlap' ? 'Overlap'
      : target === 'text' ? 'Timed text'
      : editor?.box() ? `Clip ${editor.selected + 1}` : 'No clip selected');
    this.renderMobile();
  }

  insertReference(text) {
    const editor = this.host?.editor;
    this.setInspectorContext('clip', {box: editor?.box()?.id ?? null});
    if (editor?.focusClipPrompt()) editor.insert(text);
  }

  setView(view) {
    this.view = view;
    if (this.mobileMedia.matches) this.setMobilePage('viewer');
    this.refresh();
  }

  refresh() {
    if (this.root.hidden || !this.host) return;
    const host = this.host;
    this.refreshHistory();
    if (this.inspectorTarget.kind === 'clip') {
      this.inspectorTarget = {kind: 'clip', box: host.editor.box()?.id ?? null};
    }
    const watch = host.watch();
    this.showStory(host);
    this.syncSaveStatus();
    if (this.activeDrawer === 'media') this.refreshMediaDrawer();
    if (this.activeDrawer === 'audio') this.refreshAudioDrawer();
    if (this.activeDrawer === 'text') this.refreshTextDrawer();
    const title = host.title();
    setText(this.nameLabelEl, title);
    const seq = host.sequenceName?.() ?? '';
    this.nameEl.title = seq && seq !== title ? `${title} (${seq}) — Switch story or project` : `${title} — Switch story or project`;
    this.nameEl.setAttribute('aria-label', `${title} — Switch story or project`);
    this.nameEl.classList.toggle('is-managed', this._isManagedAttached(host));
    setText(this.progressEl, host.progress?.() ?? progressText(watch, host.runningBox(), (id) => host.titleOf(id)));
    this.stopButton.hidden = host.editor.host.projectAttached === true || !(watch.running && !watch.turn);
    this._syncActivityVisibility();
    this.renderNavigation();
    const full = host.editor.fullLink.hidden ? null : host.editor.fullLink.getAttribute('href');
    const partial = full ? host.editor.partialVideo : null;
    const soFar = full ? host.editor.previewVideo : null;
    this.downloadVideo.disabled = !full;
    this.downloadVideo.title = partial ? `Download the partial video: ${partialTitle(partial)}`
      : soFar ? `Download the ${previewBadge(soFar).toLowerCase()}`
      : full ? 'Download the existing assembled full video' : 'No assembled full video is available yet.';
    this.downloadVideo.dataset.file = full ? host.editor.fullDownloadLink.download : '';
    this.refreshPlayer(watch);
  }

  refreshMediaDrawer() {
    const host = this.host;
    if (!host) return;
    this.mediaDrawer.render(host.editor.state, {
      editor: host.editor,
      regions: host.editor.regions(),
      connected: () => host.editor.host.connected(),
      commit: (rp) => host.editor.commit(rp),
      openReferencePreparation: () => {
        this.openDrawer('cast', {expand: true});
        host.editor.host.openReferencePreparation?.();
      },
    });
  }

  _openDialogueCues() {
    const editor = this.host?.editor;
    if (!editor) return;
    const clips = editor.audioLanes?.clips ?? [];
    const slot = editor.audioLanes?.selected && clips.some((c) => c.slot === editor.audioLanes.selected)
      ? editor.audioLanes.selected
      : clips[0]?.slot ?? null;
    if (slot) {
      editor.audioLanes.selectAudio(slot);
      if (editor.dialogue?.root) {
        editor.dialogue.root.hidden = false;
        editor.dialogue.root.open = true;
        editor.dialogue.root.scrollIntoView?.({block: 'nearest'});
      }
      return;
    }
    if (editor.box()) {
      this.setInspectorContext('clip', {box: editor.box().id});
      editor.setTab('write');
      if (editor.promptForm) {
        editor.promptForm.tier1Open = true;
        editor.promptForm.render();
      }
      return;
    }
    this.setInspectorContext('audio', {slot: 'audio1'});
  }

  _triggerWhisperImport() {
    const editor = this.host?.editor;
    if (!editor || editor.readOnly?.length) return;
    const state = editor.state;
    if (tracks.enabled(state) && !(state.tracks ?? []).some((t) => t.type === 'text')) {
      editor.trackEditor?.addLane('text');
      return;
    }
    editor.audioLanes?.textUpload?.click();
  }

  refreshAudioDrawer() {
    const editor = this.host?.editor;
    if (!editor) return;
    const locked = Boolean(editor.readOnly?.length);
    this.addAudioLaneBtn.disabled = locked;
    const clips = editor.state?.audio_clips ?? [];
    this.audioDrawerList.replaceChildren();
    if (!clips.length) {
      this.audioDrawerList.append(el('p', 'h3cx-note', 'No audio clips yet. Add an audio lane or drop an audio file onto the Timeline.'));
      return;
    }
    const activeSlot = this.inspectorTarget.kind === 'audio' ? this.inspectorTarget.slot : null;
    for (const clip of clips) {
      const title = clip.title || clip.name || clip.file?.filename || 'Audio';
      const item = el('button', 'h3m-drawer-item');
      item.type = 'button';
      item.dataset.audioSlot = clip.slot;
      item.setAttribute('aria-pressed', String(activeSlot === clip.slot));
      item.append(
        el('span', 'h3m-drawer-item-title', `@${clip.slot} · ${title}`),
        el('span', 'h3m-drawer-item-meta h3m-tabular', `${Number(clip.start || 0).toFixed(1)}s · ${Number(clip.duration || 0).toFixed(1)}s${clip.layer ? ` · ${clip.layer}` : ''}`),
      );
      item.addEventListener('click', (event) => {
        event.preventDefault();
        editor.audioLanes?.selectAudio(clip.slot, clip.box ?? null);
        this.refreshAudioDrawer();
      });
      this.audioDrawerList.append(item);
    }
  }

  refreshTextDrawer() {
    const editor = this.host?.editor;
    if (!editor) return;
    const state = editor.state ?? {};
    const locked = Boolean(editor.readOnly?.length);
    this.addTextLaneBtn.disabled = locked;
    this.importWhisperBtn.disabled = locked;
    const entries = [];
    if (tracks.enabled(state)) {
      const trackNames = new Map((state.tracks ?? []).map((t) => [t.id, t.name]));
      for (const lane of state.text_lanes ?? []) {
        const label = trackNames.get(lane.track) || lane.track;
        for (const cue of lane.attachment?.cues ?? []) {
          entries.push({track: lane.track, trackName: label, cue});
        }
      }
    } else if (state.timed_text?.cues?.length) {
      for (const cue of state.timed_text.cues) {
        entries.push({track: null, trackName: '', cue});
      }
    }
    this.textDrawerList.replaceChildren();
    if (!entries.length) {
      this.textDrawerList.append(el('p', 'h3cx-note', 'No timed text cues yet. Import a Whisper JSON transcript to add timed captions.'));
      return;
    }
    entries.forEach(({track, trackName, cue}, idx) => {
      const item = el('button', 'h3m-drawer-item');
      item.type = 'button';
      item.dataset.textCue = String(idx);
      const start = Number(cue.start || 0).toFixed(2);
      const end = Number(cue.end || 0).toFixed(2);
      item.append(
        el('span', 'h3m-drawer-item-title', String(cue.text || '(empty cue)')),
        el('span', 'h3m-drawer-item-meta h3m-tabular', `${start}–${end}s${trackName ? ` · ${trackName}` : ''}`),
      );
      item.addEventListener('click', (event) => {
        event.preventDefault();
        if (track && editor.audioLanes) editor.audioLanes.selectedTextTrack = track;
        editor.audioLanes?.renderText();
        editor.audioLanes?.selectText();
      });
      this.textDrawerList.append(item);
    });
  }

  // Borrowing

  place(node, parent, borrowed = this.borrowed) {
    if (!node) return;
    borrowed.push({node, parent: node.parentNode, next: node.nextSibling, open: node === this.host?.editor.pictures?.root ? node.open : undefined});
    parent.append(node);
  }

  restore(borrowed) {
    for (const {node, parent, next, open} of [...borrowed].reverse()) {
      if (open !== undefined) node.open = open;
      if (!parent) node.remove();
      else parent.insertBefore(node, next?.parentNode === parent ? next : null);
    }
  }

  borrow() {
    const regions = this.host.editor.regions();
    this.place(regions.summary, this.summarySlot);
    this.place(this.host.savedBar, this.savedSlot);
    for (const name of ['add', 'addTrack', 'next', 'all']) this.place(regions[name], this.actionsSlot);
    // Stage toolbar holds ONLY Open in new tab; single Download stays in header
    this.place(regions.open, this.fullLinks);
    this.place(regions.panel, this.pages.box);
    this.place(regions.joinSettings, this.pages.join);
    this.place(regions.cast, this.drawerPanes.cast);
    this.place(regions.references, this.mediaDrawer.refsSlot);
    this.place(regions.pictures, this.mediaDrawer.picturesSlot);
    this.place(regions.refmods, this.mediaDrawer.refmodsSlot);
    this.place(regions.sharedPrompt, this.projectPrompt);
    this.place(regions.chainSettings, this.projectChain);
    this.place(regions.readOnly, this.notice);
    this.place(regions.stillPrompts, this.drawerPanes.stills);
    if (regions.stillInstructions) this.place(regions.stillInstructions, this.projectStill);
    this.place(regions.lane, this.track);
    this.place(regions.laneFooter, this.track);
    this.place(regions.hint, this.track);
    this.place(regions.audioSettings, this.pages.audio);
    this.place(regions.dialogueSettings, this.pages.audio);
    this.place(regions.timedTextSettings, this.pages.text);
    if (regions.overlapSettings) this.place(regions.overlapSettings, this.pages.overlap);
    regions.references.open = true;
    regions.pictures.open = true;
    regions.refmods.open = true;
    regions.chainSettings.open = true;
    this.trackWidth = this.track.clientWidth;
    this.applyLaneView();
    this.host.editor.renderTrack();
  }

  giveBack() {
    this._stopShuttle();
    this.host?.editor?.trackEditor?.closeTrackMenu?.();
    this.host?.editor?.attachBridgeTo?.('continuity');
    this.returnStory();
    this.restore(this.borrowed);
    this.borrowed = [];
    this.endLive();
    this.setScreen();
    const editor = this.host?.editor;
    editor?.setLaneView();
    this.host = null;
    this.trackWidth = 0;
    if (editor) editor.touchPan = false;
    editor?.renderTrack();
    editor?.renderHint();
  }

  trackResized() {
    const width = this.track.clientWidth;
    if (!this.host || !width || width === this.trackWidth) return;
    this.trackWidth = width;
    this.host.editor.renderTrack();
  }

  // Studio-native Story bridge (delegating to StoryDrawer; zero H3C_Story DOM borrowing)

  showStory(host) {
    if (host === this.story) {
      if (this.activeDrawer === 'story') this.refreshNativeStory({checkpoints: false});
      return;
    }
    this.returnStory();
    this.story = host;
    if (!host) return;
    this._storyInputs = {
      title: this.storyDrawer.titleInput,
      premise: this.storyDrawer.premiseInput,
      rules: this.storyDrawer.rulesInput,
      continuity_notes: this.storyDrawer.notesInput,
    };
    this._loadStorySettings(host);
    this.refreshProjectActions();
    this.refreshNativeStory({checkpoints: false});
  }

  refreshNativeStory({checkpoints = true} = {}) {
    const host = this.host;
    if (!host) return;
    this.storyDrawer.render(host.editor.state, {
      host,
      editor: host.editor,
      commit: (rp) => host.editor.commit(rp),
      selectBox: (id) => this.selectStoryBox(id),
      onStatus: (msg) => {
        const busy = Boolean(host.storyJob || host.checkJob || this.storyDrawer._busy);
        if (msg) this.showActivity({text: msg, onStop: busy ? () => host.cancelStoryJob?.() : null});
        else this.hideActivity();
      },
      onAfterStory: () => this.refresh(),
    });
    if (checkpoints) this.refreshCheckpoints();
  }

  returnStory() {
    this.story = undefined;
  }

  selectStoryBox(id) {
    const editor = this.host?.editor;
    const index = editor?.state.boxes.findIndex((box) => box.id === id) ?? -1;
    if (index < 0) return;
    editor.select(index);
    this.setInspectorContext('clip', {box: id});
  }

  // Keys & CapCut transport / editing shortcuts

  _isEditableNode(node) {
    if (!node || typeof node !== 'object') return false;
    const tag = node.tagName?.toUpperCase?.();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (node.isContentEditable) return true;
    const ce = node.getAttribute?.('contenteditable');
    if (ce != null && ce !== 'false') return true;
    if (node.getAttribute?.('role') === 'combobox') return true;
    if (node.classList?.contains?.('h3cf-input')) return true;
    return false;
  }

  _isTypingTarget(target) {
    for (let cur = target; cur; cur = cur.parentNode) {
      if (this._isEditableNode(cur)) return true;
      if (cur.classList?.contains?.('h3cf') && cur.querySelector?.('.h3cf-input[aria-expanded="true"]')) return true;
    }
    const active = document.activeElement;
    if (active && active !== target) {
      for (let cur = active; cur; cur = cur.parentNode) {
        if (this._isEditableNode(cur)) return true;
        if (cur.classList?.contains?.('h3cf') && cur.querySelector?.('.h3cf-input[aria-expanded="true"]')) return true;
      }
    }
    if (this.root.querySelector?.('.h3cf-input[aria-expanded="true"]')) return true;
    return false;
  }

  _stopShuttle() {
    if (this._shuttleTimer != null) {
      clearInterval(this._shuttleTimer);
      this._shuttleTimer = null;
    }
    this.shuttleRate = 0;
  }

  togglePlay() {
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    this._stopShuttle();
    if (!video) return;
    video.playbackRate = 1;
    if (video.paused !== false) {
      this.shuttleRate = 1;
      video.play?.()?.catch?.(() => {});
    } else {
      this.shuttleRate = 0;
      video.pause?.();
    }
  }

  shuttle(direction) {
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    if (this._shuttleTimer != null) {
      clearInterval(this._shuttleTimer);
      this._shuttleTimer = null;
    }
    if (direction === 0) {
      this.shuttleRate = 0;
      if (video) {
        video.playbackRate = 1;
        video.pause?.();
      }
      return;
    }
    if (direction > 0) {
      const next = this.shuttleRate > 0 ? Math.min(4, this.shuttleRate * 2) : 1;
      this.shuttleRate = next;
      if (video) {
        video.playbackRate = next;
        video.play?.()?.catch?.(() => {});
      }
      return;
    }
    const next = this.shuttleRate < 0 ? Math.max(-4, this.shuttleRate * 2) : -1;
    this.shuttleRate = next;
    if (video) {
      video.pause?.();
      video.playbackRate = 1;
      const stepBack = () => {
        if (!video.isConnected || this.shuttleRate >= 0) {
          this._stopShuttle();
          return;
        }
        const t = Math.max(0, (Number(video.currentTime) || 0) - Math.abs(this.shuttleRate) / FPS);
        video.currentTime = t;
        this.syncPlayhead(video);
        if (t <= 0) this._stopShuttle();
      };
      this._shuttleTimer = setInterval(stepBack, Math.round(1000 / FPS));
      this._shuttleTimer?.unref?.();
    }
  }

  stepFrame(delta) {
    const editor = this.host?.editor;
    if (!editor) return;
    this._stopShuttle();
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    const total = Math.max(0, tracks.durationFrames(editor.state));
    const cur = editor.playheadFrame != null
      ? editor.playheadFrame
      : (video ? (this.timelineFrameOf(video) ?? 0) : 0);
    const next = Math.max(0, Math.min(total, Math.round(cur) + delta));
    if (video) video.pause?.();
    this.seekTimeline(next);
    if (editor.playheadFrame !== next) editor.setPlayhead?.(next);
  }

  key(event) {
    if (this.newProjectDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); this.newProjectDialog.close(); }
      return;
    }
    if (this.projectDialog?.open) {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); this.projectDialog.close(); }
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      const field = event.target?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"])');
      const editor = this.host?.editor;
      if (editor?.trackEditor?.addTrackMenu && !editor.trackEditor.addTrackMenu.hidden) editor.trackEditor.closeTrackMenu();
      else if (editor?.overflowMenu && !editor.overflowMenu.hidden) { editor.overflowMenu.hidden = true; editor.overflowButton?.setAttribute('aria-expanded', 'false'); }
      else if (editor?.aiPopover && !editor.aiPopover.hidden) { editor.aiPopover.hidden = true; editor.aiTrigger?.setAttribute('aria-expanded', 'false'); }
      else if (!this.projectPopover.hidden) { this.closeProjectPopover(); this.nameEl.focus(); }
      else if (!this.savedPopover.hidden) { this.closeSavedPopover(); this.savedPopoverBtn.focus(); }
      else if (!this.pinMenu.hidden) this.pinMenu.hidden = true;
      else if (this._framePick) this._cancelStageFramePick();
      else if (editor?.card.root.isConnected) editor.card.hide();
      else if (field) {
        field.blur();
        this.root.focus();
      } else if (this.activeDrawer) this.openDrawer(null);
      else if (this.mobileMedia.matches && this.mobilePage !== 'viewer') this.setMobilePage('viewer');
      else this.close();
      return;
    }
    const action = historyShortcut(event);
    if (action) {
      event.preventDefault();
      event.stopPropagation();
      this.host?.[action]();
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    event.stopPropagation();
    if (this._isTypingTarget(event.target)) return;
    if ((!this.projectPopover.hidden && this.projectPopover.contains(event.target))
      || (!this.savedPopover.hidden && this.savedPopover.contains(event.target))) return;

    const k = event.key;
    const lower = typeof k === 'string' ? k.toLowerCase() : '';
    const tag = event.target?.tagName?.toUpperCase?.() ?? '';
    const role = event.target?.getAttribute?.('role') ?? '';
    const isInteractiveControl = tag === 'BUTTON' || tag === 'SUMMARY' || tag === 'A'
      || role === 'button' || role === 'menuitem' || role === 'slider' || role === 'switch';
    const isTab = role === 'tab';
    const inDrawer = !!(this.drawer && !this.drawer.hidden && this.drawer.contains(event.target));
    const inModal = !!event.target?.closest?.('dialog');

    if (k === ' ' && !isInteractiveControl) {
      event.preventDefault();
      this.togglePlay();
    } else if (lower === 'j' && !inDrawer && !inModal) {
      event.preventDefault();
      this.shuttle(-1);
    } else if (lower === 'k' && !inDrawer && !inModal) {
      event.preventDefault();
      this.shuttle(0);
    } else if (lower === 'l' && !inDrawer && !inModal) {
      event.preventDefault();
      this.shuttle(1);
    } else if ((k === 'ArrowLeft' || k === 'ArrowRight') && !isTab && !isInteractiveControl && !inDrawer && !inModal) {
      event.preventDefault();
      this.stepFrame(k === 'ArrowRight' ? 1 : -1);
    } else if (lower === 's' && !isInteractiveControl && !inDrawer && !inModal) {
      event.preventDefault();
      this.host?.editor?.splitAtPlayhead();
    } else if ((k === 'Delete' || k === 'Backspace') && !isInteractiveControl && !inDrawer && !inModal
      && this.inspectorTarget?.kind === 'clip') {
      event.preventDefault();
      const editor = this.host?.editor;
      if (editor && !editor.readOnly.length && editor.box()) editor.remove();
    }
  }

  // Player

  chosenAvailable(chosen) {
    const editor = this.host.editor;
    if (!chosen?.video?.filename || !editor.state.boxes.some((box) => box.id === chosen.box)
      || (chosen.bridge && !editor.state.bridges?.some((bridge) => bridge.before === chosen.box))) return false;
    const list = editor.takes.list;
    if (list?.box !== chosen.box || !list.found || list.found.ok === false || list.found.busy) return true;
    const section = list.found[chosen.bridge ? 'bridge' : 'box'];
    if (list.found.ok !== true && !Array.isArray(section?.takes)) return true;
    return (section?.takes ?? []).some((take) => take.video?.filename === chosen.video.filename
      && take.video?.subfolder === chosen.video.subfolder && take.video?.type === chosen.video.type);
  }

  candidateAvailable(candidate) {
    const editor = this.host.editor;
    if (!candidate?.file?.filename || !editor.state.bridges?.some((bridge) => bridge.before === candidate.box)) return false;
    if (editor.status == null) return true;
    const same = (file) => file?.filename === candidate.file.filename && file?.subfolder === candidate.file.subfolder;
    return (editor.bridgeStatusOf(candidate.box)?.candidates ?? []).some((item) =>
      [item.video, item.preview?.file, item.preview?.original].some(same));
  }

  playRegion({start, end} = {}) {
    if (!Number.isFinite(start) || !Number.isFinite(end)) return;
    this.setView('full');
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    if (!video) return;
    this._clearRegionPlayback?.();
    let active = true;
    const cleanup = () => {
      if (!active) return;
      active = false;
      video.removeEventListener('timeupdate', stop);
      video.removeEventListener('seeking', onSeeking);
      video.removeEventListener('loadedmetadata', begin);
      if (this._clearRegionPlayback === cleanup) this._clearRegionPlayback = null;
    };
    const stop = () => {
      if (video.currentTime < end) return;
      video.pause();
      cleanup();
    };
    const onSeeking = () => {
      if (video.currentTime < start || video.currentTime > end) cleanup();
    };
    const begin = () => {
      if (!active) return;
      video.currentTime = start;
      video.addEventListener('timeupdate', stop);
      video.addEventListener('seeking', onSeeking);
      video.play?.()?.catch?.(() => {});
    };
    this._clearRegionPlayback = cleanup;
    if ((video.readyState ?? 0) >= 1) begin();
    else video.addEventListener('loadedmetadata', begin, {once: true});
  }

  refreshPlayer(watch) {
    const {editor} = this.host;
    const box = editor.box();
    if (this.candidate && (this.candidate.box !== box?.id || !this.candidateAvailable(this.candidate))) {
      this.candidate = null;
      if (this.view === 'candidate') this.view = 'take';
    }
    if (this.chosen && !this.chosenAvailable(this.chosen)) {
      this.chosen = this.resumeAt = null;
      if (this.view === 'chosen') {
        this.view = 'take';
        this.setScreen();
      }
    }
    if (this.view === 'bridge' && (box?.id !== this.bridgeBox
      || (editor.status != null && !editor.bridgeStatusOf(this.bridgeBox)?.video))) this.view = 'take';
    const chosen = box && this.chosen?.box === box.id ? this.chosen : null;
    if (this.view === 'chosen' && !chosen) this.view = 'take';
    const entry = this.view === 'bridge' ? editor.bridgeStatusOf(this.bridgeBox) : box ? editor.statusOf(box) : null;
    const layer = this.view === 'bridge' ? null : editor.pickedLayer?.();
    const layerEntry = layer ? entry?.videos?.find((video) => video.id === layer.id) ?? null : null;
    const take = this.view === 'chosen' ? chosen.video : this.view === 'candidate' ? this.candidate.file
      : layer ? layerEntry?.video?.file ?? null
      : (this.view === 'bridge' ? null : entry?.stack?.file) ?? entry?.video?.file ?? null;
    const takeUrl = take ? this.host.viewUrl(take) : null;
    const fullUrl = editor.fullLink.hidden ? null : editor.fullLink.getAttribute('href');
    const partial = fullUrl ? editor.partialVideo : null;
    const soFar = fullUrl ? editor.previewVideo : null;
    const partialBuilding = !!editor.status?.partial_video_building;
    const building = !!(editor.status?.preview_video_building || partialBuilding || editor.status?.full_video_building);
    const exportError = editor.status?.preview_error || editor.status?.export_error || '';
    const previewPending = !!(editor.status?.preview_video_building || editor.status?.preview_error);
    const exportName = previewPending ? 'video so far' : (partialBuilding || partial) ? 'partial video' : 'full video';
    setText(this.exportMessage, building ? `${fullUrl ? 'Updating' : 'Building'} the ${exportName}…` : exportError);
    this.exportProgress.hidden = !building;
    this.exportStatus.hidden = !this.exportMessage.textContent;
    const view = this.view ?? (fullUrl && !soFar ? 'full' : 'take');
    const takeActive = ['take', 'chosen', 'bridge', 'candidate'].includes(view);
    this.fullButton.setAttribute('aria-pressed', String(view === 'full'));
    this.fullButton.classList.toggle('is-active', view === 'full');
    this.takeButton.setAttribute('aria-pressed', String(takeActive));
    this.takeButton.classList.toggle('is-active', takeActive);
    setText(this.takeButton, layer ? `Video ${editor.pickedLabel()} take` : box?.layers?.length
      ? `Clip ${editor.selected + 1} videos` : box ? `Clip ${editor.selected + 1} take` : 'Clip take');
    this.fullButton.disabled = !fullUrl;
    this.fullButton.setAttribute('aria-busy', String(building));
    setText(this.fullButton, soFar ? previewLabel(soFar) : previewPending
      ? `Video so far · ${building ? 'building…' : 'unavailable'}`
      : partialBuilding && !fullUrl ? 'Partial video · building…'
      : 'Full video');
    this.fullButton.title = partial ? `Play the partial video: ${partialTitle(partial)}`
      : soFar ? previewTitle(soFar)
      : fullUrl ? 'Play the whole Timeline'
      : this.exportMessage.textContent || 'No video yet: render the first clip to watch the video so far.';
    this.takeButton.disabled = !box;
    const inUse = chosen?.bridge ? editor.bridgeStatusOf(chosen.box) : chosen ? editor.statusOf(box) : null;
    this.switchButton.hidden = !inUse?.video || !['chosen', chosen.bridge ? 'bridge' : 'take'].includes(view);
    setText(this.switchButton, view === 'chosen' ? 'Compare' : 'Back to take');
    this.switchButton.title = view === 'chosen' ? 'Play the take in use from the same moment' : 'Play the chosen take from the same moment';
    this.fullLinks.hidden = view !== 'full';
    this.takeLinks.hidden = view === 'full' || !takeUrl;
    for (const node of [this.takeOpen, this.takeDownload]) {
      if (!node) continue;
      if (takeUrl) node.href = takeUrl;
      else node.removeAttribute('href');
    }
    if (this.takeDownload) {
      this.takeDownload.hidden = view === 'full' || !takeUrl;
      if (takeUrl) this.takeDownload.download = take.filename;
      else this.takeDownload.removeAttribute('download');
    }

    const runningBox = this.host.runningBox();
    const preview = watch.running && box && runningBox === editor.selected + 1 ? watch.preview : null;
    const pickSource = view === 'take' && this._framePick?.takeFallback ? this._framePick.source : null;
    const pickTake = pickSource ? this._takeFileOf(editor.statusOf({id: pickSource})) : null;
    const pickUrl = pickTake ? this.host.viewUrl(pickTake) : null;
    const pinnable = !pickUrl && view === 'take' && !layer && !!takeUrl && entry?.status === 'done' && !preview
      && editor.cast.pinTargets(editor.selected).length > 0;
    this.pinButton.hidden = !pinnable;
    if (!pinnable || this.pinMenu.dataset.box !== box.id) this.pinMenu.hidden = true;
    if (this.pinNoteBox !== box?.id) [this.pinNoteBox, this.pinNote.textContent] = [null, ''];
    this.pinNote.hidden = !this.pinNote.textContent;
    setText(this.soundtrackNote, view === 'full' ? soundtrackLine(soundtrackSlots(editor.state)) : '');
    this.soundtrackNote.hidden = !this.soundtrackNote.textContent;
    this.hint.hidden = preview?.source !== 'core';
    if (preview) {
      this.showLive(preview);
      setText(this.badge, liveBadge(watch, runningBox));
    } else if (this.moving) {
      this.endLive();
      this.showMessage(MOVING);
      setText(this.badge, '');
    } else {
      this.endLive();
      if (editor.status == null && this.screen.querySelector('video:not(.h3cx-live)')) return;
      const src = view === 'full' ? fullUrl : (pickUrl ?? takeUrl);
      const shownBox = view === 'bridge' ? this.bridgeBox : (pickUrl ? pickSource : box?.id ?? '');
      const playing = this.screen.querySelector('video:not(.h3cx-live)');
      if (view === 'full' && src && !this.resumeAt && playing?.dataset.view === 'full' && playing.getAttribute('src') !== src) {
        this.resumeAt = {time: playing.currentTime, playing: !playing.paused};
      }
      if (src) this.showVideo(src, {view, box: shownBox});
      else this.showMessage(view === 'full' ? (this.exportMessage.textContent
        || 'No video yet: render the first clip to watch the video so far.') : 'Not rendered yet');
      setText(this.badge, pickUrl ? '' : view === 'chosen' ? this.chosenLabel(chosen) : view === 'candidate' ? this.candidate.label
        : view === 'bridge'
        ? `Bridge before clip ${editor.selected + 1}${!entry || entry.status === 'done' ? '' : ' · older take'}`
        : view === 'take' && takeUrl && (layer ? layerEntry : entry).status !== 'done'
        ? (!layer && entry?.reason ? `Outdated take — ${entry.reason}` : OLDER_TAKE)
        : view === 'full' && partial ? partialBadge(partial)
        : view === 'full' && soFar ? previewBadge(soFar) : '');
    }
    this.badge.hidden = !this.badge.textContent;
  }

  chosenLabel(chosen) {
    const editor = this.host.editor;
    const prefix = chosen.bridge ? `Bridge before clip ${editor.selected + 1}` : `Clip ${editor.selected + 1}`;
    const list = editor.takes.list;
    const section = list?.box === chosen.box ? list.found?.[chosen.bridge ? 'bridge' : 'box'] : null;
    const sameFile = (file) => file?.filename === chosen.video.filename && file?.subfolder === chosen.video.subfolder
      && file?.type === chosen.video.type;
    const number = (section?.takes ?? []).findIndex((take) => sameFile(take.video)) + 1;
    return number ? `${prefix} · take ${number}` : `${prefix} · ${chosen.label.replace(/^.*?take /i, 'take ')}`;
  }

  switchTake() {
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    this.resumeAt = video ? {time: video.currentTime, playing: !video.paused} : null;
    if (this.view !== 'chosen') return this.setView('chosen');
    if (this.chosen.bridge) this.bridgeBox = this.chosen.box;
    this.setView(this.chosen.bridge ? 'bridge' : 'take');
  }

  letGo() {
    this.moving = true;
    this.setScreen();
    this.refresh();
  }

  setScreen(...nodes) {
    this._clearRegionPlayback?.();
    this._stopShuttle();
    for (const video of this.screen.querySelectorAll('video:not(.h3cx-live)')) {
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
    this.screen.replaceChildren(...nodes);
    this.host?.editor.setPlayhead?.(null);
  }

  timelineFrameOf(video) {
    const editor = this.host?.editor;
    if (!editor) return null;
    const time = video.currentTime || 0, view = video.dataset.view;
    if (view === 'full') return timelineFrame(editor.videoClock, time);
    const index = editor.state.boxes.findIndex((box) => box.id === video.dataset.box);
    if (index < 0 || !['take', 'chosen', 'bridge'].includes(view)) return null;
    const start = tracks.startFrame(editor.state, editor.state.boxes[index].id);
    return view === 'bridge' ? start : start + Math.min(time * FPS, editor.state.boxes[index].frames);
  }

  syncPlayhead(video) {
    if (this.screen.firstElementChild !== video) return;
    this.host?.editor.setPlayhead?.(this.timelineFrameOf(video));
  }

  seekTimeline(frame, opts = {}) {
    const editor = this.host?.editor;
    if (!editor || !Number.isFinite(frame)) return;
    const shown = this.screen.querySelector('video:not(.h3cx-live)');
    if (shown && ['take', 'chosen'].includes(shown.dataset.view)) {
      const index = editor.state.boxes.findIndex((box) => box.id === shown.dataset.box);
      const start = index >= 0 ? tracks.startFrame(editor.state, editor.state.boxes[index].id) : 0;
      if (index >= 0 && frame >= start && frame < start + editor.state.boxes[index].frames) {
        shown.currentTime = (frame - start) / FPS;
        this.syncPlayhead(shown);
        return;
      }
    }
    if (editor.fullLink.hidden) {
      if (opts?.source) {
        const sourceFile = this._takeFileOf(editor.statusOf({id: opts.source}));
        if (sourceFile) {
          const sourceStart = tracks.startFrame(editor.state, opts.source);
          const localFrame = Number.isFinite(opts.localFrame) ? opts.localFrame : Math.max(0, frame - sourceStart);
          const targetSeconds = Math.max(0, localFrame / FPS);
          this.view = 'take';
          this.showVideo(this.host.viewUrl(sourceFile), {view: 'take', box: opts.source});
          const video = this.screen.querySelector('video:not(.h3cx-live)');
          if (video) {
            const seek = () => {
              video.currentTime = targetSeconds;
              this.syncPlayhead(video);
            };
            if ((video.readyState ?? 0) >= 1) seek();
            else video.addEventListener('loadedmetadata', seek, {once: true});
          }
          return;
        }
      }
      editor.setPlayhead(frame);
      return;
    }
    let seconds = videoSeconds(editor.videoClock, frame);
    if (seconds == null) {
      const last = editor.videoClock?.[editor.videoClock.length - 1];
      seconds = last ? Math.max(0, last[0] + last[1] - 1) / FPS : 0;
    }
    if (shown?.dataset.view !== 'full') this.setView('full');
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    if (video?.dataset.view === 'full') {
      video.currentTime = seconds;
      this.syncPlayhead(video);
    }
  }

  togglePins() {
    const {editor} = this.host;
    const box = editor.box();
    this.pinMenu.hidden = !this.pinMenu.hidden;
    if (this.pinMenu.hidden) return;
    this.pinMenu.dataset.box = box.id;
    this.pinMenu.replaceChildren(...editor.cast.pinTargets(editor.selected).map(({id, name}) =>
      button(name, `Pin this moment for ${name}`, () => this.pinFor(id, box.id))));
  }

  async pinFor(entityId, boxId) {
    const {editor} = this.host;
    const video = this.screen.querySelector('video:not(.h3cx-live)');
    this.pinMenu.hidden = true;
    await editor.cast.pin(entityId, boxId, video?.currentTime ?? 0);
    [this.pinNoteBox, this.pinNote.textContent] = [boxId, editor.cast.note];
    this.refresh();
  }

  showVideo(src, shown = {}) {
    const current = this.screen.firstElementChild;
    const resume = this.resumeAt;
    this.resumeAt = null;
    if (current?.matches('video:not(.h3cx-live)') && current.getAttribute('src') === src) {
      if (current.dataset.view !== (shown.view ?? '') || current.dataset.box !== (shown.box ?? '')) {
        Object.assign(current.dataset, {view: shown.view ?? '', box: shown.box ?? ''});
        this.syncPlayhead(current);
      }
      return;
    }
    const video = el('video');
    video.controls = true;
    video.preload = 'metadata';
    video.src = src;
    Object.assign(video.dataset, {view: shown.view ?? '', box: shown.box ?? ''});
    if (resume) [video.currentTime, video.autoplay] = [resume.time, resume.playing];
    const sync = () => this.syncPlayhead(video);
    for (const type of ['loadedmetadata', 'timeupdate', 'seeking', 'seeked']) video.addEventListener(type, sync);
    video.addEventListener('play', () => {
      const tick = () => {
        if (video.paused || !video.isConnected) return;
        sync();
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
    this.setScreen(video);
    sync();
  }

  showMessage(text) {
    const current = this.screen.firstElementChild;
    if (current?.matches('.h3cx-message') && current.textContent === text) return;
    this.setScreen(el('span', 'h3cx-message', text));
  }

  showLive(preview) {
    const moving = preview.mime === 'video/mp4';
    if (preview.source === 'kj') this.dropObjectUrl();
    const src = preview.source === 'kj' ? `data:${preview.mime};base64,${preview.data}` : this.objectUrl(preview.blob);
    let node = this.screen.firstElementChild;
    if (!node?.matches(moving ? 'video.h3cx-live' : 'img.h3cx-live')) {
      node = el(moving ? 'video' : 'img', 'h3cx-live');
      if (moving) Object.assign(node, {autoplay: true, loop: true, muted: true, playsInline: true});
      else node.alt = 'Live preview';
      this.setScreen(node);
    }
    if (node.getAttribute('src') !== src) node.src = src;
  }

  endLive() {
    if (this.screen.querySelector('.h3cx-live')) this.setScreen();
    this.dropObjectUrl();
  }

  objectUrl(blob) {
    if (this.blob !== blob) {
      this.dropObjectUrl();
      this.blob = blob;
      this.blobSrc = URL.createObjectURL(blob);
    }
    return this.blobSrc;
  }

  dropObjectUrl() {
    if (this.blobSrc) URL.revokeObjectURL(this.blobSrc);
    this.blob = null;
    this.blobSrc = null;
  }
}

let instance = null;

export function studio() {
  instance ??= new Studio();
  return instance;
}
