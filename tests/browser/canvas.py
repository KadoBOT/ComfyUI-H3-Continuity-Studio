"""Canvas in a real browser, on an isolated fixture host (no live endpoints, no generation): the first-film walk,
a film with cards and wires, the switch to Classic and back with the selection and Undo carried over, and the phone
list. Screenshots go to .tmp/canvas-*.png. Run: uv run --with playwright python tests/browser/canvas.py"""
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs
from playwright.sync_api import sync_playwright
import json
import os
import re
import struct
import sys
import zlib

ROOT = Path.cwd().resolve()
OUT = ROOT / '.tmp'
OUT.mkdir(exist_ok=True)


def png(seed, width=320, height=180):
    """A small two-tone picture, different for each name, so cards and thumbnails are told apart."""
    hue = sum(seed.encode()) % 6
    tones = [(214, 132, 72), (84, 142, 196), (96, 170, 128), (186, 104, 150), (200, 176, 92), (120, 124, 190)][hue]
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            shade = 0.35 + 0.65 * (1 - y / height) * (0.6 + 0.4 * x / width)
            disc = (x - width * 0.62) ** 2 + (y - height * 0.45) ** 2 < (height * 0.22) ** 2
            rows.extend(int(min(255, channel * (1.25 if disc else shade))) for channel in tones)
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes(rows), 6)) + chunk(b'IEND', b''))


FIXTURE = r'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}</style></head><body><script>window.fixtureApp={registerExtension(){},ui:{settings:{getSettingValue:()=>false}},extensionManager:{dialog:{confirm:async()=>true}}};</script><script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {studio, studioIfBuilt} from '/web/h3c_studio.mjs';
import {canvas, canvasIfBuilt} from '/web/h3c_canvas.mjs';
import {interfaceFor, rememberInterface, rememberedInterface, shownShell} from '/web/h3c_shells.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON, stringifyJSON} from '/web/h3c_project.mjs';
import {isStarterBlankTimeline} from '/web/h3c_timeline_model.mjs';
const file = (name) => ({filename: name, subfolder: 'h3_continuity', type: 'output'});
const FILMS = {
  blank: {doc: {version: 1, prompt: '', boxes: [{id: 'a1', frames: 96, prompt: '', seed: 1, memory: 'scene'}]}, status: {ok: true, message: '', boxes: [{id: 'a1', status: 'next'}]}},
  rich: {doc: {version: 1, prompt: '', boxes: [
    {id: 'a1', frames: 96, prompt: 'Mara steps off the night tram into the rain, neon on the wet street. @image1', seed: 11, first: 'image2', memory: 'scene'},
    {id: 'b2', frames: 120, prompt: 'She crosses to the noodle bar and shakes out her coat. @image1', seed: 12, memory: 'scene'},
    {id: 'c3', frames: 96, prompt: 'Inside, the cook looks up from the steam.', seed: 13, cut: true, memory: 'scene'},
    {id: 'd4', frames: 96, prompt: 'Morning. The same street, empty and dry.', seed: 14, cut: true, new_scene: true, memory: 'scene'},
    {id: 'e5', frames: 72, prompt: '', seed: 15, memory: 'scene'}],
    pictures: [{slot: 'image1', file: 'mara.png'}, {slot: 'image2', file: 'street.png'}, {slot: 'image3', file: 'bar.png'}],
    bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: ['image1'], description: 'Late twenties, short dark hair, yellow raincoat.', looks: []},
      {id: 'e2', kind: 'place', name: 'Noodle bar', pictures: [], description: 'A narrow counter under paper lanterns.', looks: []}], next: 3}},
    casts: {a1: {'1': 'e1'}, b2: {'1': 'e1', '2': 'e2'}, c3: {'1': 'e2'}},
    status: {ok: true, message: '', boxes: [
      {id: 'a1', status: 'done', video: {file: file('a1.mp4'), frames: 96, fps: 24}, thumb: file('a1.png')},
      {id: 'b2', status: 'done', video: {file: file('b2.mp4'), frames: 120, fps: 24}, thumb: file('b2.png')},
      {id: 'c3', status: 'outdated', video: {file: file('c3.mp4'), frames: 96, fps: 24}, thumb: file('c3.png')},
      {id: 'd4', status: 'next'}, {id: 'e5', status: 'pending'}],
      video_export: {mode: 'preview', can_build: true, ready: false}}},
  wave: {doc: {version: 1, prompt: '', boxes: [
    {id: 'a1', frames: 96, prompt: 'Mara waits under the station clock.', seed: 21, memory: 'scene'},
    {id: 'b2', frames: 96, prompt: 'She checks her watch and looks down the platform.', seed: 22, memory: 'scene'},
    {id: 'c3', frames: 96, prompt: 'The train pulls in, windows lit.', seed: 23, cut: true, memory: 'scene'}],
    bible: {entities: [{id: 'e1', kind: 'character', name: 'Mara', pictures: [], description: 'Late twenties, short dark hair.', looks: []}], next: 2}},
    casts: {a1: {'1': 'e1'}, b2: {'1': 'e1'}},
    status: {ok: true, message: '', full_video: file('wave.mp4'), boxes: [
      {id: 'a1', status: 'done', video: {file: file('a1.mp4'), frames: 96, fps: 24}, thumb: file('a1.png')},
      {id: 'b2', status: 'done', video: {file: file('b2.mp4'), frames: 96, fps: 24}, thumb: file('b2.png')},
      {id: 'c3', status: 'done', video: {file: file('c3.mp4'), frames: 96, fps: 24}, thumb: file('c3.png')}]}},
};
window.showFilm = (name, {remember = null} = {}) => {
  localStorage.clear();
  if (remember) localStorage.setItem('h3c.interface', remember);
  for (const open of [studioIfBuilt(), canvasIfBuilt()]) open?.close();
  document.querySelector('.h3ct-root')?.remove();
  const film = FILMS[name], doc = structuredClone(film.doc);
  for (const [id, cast] of Object.entries(film.casts ?? {})) doc.boxes.find((box) => box.id === id).cast = cast;
  let stored = JSON.stringify(doc), status = structuredClone(film.status), running = null, size = [512, 512];
  const queued = [], pictures = () => (parseJSON(stored).pictures ?? []);
  const shell = () => shownShell({canvas: canvasIfBuilt(), classic: studioIfBuilt()});
  const host = {read: () => stored, write: (text) => { stored = text; }, context: () => 39,
    settings: () => ({width: size[0], height: size[1], context_frames: 39}),
    timelineSize: () => [...size], setSize: (width, height) => { size = [width, height]; },
    setting: (key) => key === 'context_frames' ? {value: 39, values: [22, 39, 90, 141], locked: false} : key === 'carry_audio' ? {value: true, values: [true, false], locked: false} : null,
    setSetting: () => true,
    connected: () => ({images: pictures().map(({slot, file: name}) => ({name: slot, title: name.replace(/\.\w+$/, ''), preview: `/view?filename=${name}`, studio: true})),
      audios: [], videos: [], video_audios: []}),
    viewUrl: (item) => `/view?filename=${item.filename ?? item.file?.filename}`,
    watch: () => ({running: running != null, turn: false}), runningBox: () => running, title: () => name === 'blank' ? 'Untitled film' : 'Night tram',
    titleOf: (id) => id, changed() {}, story: () => null, node: {id: 1, widgets: [], inputs: []}, hasVideo: () => true,
    sequenceName: () => `fixture_${name}`, projectId: `fixture-${name}`, prepareStillPrompts: async () => null,
    progress: () => running != null ? `Clip ${running} · step 6 of 20` : '', stop: async () => { running = null; shell().refresh(); },
    takes: async (action, body) => action !== 'list' ? {ok: true} : {ok: true, busy: false, bridge: null, box: {warnings: [], takes: [],
      in_use: status.boxes.find((made) => made.id === body.box)?.video ? {created: `2026-01-0${queued.length + 1}T00:00:00`, seed: 1} : null}},
    uploadPicture: async (upload) => ({file: upload.name}),
    bible: async (body) => body.action === 'assign' ? {ok: false, error: 'The fixture has no Cast service.'} : {ok: true, bible: body.bible, prompts: {}, casts: {}},
    buildVideo: async () => ({ok: true}),
    queue: async (count, box, bridge, receipt, layer) => {
      queued.push(bridge ? [count, null, 'bridge'] : layer ? [count, box, 'video'] : [count, box]);
      if (bridge || layer) return;
      running = box;
      setTimeout(() => {
        running = null;
        const id = parseJSON(stored).boxes[box - 1].id;
        status = {...status, boxes: parseJSON(stored).boxes.map((item) => item.id === id
          ? {id, status: 'done', video: {file: file(`${id}-${queued.length}.mp4`), frames: item.frames, fps: 24}, thumb: file(`${id}-${queued.length}.png`)}
          : status.boxes.find((made) => made.id === item.id) ?? {id: item.id, status: 'pending'})};
        editor.setStatus(status);
        shell().refresh();
      }, 500);
      shell().refresh();
    }};
  const editor = new TimelineEditor(host);
  host.editor = editor;
  host.core = editor.core;
  document.body.append(editor.root);
  host.savedBar = Object.assign(document.createElement('span'), {textContent: 'Saved'});
  editor.root.append(host.savedBar);
  host.history = new TimelineHistory({read: () => ({timeline: parseJSON(stored), settings: {}}), identity: () => name,
    apply: (value) => { stored = stringifyJSON(value.timeline); editor.load(); shell().refresh(); },
    notify: () => shell().refreshHistory(), group: () => null, flush: () => editor.core.flushTyping()});
  host.undoStep = () => host.history.capture();
  host.changed = () => host.history.capture();
  host.undo = () => host.history.undo();
  host.redo = () => host.history.redo();
  host.jumpHistory = (index) => host.history.restore(index);
  // The node host's openStudio() and switchInterface(), as web/h3c_timeline.js has them.
  host.openStudio = (page, options) => {
    const which = interfaceFor({page, asked: options?.interface, remembered: rememberedInterface(localStorage),
      blank: isStarterBlankTimeline(editor.state, (box) => editor.statusOf(box))});
    const other = which === 'canvas' ? studioIfBuilt() : canvasIfBuilt();
    if (other && !other.root.hidden) other.close();
    const shown = which === 'canvas' ? canvas() : studio();
    if (page == null || options?.interface === which) rememberInterface(localStorage, which);
    shown.open(host, which === 'canvas' ? undefined : page, options);
  };
  host.switchInterface = (which, {page} = {}) => {
    const shown = shell();
    if (shown.host !== host || shown.root.hidden || (shown.kind === which && page == null)) return;
    editor.core.flushTyping();
    const box = editor.core.box()?.id ?? null, index = editor.core.selected;
    shown.close();
    for (const view of [studioIfBuilt(), canvasIfBuilt()]) {
      const snapshot = view?.remembered?.host === host ? view.remembered.snapshot : null;
      if (!snapshot) continue;
      if (snapshot.selectedBoxId !== box && 'inspectorTarget' in snapshot) snapshot.inspectorTarget = {kind: 'clip', box};
      Object.assign(snapshot, {selectedBoxId: box, selectedIndex: index});
      if ('card' in snapshot) snapshot.card = null;
    }
    if (which === 'classic') editor.render?.();
    host.openStudio(page, {interface: which, link: false});
  };
  editor.setStatus(status);
  host.history.capture(true);
  host.openStudio();
  shell().refresh();
  // The node asks for the status again after every edit; the fixture does it when a walk asks.
  const restatus = () => {
    const made = new Map(status.boxes.map((item) => [item.id, item]));
    status = {...status, boxes: parseJSON(stored).boxes.map((item) => made.get(item.id) ?? {id: item.id, status: 'pending'})};
    editor.setStatus(status);
    shell().refresh();
  };
  Object.assign(window, {host, editor, shell, stored: () => JSON.parse(stored), queued, restatus});
  return shell().kind;
};
window.ready = true;
</script></body></html>'''

checks = {}
errors = []


def check(name, ok):
    checks[name] = bool(ok)
    if not ok:
        print(f'FAILED: {name}')


with sync_playwright() as p:
    executable = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    chrome = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
    if not executable and chrome.is_file():
        executable = str(chrome)
    browser = p.chromium.launch(**({'executable_path': executable} if executable else {}), headless=True, args=['--disable-gpu'])

    def route(request):
        url = urlparse(request.request.url)
        path = unquote(url.path)
        if path == '/fixture':
            return request.fulfill(body=FIXTURE, content_type='text/html')
        if path == '/scripts/app.js':
            return request.fulfill(body='export const app=window.fixtureApp;', content_type='text/javascript')
        if path == '/scripts/api.js':
            return request.fulfill(body='export const api={apiURL:path=>path,addEventListener(){},fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};', content_type='text/javascript')
        if path == '/view':
            name = parse_qs(url.query).get('filename', [''])[0]
            if name.endswith('.png'):
                return request.fulfill(body=png(name), content_type='image/png')
            return request.fulfill(status=404, body='')
        target = (ROOT / path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():
            return request.fulfill(body=target.read_text(encoding='utf-8'), content_type='text/javascript')
        return request.abort()

    def open_page(width, height):
        page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=1)
        page.on('pageerror', lambda error: errors.append(f'{width}px: {error}'))
        page.on('dialog', lambda dialog: dialog.accept())
        page.on('console', lambda message: errors.append(f'{width}px console: {message.text}') if message.type == 'error' and 'Failed to load resource' not in message.text else None)
        page.route('**/*', route)
        page.goto('https://h3c.test/fixture')
        page.wait_for_function('window.ready===true')
        return page

    def settle(page, ms=120):
        page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        page.wait_for_timeout(ms)

    def menu_item(page, word):
        return page.locator('.h3cv-menu:visible button', has=page.locator('.h3cv-menu-word', has_text=re.compile(f'^{re.escape(word)}$')))

    def shot(page, name):
        settle(page)
        page.screenshot(path=str(OUT / f'canvas-{name}.png'))

    # Desktop: the first film
    page = open_page(1440, 900)
    check('a blank film opens in Canvas', page.evaluate("showFilm('blank')") == 'canvas')
    shot(page, 'desktop-1-empty')
    check('the empty board asks what happens first', page.locator('.h3cv-empty:visible h2').inner_text() == 'What happens first?')
    page.get_by_role('button', name='Write the first clip').first.click()
    settle(page)
    check('the prompt has the cursor', page.evaluate("document.activeElement === shell().panel.prompt"))
    page.keyboard.type('A red fox trots across a snowy road at dawn, breath steaming.')
    settle(page)
    check('typing is saved', page.evaluate("stored().boxes[0].prompt") == 'A red fox trots across a snowy road at dawn, breath steaming.')
    shot(page, 'desktop-2-written')
    check('Next offers to generate', page.locator('.h3cv-next').inner_text() == 'Generate clip 1')
    page.locator('.h3cv-next').click()
    settle(page)
    check('one take is queued for clip 1', page.evaluate('queued') == [[1, 1]])
    check('Next says it is generating', page.locator('.h3cv-next').inner_text() == 'Generating clip 1…')
    check('Stop shows while generating', page.locator('.h3cv-bar .h3cv-danger:visible').count() == 1)
    shot(page, 'desktop-3-generating')
    page.wait_for_selector('.h3cv-decide:visible')
    shot(page, 'desktop-4-take-landed')
    check('the landed take asks Keep or Try again', page.locator('.h3cv-decide:visible button').all_inner_texts() == ['Keep take 1', 'Try again'])
    before = page.evaluate('JSON.stringify(stored())')
    page.get_by_role('button', name='Keep take 1').click()
    settle(page)
    check('Keep writes nothing', page.evaluate('JSON.stringify(stored())') == before)
    check('Next offers what happens next', page.locator('.h3cv-next').inner_text() == 'Add what happens next')
    page.locator('.h3cv-next').click()
    settle(page)
    shot(page, 'desktop-5-next-menu')
    menu_item(page, 'Cut').click()
    settle(page)
    check('a second clip joined as a Cut', page.evaluate("stored().boxes.length === 2 && stored().boxes[1].cut === true && !stored().boxes[1].new_scene"))
    check('the new clip is selected, ready to describe', page.evaluate("editor.core.selected === 1 && document.activeElement === shell().panel.prompt"))
    page.keyboard.type('Close on its paws in the snow.')
    shot(page, 'desktop-6-two-clips')

    # Desktop: a film with cards, wires, tags and memory
    check('a film with content opens in Classic when nothing is remembered', page.evaluate("showFilm('rich')") == 'classic')
    check('Classic carries the switch', page.locator('.h3cx-bar .h3cs-switch:visible button').all_inner_texts() == ['Canvas', 'Classic'])
    shot(page, 'desktop-7-classic-switch')
    page.evaluate("editor.select(2)")
    page.locator('.h3cx-bar .h3cs-switch button', has_text='Canvas').click()
    settle(page, 400)
    check('the switch opens Canvas', page.evaluate("shell().kind") == 'canvas')
    check('the clip selected in Classic is selected in Canvas', page.locator('.h3cv-clip[aria-current="true"] .h3cv-num').inner_text() == '3')
    check('five clips and four joins', page.locator('.h3cv-clip').count() == 5 and page.locator('.h3cv-layer .h3cv-join').all_inner_texts() == ['Extend', 'Cut', 'New scene', 'Extend'])
    check('cards for the character, the place and the pictures', page.locator('.h3cv-card').count() >= 4)
    check('wires are drawn', page.locator('.h3cv-wires path.h3cv-wire-plug').count() >= 4 and page.locator('.h3cv-wires path.h3cv-wire-memory').count() >= 1)
    shot(page, 'desktop-8-board')
    text_before = page.evaluate('JSON.stringify(stored())')
    page.locator('.h3cv-clip').nth(1).click()
    settle(page)
    shot(page, 'desktop-9-clip-panel')
    check('selecting writes nothing', text_before == page.evaluate('JSON.stringify(stored())'))
    page.locator('.h3cv-layer .h3cv-join').nth(0).click()
    settle(page)
    shot(page, 'desktop-10-join-menu')
    menu_item(page, 'New scene').click()
    settle(page)
    check('the join changed through the menu', page.evaluate("stored().boxes[1].cut === true && stored().boxes[1].new_scene === true"))
    check('Undo is offered after a change', page.locator('.h3cv-history').first.is_enabled())
    page.locator('.h3cv-card', has_text='Mara').first.click()
    settle(page)
    shot(page, 'desktop-11-character-panel')
    check('the character panel names its clips', page.locator('.h3cv-panel .h3cv-plugs:visible li').count() == 5)

    # The pointer: zoom, pan, drag a card onto a clip, drag a clip along the line
    page.locator('.h3cv-zoom button', has_text='Fit').click()
    settle(page, 400)
    fitted = page.evaluate("shell().view.view.z")
    boxes = [page.locator('.h3cv-clip').nth(i).bounding_box() for i in range(5)]
    check('Fit shows the whole line', fitted < 1 and boxes[0]['x'] >= 44 and boxes[4]['x'] + boxes[4]['width'] <= 1440 - 300)
    shot(page, 'desktop-14-fit')
    before = page.evaluate("shell().view.view.x")
    stage = page.locator('.h3cv-stage').bounding_box()
    page.mouse.move(stage['x'] + 40, stage['y'] + stage['height'] - 120)
    page.mouse.down()
    page.mouse.move(stage['x'] + 140, stage['y'] + stage['height'] - 120, steps=5)
    page.mouse.up()
    settle(page)
    check('dragging the background pans', abs(page.evaluate("shell().view.view.x") - before - 100) < 2)
    card = page.locator('.h3cv-card', has_text='bar').last.bounding_box()
    target = page.locator('.h3cv-clip').nth(3).bounding_box()
    page.mouse.move(card['x'] + card['width'] / 2, card['y'] + card['height'] / 2)
    page.mouse.down()
    page.mouse.move(target['x'] + target['width'] / 2, target['y'] + target['height'] / 2, steps=8)
    shot(page, 'desktop-15-dragging-card')
    page.mouse.up()
    settle(page)
    check('a card dropped on a clip is plugged into it', '@image3' in page.evaluate("stored().boxes[3].prompt"))
    first = page.locator('.h3cv-clip').nth(0).bounding_box()
    third = page.locator('.h3cv-clip').nth(2).bounding_box()
    page.mouse.move(first['x'] + first['width'] / 2, first['y'] + 12)
    page.mouse.down()
    page.mouse.move(third['x'] + third['width'] * 0.8, third['y'] + 12, steps=10)
    shot(page, 'desktop-16-dragging-clip')
    page.mouse.up()
    settle(page)
    check('a clip dragged along the line moves', [b['id'] for b in page.evaluate("stored().boxes")][:3] == ['b2', 'c3', 'a1'])
    page.evaluate("host.undo(); host.undo()")
    settle(page)
    check('Undo puts the line back', [b['id'] for b in page.evaluate("stored().boxes")][:3] == ['a1', 'b2', 'c3'] and '@image3' not in page.evaluate("stored().boxes[3].prompt"))
    page.locator('.h3cv-zoom button', has_text='100').click() if page.locator('.h3cv-zoom button', has_text='100').count() else page.evaluate("shell().view.home()")
    settle(page, 300)

    # Sections: Classic's structured form, inside Canvas's panel
    page.locator('.h3cv-clip').nth(1).click()
    settle(page)
    page.locator('.h3cv-panel .h3cv-link', has_text='Sections').click()
    settle(page, 300)
    check('Sections shows the structured form in the panel', page.locator('.h3cv-form-slot:visible *').count() > 3)
    shot(page, 'desktop-17-sections')
    page.locator('.h3cv-panel .h3cv-link:visible').first.click()
    settle(page)
    check('and hands it back', page.locator('.h3cv-form-slot:visible *').count() == 0 and page.locator('.h3cv-panel textarea:visible').count() >= 1)

    # The project name opens the library
    page.locator('.h3cv-name').click()
    settle(page, 300)
    shot(page, 'desktop-18-library')
    page.keyboard.press('Escape')
    settle(page)
    check('Escape closes the library, not Canvas', page.evaluate("shell().kind === 'canvas' && !shell().root.hidden"))

    # Switching mid-edit: typing is kept, the selection and Undo carry over
    page.locator('.h3cv-clip').nth(4).click()
    settle(page)
    page.locator('.h3cv-panel textarea:visible').first.click()
    page.keyboard.type('She pays and leaves.')
    page.locator('.h3cv-bar .h3cs-switch button', has_text='Classic').click()
    settle(page, 400)
    check('switching mid-typing opens Classic', page.evaluate("shell().kind") == 'classic')
    check('the typing was saved by the switch', page.evaluate("stored().boxes[4].prompt") == 'She pays and leaves.')
    check('Classic has the same clip selected', page.evaluate("editor.core.selected") == 4)
    shot(page, 'desktop-12-classic-after-switch')
    page.evaluate("host.undo()")
    settle(page)
    check('Undo in Classic takes back what Canvas typed', page.evaluate("stored().boxes[4].prompt") == '')
    page.evaluate("host.undo()")
    settle(page)
    check('and then the join Canvas changed', page.evaluate("!stored().boxes[1].cut"))
    page.locator('.h3cx-bar .h3cs-switch button', has_text='Canvas').click()
    settle(page, 400)
    check('back in Canvas the join reads Extend again', page.locator('.h3cv-layer .h3cv-join').all_inner_texts() == ['Extend', 'Cut', 'New scene', 'Extend'])
    check('Redo is offered in Canvas', page.locator('.h3cv-history').nth(1).is_enabled())
    check('the choice is remembered', page.evaluate("localStorage.getItem('h3c.interface')") == 'canvas')

    # Switching while a clip generates: allowed, and the take lands in whichever view is on screen
    page.locator('.h3cv-clip').nth(3).get_by_role('button', name='Generate').click()
    settle(page)
    check('clip 4 is generating', page.evaluate("host.runningBox()") == 4 and page.locator('.h3cv-next').inner_text().startswith('Generating clip 4'))
    page.locator('.h3cv-bar .h3cs-switch button', has_text='Classic').click()
    settle(page, 200)
    check('switching mid-generation opens Classic', page.evaluate("shell().kind === 'classic' && host.runningBox() === 4"))
    page.wait_for_function("host.runningBox() == null")
    settle(page, 200)
    page.locator('.h3cx-bar .h3cs-switch button', has_text='Canvas').click()
    settle(page, 400)
    check('back in Canvas clip 4 is done', 'Done' in page.locator('.h3cv-clip').nth(3).inner_text())
    check('no Keep question for a take that landed elsewhere', page.locator('.h3cv-decide:visible').count() == 0)

    # What Classic had and Canvas now has: film settings, Generate all, remembering, several takes, a bridge,
    # another video of a clip, a join that plays, a voice, and the door to the picture generator
    check('the parity film opens in Canvas', page.evaluate("showFilm('wave', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)
    page.locator('.h3cv-settings-open').click()
    settle(page)
    check('Film settings opens with the picture size', page.evaluate("shell().settings.dialog.open && shell().settings.width.value === '512'"))
    shot(page, 'desktop-19-film-settings')
    page.evaluate("shell().settings.dialog.close()")
    page.locator('.h3cv-clip').nth(1).click()
    settle(page)
    check('the clip panel offers several takes at once', page.locator('.h3cv-take-count:visible option').count() >= 2)
    page.locator('.h3cv-panel select[aria-label="Remembering"]').select_option('selected')
    settle(page)
    check('Remembering is set and shows its moments', page.evaluate("stored().boxes[1].memory") == 'selected' and page.locator('.h3cv-moments:visible').count() == 1)
    page.evaluate("document.querySelector('.h3cv-moments').scrollIntoView({block: 'center'})")
    shot(page, 'desktop-20-remembering')
    page.locator('.h3cv-panel select[aria-label="Remembering"]').select_option('scene')
    settle(page)
    page.evaluate('restatus()')
    settle(page)
    page.locator('.h3cv-layer .h3cv-join').nth(1).click()
    settle(page)
    shot(page, 'desktop-21-join-menu-bridge')
    check('the join menu offers a bridge and to play the join', menu_item(page, 'Add a bridge').is_enabled() and menu_item(page, 'Play this join').is_enabled())
    menu_item(page, 'Add a bridge').click()
    settle(page)
    check('a bridge is added into clip 3', page.evaluate("stored().bridges?.length === 1 && stored().bridges[0].before === 'c3'"))
    check('the join shows its bridge', page.locator('.h3cv-layer .h3cv-join.h3cv-bridged').count() == 1)
    page.evaluate('restatus()')
    settle(page)
    check('the bridge can be generated once the film is checked', page.locator('.h3cv-panel button.h3cv-primary:visible', has_text='Generate the bridge').is_enabled())
    shot(page, 'desktop-22-bridge-panel')
    page.locator('.h3cv-panel button.h3cv-primary:visible', has_text='Generate the bridge').click()
    settle(page)
    check('Generate on the bridge queues only the bridge', page.evaluate('queued') == [[1, None, 'bridge']])
    page.locator('.h3cv-layer .h3cv-join').nth(0).click()
    settle(page)
    menu_item(page, 'Play this join').click()
    settle(page)
    check('a join plays on the film', page.evaluate("shell().filmPlayer.open && shell().filmNote.textContent") == 'The end of clip 1 into clip 2.')
    shot(page, 'desktop-23-play-join')
    page.evaluate("shell().filmPlayer.close()")
    page.locator('.h3cv-clip').nth(0).click()
    settle(page)
    page.locator('.h3cv-panel button', has_text='+ Video').click()
    settle(page)
    check('another video of clip 1 is added and picked', page.evaluate("stored().boxes[0].layers?.length === 1 && editor.core.pickedLayer()?.id === stored().boxes[0].layers[0].id"))
    check('the clip says it has two videos', page.locator('.h3cv-clip').nth(0).locator('.h3cv-tag').inner_text() == '2 videos')
    page.evaluate("document.querySelector('.h3cv-video-pick').scrollIntoView({block: 'center'})")
    shot(page, 'desktop-24-videos-in-a-clip')
    page.locator('.h3cv-card', has_text='Mara').first.click()
    settle(page)
    page.locator('.h3cv-voice input.h3cv-input').fill('Low and dry, unhurried.')
    page.locator('.h3cv-voice input.h3cv-input').blur()
    settle(page, 300)
    check('a character has a voice', page.evaluate("stored().bible.entities[0].voice") == 'Low and dry, unhurried.')
    shot(page, 'desktop-25-voice')
    page.locator('.h3cv-clip').nth(2).click()
    settle(page)
    page.locator('.h3cv-panel .h3cv-link:visible', has_text='Generate one in Classic').last.click()
    settle(page, 500)
    check('the picture generator opens in Classic on that clip and picture', page.evaluate("shell().kind === 'classic' && editor.core.selected === 2 && editor.activeTab === 'still' && editor.frameImages.target.kind === 'last'"))
    shot(page, 'desktop-26-picture-generator')
    check('the rich film opens in Canvas again', page.evaluate("showFilm('rich', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)

    # Keyboard: arrows between clips, the card has a focus ring, Escape leaves
    page.locator('.h3cv-clip').nth(0).focus()
    page.keyboard.press('ArrowRight')
    settle(page)
    check('the arrow key moves to the next clip', page.evaluate("editor.core.selected") == 1 and page.evaluate("document.activeElement?.dataset?.focusKey") == 'clip:b2')
    shot(page, 'desktop-13-keyboard-focus')
    page.keyboard.press('Escape')
    settle(page)
    check('Escape leaves Canvas', page.evaluate("shell().root.hidden"))
    page.close()

    # Phone
    page = open_page(390, 844)
    check('phone: a blank film opens in Canvas', page.evaluate("showFilm('blank')") == 'canvas')
    shot(page, 'phone-1-empty')
    page.get_by_role('button', name='Write the first clip').first.click()
    settle(page)
    shot(page, 'phone-2-panel')
    check('phone: the panel is full-screen with Back', page.locator('.h3cv-panel.h3cv-panel-open .h3cv-back:visible').count() == 1)
    page.keyboard.type('A paper boat on a puddle.')
    page.locator('.h3cv-back').click()
    settle(page)
    check('phone: Back returns to the list', page.locator('.h3cv-list:visible .h3cv-rowcard').count() == 1)
    box = page.locator('.h3cv-next').bounding_box()
    check('phone: Next is fixed at the bottom', box and box['y'] + box['height'] > 844 - 40 and box['width'] > 300)
    shot(page, 'phone-3-list')
    check('phone: a rich film is a list', page.evaluate("showFilm('rich', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)
    check('phone: rows, pills and chips', page.locator('.h3cv-list:visible .h3cv-rowcard').count() == 5
          and page.locator('.h3cv-list .h3cv-join').count() == 4 and page.locator('.h3cv-list .h3cv-chip').count() >= 3)
    check('phone: no board, rail, zoom or film bar', page.locator('.h3cv-world:visible, .h3cv-rail:visible, .h3cv-zoom:visible, .h3cv-film:visible').count() == 0)
    shot(page, 'phone-4-rich-list')
    page.locator('.h3cv-list .h3cv-join').nth(1).click()
    settle(page)
    shot(page, 'phone-5-join-menu')
    menu_item(page, 'Extend').click()
    settle(page)
    check('phone: a pill changes the join', page.evaluate("!stored().boxes[2].cut"))
    page.locator('.h3cv-list .h3cv-rowcard').nth(1).click()
    settle(page)
    shot(page, 'phone-6-clip-panel')
    overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('.h3cv *')].some(n => n.getClientRects().length && n.getBoundingClientRect().right > innerWidth + 1 && !n.closest('.h3cv-takes, .h3cv-list'))")
    check('phone: nothing runs off the side', not overflow)
    check('phone: the parity film is a list', page.evaluate("showFilm('wave', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)
    page.locator('.h3cv-list .h3cv-join').nth(1).click()
    settle(page)
    shot(page, 'phone-8-join-menu-bridge')
    menu_item(page, 'Add a bridge').click()
    settle(page)
    check('phone: a bridge opens in the full-screen panel', page.evaluate("stored().bridges?.length === 1") and page.locator('.h3cv-panel.h3cv-panel-open .h3cv-back:visible').count() == 1)
    shot(page, 'phone-9-bridge-panel')
    page.locator('.h3cv-back').click()
    settle(page)
    page.locator('.h3cv-list .h3cv-rowcard').nth(0).click()
    settle(page)
    page.locator('.h3cv-panel button', has_text='+ Video').click()
    settle(page)
    page.evaluate("document.querySelector('.h3cv-video-pick').scrollIntoView({block: 'start'})")
    shot(page, 'phone-10-videos')
    overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('.h3cv *')].some(n => n.getClientRects().length && n.getBoundingClientRect().right > innerWidth + 1 && !n.closest('.h3cv-takes, .h3cv-list'))")
    check('phone: the new parts stay on the screen', not overflow)
    page.locator('.h3cv-bar .h3cs-switch button', has_text='Classic').click()
    settle(page, 400)
    check('phone: the switch opens Classic', page.evaluate("shell().kind") == 'classic')
    shot(page, 'phone-7-classic')
    check('phone: Classic still shows the switch', page.locator('.h3cs-switch:visible button', has_text='Canvas').count() == 1)
    page.locator('.h3cs-switch:visible button', has_text='Canvas').click()
    settle(page, 400)
    check('phone: and back', page.evaluate("shell().kind") == 'canvas')
    page.close()
    browser.close()

check('no page errors', not errors)
for error in errors:
    print('page error:', error)
print(json.dumps(checks, indent=1))
sys.exit(0 if all(checks.values()) else 1)
