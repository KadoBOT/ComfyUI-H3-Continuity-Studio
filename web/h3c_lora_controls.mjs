// Shared LoRA path normalization, missing-file detection, option building, and
// H3C_ClipLoraRouter status banner for single-clip and bulk inspectors.
// Zero ComfyUI imports so Node DOM tests run directly with tests/web/fake_dom.mjs.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';
import { listContinuityLoraSummaries } from './h3c_continuity_weights.mjs?v=62a41253e0c3';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function normalizeLoraName(name) {
  return String(name ?? '').replaceAll('\\', '/');
}

export function buildLoraChoiceSet(choices) {
  const list = Array.isArray(choices) ? choices : [];
  return new Set(list.map(normalizeLoraName));
}

export function findMatchingLoraChoice(choices, targetName) {
  const list = Array.isArray(choices) ? choices : [];
  const target = normalizeLoraName(targetName).trim();
  if (!target) return '';
  const targetBase = target.includes('/') ? target.slice(target.lastIndexOf('/') + 1) : target;
  return list.find((name) => {
    const norm = normalizeLoraName(name).trim();
    if (!norm) return false;
    const base = norm.includes('/') ? norm.slice(norm.lastIndexOf('/') + 1) : norm;
    return norm === target || base === targetBase;
  }) ?? '';
}

export function hasLoraOverride(overrides, targetName) {
  const list = Array.isArray(overrides) ? overrides : [];
  const target = normalizeLoraName(targetName).trim();
  if (!target) return false;
  return list.some((entry) => {
    if (!entry || typeof entry !== 'object') return false;
    return normalizeLoraName(entry.name).trim() === target;
  });
}

export function pickNextLoraName(choices, existingOverrides = []) {
  const list = Array.isArray(choices) ? choices : [];
  const used = new Set(
    (Array.isArray(existingOverrides) ? existingOverrides : [])
      .map((item) => normalizeLoraName(item?.name))
      .filter(Boolean),
  );
  return list.find((name) => !used.has(normalizeLoraName(name))) ?? list[0] ?? '';
}

export function resolveLoraOptions(entryName, choices, {
  loading = false,
  loaded = false,
  normalizedChoices = null,
} = {}) {
  const rawChoices = Array.isArray(choices) ? choices : [];
  const normSet = normalizedChoices ?? buildLoraChoiceSet(rawChoices);
  const names = [...rawChoices];
  const savedName = typeof entryName === 'string' ? entryName : '';
  const normalizedEntryName = savedName ? normalizeLoraName(savedName) : '';
  const isMissing = Boolean(loaded && savedName && !normSet.has(normalizedEntryName));
  if (savedName && !names.includes(savedName)) {
    const equivIdx = names.findIndex((candidate) => normalizeLoraName(candidate) === normalizedEntryName);
    if (equivIdx >= 0) names[equivIdx] = savedName;
    else names.unshift(savedName);
  }
  const optSig = `${loading ? 'L' : (loaded ? 'R' : 'U')}:${isMissing ? savedName : ''}:${names.join('\0')}`;
  const options = !names.length
    ? [{ value: '', label: loading ? 'Loading LoRAs…' : 'No LoRAs found in models/loras' }]
    : names.map((name) => ({
      value: name,
      label: isMissing && name === savedName ? `${name} (missing)` : name,
    }));
  return {
    names,
    isMissing,
    optSig,
    options,
    selectedValue: savedName || names[0] || '',
  };
}

export function syncLoraSelectOptions(selectEl, prevSig, resolved) {
  let nextSig = prevSig;
  if (prevSig !== resolved.optSig) {
    nextSig = resolved.optSig;
    const opts = resolved.options.map(({ value, label }) => {
      const opt = el('option', null, label);
      opt.value = value;
      return opt;
    });
    selectEl.replaceChildren(...opts);
  }
  if (selectEl.value !== resolved.selectedValue) selectEl.value = resolved.selectedValue;
  return nextSig;
}

export function formatMissingLorasMessage(missingNames) {
  if (!Array.isArray(missingNames) || !missingNames.length) return '';
  return `Missing LoRA file${missingNames.length === 1 ? '' : 's'} in models/loras: ${missingNames.join(', ')}. Saved name${missingNames.length === 1 ? ' is' : 's are'} preserved until you choose another LoRA or remove it.`;
}

export function createLoraRouterBanner({ onWire } = {}) {
  const warningEl = el('div', 'h3ct-lora-warning');
  warningEl.setAttribute('aria-live', 'polite');
  const warningCopy = el('div', 'h3ct-lora-warning-copy');
  const warningTitle = el('div', 'h3ct-lora-warning-title');
  const warningDetail = el('div', 'h3ct-lora-warning-detail');
  warningCopy.append(warningTitle, warningDetail);

  const wireBtn = el('button', 'h3ct-button h3ct-lora-wire-btn', 'Insert H3 Clip LoRA Router');
  wireBtn.type = 'button';
  wireBtn.title = 'Insert and wire H3 Clip LoRA Router into this workflow (Undoable)';
  wireBtn.addEventListener('click', (event) => {
    event?.stopPropagation?.();
    onWire?.();
  });

  const undoBadge = el('span', 'h3ct-lora-undo-badge', 'Undoable');
  undoBadge.title = 'Action supports ComfyUI Undo (Ctrl+Z)';

  const warningActions = el('div', 'h3ct-lora-warning-actions');
  warningActions.append(wireBtn, undoBadge);
  warningEl.append(warningCopy, warningActions);

  const noticeEl = el('p', 'h3ct-hint');
  noticeEl.setAttribute('aria-live', 'polite');
  const staticHintEl = el(
    'p',
    'h3ct-hint',
    'Connect H3 Clip LoRA Router in your graph to apply these per-clip LoRAs without affecting other clips.',
  );

  function update({ hasRouter = null, canWire = false, disabled = false, routerNotice = '' } = {}) {
    if (hasRouter === false) {
      warningEl.classList.remove('connected');
      setText(warningTitle, 'H3 Clip LoRA Router not connected');
      setText(
        warningDetail,
        'Model-weight per-clip LoRAs require H3 Clip LoRA Router to apply during render and record in take metadata. CLIP-strength LoRAs still apply and record in take metadata when H3C_Timeline has a connected clip input.',
      );
      warningActions.hidden = !canWire;
      wireBtn.disabled = Boolean(disabled);
      const nodes = [warningEl];
      if (routerNotice) {
        setText(noticeEl, routerNotice);
        nodes.push(noticeEl);
      }
      return nodes;
    }
    if (hasRouter === true) {
      warningEl.classList.add('connected');
      setText(warningTitle, 'H3 Clip LoRA Router connected');
      setText(
        warningDetail,
        'Per-clip LoRAs will apply during render and embed into take metadata.',
      );
      warningActions.hidden = true;
      return [warningEl];
    }
    return [staticHintEl];
  }

  return {
    warningEl,
    warningCopy,
    warningTitle,
    warningDetail,
    warningActions,
    wireBtn,
    undoBadge,
    noticeEl,
    staticHintEl,
    update,
  };
}

let nextCatalogInstanceId = 1;

async function copyTextToClipboard(text, onCopy) {
  if (!text) return false;
  if (typeof onCopy === 'function') {
    await onCopy(text);
    return true;
  }
  if (typeof navigator !== 'undefined' && typeof navigator.clipboard?.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      return false;
    }
  }
  return false;
}

export function createContinuityWeightCatalog({
  addButtonLabel = 'Add to clip',
  onQuickAdd = null,
  onCopy = null,
} = {}) {
  const instanceId = nextCatalogInstanceId++;
  const popoverId = `h3ct-lora-weight-popover-${instanceId}`;

  const root = el('div', 'h3ct-lora-catalog');
  root.hidden = true;
  const headerEl = el('div', 'h3ct-lora-catalog-head');
  const labelEl = el('span', 'h3ct-lora-catalog-label', 'Continuity weights:');
  const itemsWrap = el('div', 'h3ct-lora-catalog-items');
  headerEl.append(labelEl, itemsWrap);

  const popoverEl = el('div', 'h3ct-lora-weight-popover');
  popoverEl.id = popoverId;
  popoverEl.setAttribute('role', 'region');
  popoverEl.hidden = true;

  const popHead = el('div', 'h3ct-lora-weight-popover-head');
  const popTitle = el('span', 'h3ct-lora-weight-popover-title');
  const popMeta = el('span', 'h3ct-lora-weight-popover-meta');
  popHead.append(popTitle, popMeta);

  const popFilename = el('div', 'h3ct-lora-weight-popover-filename');
  const popNotice = el('div', 'h3ct-lora-weight-popover-notice');

  const popNodesRow = el('div', 'h3ct-lora-weight-popover-nodes');
  const popNodesLabel = el('span', 'h3ct-lora-weight-popover-nodes-label', 'Compatible nodes:');
  const popNodesVal = el('span', 'h3ct-lora-weight-popover-nodes-value');
  popNodesRow.append(popNodesLabel, popNodesVal);

  const popActions = el('div', 'h3ct-lora-weight-popover-actions');
  const copyPathBtn = el('button', 'h3ct-button h3ct-lora-weight-action', 'Copy source path');
  copyPathBtn.type = 'button';
  const copyDownloadBtn = el('button', 'h3ct-button h3ct-lora-weight-action', 'Copy download URL');
  copyDownloadBtn.type = 'button';
  const copyRecipeBtn = el('button', 'h3ct-button h3ct-lora-weight-action', 'Copy recipe');
  copyRecipeBtn.type = 'button';
  const quickAddBtn = el('button', 'h3ct-button h3ct-lora-weight-action h3ct-lora-weight-add', addButtonLabel);
  quickAddBtn.type = 'button';
  popActions.append(copyPathBtn, copyDownloadBtn, copyRecipeBtn, quickAddBtn);

  const copyFeedbackEl = el('div', 'h3ct-lora-weight-popover-feedback');
  copyFeedbackEl.setAttribute('aria-live', 'polite');
  copyFeedbackEl.hidden = true;

  popoverEl.append(popHead, popFilename, popNotice, popNodesRow, popActions, copyFeedbackEl);
  root.append(headerEl, popoverEl);

  let summaries = [];
  let chipMap = new Map();
  let lastChipsSig = '';
  let openFilename = null;
  let lastDisabled = false;
  let docListenersAttached = false;
  let feedbackTimer = null;

  function clearFeedback() {
    if (feedbackTimer != null) {
      clearTimeout(feedbackTimer);
      feedbackTimer = null;
    }
    copyFeedbackEl.hidden = true;
    setText(copyFeedbackEl, '');
  }

  function showFeedback(message) {
    clearFeedback();
    if (!message) return;
    setText(copyFeedbackEl, message);
    copyFeedbackEl.hidden = false;
    feedbackTimer = setTimeout(() => {
      feedbackTimer = null;
      copyFeedbackEl.hidden = true;
      setText(copyFeedbackEl, '');
    }, 2400);
  }

  function detachDocListeners() {
    if (!docListenersAttached) return;
    docListenersAttached = false;
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('pointerdown', onDocPointerDown, true);
      document.removeEventListener('keydown', onDocKeyDown, true);
    }
  }

  function attachDocListeners() {
    if (docListenersAttached) return;
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      docListenersAttached = true;
      document.addEventListener('pointerdown', onDocPointerDown, true);
      document.addEventListener('keydown', onDocKeyDown, true);
    }
  }

  function close({ restoreFocus = false } = {}) {
    const prevFilename = openFilename;
    if (!prevFilename) return;
    openFilename = null;
    clearFeedback();
    detachDocListeners();
    popoverEl.hidden = true;
    const prevBtn = chipMap.get(prevFilename) ?? null;
    for (const btn of chipMap.values()) {
      btn.setAttribute('aria-expanded', 'false');
      btn.classList.remove('is-open');
    }
    if (restoreFocus && prevBtn && typeof prevBtn.focus === 'function') {
      prevBtn.focus();
    }
  }

  function onDocPointerDown(event) {
    if (!openFilename) return;
    const target = event?.target ?? null;
    if (target && typeof root.contains === 'function' && root.contains(target)) return;
    close({ restoreFocus: false });
  }

  function onDocKeyDown(event) {
    if (!openFilename) return;
    if (event?.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      close({ restoreFocus: true });
    }
  }

  root.addEventListener('keydown', (event) => {
    if (!openFilename) return;
    if (event?.key === 'Escape') {
      event.preventDefault?.();
      event.stopPropagation?.();
      close({ restoreFocus: true });
    }
  });

  function renderPopover() {
    const active = openFilename ? summaries.find((s) => s.filename === openFilename) ?? null : null;
    if (!active) {
      close({ restoreFocus: false });
      return;
    }

    for (const [filename, btn] of chipMap.entries()) {
      const isOpen = filename === active.filename;
      btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      btn.classList.toggle('is-open', isOpen);
    }

    popoverEl.hidden = false;
    popoverEl.setAttribute('aria-label', `${active.shortName} details`);
    setText(popTitle, active.shortName);

    const metaParts = [];
    const storageLabel = active.storage === 'bundled' ? 'Bundled' : 'External';
    metaParts.push(storageLabel);
    if (active.sizeLabel) metaParts.push(active.sizeLabel);
    if (active.shaPrefix) {
      metaParts.push(`${active.localSha256 && !active.sha256 ? 'Local SHA-256' : 'SHA-256'} ${active.shaPrefix}…`);
    }
    setText(popMeta, metaParts.join(' · '));

    setText(popFilename, active.filename);
    popNotice.className = `h3ct-lora-weight-popover-notice is-${active.tone}`;
    setText(popNotice, active.setupNotice);

    setText(popNodesVal, active.compatibleNodes.length ? active.compatibleNodes.join(', ') : 'None listed');

    const pathLabel = active.storage === 'bundled' ? 'Copy source path' : 'Copy path';
    setText(copyPathBtn, pathLabel);
    copyPathBtn.title = `Copy ${active.sourcePath}`;

    copyDownloadBtn.hidden = !active.downloadUrl;
    if (active.downloadUrl) {
      copyDownloadBtn.title = `Copy ${active.downloadUrl}`;
    }

    copyRecipeBtn.hidden = !active.recipeCommand;
    if (active.recipeCommand) {
      copyRecipeBtn.title = `Copy ${active.recipeCommand}`;
    }

    const isLora = active.kind === 'dit_lora';
    quickAddBtn.hidden = !isLora;
    if (isLora) {
      setText(quickAddBtn, addButtonLabel);
      const canAdd = Boolean(active.canQuickAdd && !lastDisabled);
      quickAddBtn.disabled = !canAdd;
      quickAddBtn.title = canAdd
        ? `${addButtonLabel}: ${active.installedName || active.filename}`
        : (lastDisabled
          ? 'Clip LoRA editing is unavailable for the current selection.'
          : 'Install this LoRA into models/loras/ to attach it as a per-clip override.');
    }

    attachDocListeners();
  }

  copyPathBtn.addEventListener('click', async (event) => {
    event?.stopPropagation?.();
    const active = summaries.find((s) => s.filename === openFilename);
    if (!active) return;
    const ok = await copyTextToClipboard(active.sourcePath, onCopy);
    showFeedback(ok ? `Copied ${active.sourcePath}` : `Path: ${active.sourcePath}`);
  });

  copyDownloadBtn.addEventListener('click', async (event) => {
    event?.stopPropagation?.();
    const active = summaries.find((s) => s.filename === openFilename);
    if (!active?.downloadUrl) return;
    const ok = await copyTextToClipboard(active.downloadUrl, onCopy);
    showFeedback(ok ? `Copied download URL for ${active.shortName}` : active.downloadUrl);
  });

  copyRecipeBtn.addEventListener('click', async (event) => {
    event?.stopPropagation?.();
    const active = summaries.find((s) => s.filename === openFilename);
    if (!active?.recipeCommand) return;
    const ok = await copyTextToClipboard(active.recipeCommand, onCopy);
    showFeedback(ok ? `Copied recipe command for ${active.shortName}` : active.recipeCommand);
  });

  quickAddBtn.addEventListener('click', (event) => {
    event?.stopPropagation?.();
    if (quickAddBtn.disabled) return;
    const active = summaries.find((s) => s.filename === openFilename);
    if (!active || !active.canQuickAdd) return;
    close({ restoreFocus: false });
    onQuickAdd?.(active);
  });

  function toggle(filename) {
    if (openFilename === filename) {
      close({ restoreFocus: false });
      return;
    }
    clearFeedback();
    openFilename = filename;
    renderPopover();
  }

  function update({
    weights = null,
    installedLoras = null,
    choicesLoaded = false,
    disabled = false,
  } = {}) {
    lastDisabled = Boolean(disabled);
    summaries = listContinuityLoraSummaries(weights, { installedLoras, choicesLoaded });
    if (!summaries.length) {
      close({ restoreFocus: false });
      root.hidden = true;
      lastChipsSig = '';
      chipMap.clear();
      itemsWrap.replaceChildren();
      return false;
    }
    root.hidden = false;

    const chipsSig = summaries.map((s) => `${s.filename}:${s.tone}:${s.label}:${s.title}`).join('\0');
    if (chipsSig !== lastChipsSig) {
      lastChipsSig = chipsSig;
      const nextMap = new Map();
      const buttons = [];
      for (const summary of summaries) {
        let btn = chipMap.get(summary.filename);
        if (!btn) {
          btn = el('button', '');
          btn.type = 'button';
          btn.dataset.weightFilename = summary.filename;
          btn.setAttribute('aria-controls', popoverId);
          btn.addEventListener('click', (event) => {
            event?.stopPropagation?.();
            toggle(summary.filename);
          });
        }
        const isOpen = openFilename === summary.filename;
        btn.className = `h3ct-lora-weight-badge h3ct-lora-weight-chip is-${summary.tone}${isOpen ? ' is-open' : ''}`;
        setText(btn, summary.label);
        btn.title = summary.title;
        btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        nextMap.set(summary.filename, btn);
        buttons.push(btn);
      }
      chipMap = nextMap;
      itemsWrap.replaceChildren(...buttons);
    }

    if (openFilename) {
      renderPopover();
    }
    return true;
  }

  function destroy() {
    close({ restoreFocus: false });
    clearFeedback();
  }

  return {
    root,
    itemsWrap,
    popoverEl,
    copyPathBtn,
    copyDownloadBtn,
    copyRecipeBtn,
    quickAddBtn,
    copyFeedbackEl,
    update,
    close,
    destroy,
    getOpenFilename: () => openFilename,
    getSummaries: () => summaries,
  };
}
