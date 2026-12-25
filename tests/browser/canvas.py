"""Canvas in a real browser, on an isolated fixture host (no live endpoints, no generation): the first-film walk,
a film with cards and wires that opens with nothing selected, the toolbar and composer around a selection, the
bridge, the stacked videos and the pieces of sound on the board, the switch to Classic and back with Undo carried
over, and the phone list. Screenshots go to .tmp/canvas-*.png. With ffmpeg on the PATH the takes are short real
videos; without it they are missing files and the cards keep their pictures.
Run: uv run --with playwright python tests/browser/canvas.py"""
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs
from playwright.sync_api import sync_playwright
import json
import os
from array import array
import math
import re
import shutil
import struct
import subprocess
import sys
import wave
import zlib

ROOT = Path.cwd().resolve()
OUT = ROOT / '.tmp'
OUT.mkdir(exist_ok=True)
MEDIA = OUT / 'canvas-media'
MEDIA.mkdir(exist_ok=True)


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


def mp4(name):
    """Two seconds of the picture its take shows on the board, with a tone. None without ffmpeg."""
    path = MEDIA / ('take-' + re.sub(r'[^\w.-]', '_', name))
    if not path.is_file():
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            return None
        still = MEDIA / 'still.png'
        still.write_bytes(png(re.sub(r'(-\d+)?\.mp4$', '.png', name)))
        done = subprocess.run([ffmpeg, '-y', '-v', 'error', '-loop', '1', '-i', str(still), '-f', 'lavfi', '-i', 'sine=frequency=330:duration=2',
                               '-t', '2', '-r', '24', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest',
                               '-movflags', '+faststart', str(path)], capture_output=True)
        if done.returncode != 0:
            path.unlink(missing_ok=True)
            return None
    return path.read_bytes()


def wav(seconds=30, rate=8000):
    """Half a minute of a tone that swells and fades, so its outline has a shape."""
    path = MEDIA / 'swell.wav'
    if not path.is_file():
        with wave.open(str(path), 'wb') as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            loud = lambda t: 0.12 + 0.88 * abs(math.sin(t * 1.3)) * abs(math.cos(t * 0.37))
            out.writeframes(array('h', (int(24000 * loud(n / rate) * math.sin(2 * math.pi * 220 * n / rate)) for n in range(seconds * rate))).tobytes())
    return path.read_bytes()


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
    audio_clips: [{slot: 'audio1', file: file('theme.wav'), title: 'Night tram theme', start: 0, source_start: 2, duration: 12, source_duration: 30,
      layer: 'music', description: 'Slow synth over rain on glass.', peaks: Array.from({length: 240}, (_, at) => 0.25 + 0.7 * Math.abs(Math.sin(at / 7) * Math.cos(at / 23)))}],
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
      queued.push(bridge ? [count, null, 'bridge'] : layer ? [count, null, 'video'] : [count, box]);
      if (bridge || layer) {
        // A bridge or another video of a clip is made a moment later, as its own file.
        setTimeout(() => {
          const film = parseJSON(stored);
          if (bridge) status = {...status, bridges: (film.bridges ?? []).map((item) => ({box: item.before, status: 'done', video: {file: file(`bridge-${item.before}.mp4`), frames: item.frames ?? 29, fps: 24}}))};
          else {
            const owner = film.boxes.find((item) => (item.layers ?? []).some((one) => one.id === layer));
            status = {...status, boxes: status.boxes.map((made) => made.id !== owner?.id ? made : {...made,
              videos: owner.layers.map((item) => item.id === layer ? {id: item.id, status: 'done', video: {file: file(`${item.id}.mp4`), frames: owner.frames, fps: 24}}
                : made.videos?.find((video) => video.id === item.id) ?? {id: item.id, status: 'pending'})})};
          }
          editor.setStatus(status);
          shell().refresh();
        }, 400);
        return;
      }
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
            if name.endswith('.wav'):
                return request.fulfill(body=wav(), content_type='audio/wav')
            video = mp4(name) if name.endswith('.mp4') else None
            if video:
                asked = re.match(r'bytes=(\d+)-(\d*)', request.request.headers.get('range', ''))
                if not asked:
                    return request.fulfill(body=video, content_type='video/mp4', headers={'Accept-Ranges': 'bytes'})
                first, last = int(asked[1]), min(int(asked[2] or len(video) - 1), len(video) - 1)
                return request.fulfill(status=206, body=video[first:last + 1], content_type='video/mp4',
                                       headers={'Accept-Ranges': 'bytes', 'Content-Range': f'bytes {first}-{last}/{len(video)}'})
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
        shown = "[...document.querySelectorAll('.h3cv-slot video, .h3cv-panel video')].filter(video=>video.currentSrc&&video.offsetParent)"
        if page.evaluate(f'()=>{shown}.length'):  # a video that is still loading draws a spinner over its picture
            try:
                page.wait_for_function(f'()=>{shown}.every(video=>video.readyState>=3||video.error)', timeout=2500)
            except Exception:
                pass
            page.wait_for_timeout(1500)  # the spinner finishes its turn before it goes
        page.screenshot(path=str(OUT / f'canvas-{name}.png'))

    def box_of(page, selector):
        found = page.locator(selector).first
        return found.bounding_box() if found.count() and found.is_visible() else None

    def onstage(page, selector):
        """The thing lies wholly on the stage."""
        stage, box = box_of(page, '.h3cv-stage'), box_of(page, selector)
        return bool(stage and box and box['x'] >= stage['x'] - 1 and box['y'] >= stage['y'] - 1
                    and box['x'] + box['width'] <= stage['x'] + stage['width'] + 1 and box['y'] + box['height'] <= stage['y'] + stage['height'] + 1)

    def around(page, selector):
        """The composer lies below the thing and the toolbar, when it has one, above it; neither over it, both on the stage."""
        box, tools, composer = box_of(page, selector), box_of(page, '.h3cv-tools'), box_of(page, '.h3cv-composer')
        return bool(box and composer and composer['y'] >= box['y'] + box['height'] - 1 and onstage(page, '.h3cv-composer')
                    and (not tools or tools['y'] + tools['height'] <= box['y'] + 1 and onstage(page, '.h3cv-tools')))

    def beside(page, selector):
        """The composer lies to the right of the thing, on the stage."""
        box, composer = box_of(page, selector), box_of(page, '.h3cv-composer')
        return bool(box and composer and composer['x'] >= box['x'] + box['width'] - 1 and onstage(page, '.h3cv-composer'))

    def inside(page, selector, holder, below=False):
        """The thing lies within the holder's sides; below=True, under it instead of within its height."""
        box, held = box_of(page, selector), box_of(page, holder)
        if not box or not held or box['width'] < 8 or box['height'] < 8:
            return False
        across = box['x'] >= held['x'] - 1 and box['x'] + box['width'] <= held['x'] + held['width'] + 1
        return across and (box['y'] >= held['y'] + held['height'] - 1 if below else box['y'] >= held['y'] - 1 and box['y'] + box['height'] <= held['y'] + held['height'] + 1)

    OVERFLOW = "document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('.h3cv *')].some(n => n.getClientRects().length && n.getBoundingClientRect().right > innerWidth + 1 && !n.closest('.h3cv-list'))"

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
    check('the composer lies under its clip, the toolbar above it', around(page, '.h3cv-clip[aria-current="true"]'))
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
    check('the take plays in the clip’s own card', inside(page, '.h3cv-slot video', '.h3cv-clip[aria-current="true"]'))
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

    # Desktop: a film with cards and wires opens with nothing selected
    check('a film with content opens in Classic when nothing is remembered', page.evaluate("showFilm('rich')") == 'classic')
    check('Classic carries the switch', page.locator('.h3cx-bar .h3cs-switch:visible button').all_inner_texts() == ['Canvas', 'Classic'])
    shot(page, 'desktop-7-classic-switch')
    page.evaluate("editor.select(2)")
    page.locator('.h3cx-bar .h3cs-switch button', has_text='Canvas').click()
    settle(page, 400)
    check('the switch opens Canvas', page.evaluate("shell().kind") == 'canvas')
    check('Canvas opens with nothing selected and nothing open', page.locator('.h3cv [aria-current="true"]').count() == 0
          and page.locator('.h3cv-tools:visible, .h3cv-composer:visible').count() == 0)
    check('the clip selected in Classic is still the film’s selected clip', page.evaluate("editor.core.selected") == 2)
    check('five clips and four joins', page.locator('.h3cv-clip').count() == 5 and page.locator('.h3cv-layer .h3cv-join').all_inner_texts() == ['Extend', 'Cut', 'New scene', 'Extend'])
    check('cards for the character, the place and the pictures', page.locator('.h3cv-card').count() >= 4)
    check('plug wires are drawn, faint; what a clip remembers is not a wire', page.locator('.h3cv-wires path.h3cv-wire-plug').count() >= 4
          and page.locator('.h3cv-wires path.h3cv-wire-lit, .h3cv-wires path.h3cv-wire-memory').count() == 0)
    shot(page, 'desktop-8-board')
    text_before = page.evaluate('JSON.stringify(stored())')
    board_at = page.evaluate("shell().view.view")
    page.locator('.h3cv-clip').nth(1).click()
    settle(page, 400)
    shot(page, 'desktop-9-clip-selected')
    check('selecting writes nothing', text_before == page.evaluate('JSON.stringify(stored())'))
    check('a selected clip has its toolbar above and its composer below', around(page, '.h3cv-clip[aria-current="true"]'))
    check('its own wires are lit', page.locator('.h3cv-wires path.h3cv-wire-lit').count() >= 1 and page.locator('.h3cv-wires path.h3cv-wire-dim').count() >= 1)
    check('the clips it remembers are marked', page.locator('.h3cv-remembered').count() == 1)
    check('what is plugged in shows as small pictures', page.locator('.h3cv-composer .h3cv-refs .h3cv-ref').count() == 2)
    check('the rest waits behind More', page.locator('.h3cv-more-box:visible').count() == 0)
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    settle(page)
    check('More shows the seed, the join and the pictures', page.locator('.h3cv-more-box:visible').count() == 1 and onstage(page, '.h3cv-composer'))
    shot(page, 'desktop-9b-more')
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    page.locator('.h3cv-composer .h3cv-refs .h3cv-ref').first.click()
    settle(page)
    shot(page, 'desktop-9c-plugged-menu')
    page.keyboard.press('Escape')
    settle(page)
    page.locator('.h3cv-layer .h3cv-join').nth(0).click()
    settle(page)
    shot(page, 'desktop-10-join-menu')
    menu_item(page, 'New scene').click()
    settle(page)
    check('the join changed through the menu', page.evaluate("stored().boxes[1].cut === true && stored().boxes[1].new_scene === true"))
    check('Undo is offered after a change', page.locator('.h3cv-history').first.is_enabled())
    home = page.evaluate("shell().view.view")
    page.keyboard.press('Escape')
    settle(page, 400)
    check('letting go puts the board back where it was', page.evaluate("shell().view.view") == board_at and home != board_at)
    page.locator('.h3cv-card', has_text='Mara').first.click()
    settle(page, 400)
    shot(page, 'desktop-11-character')
    check('a character shows the clips it is in as numbers', page.locator('.h3cv-composer .h3cv-clipchip:visible').count() == 5
          and page.locator('.h3cv-composer .h3cv-clipchip[aria-pressed="true"]:visible').count() == 2)
    check('the composer lies under the card', around(page, '.h3cv-card[aria-current="true"]'))
    page.keyboard.press('Escape')
    settle(page)
    check('Escape lets go of the selection and stays in Canvas', page.evaluate("!shell().root.hidden") and page.locator('.h3cv-tools:visible, .h3cv-composer:visible').count() == 0)

    # The pointer: zoom, pan, drag a card onto a clip, drag a clip along the line
    page.locator('.h3cv-zoom button', has_text='Fit').click()
    settle(page, 400)
    fitted = page.evaluate("shell().view.view.z")
    boxes = [page.locator('.h3cv-clip').nth(i).bounding_box() for i in range(5)]
    check('Fit shows the whole line', fitted <= 1 and boxes[0]['x'] >= 44 and boxes[4]['x'] + boxes[4]['width'] <= 1440)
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
    page.evaluate("shell().closePanel(); shell().view.home()")
    settle(page, 300)

    # Sections: Classic's structured form, inside the composer
    page.locator('.h3cv-clip').nth(1).click()
    settle(page, 400)
    page.locator('.h3cv-composer .h3cv-link', has_text='Sections').click()
    settle(page, 300)
    check('Sections shows the structured form in the composer', page.locator('.h3cv-form-slot:visible *').count() > 3 and onstage(page, '.h3cv-composer'))
    shot(page, 'desktop-17-sections')
    # Its fields look like fields, and one Section button with a menu stands where Classic has a row of tabs
    words_before = page.evaluate("stored().boxes[1].prompt")
    boxes = "[...document.querySelectorAll('.h3cv-form-slot :is(textarea,select,input:not([type=checkbox]))')].filter(node=>node.offsetParent)"
    # a field that marks its @mentions keeps its background on the layer behind it
    framed = f"()=>{boxes}.length>0&&{boxes}.every(node=>{{const filled=(one)=>!!one&&getComputedStyle(one).backgroundColor!=='rgba(0, 0, 0, 0)';return parseFloat(getComputedStyle(node).borderTopWidth)>=1&&(filled(node)||filled(node.parentNode.querySelector('.h3cm-layer')))}})"
    pick = page.locator('.h3cv-form-slot .h3cv-section-pick')
    section_items = lambda: page.locator('.h3cv-menu:visible button .h3cv-menu-word').all_inner_texts()
    check('the form draws its text boxes as boxes', page.evaluate(framed))
    check('one Section button stands in for the tabs', pick.count() == 1 and page.locator('.h3cv-form-slot [role=tab]').count() == 0 and 'Shots' in pick.inner_text())
    same_line = page.evaluate("()=>{const a=document.querySelector('.h3cv-form-slot .h3cv-section-pick').getBoundingClientRect(),b=document.querySelector('.h3cv-form-slot .h3sw-head').getBoundingClientRect();return Math.abs((a.top+a.bottom)/2-(b.top+b.bottom)/2)<6&&b.left>a.right}")
    check('on the same line as Advanced', same_line)
    page.locator('.h3cv-form-slot button', has_text='Add shot').click()
    settle(page, 300)
    pick.click()
    settle(page)
    check('its menu lists the sections by what they are about', page.locator('.h3cv-menu:visible .h3cv-menu-title').all_inner_texts()[:3] == ['The clip', 'Its shots', 'Its sound']
          and [word.strip() for word in section_items() if word.strip() in ('Shots', 'Acting', 'Soundscape')] == ['Shots', 'Soundscape'])
    page.keyboard.press('Escape')
    page.locator('.h3cv-form-slot .h3sw-head').first.click()
    settle(page, 300)
    pick.click()
    settle(page)
    names = [word.strip() for word in section_items()]
    check('with Advanced on, the details of a shot join its group', names[names.index('Shots'):names.index('Shots') + 7] == ['Shots', 'Action', 'Camera', 'Effects', 'Lighting', 'Acting', 'Continuity'])
    shot(page, 'desktop-17c-section-menu')
    menu_item(page, 'Acting').click()
    settle(page, 300)
    check('choosing one shows it and names it on the button', 'Acting' in pick.inner_text() and page.locator('.h3cv-form-slot textarea:visible').count() >= 5 and page.evaluate(framed))
    check('and the focus goes back to the button', page.evaluate("()=>document.activeElement?.classList.contains('h3cv-section-pick')"))
    check('the count says how many sections are written', re.search(r'\d+ of \d+ written', page.locator('.h3cv-form-slot .h3cv-section-count').inner_text()) is not None)
    shot(page, 'desktop-17b-sections-advanced')
    unframed = []
    for name in names:
        pick.click()
        settle(page, 100)
        menu_item(page, name).click()
        settle(page, 150)
        if name not in pick.inner_text() or (page.evaluate(f'()=>{boxes}.length') and not page.evaluate(framed)):
            unframed.append(name)
    check('every section of the form opens from the menu and draws its fields as boxes', len(names) >= 12 and not unframed)
    if unframed:
        print('  ', unframed)
    page.evaluate("host.undo()")
    settle(page, 300)
    check('Undo takes the added shot back out', page.evaluate("stored().boxes[1].prompt") == words_before)
    page.locator('.h3cv-composer .h3cv-link', has_text='One box').click()
    settle(page)
    check('and hands it back', page.locator('.h3cv-form-slot:visible *').count() == 0 and page.locator('.h3cv-composer textarea:visible').count() >= 1)

    # The project name opens the library
    page.locator('.h3cv-name').click()
    settle(page, 300)
    shot(page, 'desktop-18-library')
    page.keyboard.press('Escape')
    settle(page)
    check('Escape closes the library, not Canvas', page.evaluate("shell().kind === 'canvas' && !shell().root.hidden"))

    # Switching mid-edit: typing is kept, the selection and Undo carry over
    page.locator('.h3cv-clip').nth(4).click()
    settle(page, 400)
    page.locator('.h3cv-composer textarea:visible').first.click()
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
    page.evaluate("shell().closePanel()")
    settle(page)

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

    # On the board: the piece of the song under each clip, a bridge as a card on the line, another video of a clip
    # under it, and the settings Classic had: the film's settings, remembering, several takes, a voice
    check('the film with sound opens in Canvas', page.evaluate("showFilm('wave', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)
    check('each clip carries the piece of the song it hears', page.locator('.h3cv-chunk').count() == 3
          and all(inside(page, f'.h3cv-chunk >> nth={i}', f'.h3cv-clip >> nth={i}', below=True) for i in range(3)))
    check('the song is a card on the board', page.locator('.h3cv-card', has_text='Night tram theme').count() == 1)
    page.wait_for_function("new Set([...document.querySelectorAll('.h3cv-chunk .h3cv-wave path')].map((path) => path.getAttribute('d'))).size === 3")
    check('each piece shows the outline of its own part of the recording', True)
    shot(page, 'desktop-19-board-with-sound')
    page.locator('.h3cv-settings-open').click()
    settle(page)
    check('Film settings opens with the picture size', page.evaluate("shell().settings.dialog.open && shell().settings.width.value === '512'"))
    shot(page, 'desktop-19b-film-settings')
    page.evaluate("shell().settings.dialog.close()")
    page.locator('.h3cv-chunk').nth(1).click()
    settle(page, 400)
    check('a piece of sound selects its recording', page.evaluate("shell().panel.title.textContent") == 'Night tram theme'
          and page.locator('.h3cv-chunk[aria-current="true"]').count() == 3 and page.locator('.h3cv-composer audio:visible').count() == 1)
    check('the recording lists what each clip hears', page.locator('.h3cv-composer .h3cv-clipchip:visible').count() == 3)
    shot(page, 'desktop-20-sound')
    page.keyboard.press('Escape')
    page.locator('.h3cv-clip').nth(1).click()
    settle(page, 400)
    check('the composer offers several takes at once', page.locator('.h3cv-take-count:visible option').count() >= 2)
    check('the composer shows the piece the clip hears', page.locator('.h3cv-composer .h3cv-ref-sound:visible').count() == 1)
    page.locator('.h3cv-composer select[aria-label="Remembering"]').select_option('selected')
    settle(page)
    check('Remembering is set and shows its moments', page.evaluate("stored().boxes[1].memory") == 'selected' and page.locator('.h3cv-moments:visible').count() == 1
          and onstage(page, '.h3cv-composer'))
    shot(page, 'desktop-20b-remembering')
    page.locator('.h3cv-composer select[aria-label="Remembering"]').select_option('scene')
    settle(page)
    page.evaluate('restatus()')
    settle(page)
    page.locator('.h3cv-layer .h3cv-join').nth(1).click()
    settle(page)
    shot(page, 'desktop-21-join-menu-bridge')
    check('the join menu offers a bridge and to play the join', menu_item(page, 'Add a bridge').is_enabled() and menu_item(page, 'Play this join').is_enabled())
    menu_item(page, 'Add a bridge').click()
    settle(page, 400)
    check('a bridge is added into clip 3', page.evaluate("stored().bridges?.length === 1 && stored().bridges[0].before === 'c3'"))
    check('the bridge is a card on the line, selected', page.locator('.h3cv-bridge[aria-current="true"]').count() == 1
          and page.locator('.h3cv-layer .h3cv-join').all_inner_texts() == ['Extend', 'Cut'])
    boxes = [page.locator(selector).bounding_box() for selector in ['.h3cv-clip >> nth=1', '.h3cv-bridge', '.h3cv-clip >> nth=2']]
    check('it sits between the clips it joins', boxes[0]['x'] + boxes[0]['width'] < boxes[1]['x'] and boxes[1]['x'] + boxes[1]['width'] < boxes[2]['x'])
    check('the film bar shows the bridge between its clips', page.locator('.h3cv-segments .h3cv-segment').count() == 4 and page.locator('.h3cv-segments .h3cv-segment-bridge[aria-current="true"]').count() == 1)
    page.evaluate('restatus()')
    settle(page)
    check('the bridge can be generated once the film is checked', page.locator('.h3cv-composer button.h3cv-go:visible', has_text='Generate the bridge').is_enabled())
    check('the bridge’s composer lies under it', around(page, '.h3cv-bridge'))
    shot(page, 'desktop-22-bridge')
    page.locator('.h3cv-composer button.h3cv-go:visible', has_text='Generate the bridge').click()
    settle(page)
    check('Generate on the bridge queues only the bridge', page.evaluate('queued') == [[1, None, 'bridge']])
    page.wait_for_function("editor.core.bridgeStatusOf('c3')?.status === 'done'")
    settle(page, 400)
    check('the bridge’s video plays in its own card', inside(page, '.h3cv-slot video', '.h3cv-bridge'))
    shot(page, 'desktop-22b-bridge-made')
    page.locator('.h3cv-tools .h3cv-tool:visible', has_text='Watch big').click()
    settle(page, 300)
    check('Watch big plays the selection large', page.evaluate("shell().filmPlayer.open && shell().filmNote.textContent") == 'Bridge into clip 3')
    shot(page, 'desktop-22c-watch-big')
    page.evaluate("shell().filmPlayer.close()")
    page.locator('.h3cv-layer .h3cv-join').nth(0).click()
    settle(page)
    menu_item(page, 'Play this join').click()
    settle(page)
    check('a join plays on the film', page.evaluate("shell().filmPlayer.open && shell().filmNote.textContent") == 'The end of clip 1 into clip 2.')
    shot(page, 'desktop-23-play-join')
    page.evaluate("shell().filmPlayer.close()")
    page.locator('.h3cv-clip').nth(0).click()
    settle(page, 400)
    page.locator('.h3cv-tools .h3cv-tool:visible', has_text=re.compile('^Video$')).click()
    settle(page, 400)
    check('another video of clip 1 is added and picked', page.evaluate("stored().boxes[0].layers?.length === 1 && editor.core.pickedLayer()?.id === stored().boxes[0].layers[0].id"))
    check('it is a card under its clip, selected', page.locator('.h3cv-video[aria-current="true"]').count() == 1
          and inside(page, '.h3cv-video', '.h3cv-clip >> nth=0', below=True))
    check('the label between them says when the picture switches', page.locator('.h3cv-swap').inner_text().startswith('Switches at '))
    check('the composer opens beside a clip with videos under it', beside(page, '.h3cv-clip >> nth=0'))
    shot(page, 'desktop-24-videos-in-a-clip')
    page.locator('.h3cv-composer textarea:visible').first.fill('Close on her hands around the paper cup.')
    page.locator('.h3cv-composer textarea:visible').first.blur()
    page.evaluate('restatus()')
    settle(page)
    page.locator('.h3cv-composer button.h3cv-go:visible').click()
    settle(page)
    check('Generate on the video queues that video', page.evaluate('queued.at(-1)') == [1, None, 'video'])
    page.wait_for_function("editor.core.videosOf(0).at(-1).state === 'done'")
    settle(page, 500)
    check('both videos show when each is on screen', page.locator('.h3cv-clip >> nth=0').locator('.h3cv-onscreen').count() == 1 and page.locator('.h3cv-video .h3cv-onscreen').count() == 1)
    shot(page, 'desktop-24b-video-made')
    page.locator('.h3cv-swap').click()
    settle(page, 400)
    check('the switch opens from its label', page.evaluate("shell().panel.title.textContent") == 'The switch in clip 1' and page.locator('.h3cv-composer .h3cv-switch:visible').count() == 1)
    shot(page, 'desktop-24c-switch')
    page.keyboard.press('Escape')
    page.locator('.h3cv-card', has_text='Mara').first.click()
    settle(page, 400)
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    settle(page)
    page.locator('.h3cv-voice input.h3cv-input').fill('Low and dry, unhurried.')
    page.locator('.h3cv-voice input.h3cv-input').blur()
    settle(page, 300)
    check('a character has a voice', page.evaluate("stored().bible.entities[0].voice") == 'Low and dry, unhurried.' and onstage(page, '.h3cv-composer'))
    shot(page, 'desktop-25-voice')
    page.evaluate("shell().closePanel(); shell().view.fit()")
    settle(page, 400)
    shot(page, 'desktop-26-whole-board')
    page.locator('.h3cv-clip').nth(2).click()
    settle(page, 400)
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    settle(page)
    page.locator('.h3cv-composer .h3cv-link:visible', has_text='Generate one in Classic').last.click()
    settle(page, 500)
    check('the picture generator opens in Classic on that clip and picture', page.evaluate("shell().kind === 'classic' && editor.core.selected === 2 && editor.activeTab === 'still' && editor.frameImages.target.kind === 'last'"))
    shot(page, 'desktop-27-picture-generator')
    check('the rich film opens in Canvas again', page.evaluate("showFilm('rich', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)

    # Keyboard: arrows between clips, the card has a focus ring, Escape lets go and then leaves
    page.locator('.h3cv-clip').nth(0).focus()
    page.keyboard.press('ArrowRight')
    settle(page, 400)
    check('the arrow key moves to the next clip', page.evaluate("editor.core.selected") == 1 and page.evaluate("document.activeElement?.dataset?.focusKey") == 'clip:b2')
    shot(page, 'desktop-13-keyboard-focus')
    page.keyboard.press('Escape')
    settle(page)
    check('Escape lets go of the clip first', page.evaluate("!shell().root.hidden") and page.locator('.h3cv-composer:visible').count() == 0)
    page.keyboard.press('Escape')
    settle(page)
    check('Escape leaves Canvas', page.evaluate("shell().root.hidden"))
    page.close()

    # A short window: the composer stays on the stage
    page = open_page(1180, 640)
    page.evaluate("showFilm('wave', {remember: 'canvas'})")
    settle(page, 300)
    page.locator('.h3cv-clip').nth(1).click()
    settle(page, 400)
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    settle(page)
    check('short window: the composer opens beside the clip, with More in view', beside(page, '.h3cv-clip[aria-current="true"]') and onstage(page, '.h3cv-tools')
          and page.evaluate("document.querySelector('.h3cv-more-box').getBoundingClientRect().top < document.querySelector('.h3cv-composer').getBoundingClientRect().bottom - 120"))
    shot(page, 'short-1-clip-more')
    page.close()

    # Phone
    page = open_page(390, 844)
    check('phone: a blank film opens in Canvas', page.evaluate("showFilm('blank')") == 'canvas')
    shot(page, 'phone-1-empty')
    page.get_by_role('button', name='Write the first clip').first.click()
    settle(page)
    shot(page, 'phone-2-sheet')
    check('phone: the clip opens full-screen with Back', page.locator('.h3cv-panel.h3cv-panel-open .h3cv-back:visible').count() == 1)
    page.keyboard.type('A paper boat on a puddle.')
    page.locator('.h3cv-back').click()
    settle(page)
    check('phone: Back returns to the list', page.locator('.h3cv-list:visible .h3cv-rowcard').count() == 1 and page.locator('.h3cv-composer:visible').count() == 0)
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
    shot(page, 'phone-6-clip-sheet')
    check('phone: the take plays in the sheet', inside(page, '.h3cv-composer video', '.h3cv-composer'))
    check('phone: nothing runs off the side', not page.evaluate(OVERFLOW))
    page.locator('.h3cv-composer .h3cv-more:visible').click()
    settle(page)
    page.evaluate("document.querySelector('.h3cv-more-box').scrollIntoView({block: 'start'})")
    shot(page, 'phone-6b-more')
    check('phone: More stays on the screen', not page.evaluate(OVERFLOW))
    check('phone: the film with sound is a list', page.evaluate("showFilm('wave', {remember: 'canvas'})") == 'canvas')
    settle(page, 300)
    shot(page, 'phone-8-sound-list')
    page.locator('.h3cv-list .h3cv-join').nth(1).click()
    settle(page)
    menu_item(page, 'Add a bridge').click()
    settle(page)
    check('phone: a bridge opens full-screen', page.evaluate("stored().bridges?.length === 1") and page.locator('.h3cv-panel.h3cv-panel-open .h3cv-back:visible').count() == 1)
    shot(page, 'phone-9-bridge-sheet')
    page.locator('.h3cv-back').click()
    settle(page)
    page.locator('.h3cv-list .h3cv-rowcard').nth(0).click()
    settle(page)
    page.locator('.h3cv-tools .h3cv-tool:visible', has_text=re.compile('^Video$')).click()
    settle(page)
    check('phone: another video is added and open', page.evaluate("stored().boxes[0].layers?.length === 1") and page.locator('.h3cv-tools h2').inner_text() == 'Clip 1 · video 1b')
    shot(page, 'phone-10-video-sheet')
    check('phone: the new parts stay on the screen', not page.evaluate(OVERFLOW))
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
