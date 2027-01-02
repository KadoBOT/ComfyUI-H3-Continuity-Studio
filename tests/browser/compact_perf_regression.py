"""Browser performance regression suite for Compact clip switching, progress-only refresh, and rAF scrubbing."""
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def make_30_clips(structured=False, with_dialogue=False):
    boxes = []
    for i in range(30):
        box = {
            "id": f"c{i + 1}",
            "frames": 81,
            "exact": True,
            "seed": 1000 + i,
            "cut": i == 0 or (i % 5 == 0),
            "memory": "scene" if i > 0 else "off",
            "first": "image1" if i == 0 else "",
            "last": "",
            "prompt": (
                f"integrated_multimodal_description:\n"
                f"[Shot 1] Hero walks through neon alley {i + 1}.\n"
                f"Style: Cinematic.\n"
                f"Scene sound: Rain on pavement."
            ),
        }
        if structured:
            dlg = []
            if with_dialogue:
                box["dialogue"] = "manual"
                dlg = [{
                    "speakers": ["S1"],
                    "identity": "Hero",
                    "language": "English",
                    "text": f"Watch the corner on alley {i + 1}.",
                    "delivery": "Quietly",
                    "voiceover": False,
                    "singing": False,
                    "from_previous": False,
                    "to_next": False,
                    "cutoff": False,
                }]
            box["prompt_spec"] = {
                "version": 1,
                "advanced": False,
                "subject_definitions": [],
                "summary": "",
                "task_types": [],
                "retention_analysis": [],
                "style": "Cinematic",
                "shots": [{
                    "number": 1,
                    "start_ms": 0,
                    "transition": "cut",
                    "composition": {"shot_size": "Medium Shot", "framing": ""},
                    "camera_chain": {
                        "position": "",
                        "movement": "Tracking",
                        "direction": "",
                        "secondary_movement": "",
                        "secondary_direction": "",
                        "speed": "",
                        "amplitude": "",
                        "subject_followed": "",
                        "focus": "",
                        "depth_of_field": "",
                    },
                    "subject_state": {"summary": f"Hero walks through alley {i + 1}"},
                    "action_chain": {"primary_action": f"Steps past neon sign {i + 1}"},
                    "environment_feedback": {"physical_response": "", "effects": []},
                    "lighting": {},
                    "continuity": {},
                    "style": "Cinematic",
                    "scene_sound": "Rain on pavement",
                    "dialogue": dlg,
                }],
                "overall_soundscape": "",
                "non_diegetic_music": "",
                "alignment": [],
            }
        boxes.append(box)
    return {"version": 2, "prompt": "Shared cyberpunk world.", "boxes": boxes}


HTML_TMPL = r"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}</style></head><body>
<script>window.fixtureApp={registerExtension(){},ui:{settings:{getSettingValue:()=>false}},extensionManager:{dialog:{confirm:async()=>true}}};</script>
<script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON,stringifyJSON} from '/web/h3c_project.mjs';
import {SequencePlayer, buildSequencePlaylist} from '/web/h3c_sequence_player.mjs';

const pixel='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWWQAAAAASUVORK5CYII=';
let text=__DOC_JSON__;
const host={
  read:()=>text,
  write:v=>{text=v;},
  context:()=>39,
  settings:()=>({width:512,height:512,context_frames:39}),
  connected:()=>({images:[{name:'image1',title:'Ref 1',description:'',file:{filename:'r1.png',subfolder:'',type:'input'}}],audios:[],videos:[],video_audios:[]}),
  viewUrl:()=>pixel,
  watch:()=>({running:false}),
  runningBox:()=>null,
  title:()=>'Perf 30 clips',
  sequenceName:()=>'perf-30',
  titleOf:id=>id,
  story:()=>null,
  hasVideo:()=>true,
  node:{id:1,widgets:[],inputs:[]},
  queue:async()=>{},
  preflight:async()=>({}),
};
const editor=new TimelineEditor(host);
host.editor=editor;
document.body.append(editor.root);
host.history=new TimelineHistory({
  read:()=>({timeline:parseJSON(text),settings:{}}),
  identity:()=>'perf-30',
  apply:v=>{text=stringifyJSON(v.timeline);editor.load();},
  notify(){},
  group:()=>null,
  flush:()=>editor.flushTyping(),
});
host.changed=()=>host.history.capture();
host.undoStep=()=>host.history.capture();
const studio=new Studio();
studio.open(host);
editor.select(0);
editor.inspectClip();
studio.setInspectorVisible(true);
window.__editor=editor;
window.__studio=studio;
window.__host=host;
window.__SequencePlayer=SequencePlayer;
window.__buildSequencePlaylist=buildSequencePlaylist;
</script></body></html>"""


def _serve_route(html):
    def handle(route):
        url = urlparse(route.request.url)
        if url.path == "/fixture.html":
            route.fulfill(status=200, content_type="text/html", body=html)
        elif url.path.startswith("/web/"):
            fp = ROOT / url.path.lstrip("/")
            ct = "text/javascript; charset=utf-8" if fp.suffix in (".js", ".mjs") else "text/css; charset=utf-8"
            route.fulfill(status=200, content_type=ct, body=fp.read_text(encoding="utf-8"))
        else:
            route.fulfill(status=200, content_type="application/json", body="{}")
    return handle


def main(screenshot_path=None):
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if not executable:
        for candidate in (
            Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
            Path("/usr/bin/google-chrome"),
        ):
            if candidate.is_file():
                executable = str(candidate)
                break
    with sync_playwright() as p:
        browser = p.chromium.launch(
            **({"executable_path": executable} if executable else {}),
            headless=True,
        )
        try:
            # 1 & 2. Compact 30-clip switching: 0 childList mutations, 0 _resetPanel calls, and < 16ms p95 across legacy, structured, text AI, and dialogue
            modes = [
                ("legacy", False, False, False),
                ("structured", True, False, False),
                ("structured_ai", True, True, False),
                ("structured_dialogue", True, True, True),
            ]
            for mode_name, structured, has_ai, with_dialogue in modes:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                html = HTML_TMPL.replace(
                    "__DOC_JSON__",
                    json.dumps(json.dumps(make_30_clips(structured=structured, with_dialogue=with_dialogue))),
                )
                if has_ai:
                    html = html.replace(
                        "hasVideo:()=>true,",
                        "hasVideo:()=>true,hasTextAi:()=>true,aiSettingsChecked:()=>true,",
                    )
                page.route("**/*", _serve_route(html))
                page.goto("http://h3.local/fixture.html", wait_until="networkidle")
                page.wait_for_function("() => Boolean(window.__editor)")

                # Warm up across cut and continue clips
                for idx in [1, 2, 4, 5, 2]:
                    page.evaluate(f"window.__editor.select({idx})")
                page.wait_for_timeout(100)

                res = page.evaluate("""() => {
                    const pf = window.__editor.promptForm;
                    let resetCalls = 0;
                    const origReset = pf ? pf._resetPanel.bind(pf) : null;
                    if (pf) pf._resetPanel = (...a) => { resetCalls++; return origReset(...a); };
                    let childListCount = 0;
                    const obs = new MutationObserver(records => {
                        for (const r of records) if (r.type === 'childList') childListCount++;
                    });
                    obs.observe(document.body, { childList: true, subtree: true });
                    const times = [];
                    const t0 = performance.now();
                    for (let k = 0; k < 10; k++) {
                        const s0 = performance.now();
                        window.__editor.select(2 + (k % 10));
                        void document.body.offsetHeight;
                        times.push(performance.now() - s0);
                    }
                    const elapsed = performance.now() - t0;
                    for (const r of obs.takeRecords()) if (r.type === 'childList') childListCount++;
                    obs.disconnect();
                    if (pf) pf._resetPanel = origReset;
                    times.sort((a, b) => a - b);
                    const p95 = times[Math.min(times.length - 1, Math.round(0.95 * (times.length - 1)))];
                    return { elapsed, p95, childListCount, resetCalls };
                }""")
                print(
                    f"[compact-switch:{mode_name}] 10 switches: {res['elapsed']:.2f}ms, "
                    f"p95={res['p95']:.2f}ms, childList={res['childListCount']}, resetCalls={res['resetCalls']}"
                )
                assert res["childListCount"] == 0, f"{mode_name}: expected 0 childList mutations, got {res['childListCount']}"
                assert res["resetCalls"] == 0, f"{mode_name}: expected 0 _resetPanel calls, got {res['resetCalls']}"
                assert res["p95"] < 16.0, f"{mode_name}: expected < 16ms p95, got {res['p95']:.2f}ms"
                assert res["elapsed"] < 100.0, f"{mode_name}: expected < 100ms for 10 switches, got {res['elapsed']:.2f}ms"

                if mode_name == "structured" and screenshot_path:
                    page.screenshot(path=str(screenshot_path), full_page=False)

                if mode_name == "structured_dialogue":
                    # Verify pooled dialogue edits, checkbox toggles, and undo/redo target the newly selected clip
                    mut = page.evaluate("""() => {
                        const ed = window.__editor;
                        const host = window.__host;
                        ed.select(5);
                        const words = ed.promptForm.controls.get('Shot 1 dialogue 1 words');
                        words.value = 'Edited on clip 6';
                        words.dispatchEvent(new Event('input', { bubbles: true }));
                        ed.flushTyping();
                        const chk = ed.promptForm.root.querySelector('input[aria-label="Shot 1 dialogue 1 Off-screen voiceover"]');
                        chk.checked = true;
                        chk.dispatchEvent(new Event('change', { bubbles: true }));
                        const afterToggle = {
                            c6Text: ed.state.boxes[5].prompt_spec.shots[0].dialogue[0].text,
                            c6Vo: ed.state.boxes[5].prompt_spec.shots[0].dialogue[0].voiceover,
                            c1Vo: ed.state.boxes[0].prompt_spec.shots[0].dialogue[0].voiceover,
                        };
                        host.history.undo();
                        const afterUndo = ed.state.boxes[5].prompt_spec.shots[0].dialogue[0].voiceover;
                        host.history.redo();
                        const afterRedo = ed.state.boxes[5].prompt_spec.shots[0].dialogue[0].voiceover;
                        // Click pooled AI trigger on Shot 1 Main Action to confirm compose bar opens for active clip
                        const trigger = ed.promptForm.root.querySelector('button[aria-label="Enhance Shot 1 Main Action with AI"]');
                        trigger.click();
                        const aiBarOpen = Boolean(ed.promptForm.root.querySelector('.h3fa-bar'));
                        return { afterToggle, afterUndo, afterRedo, aiBarOpen };
                    }""")
                    assert mut["afterToggle"]["c6Text"] == "Edited on clip 6", mut
                    assert mut["afterToggle"]["c6Vo"] is True, mut
                    assert mut["afterToggle"]["c1Vo"] is False, mut
                    assert mut["afterUndo"] is False, mut
                    assert mut["afterRedo"] is True, mut
                    assert mut["aiBarOpen"] is True, mut

                # 3. 50 progress/b_preview updates via refreshProgress skip refreshHistory/showStory/renderNavigation
                if not structured:
                    prog = page.evaluate("""() => {
                        const s = window.__studio;
                        const counts = { refreshHistory: 0, showStory: 0, renderNavigation: 0, refreshProgress: 0 };
                        const wrap = (k) => {
                            const orig = s[k].bind(s);
                            s[k] = (...a) => { counts[k]++; return orig(...a); };
                        };
                        wrap('refreshHistory');
                        wrap('showStory');
                        wrap('renderNavigation');
                        wrap('refreshProgress');
                        for (let i = 0; i < 50; i++) {
                            s.refreshProgress();
                        }
                        return counts;
                    }""")
                    print(f"[progress-only] {prog}")
                    assert prog["refreshProgress"] == 50
                    assert prog["refreshHistory"] == 0, f"refreshHistory called {prog['refreshHistory']} times"
                    assert prog["showStory"] == 0, f"showStory called {prog['showStory']} times"
                    assert prog["renderNavigation"] == 0, f"renderNavigation called {prog['renderNavigation']} times"

                    # 3b. 1 Hz _syncProgressTick during active render in Storyboard view must not rebuild heavy panels or Storyboard DOM
                    tick = page.evaluate("""async () => {
                        const s = window.__studio;
                        const host = window.__host;
                        const origWatch = host.watch;
                        const origRunningBox = host.runningBox;
                        const origProgress = host.progress;
                        s.setStoryboardActive(true);
                        host.watch = () => ({ running: true, remaining: 1, step: 4, total: 20, max: 20 });
                        host.runningBox = () => 'c1';
                        host.progress = () => 'Rendering Clip 1 · 4/20';

                        const counts = {
                            refresh: 0,
                            refreshProgress: 0,
                            refreshHistory: 0,
                            showStory: 0,
                            renderNavigation: 0,
                            refreshPlayer: 0,
                            storyboardRender: 0,
                        };
                        const restore = [];
                        let playerDirtyDuringTick = false;
                        let hasStoryboardView = false;
                        try {
                            const wrap = (obj, key, countKey = key) => {
                                if (!obj || typeof obj[key] !== 'function') return;
                                const orig = obj[key].bind(obj);
                                obj[key] = (...a) => { counts[countKey]++; return orig(...a); };
                                restore.push(() => { obj[key] = orig; });
                            };
                            hasStoryboardView = Boolean(s.storyboardView && typeof s.storyboardView.render === 'function');
                            wrap(s, 'refresh');
                            wrap(s, 'refreshProgress');
                            wrap(s, 'refreshHistory');
                            wrap(s, 'showStory');
                            wrap(s, 'renderNavigation');
                            wrap(s, 'refreshPlayer');
                            wrap(s.storyboardView, 'render', 'storyboardRender');

                            s._playerDirty = false;
                            s._syncProgressTick(true);
                            const deadline = Date.now() + 4000;
                            while (counts.refreshProgress < 2 && Date.now() < deadline) {
                                await new Promise(r => setTimeout(r, 50));
                            }
                            playerDirtyDuringTick = Boolean(s._playerDirty);
                        } finally {
                            s._syncProgressTick(false);
                            for (const fn of restore) fn();
                            host.watch = origWatch;
                            host.runningBox = origRunningBox;
                            host.progress = origProgress;
                            s.setStoryboardActive(false);
                        }
                        return { ...counts, playerDirtyDuringTick, hasStoryboardView };
                    }""")
                    print(f"[progress-tick-storyboard] {tick}")
                    assert tick["hasStoryboardView"] is True, "expected Studio.storyboardView.render to exist"
                    assert tick["refreshProgress"] >= 2, f"expected >= 2 1 Hz refreshProgress ticks, got {tick['refreshProgress']}"
                    assert tick["refresh"] == 0, f"refresh called {tick['refresh']} times during 1 Hz tick"
                    assert tick["refreshHistory"] == 0, f"refreshHistory called {tick['refreshHistory']} times during 1 Hz tick"
                    assert tick["showStory"] == 0, f"showStory called {tick['showStory']} times during 1 Hz tick"
                    assert tick["renderNavigation"] == 0, f"renderNavigation called {tick['renderNavigation']} times during 1 Hz tick"
                    assert tick["refreshPlayer"] == 0, f"refreshPlayer called {tick['refreshPlayer']} times during Storyboard 1 Hz tick"
                    assert tick["storyboardRender"] == 0, f"storyboardView.render called {tick['storyboardRender']} times during 1 Hz tick"
                    assert tick["playerDirtyDuringTick"] is True, "expected _playerDirty to be true during Storyboard progress tick"

                    # 4. SequencePlayer rapid scrub across 10 segments in 200ms debounces cross-segment loads
                    scrub = page.evaluate("""async () => {
                        const boxes = Array.from({length: 10}, (_, i) => ({id: `c${i + 1}`, frames: 48, exact: true, cut: i > 0}));
                        const statusBoxes = boxes.map(b => ({id: b.id, status: 'done', video: {file: {filename: `${b.id}.mp4`}, frames: 48, fps: 24}}));
                        const pl = window.__buildSequencePlaylist({version: 1, boxes}, {ok: true, boxes: statusBoxes}, f => `/view/${f.filename}`);
                        const player = new window.__SequencePlayer(pl);
                        document.body.append(player.root);
                        let srcLoads = 0;
                        for (const v of player._slots) {
                            const origLoad = v.load.bind(v);
                            v.load = function() { srcLoads++; return origLoad(); };
                        }
                        // Drag across 10 segments over ~180ms (every 20ms)
                        for (let seg = 1; seg < 10; seg++) {
                            player._scrubber.value = String(seg * 2 + 0.5);
                            player._scrubber.dispatchEvent(new Event('input'));
                            await new Promise(r => setTimeout(r, 20));
                        }
                        const loadsDuringDrag = srcLoads;
                        const clipLabelDuringDrag = player._clipEl.textContent;
                        // Release pointer (change)
                        player._scrubber.value = String(9 * 2 + 0.5);
                        player._scrubber.dispatchEvent(new Event('change'));
                        const loadsAfterChange = srcLoads;
                        player.destroy();
                        return { loadsDuringDrag, loadsAfterChange, clipLabelDuringDrag };
                    }""")
                    print(f"[scrub-debounce] {scrub}")
                    assert scrub["loadsDuringDrag"] == 0, f"expected 0 loads during rapid drag, got {scrub['loadsDuringDrag']}"
                    assert scrub["loadsAfterChange"] == 1, f"expected 1 load on change, got {scrub['loadsAfterChange']}"
                    assert "Clip 10" in scrub["clipLabelDuringDrag"], f"expected readout to show Clip 10, got {scrub['clipLabelDuringDrag']}"

                page.close()
        finally:
            browser.close()
    print("ALL COMPACT PERF REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    import sys
    shot = sys.argv[1] if len(sys.argv) > 1 else None
    main(screenshot_path=shot)
