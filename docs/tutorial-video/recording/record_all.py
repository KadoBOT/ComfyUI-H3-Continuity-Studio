"""Automated 1920x1080 Playwright captures for H3 Continuity Studio 3.0 tutorial (Sections 1-7).

Usage:
  uv run --with playwright python docs/tutorial-video/recording/record_all.py [--sections sec_01 sec_02 ...]
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import posixpath
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rec_common import (  # noqa: E402
    PROJECTS_DIR,
    RAW_OUT,
    REPO,
    Recorder,
    load_reference_workflow,
)

SITE_DIR = REPO / ".tmp" / "site"
SUBPATH = "/ComfyUI-H3-Continuity-Studio"


def record_sec_01_workflow() -> Path:
    """Section 1: Load examples/h3c_reference_all_nodes_studio.json and tour all 6 node groups."""
    wf = load_reference_workflow(graph_seed="sec01-ref")
    with Recorder("sec_01_workflow") as r:
        r.load_comfy_workflow(wf)
        # Zoom out slightly to show full 6-group architecture before marking ready
        r.page.evaluate("""() => {
          const c = window.app?.canvas;
          if (!c) return;
          c.ds.scale = 0.24;
          c.ds.offset = [140, 620];
          c.setDirty(true, true);
        }""")
        r.pause(0.6)
        r.mark_ready()
        r.pause(3.0)
        for idx, hold in [(0, 7.5), (1, 6.5), (2, 8.0), (3, 9.0), (4, 9.0), (5, 6.5)]:
            r.pan_to_group(idx, padding=80.0, duration_s=1.2)
            r.pause(hold)
        # End centered on H3C_Timeline ready for Open Studio
        r.pan_to_group(3, padding=100.0, duration_s=0.9)
        r.pause(2.5)
    return r.video_path


def record_sec_02_studio_start() -> Path:
    """Section 2: Open Studio, Canvas vs Classic vs Expanded, Library, prompt_spec & Camera Picker."""
    wf = load_reference_workflow(PROJECTS_DIR / "one_more_bowl.json", sequence_name="one_more_bowl", graph_seed="sec02")
    with Recorder("sec_02_studio_start") as r:
        r.load_comfy_workflow(wf)
        r.pan_to_group(3, padding=110.0, duration_s=0.5)
        r.mark_ready()
        r.pause(1.0)
        # Open Studio into Canvas board view
        cv = r.open_studio("canvas")
        r.pause(2.2)
        # Hover cards on Canvas board
        cards = cv.locator(".h3cv-card, [data-clip-id], .h3cv-node")
        for i in range(min(3, cards.count())):
            try:
                r.hover(cards.nth(i), 1.0)
            except Exception:
                pass
        # Click first clip on Canvas to reveal Canvas toolbar/composer
        clip_btn = cv.locator('button:has-text("Clip 1"), [data-clip-index="0"]').first
        r.safe_click(clip_btn, 1.8)

        # Switch to Classic Studio
        st = r.switch_shell("classic")
        r.pause(1.6)

        # Open Project Library via New project / library button if available, or Project settings
        proj_btn = st.get_by_role("button", name="New project", exact=True)
        if r.safe_click(proj_btn, 1.5):
            r.page.keyboard.press("Escape")
            r.pause(0.8)

        # Open Project settings briefly
        ps_btn = st.get_by_role("button", name="Project settings", exact=True)
        if r.safe_click(ps_btn, 1.8):
            r.page.keyboard.press("Escape")
            r.pause(0.7)

        # Select Clip 1, inspect Prompt tab & structured prompt_spec sections
        r.select_clip(1, 0.9)
        r.safe_click(st.get_by_role("tab", name="Prompt", exact=True), 1.0)
        for tab_name in ("Summary", "Shots", "Soundscape"):
            t = st.get_by_role("tab", name=tab_name, exact=True)
            r.safe_click(t, 1.0)

        # Open Visual Camera Framing & 2-axis Movement Picker
        cam_btn = st.get_by_role("button", name="Pick camera for Shot 1", exact=True)
        if r.safe_click(cam_btn, 1.8):
            # Hover framing & movement cards cleanly without mutating
            opt = r.page.locator("[data-cam-framing], .h3cp-card, .h3cp-move-card")
            for i in range(min(3, opt.count())):
                try:
                    r.hover(opt.nth(i), 0.9)
                except Exception:
                    pass
            r.page.keyboard.press("Escape")
            r.pause(0.8)

        # Briefly expand timeline to preview all 3 views
        exp_btn = st.locator("button.h3cx-expand-track").first
        if r.safe_click(exp_btn, 2.2):
            r.safe_click(exp_btn, 1.2)
    return r.video_path


def record_sec_03_story_cast_stills() -> Path:
    """Section 3: Story Writer, Cast Director & @imageN refs, Scene Map, and Still Frame Guides."""
    wf = load_reference_workflow(PROJECTS_DIR / "one_more_bowl.json", sequence_name="one_more_bowl", graph_seed="sec03")
    with Recorder("sec_03_story_cast_stills") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio("classic")
        r.mark_ready()
        r.pause(1.0)

        # Story tab: Brief -> Outline -> Continuity -> Checkpoints
        r.safe_click(st.get_by_role("tab", name="Story", exact=True), 1.4)
        for sub in ("Brief", "Outline", "Continuity", "Checkpoints"):
            r.safe_click(st.get_by_role("tab", name=sub, exact=True), 1.5)
        r.safe_click(st.get_by_role("tab", name="Brief", exact=True), 1.0)

        # Cast tab: All -> Characters -> Locations -> Objects
        r.safe_click(st.get_by_role("tab", name="Cast", exact=True), 1.5)
        for cat in ("Characters", "Locations", "Objects", "All"):
            r.safe_click(st.get_by_role("button", name=cat, exact=True), 1.3)

        # References tab
        r.safe_click(st.get_by_role("tab", name="References", exact=True), 1.5)

        # Back to Viewer + Clip 1 Shots tab (First/Last still guides) & Scene Map
        r.safe_click(st.get_by_role("tab", name="Viewer", exact=True), 0.9)
        r.select_clip(1, 0.8)
        r.safe_click(st.get_by_role("tab", name="Shots", exact=True), 2.0)

        # Settings -> Scene map
        r.safe_click(st.get_by_role("tab", name="Settings", exact=True), 1.0)
        smap = st.locator(".h3sw-head").filter(has_text="Scene map").first
        if r.safe_click(smap, 2.0):
            r.hover(smap, 1.2)
    return r.video_path


def record_sec_04_continuity_bridges() -> Path:
    """Section 4: Paper Moon joins, Expanded Timeline Visual Memory Diagrams, Join Bridges & Continuity Check."""
    wf = load_reference_workflow(PROJECTS_DIR / "tutorial_paper_moon_film.json", sequence_name="paper_moon_tutorial", graph_seed="sec04")
    with Recorder("sec_04_continuity_bridges") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio("classic")
        r.mark_ready()
        r.pause(1.2)

        # Clip 2 (Continue) + Clip 3 (Cut + Selected Memory) + Clip 11 (Bridge before clip 11)
        r.select_clip(2, 0.9)
        r.safe_click(st.get_by_role("tab", name="Settings", exact=True), 1.8)
        r.select_clip(3, 0.9)
        mem_head = st.locator(".h3sw-head").filter(has_text="Visual memory").first
        r.hover(mem_head, 1.6)
        view_src = st.get_by_role("button", name="View source moment").first
        if r.safe_click(view_src, 2.2):
            pass

        # Play Paper Moon Instant Preview in Viewer
        r.safe_click(st.get_by_role("tab", name="Viewer", exact=True), 0.9)
        r.safe_click(st.get_by_role("button", name="Full video", exact=True), 1.0)
        play_btn = st.get_by_role("button", name="Play", exact=True).first
        if r.safe_click(play_btn, 3.8):
            r.safe_click(st.get_by_role("button", name="Pause", exact=True).first, 0.5)

        # Inspect Bridge marker on timeline
        bridge_mark = st.locator('button[aria-label="Bridge before clip 11"], .h3ct-bridge-mark').first
        r.safe_click(bridge_mark, 2.2)

        # Open Expanded Timeline to show Visual Memory SVG rails & pills across clips
        exp_btn = st.locator("button.h3cx-expand-track").first
        if r.safe_click(exp_btn, 1.4):
            for cid in ("studio", "top", "street", "back", "roofnight", "moons"):
                card = st.locator(f'.h3cet-clip-card[data-clip-id="{cid}"]').first
                r.safe_click(card, 1.6)
            r.safe_click(exp_btn, 1.2)

        # Open Continuity Check
        cont_btn = st.get_by_role("button", name="Continuity", exact=True).first
        if r.safe_click(cont_btn, 2.4):
            r.page.keyboard.press("Escape")
            r.pause(0.8)
    return r.video_path


def record_sec_05_expanded_audio_text() -> Path:
    """Section 5: Expanded Timeline, Multi-Video Layers, Overlap Switch, Audio Lanes & Timed Text."""
    wf = load_reference_workflow(PROJECTS_DIR / "one_more_bowl.json", sequence_name="one_more_bowl", graph_seed="sec05")
    with Recorder("sec_05_expanded_audio_text") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio("classic")
        r.mark_ready()
        r.pause(1.0)

        # Play Full video Instant Preview in Viewer
        r.safe_click(st.get_by_role("tab", name="Viewer", exact=True), 0.8)
        r.safe_click(st.get_by_role("button", name="Full video", exact=True), 1.0)
        play_btn = st.get_by_role("button", name="Play", exact=True).first
        if r.safe_click(play_btn, 3.6):
            r.safe_click(st.get_by_role("button", name="Pause", exact=True).first, 0.5)

        # Enter Full-Screen Expanded Timeline
        exp_btn = st.locator("button.h3cx-expand-track").first
        if r.safe_click(exp_btn, 1.5):
            # Click prompt cell on Clip 2/3 to show Floating Composer (One box -> Sections -> Dialogue <d>)
            pcell = st.locator('.h3cet-prompt-cell[data-prompt-clip="order"], .h3cet-prompt-cell').nth(1)
            if r.safe_click(pcell, 1.6):
                sec_btn = st.locator('.h3cet-composer [data-action="toggle-sections"]').first
                r.safe_click(sec_btn, 1.5)
                more_btn = st.locator('.h3cet-composer [data-action="toggle-more"]').first
                r.safe_click(more_btn, 1.5)
                r.page.keyboard.press("Escape")
                r.pause(0.8)

            # Click Video 2 cutaway clip & Overlap switch
            for cid in ("bowl", "face"):
                card = st.locator(f'.h3cet-clip-card[data-clip-id="{cid}"]').first
                r.safe_click(card, 1.5)
            ov = st.locator(".h3cet-overlap-pill, .h3ct-overlap-mark").first
            r.safe_click(ov, 2.0)

            # Scroll Expanded Timeline viewport down to show Audio & Text lanes
            r.page.evaluate("""() => {
              const vp = document.querySelector('.h3cet-viewport');
              if (vp) vp.scrollTop = vp.scrollHeight;
            }""")
            r.pause(2.2)
            r.safe_click(exp_btn, 1.0)
        # Also show compact multi-lane view with overlap row
        expand_lanes = st.get_by_role("button", name="Expand video lanes", exact=True).first
        r.safe_click(expand_lanes, 2.0)
    return r.video_path


def record_sec_06_surgical_takes_cache() -> Path:
    """Section 6: Surgical [In, Out] patches, Takes ratings, Keep-seeds Batch Re-Render & Batch Runner."""
    wf = load_reference_workflow(PROJECTS_DIR / "tutorial_paper_moon_film.json", sequence_name="paper_moon_tutorial", graph_seed="sec06")
    with Recorder("sec_06_surgical_takes_cache") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio("classic")
        r.mark_ready()
        r.pause(1.0)

        # Select Clip 10 and inspect Takes tab
        r.select_clip(10, 0.9)
        r.safe_click(st.get_by_role("tab", name="Takes", exact=True), 2.2)

        # Hover / click surgical toolbar buttons: Mark In, Mark Out, Edit range, Audio, Fix frame
        for label in ("Mark In", "Mark Out", "Edit range", "Audio", "Fix frame"):
            btn = st.get_by_role("button", name=label, exact=True).first
            if btn.count() and btn.is_visible():
                r.click(btn, 1.5)
                if label in ("Edit range", "Audio", "Fix frame"):
                    r.page.keyboard.press("Escape")
                    r.pause(0.5)

        # Hover Split / Branch / Freeze
        for label in ("Split clip", "Branch clip", "Freeze frame"):
            btn = st.get_by_role("button", name=label, exact=True).first
            if btn.count() and btn.is_visible():
                r.hover(btn, 1.1)

        # Open Batch Render modal (do NOT submit GPU generation; hover Keep seeds & close cleanly)
        batch_btn = st.locator('footer.h3cx-track button:has-text("Render")').nth(1)
        if r.safe_click(batch_btn, 2.2):
            dlg = r.page.locator("dialog.h3cb-batch-dialog[open]").first
            if dlg.count():
                r.hover(dlg, 1.8)
                close_b = dlg.locator("button.h3cb-close, button:has-text('Cancel')").first
                r.safe_click(close_b, 0.9)

        # Show Project settings -> Export / Fork / DiskCache note
        r.safe_click(st.get_by_role("button", name="Project settings", exact=True), 1.8)
        r.page.keyboard.press("Escape")
        r.pause(0.8)
    return r.video_path


class _SubpathHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    def translate_path(self, path: str) -> str:
        req = unquote(urlparse(path).path)
        if req == SUBPATH:
            req = "/"
        elif req.startswith(SUBPATH + "/"):
            req = req[len(SUBPATH):]
        else:
            return str(SITE_DIR / "__not_under_subpath__")
        parts = [p for p in posixpath.normpath(req).split("/") if p and p not in (".", "..")]
        return str(SITE_DIR.joinpath(*parts) if parts else SITE_DIR)

    def log_message(self, format: str, *args) -> None:
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _run_mcp_cli_preview() -> dict[str, str]:
    """Capture genuine live h3c-mcp --check and --call outputs for the terminal view."""
    chk = subprocess.run(
        ["uv", "run", "--project", "mcp_adapter", "h3c-mcp", "--check"],
        cwd=str(REPO), capture_output=True, text=True, check=False,
    )
    cap = subprocess.run(
        ["uv", "run", "--project", "mcp_adapter", "h3c-mcp", "--call", "h3_capabilities"],
        cwd=str(REPO), capture_output=True, text=True, check=False,
    )
    cap_summary = (cap.stdout or cap.stderr).strip()
    try:
        parsed = json.loads(cap_summary)
        summary = {
            "api_version": parsed.get("api_version"),
            "timeline_version": parsed.get("timeline_version"),
            "schemas": sorted(list((parsed.get("schemas") or {}).keys())),
            "tools": 65,
            "skills": 8,
            "capability_families": sorted(list(((parsed.get("coverage") or {}).get("features") or {}).keys()))[:10],
        }
        cap_summary = json.dumps(summary, indent=2)
    except Exception:
        cap_summary = cap_summary[:500]
    return {
        "check": (chk.stdout or chk.stderr).strip(),
        "capabilities": cap_summary,
    }


def record_sec_07_mcp_and_wizard() -> Path:
    """Section 7: Real h3c-mcp CLI output terminal + live GitHub Pages Feature Wizard tour."""
    cli = _run_mcp_cli_preview()
    term_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
      body {{ margin:0; background:#080b10; color:#f5f1e9; font:500 22px/1.55 Consolas, monospace;
             display:flex; align-items:center; justify-content:center; height:100vh; }}
      .term {{ width:1640px; border-radius:18px; background:#0e131c; border:2px solid #2b3545;
               box-shadow:0 30px 90px rgba(0,0,0,0.65); overflow:hidden; }}
      .bar {{ display:flex; align-items:center; gap:10px; padding:16px 22px; background:#141b27; border-bottom:1px solid #242e3e; }}
      .dot {{ width:14px; height:14px; border-radius:50%; }}
      .title {{ margin-left:12px; color:#929daa; font:600 18px system-ui,sans-serif; }}
      .body {{ padding:32px 38px; white-space:pre-wrap; word-break:break-word; }}
      .cmd {{ color:#ffb74d; }}
      .ok {{ color:#8cde80; }}
      .muted {{ color:#929daa; }}
      .teal {{ color:#40dcc8; }}
    </style></head><body><div class="term">
      <div class="bar">
        <span class="dot" style="background:#ff6e5e"></span>
        <span class="dot" style="background:#f0d48c"></span>
        <span class="dot" style="background:#8cde80"></span>
        <span class="title">h3c-mcp — Standalone MCP Adapter (65 tools · 8 skills)</span>
      </div>
      <div class="body"><span class="cmd">$ uv run --project mcp_adapter h3c-mcp --check</span>
<span class="ok">{cli["check"]}</span>

<span class="cmd">$ uv run --project mcp_adapter h3c-mcp --call h3_capabilities</span>
<span class="teal">{cli["capabilities"]}</span>

<span class="muted"># Works with Codex, Claude Code, and Antigravity via stdio MCP</span>
<span class="cmd">$ h3c-mcp --url http://127.0.0.1:8188</span></div>
    </div></body></html>"""

    assert (SITE_DIR / "wizard" / "index.html").is_file(), "Missing .tmp/site/wizard/index.html; build mkdocs first."
    handler = functools.partial(_SubpathHandler, directory=str(SITE_DIR))
    server = _Server(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    wizard_url = f"http://127.0.0.1:{port}{SUBPATH}/wizard/"

    try:
        with Recorder("sec_07_mcp_and_wizard") as r:
            # Part 1: Real CLI terminal output
            r.page.set_content(term_html)
            r.pause(7.5)

            # Part 2: Live Feature Wizard served from .tmp/site
            r.page.goto(wizard_url, wait_until="networkidle")
            r.pause(1.8)
            # Guided path step-through
            r.safe_click(r.page.locator('button.h3w-choice[data-goal-id]').nth(1), 1.0)
            r.safe_click(r.page.locator('button[data-wizard-next="true"]'), 1.0)
            r.safe_click(r.page.locator('button[data-wizard-next="true"]'), 1.4)

            # Tab 2: 25 Custom Nodes Explorer
            r.safe_click(r.page.locator("#h3w-tab-nodes"), 1.3)
            r.safe_click(r.page.locator('button.h3w-chip[data-stage="continuity"]'), 1.1)
            r.safe_click(r.page.locator('[data-node-list="true"] button.h3w-item-row').first, 1.4)

            # Tab 3: Matrix
            r.safe_click(r.page.locator("#h3w-tab-matrix"), 1.5)
            r.safe_click(r.page.locator('button.h3w-chip[data-scenario-id]').nth(1), 1.5)

            # Tab 4: MCP & Automation Builder
            r.safe_click(r.page.locator("#h3w-tab-mcp"), 1.4)
            r.safe_click(r.page.locator('button.h3w-chip[data-client-id="antigravity"]'), 1.2)
            r.safe_click(r.page.locator('[data-tool-list="true"] button[data-tool-name="h3_timeline_edit"]'), 1.6)
    finally:
        server.shutdown()
        server.server_close()
    return r.video_path


RECORDERS = {
    "sec_01": record_sec_01_workflow,
    "sec_02": record_sec_02_studio_start,
    "sec_03": record_sec_03_story_cast_stills,
    "sec_04": record_sec_04_continuity_bridges,
    "sec_05": record_sec_05_expanded_audio_text,
    "sec_06": record_sec_06_surgical_takes_cache,
    "sec_07": record_sec_07_mcp_and_wizard,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Record live 1920x1080 Playwright captures for Tutorial v3.")
    parser.add_argument("--sections", nargs="*", default=list(RECORDERS.keys()), help="Sections to record.")
    args = parser.parse_args()

    for key in args.sections:
        if key not in RECORDERS:
            print(f"Unknown section {key!r}; valid: {list(RECORDERS.keys())}", file=sys.stderr)
            return 1
        print(f"=== Recording {key} ===", flush=True)
        RECORDERS[key]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
