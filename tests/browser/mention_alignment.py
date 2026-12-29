"""Headless Playwright regression test for MentionLayer alignment, clipping, visibility gating, and FieldAssist sync."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import os
import sys

ROOT = Path(__file__).resolve().parents[2]
SCREENSHOT_DIR = Path(os.environ.get('H3C_SCREENSHOT_DIR', '/tmp'))
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

FIXTURE = r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body { margin: 0; padding: 16px; background: #15171b; color: #ddd; font: 14px system-ui, sans-serif; }
  * { box-sizing: border-box; }
  .stage { max-width: 560px; margin: 0 auto; }
</style></head><body><div class="stage" id="stage"></div>
<script>
window.fixtureApp = {
  registerExtension() {},
  ui: { settings: { getSettingValue: () => false } },
  extensionManager: { dialog: { confirm: async () => true } },
};
</script>
<script type="module">
import { TimelineEditor } from '/web/h3c_timeline_editor.mjs';
import { createEmptyPromptSpec } from '/web/h3c_prompt_spec.mjs';

const longAction = [
  'Opening beat with @image1 stepping into the neon rain while @audio1 hums softly.',
  'Line two describes wet reflections across the overpass and @image1 turning toward the camera.',
  'Line three carries @audio1 thunder rolling over distant traffic and glowing windows.',
  'Line four follows @image1 sprinting past iron railings under flickering streetlamps.',
  'Line five lingers on @image1 catching breath beside @audio1 raindrop percussion.',
  'Line six ends with @image1 looking up as the skyline clears.',
].join('\n');

const spec = createEmptyPromptSpec({ advanced: false });
spec.style = 'Moody neo-noir 35mm cinematography with @image1 reference framing.';
spec.shots[0].subject_state.summary = '@image1 stands beneath the awning while @audio1 plays.';
spec.shots[0].action_chain.primary_action = longAction;

let stored = JSON.stringify({
  version: 1,
  prompt: '',
  requires: ['structured-prompts-1'],
  boxes: [{
    id: 'clip-1',
    frames: 120,
    exact: true,
    seed: 7,
    cut: true,
    prompt: '',
    prompt_spec: spec,
  }],
});

const host = {
  read: () => stored,
  write: (text) => { stored = text; },
  context: () => 24,
  settings: () => ({ width: 512, height: 512, context_frames: 24 }),
  connected: () => ({ images: ['image1'], audios: ['audio1'], videos: [], video_audios: [] }),
  viewUrl: () => '/none',
  watch: () => ({ running: false }),
  runningBox: () => null,
  title: () => 'Mention Alignment Fixture',
  titleOf: (id) => id,
  changed() {},
  story: () => null,
  node: { id: 1, widgets: [], inputs: [] },
  hasVideo: () => true,
  hasTextAi: () => true,
  aiSettingsChecked: () => true,
  refreshTextAiStatus: () => Promise.resolve(true),
  triggerWordsInfo: () => ({
    wired: true,
    sourceTitle: 'Lora Loader (LoraManager)',
    tokens: 'noir_rain_fx, neon_glow',
    tokensSource: 'static',
  }),
};

const editor = new TimelineEditor(host);
host.editor = editor;
document.getElementById('stage').append(editor.root);

window.editor = editor;
window.nextFrames = (n = 2) => new Promise((resolve) => {
  const step = (rem) => (rem <= 0 ? resolve() : requestAnimationFrame(() => step(rem - 1)));
  step(n);
});
window.ready = true;
</script></body></html>'''


def main():
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    if not executable and Path('/usr/bin/google-chrome').is_file():
        executable = '/usr/bin/google-chrome'
    elif not executable:
        chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
        if chrome.is_file():
            executable = str(chrome)

    with sync_playwright() as p:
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
            if path == '/scripts/app.js':
                return request.fulfill(body='export const app = window.fixtureApp;', content_type='text/javascript')
            if path == '/scripts/api.js':
                return request.fulfill(
                    body='export const api = { apiURL: p => p, addEventListener() {}, removeEventListener() {}, fetchApi: async () => ({ status: 200, ok: true, json: async () => ({ revision: 0, value: null }) }) };',
                    content_type='text/javascript',
                )
            target = (ROOT / path.lstrip('/')).resolve()
            if ROOT in target.parents and target.is_file():
                return request.fulfill(body=target.read_text(encoding='utf-8'), content_type='text/javascript')
            return request.abort()

        page.route('**/*', route)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready === true')
        page.evaluate('window.nextFrames(3)')

        # 1. While in structured mode, raw prompt textarea is hidden and must not lock painted = true.
        hidden_state = page.evaluate('''() => ({
            rawPrompt: editor.rawPrompt,
            rawPromptElHidden: editor.rawPromptEl.hidden,
            painted: editor.promptMarks.painted,
        })''')
        assert hidden_state['rawPrompt'] is False, f'Expected structured mode initially: {hidden_state}'
        assert hidden_state['rawPromptElHidden'] is True, f'Expected rawPromptEl hidden: {hidden_state}'
        assert hidden_state['painted'] is False, f'Hidden raw MentionLayer must not mark painted=true: {hidden_state}'

        # 2. Structured prompt field with FieldAssist enabled renders highlights immediately with paddingRight: 32px and boxSizing: border-box.
        page.get_by_role('tab', name='Shots', exact=True).click()
        page.evaluate('window.nextFrames(3)')
        structured = page.evaluate('''() => {
            const area = document.querySelector('textarea[aria-label="Shot 1 Main Action"]');
            if (!area) return { error: 'missing Shot 1 Main Action textarea' };
            const wrap = area.closest('.h3cm-wrap');
            const layer = wrap.querySelector('.h3cm-layer');
            const inputWrap = wrap.parentElement;
            const marks = [...layer.querySelectorAll('.h3cm-mark')];
            const areaRect = area.getBoundingClientRect();
            const layerRect = layer.getBoundingClientRect();
            const wrapRect = wrap.getBoundingClientRect();
            const layerStyle = getComputedStyle(layer);
            const wrapStyle = getComputedStyle(wrap);
            const areaStyle = getComputedStyle(area);

            // Scroll the structured textarea
            area.style.height = '68px';
            area.scrollTop = 48;
            area.dispatchEvent(new Event('scroll'));

            return {
                hasTriggerClass: inputWrap.classList.contains('h3fa-has-trigger'),
                markCount: marks.length,
                areaPaddingRight: areaStyle.paddingRight,
                layerPaddingRight: layerStyle.paddingRight,
                layerBoxSizing: layerStyle.boxSizing,
                wrapOverflow: wrapStyle.overflow,
                wrapBoxSizing: wrapStyle.boxSizing,
                layerOverflow: layerStyle.overflow,
                topDelta: Math.abs(layerRect.top - areaRect.top),
                leftDelta: Math.abs(layerRect.left - areaRect.left),
                widthDelta: Math.abs(layerRect.width - areaRect.width),
                heightDelta: Math.abs(layerRect.height - areaRect.height),
                wrapTopDelta: Math.abs(wrapRect.top - areaRect.top),
                areaScrollTop: area.scrollTop,
                layerScrollTop: layer.scrollTop,
                ariaHidden: layer.getAttribute('aria-hidden'),
            };
        }''')
        assert 'error' not in structured, structured
        assert structured['hasTriggerClass'] is True, structured
        assert structured['markCount'] >= 4, f'Expected immediate mention highlights on load: {structured}'
        assert structured['areaPaddingRight'] == '32px', structured
        assert structured['layerPaddingRight'] == '32px', structured
        assert structured['layerBoxSizing'] == 'border-box', structured
        assert structured['wrapBoxSizing'] == 'border-box', structured
        assert structured['wrapOverflow'] == 'visible', structured
        assert structured['layerOverflow'] != 'visible', structured
        assert structured['topDelta'] <= 1.0, structured
        assert structured['leftDelta'] <= 1.0, structured
        assert structured['widthDelta'] <= 1.0, structured
        assert structured['heightDelta'] <= 1.0, structured
        assert abs(structured['layerScrollTop'] - structured['areaScrollTop']) <= 1.0, structured
        assert structured['ariaHidden'] == 'true', structured

        page.locator('textarea[aria-label="Shot 1 Main Action"]').locator('xpath=ancestor::div[contains(@class,"h3pf-field")]').first.screenshot(
            path=str(SCREENSHOT_DIR / 'mention_structured_assist.png')
        )

        # 3. Toggle to Raw mode with both _rawBannerEl and _triggerNoticeSlot.root visible.
        page.get_by_role('button', name='Raw text').click()
        page.evaluate('window.nextFrames(3)')

        # Verify automatic reveal sync BEFORE calling resync() manually.
        pre_resync = page.evaluate('''() => {
            const area = editor.promptEl;
            const layer = editor.promptMarks.layer;
            const areaRect = area.getBoundingClientRect();
            const layerRect = layer.getBoundingClientRect();
            const layerStyle = getComputedStyle(layer);
            const areaStyle = getComputedStyle(area);
            return {
                painted: editor.promptMarks.painted,
                styleDirty: editor.promptMarks._styleDirty,
                topDelta: Math.abs(layerRect.top - areaRect.top),
                leftDelta: Math.abs(layerRect.left - areaRect.left),
                widthDelta: Math.abs(layerRect.width - areaRect.width),
                heightDelta: Math.abs(layerRect.height - areaRect.height),
                layerBoxSizing: layerStyle.boxSizing,
                layerFontSize: layerStyle.fontSize,
                areaFontSize: areaStyle.fontSize,
                markCount: layer.querySelectorAll('.h3cm-mark').length,
            };
        }''')
        assert pre_resync['painted'] is True, f'Expected raw MentionLayer painted automatically on reveal before resync(): {pre_resync}'
        assert pre_resync['styleDirty'] is False, f'Expected clean style state after reveal before resync(): {pre_resync}'
        assert pre_resync['topDelta'] <= 1.0, pre_resync
        assert pre_resync['leftDelta'] <= 1.0, pre_resync
        assert pre_resync['widthDelta'] <= 1.0, pre_resync
        assert pre_resync['heightDelta'] <= 1.0, pre_resync
        assert pre_resync['layerBoxSizing'] == 'border-box', pre_resync
        assert pre_resync['layerFontSize'] == pre_resync['areaFontSize'], pre_resync
        assert pre_resync['markCount'] >= 4, pre_resync

        raw = page.evaluate('''() => {
            const area = editor.promptEl;
            const wrap = editor.promptMarks.root;
            const layer = editor.promptMarks.layer;
            const rawBanner = editor._rawBannerEl;
            const triggerNotice = editor._triggerNoticeSlot?.root;

            area.style.height = '110px';
            editor.promptMarks.resync();

            const areaRect = area.getBoundingClientRect();
            const layerRect = layer.getBoundingClientRect();
            const wrapRect = wrap.getBoundingClientRect();
            const bannerRect = rawBanner.getBoundingClientRect();
            const noticeRect = triggerNotice.getBoundingClientRect();

            // Scroll raw prompt to mid-scroll so @image1/@audio1 mentions are visible while earlier mentions clip cleanly
            area.scrollTop = Math.min(96, Math.max(24, area.scrollHeight - area.clientHeight));
            area.dispatchEvent(new Event('scroll'));

            const marks = [...layer.querySelectorAll('.h3cm-mark')];
            const wrapStyle = getComputedStyle(wrap);
            const layerStyle = getComputedStyle(layer);

            return {
                painted: editor.promptMarks.painted,
                rawBannerInWrap: wrap.contains(rawBanner),
                triggerNoticeInWrap: wrap.contains(triggerNotice),
                rawBannerInContainer: editor.rawPromptEl.contains(rawBanner),
                triggerNoticeInContainer: editor.rawPromptEl.contains(triggerNotice),
                bannerHeight: bannerRect.height,
                noticeHeight: noticeRect.height,
                bannerAboveArea: bannerRect.bottom <= areaRect.top + 1,
                noticeAboveArea: noticeRect.bottom <= areaRect.top + 1,
                topDelta: Math.abs(layerRect.top - areaRect.top),
                leftDelta: Math.abs(layerRect.left - areaRect.left),
                widthDelta: Math.abs(layerRect.width - areaRect.width),
                heightDelta: Math.abs(layerRect.height - areaRect.height),
                wrapTopDelta: Math.abs(wrapRect.top - areaRect.top),
                wrapBottomDelta: Math.abs(wrapRect.bottom - areaRect.bottom),
                wrapOverflow: wrapStyle.overflow,
                layerOverflow: layerStyle.overflow,
                layerBoxSizing: layerStyle.boxSizing,
                scrollHeight: area.scrollHeight,
                clientHeight: area.clientHeight,
                areaScrollTop: area.scrollTop,
                layerScrollTop: layer.scrollTop,
                markCount: marks.length,
            };
        }''')
        assert raw['painted'] is True, f'Expected raw MentionLayer painted after reveal: {raw}'
        assert raw['rawBannerInWrap'] is False, raw
        assert raw['triggerNoticeInWrap'] is False, raw
        assert raw['rawBannerInContainer'] is True, raw
        assert raw['triggerNoticeInContainer'] is True, raw
        assert raw['bannerHeight'] > 0 and raw['noticeHeight'] > 0, raw
        assert raw['bannerAboveArea'] is True and raw['noticeAboveArea'] is True, raw
        assert raw['topDelta'] <= 1.0, f'Expected .h3cm-layer top == promptEl top within 1px: {raw}'
        assert raw['leftDelta'] <= 1.0, raw
        assert raw['widthDelta'] <= 1.0, raw
        assert raw['heightDelta'] <= 1.0, raw
        assert raw['wrapTopDelta'] <= 1.0 and raw['wrapBottomDelta'] <= 1.0, raw
        assert raw['wrapOverflow'] == 'visible', raw
        assert raw['layerOverflow'] != 'visible', raw
        assert raw['layerBoxSizing'] == 'border-box', raw
        assert raw['areaScrollTop'] > 0, f'Expected raw textarea to scroll: {raw}'
        assert abs(raw['layerScrollTop'] - raw['areaScrollTop']) <= 1.0, raw
        assert raw['markCount'] >= 4, raw

        page.locator('.h3ct-raw-prompt').first.screenshot(path=str(SCREENSHOT_DIR / 'mention_raw_banners.png'))

        assert not errors, f'Page errors occurred: {errors}'
        browser.close()
        print('PASS: mention_alignment.py verified all scenarios successfully.')


if __name__ == '__main__':
    main()
