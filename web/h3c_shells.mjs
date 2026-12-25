// Which full-window view of a film opens (Canvas or the Classic Studio), and which one is on screen for the host
// to tell. No page code: the host passes the storage and the shells it has built.

export const INTERFACE_KEY = 'h3c.interface';
const KNOWN = ['canvas', 'classic'];

// The interface this browser used last, or null. A browser that refuses storage remembers nothing.
export function rememberedInterface(storage) {
  try {
    const value = storage?.getItem(INTERFACE_KEY);
    return KNOWN.includes(value) ? value : null;
  } catch {
    return null;
  }
}

export function rememberInterface(storage, which) {
  if (!KNOWN.includes(which)) return;
  try {
    storage?.setItem(INTERFACE_KEY, which);
  } catch {
    // Private windows can refuse storage; the choice then lasts until the page reloads.
  }
}

// asked: an interface the caller names (the switch, or reopening the one that was on screen). page: a Classic page
// asked for, which only Classic has. Otherwise the one used last; with nothing remembered, a blank film opens in
// Canvas and a film with content in Classic, so work in progress looks as it did.
export function interfaceFor({page = null, asked = null, remembered = null, blank = false} = {}) {
  if (KNOWN.includes(asked)) return asked;
  if (page != null) return 'classic';
  return KNOWN.includes(remembered) ? remembered : blank ? 'canvas' : 'classic';
}

// What the host tells when no view has been built: nothing is open, and every notification is dropped.
export const IDLE = {
  kind: 'none', host: null, root: Object.freeze({hidden: true}), page: null, remembered: null, openRevision: 0,
  close() {}, refresh() {}, refreshHistory() {}, snapshot() { return null; }, restoreSnapshot() {},
  syncSaveStatus() {}, showConflictBanner() {}, hideConflictBanner() {}, showSyncNotice() {}, hideSyncNotice() {},
  showActivity() {}, hideActivity() {}, onProjectSwitched() {}, onExternalProjectSynced() {},
};

// The view on screen: Canvas when it is showing, else the Classic Studio if it was ever built (open or not, as the
// host has always been told), else IDLE. canvas, classic: the instances built so far, or null.
export function shownShell({canvas = null, classic = null} = {}) {
  if (canvas && !canvas.root.hidden) return canvas;
  return classic ?? IDLE;
}
