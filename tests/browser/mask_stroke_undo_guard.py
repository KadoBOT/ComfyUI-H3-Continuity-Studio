"""Headless Chromium verification for scoped spatial mask stroke undo/redo and inline unsaved guard."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import json
import os

ROOT = Path.cwd().resolve()

FIXTURE = r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}</style></head><body><script>window.fixtureApp={registerExtension(){},ui:{settings:{getSettingValue:()=>false}},extensionManager:{dialog:{confirm:async()=>true}}};</script><script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON,stringifyJSON} from '/web/h3c_project.mjs';
import * as model from '/web/h3c_timeline_model.mjs';

const DOC = JSON.stringify({
  version: 1,
  prompt: '',
  requires: ['clip-edits-1'],
  settings: { width: 640, height: 360 },
  boxes: [
    {
      id: 'b1',
      frames: 90,
      exact: true,
      prompt: 'A lone actor stands in a moody corridor.',
      seed: 7,
      cut: false,
      patches: [
        {
          id: 'p_existing',
          kind: 'ai_chunk',
          in_frame: 0,
          out_frame: 24,
          prompt: 'Warm rim light.',
          audio_mode: 'keep_original',
          bypass: false,
        },
      ],
    },
  ],
});
const file = name => ({ filename: name, subfolder: 'h3_continuity', type: 'output' });
const STATUS = {
  ok: true,
  message: '',
  boxes: [
    { id: 'b1', status: 'done', video: { file: file('b1.mp4'), frames: 90, fps: 24 } },
  ],
};

window.showStudio = () => {
  let stored = DOC;
  let undoCount = 0;
  let redoCount = 0;
  let uploadCount = 0;
  const host = {
    read: () => stored,
    write: text => { stored = text; },
    context: () => 39,
    settings: () => ({ width: 640, height: 360, context_frames: 39 }),
    connected: () => ({ images: [], audios: [], videos: [], video_audios: [] }),
    viewUrl: f => `/view?filename=${f.filename}`,
    watch: () => ({ running: false }),
    runningBox: () => null,
    title: () => 'Mask Undo Guard',
    titleOf: id => id,
    changed() {},
    story: () => null,
    node: { id: 1, widgets: [], inputs: [] },
    hasVideo: () => true,
    queue: async () => {},
    sequenceName: () => 'mask-guard-fixture',
    prepareStillPrompts: async () => null,
    uploadPatchMask: async () => {
      uploadCount += 1;
      return { filename: `saved_mask_${uploadCount}.png`, subfolder: 'h3_previews', type: 'output' };
    },
  };
  const editor = new TimelineEditor(host);
  host.editor = editor;
  document.body.append(editor.root);
  host.history = new TimelineHistory({
    read: () => ({ timeline: parseJSON(stored), settings: {} }),
    identity: () => 'mask-guard',
    apply: value => { stored = stringifyJSON(value.timeline); editor.load(); },
    notify: () => {},
    group: () => null,
    flush: () => {},
  });
  host.undoStep = () => host.history.capture();
  host.undo = () => { undoCount += 1; return host.history.undo(); };
  host.redo = () => { redoCount += 1; return host.history.redo(); };
  host.history.capture();

  const studio = new Studio();
  studio.open(host);
  editor.setStatus(STATUS);
  editor.select(0);

  // Create a brand-new patch (recorded in timeline undo history!) so a leaked Ctrl+Z would delete it.
  model.addPatch(editor.state, 0, {
    id: 'p_new',
    kind: 'ai_chunk',
    in_frame: 30,
    out_frame: 60,
    prompt: 'Add subtle haze.',
    audio_mode: 'keep_original',
  });
  editor.commit();
  host.history.capture();

  studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_new' });
  studio.refresh();
  studio.patchInspector.openMaskEditor();
  studio.refresh();

  Object.assign(window, {
    editor,
    studio,
    host,
    stored: () => JSON.parse(stored),
    counts: () => ({ undoCount, redoCount, uploadCount }),
  });
  return true;
};
window.ready = true;
</script></body></html>'''


def run():
    screenshot_dir = os.environ.get('H3C_SCREENSHOT_DIR', '/tmp')
    with sync_playwright() as p:
        executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
        if not executable and Path('/usr/bin/google-chrome').is_file():
            executable = '/usr/bin/google-chrome'
        browser = p.chromium.launch(
            **({'executable_path': executable} if executable else {}),
            headless=True,
            args=['--no-sandbox', '--disable-gpu'],
        )
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))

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
        page.wait_for_function('window.ready === true')
        page.evaluate('showStudio()')
        settle = lambda: page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
        settle()

        overlay = page.locator('.h3cp-mask-overlay')
        undo_btn = overlay.get_by_role('button', name='Undo', exact=True)
        redo_btn = overlay.get_by_role('button', name='Redo', exact=True)
        clear_btn = overlay.get_by_role('button', name='Clear', exact=True)
        done_btn = overlay.get_by_role('button', name='Done', exact=True)
        unsaved_badge = overlay.locator('.h3cp-mask-unsaved')
        confirm_strip = overlay.locator('.h3cp-mask-confirm-strip')
        canvas = overlay.locator('.h3cp-mask-canvas')

        # 1. Initial toolbar state
        assert undo_btn.is_visible() and undo_btn.is_disabled(), 'Undo must be visible and disabled initially'
        assert redo_btn.is_visible() and redo_btn.is_disabled(), 'Redo must be visible and disabled initially'
        assert not unsaved_badge.is_visible(), 'Unsaved changes must be hidden initially'
        assert not confirm_strip.is_visible(), 'Confirmation strip must be hidden initially'

        # 2. Paint two strokes on the Stage mask canvas
        box = canvas.bounding_box()
        assert box is not None and box['width'] > 50 and box['height'] > 50
        page.mouse.move(box['x'] + box['width'] * 0.35, box['y'] + box['height'] * 0.50)
        page.mouse.down()
        page.mouse.move(box['x'] + box['width'] * 0.50, box['y'] + box['height'] * 0.45, steps=6)
        page.mouse.up()
        page.mouse.move(box['x'] + box['width'] * 0.55, box['y'] + box['height'] * 0.55)
        page.mouse.down()
        page.mouse.move(box['x'] + box['width'] * 0.65, box['y'] + box['height'] * 0.62, steps=6)
        page.mouse.up()
        settle()

        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 2
        assert undo_btn.is_enabled(), 'Undo must be enabled after painting'
        assert redo_btn.is_disabled(), 'Redo must remain disabled before undo'
        assert unsaved_badge.is_visible(), 'Unsaved changes must be visible while dirty'
        page.screenshot(path=str(Path(screenshot_dir) / 'mask_editor_toolbar.png'))

        # 3. Ctrl+Z undoes last stroke, enables Redo, and NEVER deletes newly created patch or calls host.undo()
        canvas.focus()
        page.keyboard.press('Control+z')
        settle()
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 1
        assert page.evaluate('studio.patchInspector._maskRedoStrokes.length') == 1
        assert redo_btn.is_enabled()
        assert page.evaluate('counts().undoCount') == 0, 'host.undo() must not run while mask editor is open'
        assert page.evaluate("stored().boxes[0].patches.some(p => p.id === 'p_new')"), 'Newly created patch must survive Ctrl+Z'

        # 4. Ctrl+Shift+Z and Ctrl+Y restore stroke
        page.keyboard.press('Control+Shift+Z')
        settle()
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 2
        page.keyboard.press('Control+z')
        settle()
        page.keyboard.press('Control+y')
        settle()
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 2

        # 5. Undo all strokes, then press Ctrl+Z again on empty stack -> still blocks Studio timeline undo
        page.keyboard.press('Control+z')
        page.keyboard.press('Control+z')
        settle()
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 0
        assert undo_btn.is_disabled()
        assert not unsaved_badge.is_visible()
        page.keyboard.press('Control+z')
        settle()
        assert page.evaluate('counts().undoCount') == 0, 'Ctrl+Z on empty stack must still block host.undo()'
        assert page.evaluate("stored().boxes[0].patches.some(p => p.id === 'p_new')"), 'Newly created patch must still exist'

        # 6. Apply preset, Clear, then Undo restores cleared stroke
        overlay.get_by_role('button', name='Center', exact=True).click()
        settle()
        clear_btn.click()
        settle()
        assert page.evaluate("studio.patchInspector._maskStrokes.at(-1)?.tool === 'clear'")
        undo_btn.click()
        settle()
        assert page.evaluate("studio.patchInspector._maskStrokes.at(-1)?.tool === 'rect'")

        # 7. Clicking Done while dirty reveals inline confirmation strip with Save and close, Discard, Keep editing
        done_btn.click()
        settle()
        assert confirm_strip.is_visible(), 'Clicking Done while dirty must open inline confirmation strip'
        assert overlay.get_by_role('button', name='Save and close', exact=True).is_visible()
        assert overlay.get_by_role('button', name='Discard', exact=True).is_visible()
        assert overlay.get_by_role('button', name='Keep editing', exact=True).is_visible()
        assert page.evaluate('studio.patchInspector._maskOverlayEl.contains(document.activeElement)'), 'Focus must remain inside mask overlay'
        page.screenshot(path=str(Path(screenshot_dir) / 'mask_editor_unsaved_guard.png'))

        # 8. Keep editing dismisses strip without losing strokes
        overlay.get_by_role('button', name='Keep editing', exact=True).click()
        settle()
        assert not confirm_strip.is_visible()
        assert page.evaluate('studio.patchInspector._maskOpen') is True
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 1

        # 9. Pressing Escape while dirty opens strip; Save and close uploads PNG and closes
        page.keyboard.press('Escape')
        settle()
        assert confirm_strip.is_visible()
        overlay.get_by_role('button', name='Save and close', exact=True).click()
        page.wait_for_function('studio.patchInspector._maskOpen === false', timeout=3000)
        assert page.evaluate('counts().uploadCount') == 1

        # 10. Patch switch while dirty opens confirmation strip; Discard completes switch
        page.evaluate('studio.patchInspector.openMaskEditor()')
        settle()
        overlay.get_by_role('button', name='Left half', exact=True).click()
        settle()
        page.evaluate("studio.inspect({ kind: 'patch', boxId: 'b1', patchId: 'p_existing' })")
        settle()
        assert confirm_strip.is_visible(), 'Patch switch while dirty must open confirmation strip'
        assert page.evaluate("studio.inspectorTarget.patchId === 'p_new'")
        overlay.get_by_role('button', name='Discard', exact=True).click()
        settle()
        assert page.evaluate('studio.patchInspector._maskOpen') is False
        assert page.evaluate("studio.inspectorTarget.patchId === 'p_existing'")
        assert page.evaluate('studio.patchInspector._maskStrokes.length') == 0

        assert not errors, f'Unexpected page errors: {errors}'
        browser.close()
    print(json.dumps({'ok': True, 'screenshots': ['mask_editor_toolbar.png', 'mask_editor_unsaved_guard.png']}))


if __name__ == '__main__':
    run()
