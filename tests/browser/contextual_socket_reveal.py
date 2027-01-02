"""Isolated Playwright test for contextual socket reveal actions across Compact Inspector and Expanded Timeline."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import os
import sys

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE

ROOT = Path.cwd().resolve()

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
    page = browser.new_page(viewport=dict(width=1280, height=800))
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))

    def route(request):
        path = unquote(urlparse(request.request.url).path)
        if path == '/fixture':
            return request.fulfill(body=FIXTURE, content_type='text/html')
        if path == '/scripts/app.js':
            return request.fulfill(body='export const app=window.fixtureApp;', content_type='text/javascript')
        if path == '/scripts/api.js':
            return request.fulfill(
                body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};',
                content_type='text/javascript',
            )
        target = (ROOT / path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():
            return request.fulfill(body=target.read_text(encoding='utf-8'), content_type='text/javascript')
        return request.abort()

    page.route('**/*', route)
    page.goto('https://h3c.test/fixture')
    page.wait_for_function('window.ready===true')
    page.evaluate('showStudio()')

    # 1. Without host.revealOptionalSocket (read-only/headless fixture): zero reveal buttons rendered.
    page.evaluate("""() => {
      studio.setReferencesVisible(true);
      editor.promptReferencesDetails.open = true;
      editor.render();
      studio.refresh();
    }""")
    assert page.locator('[data-reveal-socket]:visible').count() == 0

    # 2. Wire host.revealOptionalSocket backed by real h3c_timeline_sockets.mjs on a mock node.
    page.evaluate("""async () => {
      const sockets = await import('/web/h3c_timeline_sockets.mjs');
      const node = {
        properties: {},
        inputs: [
          { name: 'clip', type: 'CLIP', link: 1 },
          { name: 'vae', type: 'VAE', link: 2 },
          { name: 'images.image1', type: 'IMAGE', link: null, shape: 7 },
          { name: 'audios.audio1', type: 'AUDIO', link: null, shape: 7 },
          { name: 'videos.video1', type: 'VIDEO', link: null, shape: 7 },
          { name: 'video_audios.video_audio1', type: 'AUDIO', link: null, shape: 7 },
          { name: 'still_recipe', type: 'H3C_STILL_RECIPE', link: null, shape: 7 },
          { name: 'still_image', type: 'IMAGE', link: null, shape: 7 },
          { name: 'story', type: 'H3C_STORY', link: null, shape: 7 },
          { name: 'text_generator', type: 'STRING', link: null, shape: 7 },
          { name: 'trigger_words', type: 'STRING', link: null, shape: 7 },
        ],
        addInput(name, type, extra = {}) { this.inputs.push({ name, type, link: null, ...extra }); },
        removeInput(index) { this.inputs.splice(index, 1); },
      };
      sockets.syncOptionalSockets(node);
      window._revealNode = node;
      window._revealSockets = sockets;
      window._revealed = [];
      window._triggerInfo = { wired: false, sourceTitle: '', tokens: '', tokensSource: null };
      editor.host.triggerWordsInfo = () => window._triggerInfo;
      editor.host.revealOptionalSocket = (group) => {
        window._revealed.push(group);
        sockets.revealOptionalSocket(node, group);
        return true;
      };
      editor.rawPrompt = true;
      editor.promptReferencesDetails.open = true;
      studio.setReferencesVisible(true);
      editor.render();
      studio.refresh();
    }""")

    # 2a. Slots References 2x2 grid shows all 4 reference groups when empty.
    slots_btns = page.locator('.h3cr-switches [data-reveal-socket]:visible')
    assert slots_btns.count() == 4
    assert [slots_btns.nth(i).get_attribute('data-reveal-socket') for i in range(4)] == [
        'images', 'audios', 'videos', 'video_audios',
    ]

    # 2b. Empty prompt chips hint shows inline reveal buttons for images, videos, video_audios, audios.
    chip_btns = page.locator('.h3ct-chips [data-reveal-socket]:visible')
    assert chip_btns.count() == 4
    assert [chip_btns.nth(i).get_attribute('data-reveal-socket') for i in range(4)] == [
        'images', 'videos', 'video_audios', 'audios',
    ]

    # 2c. Raw prompt unwired trigger_words row is compact single-line (<= 40px tall) and triggers revealOptionalSocket('trigger_words').
    raw_trigger_notice = page.locator('.h3ct-trigger-notice:visible')
    assert raw_trigger_notice.count() == 1
    raw_height = raw_trigger_notice.bounding_box()['height']
    assert raw_height <= 42, f'Expected compact single-line trigger_words row, got height={raw_height}'
    raw_trigger_notice.locator('[data-reveal-socket="trigger_words"]').click()
    assert page.evaluate('window._revealed.at(-1)') == 'trigger_words'
    assert page.evaluate('window._revealNode.inputs.map(i => i.name)') == ['clip', 'vae', 'trigger_words']

    # Capture Compact Inspector screenshot (Slots 2x2 grid + Clip Inspector Trigger words row + empty prompt chips)
    if screenshot_dir is not None:
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot_dir / 'contextual_reveal_compact.png'))

    # 2d. Partially wired state: connect one image -> Slots keeps Reveal audio, Reveal video, Reveal video audio.
    page.evaluate("""() => {
      editor.host.connected = () => ({
        images: [{ name: 'image1', title: 'hero.png' }],
        audios: [],
        videos: [],
        video_audios: [],
      });
      editor.render();
      studio.refresh();
    }""")
    partial_slots_btns = page.locator('.h3cr-switches [data-reveal-socket]:visible')
    assert [partial_slots_btns.nth(i).get_attribute('data-reveal-socket') for i in range(partial_slots_btns.count())] == [
        'audios', 'videos', 'video_audios',
    ]
    partial_slots_btns.locator('xpath=..').locator('[data-reveal-socket="audios"]').click()
    assert page.evaluate('window._revealed.at(-1)') == 'audios'
    assert 'audios.audio1' in page.evaluate('window._revealNode.inputs.map(i => i.name)')
    assert 'videos.video1' not in page.evaluate('window._revealNode.inputs.map(i => i.name)')

    # 2e. Structured prompt mode shows single-line unwired Reveal trigger_words row and switches to wired banner when connected.
    page.evaluate("""() => {
      editor.rawPrompt = false;
      editor.renderPrompt();
    }""")
    struct_notice = page.locator('.h3pf-trigger-notice:visible')
    assert struct_notice.count() == 1
    assert struct_notice.bounding_box()['height'] <= 42
    struct_notice.locator('[data-reveal-socket="trigger_words"]').click()
    assert page.evaluate('window._revealed.at(-1)') == 'trigger_words'

    # Mobile narrow viewport (375x812) keeps unwired trigger_words row single-line and non-overflowing.
    page.set_viewport_size(dict(width=375, height=812))
    page.wait_for_timeout(80)
    page.evaluate("studio.setMobilePage('clip'); studio.refresh();")
    page.wait_for_timeout(80)
    mobile_box = struct_notice.bounding_box()
    mobile_badge = struct_notice.locator('.h3pf-trigger-badge').bounding_box()
    mobile_btn = struct_notice.locator('[data-reveal-socket="trigger_words"]').bounding_box()
    assert mobile_box['height'] <= 56, f'Expected single-line mobile trigger row, got {mobile_box}'
    assert abs((mobile_badge['y'] + mobile_badge['height'] / 2) - (mobile_btn['y'] + mobile_btn['height'] / 2)) <= 4
    assert mobile_box['x'] + mobile_box['width'] <= 376, f'Mobile trigger row overflowed: {mobile_box}'
    page.set_viewport_size(dict(width=1280, height=800))
    page.wait_for_timeout(80)

    # Wiring trigger_words switches to wired banner and hides Reveal trigger_words button.
    page.evaluate("""() => {
      window._triggerInfo = { wired: true, sourceTitle: 'Lora Loader', tokens: 'film_grain', tokensSource: 'static' };
      editor._syncTriggerWordsNotice();
    }""")
    assert struct_notice.locator('[data-reveal-socket="trigger_words"]:visible').count() == 0
    assert 'film_grain' in struct_notice.inner_text()

    # 3. Expanded Timeline Floating Composer + Plug Popover parity.
    page.locator('button.h3cx-expand-track').click()
    page.wait_for_timeout(100)
    page.evaluate("editor.expandedTimeline.openClipComposer(0, null, editor.expandedTimeline.root);")
    page.wait_for_timeout(80)
    comp_btns = page.locator('.h3cet-comp-reveal [data-reveal-socket]:visible')
    assert [comp_btns.nth(i).get_attribute('data-reveal-socket') for i in range(comp_btns.count())] == [
        'audios', 'videos', 'video_audios',
    ]
    comp_btns.locator('xpath=..').locator('[data-reveal-socket="videos"]').click()
    assert page.evaluate('window._revealed.at(-1)') == 'videos'
    assert 'videos.video1' in page.evaluate('window._revealNode.inputs.map(i => i.name)')

    # Open Plug popover and verify reveal buttons are present and clickable.
    page.locator('.h3cet-p-ref-add').click()
    pop_btns = page.locator('.h3cet-pop-reveal [data-reveal-socket]:visible')
    assert [pop_btns.nth(i).get_attribute('data-reveal-socket') for i in range(pop_btns.count())] == [
        'audios', 'videos', 'video_audios',
    ]
    if screenshot_dir is not None:
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot_dir / 'contextual_reveal_expanded.png'))
    pop_btns.locator('xpath=..').locator('[data-reveal-socket="video_audios"]').click()
    assert page.evaluate('window._revealed.at(-1)') == 'video_audios'
    assert 'video_audios.video_audio1' in page.evaluate('window._revealNode.inputs.map(i => i.name)')

    assert not errors, f'Unexpected page errors: {errors}'
    browser.close()
    print('contextual_socket_reveal.py: PASS')
