"""Isolated Playwright test for Studio live capability gating on unwired starter workflows."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE

ROOT = Path.cwd().resolve()

with sync_playwright() as p:
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or '/usr/bin/google-chrome'
    browser = p.chromium.launch(
        executable_path=executable,
        headless=True,
        args=['--no-sandbox', '--disable-gpu'],
    )
    page = browser.new_page(viewport=dict(width=1440, height=900))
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

    # 1. Starter unwired desktop layout: References sidebar collapsed, optional tabs tucked in + Tools.
    assert page.evaluate('studio.referencesVisible') is False
    assert page.locator('.h3cx-library').is_hidden()
    assert page.get_by_role('tab', name='Viewer', exact=True).is_visible()
    assert page.locator('.h3cx-library-nav [role=tab]:visible').count() == 1
    assert page.locator('.h3cx-tools-btn').is_visible()
    assert page.locator('.h3cx-tools-btn').inner_text().strip() == '+ Tools'
    assert page.locator('.h3ct-panel-tabs [role=tab]', has_text='Still shots').is_hidden()

    # 2. Keyboard open (+ Tools ArrowDown), navigate menu, open Story, verify active cue and focus restore.
    tools_btn = page.locator('.h3cx-tools-btn')
    tools_btn.focus()
    tools_btn.press('ArrowDown')
    assert page.locator('#h3cx-tools-menu').is_visible()
    assert page.evaluate('document.activeElement?.dataset?.tool') == 'story'
    assert 'Connect socket or AI API' in page.locator('#h3cx-tools-menu').inner_text()
    page.locator('#h3cx-tools-menu [data-tool="story"]').click()
    assert page.evaluate('studio.focusPage') == 'story'
    assert tools_btn.inner_text().strip() == '+ Tools · Story'
    assert tools_btn.get_attribute('aria-current') == 'page'

    # Returning to Viewer via Escape restores focus to + Tools button.
    page.keyboard.press('Escape')
    assert page.evaluate('studio.focusPage') is None
    assert page.evaluate('document.activeElement === studio.toolsMenuButton') is True
    assert tools_btn.inner_text().strip() == '+ Tools'

    # 2b. Tablet width (760x900): portaled #h3cx-tools-menu stays unclipped above .h3cx-bar overflow-x:auto.
    page.set_viewport_size(dict(width=760, height=900))
    page.wait_for_timeout(100)
    tools_btn.click()
    assert page.locator('#h3cx-tools-menu').is_visible()
    tablet_metrics = page.evaluate("""() => {
      const menu = document.getElementById('h3cx-tools-menu');
      const rect = menu.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
      return {
        parentIsRoot: menu.parentElement === studio.root,
        width: rect.width,
        height: rect.height,
        top: rect.top,
        bottom: rect.bottom,
        left: rect.left,
        right: rect.right,
        hitInsideMenu: Boolean(hit && (hit === menu || menu.contains(hit))),
      };
    }""")
    assert tablet_metrics['parentIsRoot'] is True, tablet_metrics
    assert tablet_metrics['height'] >= 100 and tablet_metrics['right'] <= 760, tablet_metrics
    assert tablet_metrics['hitInsideMenu'] is True, tablet_metrics
    page.keyboard.press('Escape')
    page.set_viewport_size(dict(width=1440, height=900))
    page.wait_for_timeout(100)

    # 3. Explicit openStillTarget keeps Still shots tab visible & active on unwired host.
    page.evaluate("editor.openStillTarget('a1', {kind: 'first'})")
    assert page.evaluate("editor.activeTab") == 'still'
    assert page.locator('.h3ct-panel-tabs [role=tab]', has_text='Still shots').is_visible()
    page.get_by_role('tab', name='Clip', exact=True).click()
    assert page.locator('.h3ct-panel-tabs [role=tab]', has_text='Still shots').is_hidden()

    # 4. Wiring sockets promotes tabs, hides + Tools, and auto-opens References sidebar.
    page.evaluate("""() => {
      editor.host.connected = () => ({images: [{name: 'image1', title: 'hero.png'}], audios: [], videos: [], video_audios: []});
      editor.host.hasTextGenerator = () => true;
      editor.host.hasStillImageInput = () => true;
      studio.refresh();
    }""")
    assert page.locator('.h3cx-tools-wrap').is_hidden()
    assert page.get_by_role('tab', name='Story', exact=True).is_visible()
    assert page.get_by_role('tab', name='Cast', exact=True).is_visible()
    assert page.get_by_role('tab', name='References', exact=True).is_visible()
    assert page.locator('.h3cx-library').is_visible()
    assert page.locator('.h3ct-panel-tabs [role=tab]', has_text='Still shots').is_visible()

    # 5. Mobile 390x844 has 0px horizontal overflow and hides + Tools wrapper.
    page.set_viewport_size(dict(width=390, height=844))
    page.wait_for_timeout(100)
    overflow = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
    assert overflow <= 0, f'Unexpected horizontal overflow on mobile: {overflow}px'
    assert page.locator('.h3cx-tools-wrap').is_hidden()

    assert not errors, errors
    print(json.dumps(dict(starter='pass', tools_menu='pass', still_opt_in='pass', promotion='pass', mobile_overflow=overflow, errors=errors)))
    browser.close()
