"""Playwright check for Bulk Inspector cold-load LoRA add, Windows path normalization, missing-file alerts, and H3C_ClipLoraRouter wiring."""
from pathlib import Path
from urllib.parse import unquote, urlparse
import json
import os
from playwright.sync_api import sync_playwright

ROOT = Path.cwd().resolve()

FIXTURE = r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{margin:0;padding:16px;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}
</style></head><body><script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';

window.mountScenario = (scenario) => {
  window.__ctx?.editor?.destroy?.();
  document.body.innerHTML = '';
  let stored = JSON.stringify(scenario.doc);
  let wired = Boolean(scenario.wired);
  let wireCalls = 0;
  let listCalls = 0;
  let resolveLoras = null;

  const host = {
    read: () => stored,
    write: (text) => { stored = text; },
    context: () => 22,
    settings: () => ({ width: 512, height: 512, context_frames: 22 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: (file) => `/view?filename=${file.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Bulk LoRA Fixture',
    titleOf: (id) => id,
    changed() {},
    hasVideo: () => true,
    feeding: () => false,
    hasClipLoraRouter: () => wired,
    wireClipLoraRouter: () => {
      wireCalls += 1;
      wired = true;
      return { ok: true, wired: true, fallback: false };
    },
    listLoras: () => {
      listCalls += 1;
      if (scenario.deferredLoras) {
        return new Promise((resolve) => { resolveLoras = resolve; });
      }
      return Promise.resolve(scenario.installedLoras);
    },
  };

  const editor = new TimelineEditor(host);
  document.body.append(editor.root);
  editor.setSelectedIds(scenario.selectIds);
  window.__ctx = {
    editor,
    stored: () => JSON.parse(stored),
    getWireCalls: () => wireCalls,
    getListCalls: () => listCalls,
    resolveLoras: (list) => resolveLoras?.(list),
  };
  return true;
};
window.ready = true;
</script></body></html>'''


def main():
    raw_screenshot_dir = os.environ.get('H3C_SCREENSHOT_DIR', '').strip()
    screenshot_dir = Path(raw_screenshot_dir) if raw_screenshot_dir else None
    with sync_playwright() as p:
        executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
        if not executable and Path('/usr/bin/google-chrome').is_file():
            executable = '/usr/bin/google-chrome'
        browser = p.chromium.launch(
            **({'executable_path': executable} if executable else {}),
            headless=True,
            args=['--no-sandbox', '--disable-gpu'],
        )
        page = browser.new_page(viewport={'width': 1280, 'height': 960}, device_scale_factor=1)
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))

        def route(request):
            path = unquote(urlparse(request.request.url).path)
            if path == '/fixture':
                return request.fulfill(body=FIXTURE, content_type='text/html')
            target = (ROOT / path.lstrip('/')).resolve()
            if ROOT in target.parents and target.is_file():
                return request.fulfill(body=target.read_text(encoding='utf-8'), content_type='text/javascript')
            return request.abort()

        page.route('**/*', route)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')

        # 1. Cold-load bulk LoRA add
        page.evaluate("""() => window.mountScenario({
          doc: {
            version: 1,
            prompt: '',
            boxes: [
              { id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1 },
              { id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2 },
            ],
          },
          selectIds: ['b1', 'b2'],
          deferredLoras: true,
          wired: false,
        })""")
        add_btn = page.locator('[data-action="bulk-add-lora"]')
        add_btn.click()
        loading_state = page.evaluate("""() => ({
          disabled: window.__ctx.editor.bulkInspector.loraAddBtn.disabled,
          text: window.__ctx.editor.bulkInspector.loraAddBtn.textContent,
          noticeHidden: window.__ctx.editor.bulkInspector.noticeEl.hidden,
          listCalls: window.__ctx.getListCalls(),
        })""")
        assert loading_state == {
            'disabled': True,
            'text': 'Loading LoRAs…',
            'noticeHidden': True,
            'listCalls': 1,
        }, loading_state

        page.evaluate("() => window.__ctx.resolveLoras(['cinema_look.safetensors', 'motion_boost.safetensors'])")
        page.wait_for_function("() => !window.__ctx.editor.bulkInspector.loraAddBtn.disabled")
        cold_after = page.evaluate("""() => ({
          b1: window.__ctx.stored().boxes[0].lora_overrides,
          b2: window.__ctx.stored().boxes[1].lora_overrides,
          btnText: window.__ctx.editor.bulkInspector.loraAddBtn.textContent,
        })""")
        assert cold_after['b1'][0]['name'] == 'cinema_look.safetensors', cold_after
        assert cold_after['b2'][0]['name'] == 'cinema_look.safetensors', cold_after
        assert cold_after['btnText'] == '+ Add LoRA', cold_after

        # 2. Windows path normalization, missing-file alert, and disconnected router warning
        page.evaluate("""() => window.mountScenario({
          doc: {
            version: 1,
            requires: ['clip-loras-1'],
            prompt: '',
            boxes: [
              {
                id: 'b1', frames: 73, cut: true, prompt: 'Clip 1', seed: 1,
                lora_overrides: [
                  { name: 'packs\\\\win_style.safetensors', strength_model: 0.75, enabled: true },
                  { name: 'deleted_pack.safetensors', strength_model: 0.5, enabled: true },
                ],
              },
              {
                id: 'b2', frames: 68, cut: false, prompt: 'Clip 2', seed: 2,
                lora_overrides: [
                  { name: 'packs\\\\win_style.safetensors', strength_model: 0.75, enabled: true },
                  { name: 'deleted_pack.safetensors', strength_model: 0.5, enabled: true },
                ],
              },
            ],
          },
          selectIds: ['b1', 'b2'],
          deferredLoras: false,
          installedLoras: ['packs/win_style.safetensors', 'motion_boost.safetensors'],
          wired: false,
        })""")
        page.wait_for_function("() => Array.isArray(window.__ctx.editor.loraChoices)")

        validation_state = page.evaluate("""() => {
          const bi = window.__ctx.editor.bulkInspector;
          const rows = [...bi.loraListEl.querySelectorAll('.h3ct-lora-row')];
          return {
            rowCount: rows.length,
            row0Missing: rows[0].classList.contains('is-missing'),
            row0Value: rows[0].querySelector('select').value,
            row1Missing: rows[1].classList.contains('is-missing'),
            row1Value: rows[1].querySelector('select').value,
            row1SelectedLabel: rows[1].querySelector('select').selectedOptions[0]?.textContent,
            missingBannerHidden: bi.loraMissingEl.hidden,
            missingBannerText: bi.loraMissingEl.textContent,
            routerWarningVisible: !bi.loraRouterWrap.hidden,
            routerConnected: bi.loraRouterWrap.querySelector('.h3ct-lora-warning')?.classList.contains('connected'),
            routerTitle: bi.loraRouterWrap.querySelector('.h3ct-lora-warning-title')?.textContent,
            savedNames: window.__ctx.stored().boxes[0].lora_overrides.map((o) => o.name),
          };
        }""")
        assert validation_state['rowCount'] == 2, validation_state
        assert validation_state['row0Missing'] is False, validation_state
        assert validation_state['row0Value'] == 'packs\\win_style.safetensors', validation_state
        assert validation_state['row1Missing'] is True, validation_state
        assert validation_state['row1Value'] == 'deleted_pack.safetensors', validation_state
        assert validation_state['row1SelectedLabel'] == 'deleted_pack.safetensors (missing)', validation_state
        assert validation_state['missingBannerHidden'] is False, validation_state
        assert 'deleted_pack.safetensors' in validation_state['missingBannerText'], validation_state
        assert validation_state['routerWarningVisible'] is True, validation_state
        assert validation_state['routerConnected'] is False, validation_state
        assert validation_state['routerTitle'] == 'H3 Clip LoRA Router not connected', validation_state
        assert validation_state['savedNames'] == ['packs\\win_style.safetensors', 'deleted_pack.safetensors'], validation_state

        if screenshot_dir is not None:
            screenshot_dir.mkdir(parents=True, exist_ok=True)
            lora_section = page.locator('.h3ct-bulk-section').last
            lora_section.scroll_into_view_if_needed()
            lora_section.screenshot(path=str(screenshot_dir / 'bulk_lora_disconnected.png'))

        # 3. Click Insert H3 Clip LoRA Router button in Bulk Inspector
        page.locator('.h3ct-bulk-panel .h3ct-lora-wire-btn').click()
        wired_state = page.evaluate("""() => {
          const bi = window.__ctx.editor.bulkInspector;
          return {
            wireCalls: window.__ctx.getWireCalls(),
            routerConnected: bi.loraRouterWrap.querySelector('.h3ct-lora-warning')?.classList.contains('connected'),
            routerTitle: bi.loraRouterWrap.querySelector('.h3ct-lora-warning-title')?.textContent,
          };
        }""")
        assert wired_state == {
            'wireCalls': 1,
            'routerConnected': True,
            'routerTitle': 'H3 Clip LoRA Router connected',
        }, wired_state

        if screenshot_dir is not None:
            lora_section = page.locator('.h3ct-bulk-section').last
            lora_section.scroll_into_view_if_needed()
            lora_section.screenshot(path=str(screenshot_dir / 'bulk_lora_connected.png'))

        assert not errors, errors
        print(json.dumps({'ok': True, 'cold': cold_after, 'validation': validation_state, 'wired': wired_state}))
        browser.close()


if __name__ == '__main__':
    main()
