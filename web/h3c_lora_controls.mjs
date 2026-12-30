// Shared LoRA path normalization, missing-file detection, option building, and
// H3C_ClipLoraRouter status banner for single-clip and bulk inspectors.
// Zero ComfyUI imports so Node DOM tests run directly with tests/web/fake_dom.mjs.
import { setText } from './h3c_dom.mjs?v=59dbfd6fe908';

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
