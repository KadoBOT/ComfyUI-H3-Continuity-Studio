"""Automated 1920x1080 Playwright captures for H3 Continuity Studio 3.0 tutorial (Classic Studio-first).

Usage:
  uv run --with playwright python docs/tutorial-video/recording/record_all.py [--sections sec_01 sec_02 ...]
"""
from __future__ import annotations

import argparse
import copy
import functools
import http.server
import json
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
    COMFY_URL,
    RAW_OUT,
    REPO,
    Recorder,
    api_json,
    cleanup_demo_projects,
    load_demo_project_state,
    load_reference_workflow,
    save_demo_project_state,
)

SITE_DIR = REPO / ".tmp" / "site"
SUBPATH = "/ComfyUI-H3-Continuity-Studio"
COMFY_SEQUENCES_DIR = Path("D:/Projects/ComfyUI_windows_portable/ComfyUI/output/h3_sequences")


def _find_full_video(sequence_name: str) -> Path | None:
    seq_dir = COMFY_SEQUENCES_DIR / sequence_name
    if not seq_dir.is_dir():
        return None
    for pat in (f"{sequence_name}_full.mp4", "tracks@*.mp4", "*_full.mp4"):
        matches = sorted(seq_dir.glob(pat), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches:
            return matches[0]
    mp4s = sorted(seq_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    return mp4s[0] if mp4s else None


def record_sec_01_workflow() -> Path:
    """Section 1: Start from a blank ComfyUI node graph, wire core nodes live, then tour 25-node reference workflow."""
    wf = load_reference_workflow(graph_seed="sec01-ref")
    with Recorder("sec_01_workflow") as r:
        r.open_blank_comfy()
        r.mark_ready()
        r.pause(1.8)

        # Build the core spine live on the empty ComfyUI node graph
        r.page.evaluate("""() => {
          const g = window.app.graph;
          const add = (type, pos, title) => {
            const n = LiteGraph.createNode(type);
            if (!n) return null;
            n.pos = pos;
            if (title) n.title = title;
            g.add(n);
            return n;
          };
          const unet = add('UNETLoader', [60, 80]);
          const clip = add('CLIPLoader', [60, 230]);
          const vvae = add('VAELoader', [60, 390], 'Video VAE');
          const avae = add('VAELoader', [60, 520], 'Audio VAE');
          const tiny = add('ModelPreviewOverrideKJ', [420, 80]);
          if (unet && tiny) unet.connect(0, tiny, 0);
          if (avae && tiny) avae.connect(0, tiny, 2);

          const tl = add('H3C_Timeline', [420, 290]);
          if (clip && tl) clip.connect(0, tl, 0);
          if (vvae && tl) vvae.connect(0, tl, 1);
          if (avae && tl) avae.connect(0, tl, 2);

          window.app.canvas.setDirty(true, true);
        }""")
        r.pause(3.2)

        r.page.evaluate("""() => {
          const g = window.app.graph;
          const find = (type) => (g._nodes || []).find(n => n.type === type);
          const add = (type, pos) => {
            const n = LiteGraph.createNode(type);
            if (!n) return null;
            n.pos = pos;
            g.add(n);
            return n;
          };
          const tiny = find('ModelPreviewOverrideKJ');
          const tl = find('H3C_Timeline');
          const vvae = (g._nodes || []).filter(n => n.type === 'VAELoader')[0];
          const avae = (g._nodes || []).filter(n => n.type === 'VAELoader')[1];

          const cont = add('H3C_ContinuationModel', [820, 80]);
          const prot = add('H3C_ContinuityProtection', [1140, 80]);
          const shift = add('MiniMaxH3SigmaShift', [1140, 280]);
          const guider = add('BasicGuider', [1140, 410]);
          const sched = add('BasicScheduler', [1140, 520]);
          const noise = add('RandomNoise', [1140, 650]);
          const sel = add('KSamplerSelect', [1140, 760]);
          const samp = add('SamplerCustomAdvanced', [1480, 260]);
          const cache = add('H3C_DiskCache', [1800, 260]);
          const dec = add('H3C_ContextAVDecode', [2120, 260]);
          const save = add('H3C_SaveSegment', [2440, 260]);

          if (tiny && cont) tiny.connect(0, cont, 0);
          if (tl && cont) tl.connect(8, cont, 1);
          if (cont && prot) cont.connect(0, prot, 0);
          if (tl && prot) { tl.connect(2, prot, 1); tl.connect(4, prot, 2); }
          if (prot && shift) prot.connect(0, shift, 0);
          if (shift && guider) shift.connect(0, guider, 0);
          if (tl && guider) tl.connect(0, guider, 1);
          if (shift && sched) shift.connect(0, sched, 0);
          if (noise && samp) noise.connect(0, samp, 0);
          if (guider && samp) guider.connect(0, samp, 1);
          if (sel && samp) sel.connect(0, samp, 2);
          if (sched && samp) sched.connect(0, samp, 3);
          if (tl && samp) tl.connect(2, samp, 4);
          if (samp && cache) samp.connect(0, cache, 0);
          if (cache && dec) cache.connect(0, dec, 0);
          if (vvae && dec) vvae.connect(0, dec, 1);
          if (avae && dec) avae.connect(0, dec, 2);
          if (dec && save) { dec.connect(0, save, 0); dec.connect(1, save, 1); }

          const c = window.app.canvas;
          c.ds.scale = 0.56;
          c.ds.offset = [40, 120];
          c.setDirty(true, true);
        }""")
        r.pause(5.0)

        # Load the complete 25-node reference workflow and pan smoothly across all 6 labeled groups
        r.page.evaluate("async (wf) => { await window.app.loadGraphData(wf); }", wf)
        r.pause(1.0)
        r.dismiss_modals()
        r.page.evaluate("""() => {
          const c = window.app?.canvas;
          if (!c) return;
          c.ds.scale = 0.24;
          c.ds.offset = [140, 620];
          c.setDirty(true, true);
        }""")
        r.pause(2.5)
        for idx, hold in [(0, 4.0), (1, 3.6), (2, 4.2), (3, 4.8), (4, 4.5), (5, 3.6)]:
            r.pan_to_group(idx, padding=80.0, duration_s=0.9)
            r.pause(hold)
        r.pan_to_group(3, padding=105.0, duration_s=0.8)
        r.pause(2.0)
    return r.video_path


def record_sec_02_studio_start() -> Path:
    """Section 2: Open Studio -> New empty project -> Settings -> Story -> Cast -> Live Still & @image1."""
    cleanup_demo_projects(("lantern_pier", "smoke_test"))
    wf = load_reference_workflow(sequence_name="lantern_pier", width=768, height=448, context_frames="22", graph_seed="lantern-pier")
    with Recorder("sec_02_studio_start") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio()
        r.mark_ready()
        r.pause(0.8)

        # Create brand-new empty project from scratch
        r.click(st.get_by_role("button", name="New project", exact=True), 0.9)
        dlg = r.page.locator("dialog.h3cx-new-project[open]")
        title_in = dlg.locator('input[aria-label="Project title (optional)"]')
        title_in.click()
        title_in.fill("Lantern Pier")
        r.pause(0.7)
        r.click(dlg.get_by_role("button", name="Create project", exact=True), 1.4)

        binding = r.read_timeline_project_binding()
        print("[sec_02] Created brand-new project:", binding, flush=True)
        save_demo_project_state({
            "project_id": binding.get("project_id", ""),
            "sequence": binding.get("sequence", "lantern_pier"),
            "width": binding.get("width", 768),
            "height": binding.get("height", 448),
            "context_frames": binding.get("context_frames", "22"),
        })

        # Project settings: shared prompt, Long continuing chains protection, Autosave & Save checkpoint
        r.click(st.get_by_role("button", name="Project settings", exact=True), 1.1)
        shared = st.locator('.h3cx-project-prompt textarea[aria-label="Shared prompt"]').first
        if shared.count() and shared.is_visible():
            shared.fill("Painterly cinematic twilight harbor atmosphere, warm amber lantern light, calm dark indigo water.")
            shared.dispatch_event("input")
            r.pause(0.8)
        chain_sum = st.locator('.h3cx-project-section summary:has-text("Long continuing chains"):visible').first
        if r.safe_click(chain_sum, 0.9):
            ctx_noise = st.locator('.h3cx-project-section label.h3ct-field:has-text("Context noise") input[type="checkbox"]:visible').first
            if ctx_noise.count() and ctx_noise.is_visible() and not ctx_noise.is_checked():
                r.click(ctx_noise, 0.7)
        save_cp = st.locator('.h3cx-project-section button:has-text("Save checkpoint"):visible').first
        r.safe_click(save_cp, 1.0)

        # Story tab: Brief -> Outline -> Continuity -> Checkpoints
        r.click(st.locator("#h3cx-tab-story"), 1.0)
        story_title = st.locator('input[aria-label="Story title"]').first
        if story_title.count():
            story_title.fill("Lantern Pier")
            story_title.dispatch_event("change")
        premise = st.locator('textarea[aria-label="Story premise"]').first
        if premise.count():
            premise.fill("Mira, a harbor keeper in a navy wool coat, walks down a lantern-lit wooden pier at twilight and lifts an amber beacon toward the misty bay.")
            premise.dispatch_event("change")
        r.safe_click(st.locator('button.h3cx-preset-pill:has-text("Short film")').first, 0.6)
        r.safe_click(st.locator('button.h3cx-preset-pill:has-text("15s")').first, 0.6)
        r.pause(0.8)
        for sub in ("Outline", "Continuity", "Checkpoints", "Brief"):
            r.safe_click(st.get_by_role("tab", name=sub, exact=True), 1.0)

        # Cast tab: Visual style + Character Mira + Location Lantern Pier
        r.click(st.locator("#h3cx-tab-cast"), 1.0)
        vstyle = st.locator('textarea[aria-label="Style of every clip"]').first
        if vstyle.count():
            vstyle.fill("Warm amber tungsten lantern highlights against deep indigo twilight sky, crisp painterly realism.")
            vstyle.dispatch_event("input")
            r.pause(0.4)
            r.safe_click(st.locator('button[data-key="style-apply"]').first, 0.8)

        # Entity 1: Mira
        r.click(st.get_by_role("button", name="+ Add entity", exact=True), 0.8)
        name_in = st.locator('input[data-key="name"]').first
        name_in.fill("Mira")
        name_in.dispatch_event("change")
        r.pause(0.6)
        desc_in = st.locator('textarea[data-key="description"]').first
        desc_in.fill("Young harbor keeper in a weathered navy wool coat and knit scarf holding a glowing amber paper lantern")
        desc_in.dispatch_event("input")
        r.safe_click(st.locator('button[data-key="description-apply"]').first, 0.8)

        # Entity 2: Lantern Pier
        r.click(st.get_by_role("button", name="+ Add entity", exact=True), 0.8)
        kind_sel = st.locator('select[data-key="kind"]').first
        kind_sel.select_option("place")
        r.pause(0.5)
        name_in = st.locator('input[data-key="name"]').first
        name_in.fill("Lantern Pier")
        name_in.dispatch_event("change")
        r.pause(0.6)
        desc_in = st.locator('textarea[data-key="description"]').first
        desc_in.fill("Weathered wooden harbor pier strung with warm paper lanterns over calm dark indigo water at twilight")
        desc_in.dispatch_event("input")
        r.safe_click(st.locator('button[data-key="description-apply"]').first, 0.8)

        # Back to Viewer, add Clip 1 and schedule Mira + Lantern Pier on Clip 1
        r.click(st.locator("#h3cx-tab-viewer"), 0.8)
        r.click(st.get_by_role("button", name="Add clip", exact=True).first, 0.8)
        r.select_clip(1, 0.5)
        r.click(st.get_by_role("tab", name="Settings", exact=True), 0.5)
        exact_sw = st.locator('.h3sw-head', has_text='Exact length').first
        r.click(exact_sw, 0.4)
        frames_in = st.locator('label.h3ct-field', has_text='Frames').locator('input[type="number"]').first
        frames_in.fill("56")
        frames_in.dispatch_event("change")
        r.pause(0.4)

        # Schedule Mira + Lantern Pier via Clip 1 Cast strip controls
        r.click(st.get_by_role("tab", name="Prompt", exact=True), 0.5)
        add_cast_btn = st.locator('button[data-key="schedule-add"]:visible').first
        if r.safe_click(add_cast_btn, 0.6):
            r.safe_click(r.page.locator('.h3cc-popover button:has-text("Mira"):visible').first, 0.6)
            if r.page.locator('.h3cc-popover:visible').count():
                r.page.keyboard.press("Escape")
                r.pause(0.3)
        add_place_btn = st.locator('button[data-key="schedule-place"]:visible').first
        if r.safe_click(add_place_btn, 0.6):
            r.safe_click(r.page.locator('.h3cc-popover button:has-text("Lantern Pier"):visible').first, 0.6)
            if r.page.locator('.h3cc-popover:visible').count():
                r.page.keyboard.press("Escape")
                r.pause(0.3)

        # Open Cast tab -> Prepare references panel, switch to Characters category, enable Prepare characters, generate live still via H3C_MiniMaxH3ImageStill, and click Use as reference
        r.click(st.locator("#h3cx-tab-cast"), 1.0)
        prep_sum = st.locator('.h3cr-preparation summary:visible').first
        if prep_sum.count() and not st.locator('.h3cr-preparation[open]').count():
            r.safe_click(prep_sum, 0.7)
        char_tab = st.locator('.h3cr-tabs [role="tab"][aria-label="Characters"]:visible').first
        r.safe_click(char_tab, 0.7)
        char_toggle = st.locator('button.h3cr-prepare[aria-label="Prepare characters references"]:visible').first
        if char_toggle.count() and char_toggle.get_attribute("aria-checked") != "true":
            r.click(char_toggle, 0.8)
        auto_chk = st.locator('input[aria-label="Auto-approve generated references"]:visible').first
        if auto_chk.count() and auto_chk.is_checked():
            r.click(auto_chk, 0.5)
        mira_row = st.locator('.h3cr-item-row:has-text("Mira") button.h3cr-item:visible').first
        r.safe_click(mira_row, 0.8)
        gen_ref = st.get_by_role("button", name="Generate reference", exact=True).first
        if gen_ref.count() and gen_ref.is_visible() and not gen_ref.is_disabled():
            print("[sec_02] Generating live Mira reference still via H3C_MiniMaxH3ImageStill...", flush=True)
            r.click(gen_ref, 0.8)
            for _ in range(180):
                use_btn = st.get_by_role("button", name="Use as reference", exact=True).first
                if use_btn.count() and use_btn.is_visible() and not use_btn.is_disabled():
                    r.pause(0.8)
                    r.click(use_btn, 1.2)
                    print("[sec_02] Approved Mira reference via Use as reference!", flush=True)
                    break
                approved_btn = st.get_by_role("button", name="Approved reference", exact=True).first
                if approved_btn.count() and approved_btn.is_visible():
                    r.pause(0.8)
                    print("[sec_02] Mira reference auto-approved!", flush=True)
                    break
                r.pause(0.5)
        else:
            print("[sec_02] Note: Generate reference not ready; disabled=", gen_ref.is_disabled() if gen_ref.count() else "missing", flush=True)

        # Persist Mira's approved @image slot into demo_project.json
        cur_proj = api_json(f"/h3c/projects/{binding['project_id']}")["project"]
        mira_pics = ((cur_proj.get("timeline", {}).get("bible", {}).get("entities") or [{}])[0].get("pictures") or [])
        mira_slot = mira_pics[0] if mira_pics else ""
        save_demo_project_state({
            **json.loads((RAW_OUT / "demo_project.json").read_text(encoding="utf-8")),
            "mira_slot": mira_slot,
        })
        print("[sec_02] Saved mira_slot=", repr(mira_slot), flush=True)

        # Briefly inspect Shots tab (frame guides) & Scene map on Clip 1
        r.click(st.locator("#h3cx-tab-viewer"), 0.8)
        r.select_clip(1, 0.6)
        r.safe_click(st.get_by_role("tab", name="Shots", exact=True), 1.5)
        r.safe_click(st.get_by_role("tab", name="Settings", exact=True), 0.7)
        smap = st.locator(".h3sw-head").filter(has_text="Scene map").first
        r.safe_click(smap, 1.4)
        r.pause(1.0)
    return r.video_path


def record_sec_03_clips_and_live_render() -> Path:
    """Section 3: Author 3 clips (56f, 51f, 56f), use Camera Picker, live GPU render with Pin PiP, and play Full video."""
    demo = load_demo_project_state()
    proj = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
    wf = load_reference_workflow(
        project_id=demo["project_id"],
        sequence_name=demo["sequence"],
        timeline_obj=proj["timeline"],
        width=demo["width"],
        height=demo["height"],
        context_frames=demo["context_frames"],
        graph_seed="lantern-pier",
    )

    with Recorder("sec_03_clips_and_live_render") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio()
        r.click(st.locator("#h3cx-tab-viewer"), 0.5)
        r.mark_ready()
        r.pause(0.8)

        mira_ref = f"@{demo['mira_slot']} " if demo.get("mira_slot") else ""
        # Clip 1 (56f, 17k+5): prompt_spec + Camera Picker + approved Mira ref
        r.select_clip(1, 0.6)
        r.click(st.get_by_role("tab", name="Prompt", exact=True), 0.6)
        r.safe_click(st.get_by_role("button", name="Sections", exact=True), 0.5)
        sum_box = st.locator('textarea[data-key="Summary"]').first
        if sum_box.count():
            sum_box.fill(f"{mira_ref}Mira stands at the edge of the weathered wooden pier holding a glowing amber paper lantern at twilight.")
            sum_box.dispatch_event("change")
            r.pause(0.6)
        r.safe_click(st.get_by_role("tab", name="Shots", exact=True).nth(1) if st.get_by_role("tab", name="Shots").count() > 1 else st.locator('.h3pf-tabs [role="tab"]:has-text("Shots")').first, 0.7)
        cam_btn = st.get_by_role("button", name="Pick camera for Shot 1", exact=True).first
        if r.safe_click(cam_btn, 1.0):
            cam_modal = r.page.locator(".h3cam").first
            if cam_modal.count() and cam_modal.is_visible():
                cards = cam_modal.locator(".h3cam-card:visible")
                for i in range(min(3, cards.count())):
                    r.hover(cards.nth(i), 0.6)
                if cards.count():
                    r.safe_click(cards.first, 0.5)
                move_tab = cam_modal.locator('.h3cam-mode-btn:has-text("Movement")').first
                if r.safe_click(move_tab, 0.6):
                    mcards = cam_modal.locator(".h3cam-card:visible")
                    if mcards.count():
                        r.safe_click(mcards.first, 0.6)
                apply_cam = cam_modal.locator('.h3cam-actions button.h3ct-primary').first
                if apply_cam.count() and not apply_cam.is_disabled():
                    r.safe_click(apply_cam, 0.6)
                else:
                    r.safe_click(cam_modal.locator('.h3cam-actions button:has-text("Cancel")').first, 0.6)
                cam_modal.wait_for(state="detached", timeout=5000)

        # Fill Shot 1 Subject / Scene, Main Action, and Scene sound in structured Sections mode
        subj_in = st.locator('textarea[data-key="Shot 1 Subject / Scene"]').first
        if subj_in.count():
            subj_in.fill(f"{mira_ref}Mira stands on the weathered wooden harbor pier holding a glowing amber paper lantern at twilight.")
            subj_in.dispatch_event("change")
            r.pause(0.5)
        act_in = st.locator('textarea[data-key="Shot 1 Main Action"]').first
        if act_in.count():
            act_in.fill("Gentle twilight breeze moves her navy coat as warm amber lantern light shimmers across the dark rippling water.")
            act_in.dispatch_event("change")
            r.pause(0.5)
        snd_in = st.locator('textarea[data-key="Shot 1 Scene sound"]').first
        if snd_in.count():
            snd_in.fill("Soft wooden pier creaks and gentle lapping harbor waves.")
            snd_in.dispatch_event("change")
            r.pause(0.5)

        # Briefly preview the compiled Raw text prompt
        r.safe_click(st.get_by_role("button", name="Raw text", exact=True), 0.9)

        # Add Clip 2 (51f, 17k grid, Continue)
        r.click(st.get_by_role("button", name="Add clip", exact=True).first, 0.8)
        r.select_clip(2, 0.6)
        r.click(st.get_by_role("tab", name="Settings", exact=True), 0.5)
        r.click(st.locator('.h3sw-head', has_text='Exact length').first, 0.4)
        f2 = st.locator('label.h3ct-field', has_text='Frames').locator('input[type="number"]').first
        f2.fill("51")
        f2.dispatch_event("change")
        r.pause(0.4)
        r.click(st.get_by_role("tab", name="Prompt", exact=True), 0.5)
        r.safe_click(st.get_by_role("button", name="Raw text", exact=True), 0.4)
        p2 = st.locator('textarea[aria-label="Clip prompt (raw text)"]')
        p2.fill(
            f"summary:\n{mira_ref}Mira lifts the glowing amber lantern high toward the misty twilight bay.\n\n"
            "detailed_description:\nSmooth continuation as Mira raises the lantern, golden light brightening her face and coat while soft ripples shimmer across the harbor."
        )
        p2.dispatch_event("input")
        r.pause(0.8)

        # Add Clip 3 (56f, 17k+5 grid, Cut + Same scene memory)
        r.click(st.get_by_role("button", name="Add clip", exact=True).first, 0.8)
        r.select_clip(3, 0.6)
        r.click(st.get_by_role("tab", name="Settings", exact=True), 0.5)
        r.click(st.locator('.h3sw-head', has_text='Exact length').first, 0.4)
        f3 = st.locator('label.h3ct-field', has_text='Frames').locator('input[type="number"]').first
        f3.fill("56")
        f3.dispatch_event("change")
        r.pause(0.4)
        cut_sw = st.locator('.h3sw-head', has_text='Cut').first
        r.safe_click(cut_sw, 0.5)
        r.click(st.get_by_role("tab", name="Prompt", exact=True), 0.5)
        r.safe_click(st.get_by_role("button", name="Raw text", exact=True), 0.4)
        p3 = st.locator('textarea[aria-label="Clip prompt (raw text)"]')
        p3.fill(
            f"summary:\nClose-up of {mira_ref}Mira smiling softly in warm amber lantern light as a distant harbor beacon blinks.\n\n"
            "detailed_description:\nReverse angle close-up matching the twilight pier lighting, gentle wind in her hair, distant buoy bell and calm water."
        )
        p3.dispatch_event("input")
        r.pause(0.8)

        # Trigger live GPU rendering inside Studio for all 3 clips!
        existing_batch_ids = {
            b.get("id")
            for b in api_json(f"/h3c/timeline/batches?sequence={demo['sequence']}&include_finished=1").get("batches", [])
        }
        render_all = st.locator('footer.h3cx-track button.h3ct-primary:has-text("remaining"):visible').first
        print("[sec_03] Triggering live GPU Render remaining for 3 clips...", repr(render_all.inner_text()), flush=True)
        r.click(render_all, 0.8)
        # If batch confirmation dialog opens, confirm its primary Render button
        dlg = r.page.locator("dialog.h3cb-batch-dialog[open]").first
        if dlg.count():
            go_btn = dlg.locator('button:has-text("in order"), button.h3cb-primary').first
            r.safe_click(go_btn, 0.6)

        t0 = time.monotonic()
        pip_pinned = False
        saw_tinyvae_frame = False
        while time.monotonic() - t0 < 420:
            pip_btn = st.locator('button:has-text("Pin PiP"), button:has-text("PiP pinned")').first
            if not pip_pinned and pip_btn.count() and pip_btn.is_visible():
                r.safe_click(pip_btn, 0.4)
                pip_pinned = True
                print(f"[sec_03] Pinned Live PiP preview at {time.monotonic() - t0:.1f}s", flush=True)
            if pip_pinned and not saw_tinyvae_frame:
                has_frame = r.page.evaluate("""() => {
                  const pip = document.querySelector('.h3cx-live-pip');
                  if (!pip || pip.hidden) return false;
                  const img = pip.querySelector('img');
                  const vid = pip.querySelector('video');
                  const empty = pip.querySelector('.h3cx-live-pip-empty');
                  const imgOk = img && !img.hidden && img.complete && img.naturalWidth > 0;
                  const vidOk = vid && !vid.hidden && vid.videoWidth > 0;
                  return Boolean((imgOk || vidOk) && (!empty || empty.hidden));
                }""")
                if has_frame:
                    saw_tinyvae_frame = True
                    print(f"[sec_03] Live TinyVAE preview frame visible in PiP at {time.monotonic() - t0:.1f}s!", flush=True)
            cur = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
            st_res = api_json(
                "/h3c/timeline/status",
                {
                    "name": demo["sequence"],
                    "timeline": json.dumps(cur["timeline"]),
                    "width": demo["width"],
                    "height": demo["height"],
                    "context_frames": str(demo["context_frames"]),
                },
            )
            done_cnt = int(st_res.get("done") or 0)
            new_batches = [
                b
                for b in api_json(f"/h3c/timeline/batches?sequence={demo['sequence']}&include_finished=1").get("batches", [])
                if b.get("id") not in existing_batch_ids
            ]
            latest_batch = new_batches[0] if new_batches else None
            if done_cnt >= 3 and (not latest_batch or latest_batch.get("state") == "succeeded"):
                print(f"[sec_03] All 3 clips rendered live in {time.monotonic() - t0:.1f}s (saw_tinyvae={saw_tinyvae_frame})!", flush=True)
                break
            if latest_batch and latest_batch.get("state") == "failed":
                raise RuntimeError(f"Batch failed: {latest_batch.get('error')}")
            r.pause(0.6)
        else:
            raise RuntimeError("Timed out waiting for live 3-clip GPU render in sec_03!")

        r.pause(2.0)
        # Ensure master Full video is built and play it right inside Studio Viewer
        cur = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
        api_json("/h3c/timeline/video/build", {
            "name": demo["sequence"],
            "timeline": json.dumps(cur["timeline"]),
            "width": demo["width"],
            "height": demo["height"],
            "context_frames": str(demo["context_frames"]),
            "quality": "master",
        })
        for _ in range(40):
            mp4 = _find_full_video(demo["sequence"])
            if mp4 and (mp4.name.endswith("_full.mp4") or mp4.name.startswith("tracks@")):
                break
            r.pause(0.5)
        r.click(st.locator("#h3cx-tab-viewer"), 0.6)
        r.safe_click(st.get_by_role("button", name="Full video", exact=True), 2.5)
        play_btn = st.get_by_role("button", name="Play", exact=True).first
        if r.safe_click(play_btn, 6.8):
            r.safe_click(st.get_by_role("button", name="Pause", exact=True).first, 0.6)

        full_mp4 = _find_full_video(demo["sequence"])
        demo["full_video_path"] = str(full_mp4) if full_mp4 else ""
        save_demo_project_state(demo)
        print("[sec_03] Saved demo_project.json:", demo, flush=True)
        for leftover in (RAW_OUT / "sec_03_playback.webm", RAW_OUT / "sec_03_playback.meta.json"):
            if leftover.is_file():
                leftover.unlink()
    return r.video_path


def record_sec_04_continuity_bridges() -> Path:
    """Section 4: Continue/Cut/New scene, Visual Memory modes + SVG rails, Unified Join Bridges & Continuity Check."""
    demo = load_demo_project_state()
    proj = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
    clean_timeline = copy.deepcopy(proj["timeline"])
    wf = load_reference_workflow(
        project_id=demo["project_id"],
        sequence_name=demo["sequence"],
        timeline_obj=proj["timeline"],
        width=demo["width"],
        height=demo["height"],
        context_frames=demo["context_frames"],
        graph_seed="lantern-pier",
    )
    try:
        with Recorder("sec_04_continuity_bridges") as r:
            r.load_comfy_workflow(wf)
            st = r.open_studio()
            r.click(st.locator("#h3cx-tab-viewer"), 0.4)
            r.mark_ready()
            r.pause(1.0)

            # Clip 2 (Continue) + Clip 3 (Cut + Visual Memory modes)
            r.select_clip(2, 0.9)
            r.click(st.get_by_role("tab", name="Settings", exact=True), 1.0)
            r.select_clip(3, 0.9)
            mem_sel = st.locator('select[aria-label*="Visual memory"], .h3sw-head:has-text("Visual memory")').first
            r.hover(mem_sel, 1.2)
            mem_dropdown = st.locator('label.h3ct-field:has-text("Memory") select, select[aria-label="Visual memory"]').first
            if mem_dropdown.count():
                for val in ("scene_tail", "cast", "selected", "off", "scene"):
                    try:
                        mem_dropdown.select_option(val)
                        r.pause(0.8)
                    except Exception:
                        pass

            # Expanded Timeline briefly to show SVG Visual Memory rails & dependency pills across Clips 1-3
            exp_btn = st.locator("button.h3cx-expand-track").first
            if r.safe_click(exp_btn, 1.5):
                for n in (1, 2, 3):
                    card = st.locator('.h3cet-clip-card').nth(n - 1)
                    r.safe_click(card, 1.4)
                r.safe_click(exp_btn, 1.0)

            # Unified Join Bridge on Clip 3: toggle Bridge ON and demonstrate Insert / FLF2VA / Edit + AI Draft Bridge
            r.select_clip(3, 0.8)
            r.click(st.get_by_role("tab", name="Settings", exact=True), 0.7)
            br_sw = st.locator('.h3sw-head', has_text='Bridge').first
            if r.safe_click(br_sw, 1.0):
                mode_sel = st.locator('select[aria-label="Bridge mode"]').first
                if mode_sel.count():
                    for m in ("insert", "flf2va", "edit"):
                        try:
                            mode_sel.select_option(m)
                            r.pause(1.1)
                        except Exception:
                            pass
                draft_btn = st.get_by_role("button", name="AI Draft Bridge", exact=True).first
                r.hover(draft_btn, 1.2)
                r.safe_click(br_sw, 0.8)

            # Continuity Check (CIELAB drift & seam diagnostics)
            cont_btn = st.get_by_role("button", name="Continuity", exact=True).first
            if cont_btn.count() and cont_btn.is_visible():
                r.safe_click(cont_btn, 2.2)
                if r.page.locator('dialog[open]').count():
                    r.page.keyboard.press("Escape")
                    r.pause(0.8)
            else:
                r.safe_click(st.get_by_role("tab", name="Takes", exact=True), 1.0)
                cc = st.locator('.h3sw-head', has_text='Continuity check').first
                if cc.count() and cc.is_visible():
                    r.hover(cc, 1.8)
        return r.video_path
    finally:
        cur = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
        api_json(
            f"/h3c/projects/{demo['project_id']}/save",
            {"timeline": clean_timeline, "expected_revision": cur["revision"]},
        )


def record_sec_05_expanded_audio_text() -> Path:
    """Section 5: Full-screen Expanded Timeline, Floating Composer, Video 2 cutaway, Audio & Timed Text."""
    demo = load_demo_project_state()
    proj = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
    clean_timeline = copy.deepcopy(proj["timeline"])
    wf = load_reference_workflow(
        project_id=demo["project_id"],
        sequence_name=demo["sequence"],
        timeline_obj=proj["timeline"],
        width=demo["width"],
        height=demo["height"],
        context_frames=demo["context_frames"],
        graph_seed="lantern-pier",
    )
    try:
        with Recorder("sec_05_expanded_audio_text") as r:
            r.load_comfy_workflow(wf)
            st = r.open_studio()
            r.click(st.locator("#h3cx-tab-viewer"), 0.4)
            r.mark_ready()
            r.pause(0.8)

            # Enter Full-Screen Expanded Timeline
            exp_btn = st.locator("button.h3cx-expand-track").first
            if r.safe_click(exp_btn, 1.5):
                # Open Floating Composer -> toggle One box / Sections / More (<d> dialogue cues)
                pcell = st.locator(".h3cet-prompt-cell").first
                if r.safe_click(pcell, 1.4):
                    r.safe_click(st.locator('.h3cet-composer [data-action="toggle-sections"]').first, 1.4)
                    r.safe_click(st.locator('.h3cet-composer [data-action="toggle-more"]').first, 1.4)
                    if r.page.locator('.h3cet-composer:visible').count():
                        r.page.keyboard.press("Escape")
                        r.pause(0.8)

                # Add Video 2 lane (multi-video cutaway / overlap switch)
                r.safe_click(st.locator('button[data-add-lane-btn="video"]').first, 1.5)
                vrows = st.locator('.h3cet-vtrack-row')
                if vrows.count() > 1:
                    r.hover(vrows.nth(1), 1.2)
                else:
                    r.hover(st.locator('.h3cet-video-row').first, 1.2)

                # Add Audio lane (in_full_video, through_bridges, beats, pin_target_audio)
                r.safe_click(st.locator('button[data-add-lane-btn="audio"]').first, 1.5)
                r.page.evaluate("""() => {
                  const vp = document.querySelector('.h3cet-viewport');
                  if (vp) vp.scrollTop = vp.scrollHeight;
                }""")
                r.pause(1.2)

                # Add Text lane (Whisper Timed Text)
                r.safe_click(st.locator('button[data-add-lane-btn="text"]').first, 1.5)
                r.pause(1.4)
                r.safe_click(exp_btn, 1.0)

            # Show compact multi-lane view & dialogue/audio settings in Inspector
            expand_lanes = st.get_by_role("button", name="Expand video lanes", exact=True).first
            r.safe_click(expand_lanes, 1.5)
            r.select_clip(2, 0.8)
            r.click(st.get_by_role("tab", name="Settings", exact=True), 0.7)
            r.safe_click(st.locator('.h3sw-head', has_text='Multiple videos').first, 1.2)
        return r.video_path
    finally:
        # Restore clean 3/3 rendered project without leaving an unrendered temporary video 2b slot for sec_06
        cur = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
        api_json(
            f"/h3c/projects/{demo['project_id']}/save",
            {"timeline": clean_timeline, "expected_revision": cur["revision"]},
        )
        print("[sec_05] Restored clean 3-clip project timeline (no stray video 2b).", flush=True)


def record_sec_06_surgical_takes_cache() -> Path:
    """Section 6: Surgical [In, Out] patches, Takes, Keep-seeds Batch Re-Render, Batch Runner & Continuous Export."""
    demo = load_demo_project_state()
    proj = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
    wf = load_reference_workflow(
        project_id=demo["project_id"],
        sequence_name=demo["sequence"],
        timeline_obj=proj["timeline"],
        width=demo["width"],
        height=demo["height"],
        context_frames=demo["context_frames"],
        graph_seed="lantern-pier",
    )
    with Recorder("sec_06_surgical_takes_cache") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio()
        r.click(st.locator("#h3cx-tab-viewer"), 0.4)
        r.mark_ready()
        r.pause(0.9)

        # Inspect Clip 1 Takes tab (star ratings, seed, Flatten)
        r.select_clip(1, 0.8)
        r.click(st.get_by_role("tab", name="Takes", exact=True), 1.8)
        star = st.locator('.h3ct-star, button[aria-label*="star"]').first
        r.safe_click(star, 0.8)

        # Surgical toolbar: Mark In, Mark Out, Edit range, Audio, Fix frame, Split, Branch, Freeze
        for label in ("Mark In", "Mark Out", "Edit range", "Audio", "Fix frame"):
            btn = st.get_by_role("button", name=label, exact=True).first
            if btn.count() and btn.is_visible():
                r.click(btn, 1.4)
                if label in ("Edit range", "Audio", "Fix frame") and r.page.locator('dialog[open]').count():
                    r.page.keyboard.press("Escape")
                    r.pause(0.5)
        for label in ("Split clip", "Branch clip", "Freeze frame"):
            btn = st.get_by_role("button", name=label, exact=True).first
            if btn.count() and btn.is_visible():
                r.hover(btn, 0.9)

        # Batch Re-Render modal highlighting Keep current seeds (H3C_DiskCache + FaceRefiner)
        batch_btn = st.locator('footer.h3cx-track button:has-text("Re-render all"):visible, footer.h3cx-track button:has-text("Re-render"):visible').first
        print("[sec_06] Batch button text:", repr(batch_btn.inner_text()) if batch_btn.count() else "MISSING", flush=True)
        if r.safe_click(batch_btn, 2.0):
            dlg = r.page.locator("dialog.h3cb-batch-dialog[open]").first
            if dlg.count():
                keep = dlg.locator('input[data-option="keep-seeds"]').first
                print("[sec_06] Batch modal title:", repr(dlg.locator('.h3cb-title').inner_text()), "keep_seeds_visible=", keep.is_visible() if keep.count() else False, flush=True)
                if keep.count():
                    r.hover(keep, 1.8)
                r.safe_click(dlg.locator("button.h3cb-close, button:has-text('Cancel')").first, 0.8)

        # Project settings -> Long continuing chains & Export / Checkpoints
        r.click(st.get_by_role("button", name="Project settings", exact=True), 1.2)
        r.safe_click(st.locator('.h3cx-project-section summary:has-text("Long continuing chains"):visible').first, 1.2)
        r.pause(1.0)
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


def _run_mcp_on_demo(project_id: str) -> dict[str, str]:
    target = {"kind": "native", "project_id": project_id, "timeline_node": "31"}
    chk = subprocess.run(
        ["uv", "run", "--project", "mcp_adapter", "h3c-mcp", "--check"],
        cwd=str(REPO), capture_output=True, text=True, check=False,
    )
    getp = subprocess.run(
        [
            "uv", "run", "--project", "mcp_adapter", "h3c-mcp",
            "--call", "h3_get_project",
            "--arguments", json.dumps({"target": target}),
        ],
        cwd=str(REPO), capture_output=True, text=True, check=False,
    )
    rev = {}
    try:
        parsed = json.loads((getp.stdout or "{}").strip())
        rev = parsed.get("revision") or {}
        doc = json.loads(parsed.get("document_json") or "{}")
        tl = doc.get("timeline") or {}
        summary = json.dumps({
            "project_id": project_id,
            "revision": rev,
            "execution_ready": parsed.get("execution_ready"),
            "title": doc.get("title") or (tl.get("story") or {}).get("title"),
            "clips": len(tl.get("boxes", [])),
        }, indent=2)
    except Exception:
        summary = (getp.stdout or getp.stderr).strip()[:400]

    edit_res = subprocess.run(
        [
            "uv", "run", "--project", "mcp_adapter", "h3c-mcp",
            "--call", "h3_timeline_edit",
            "--arguments", json.dumps({
                "target": target,
                "expected_revision": rev,
                "operations": [{
                    "op": "add_marker",
                    "marker": {"id": "m_mcp_1", "frame": 56, "label": "Lantern Lift (MCP)", "color": "#40dcc8"},
                }],
            }),
        ],
        cwd=str(REPO), capture_output=True, text=True, check=False,
    )
    edit_txt = (edit_res.stdout or edit_res.stderr).strip()[:400]
    return {
        "check": (chk.stdout or chk.stderr).strip(),
        "project": summary,
        "edit": edit_txt,
    }


def record_sec_07_mcp_and_wizard() -> tuple[Path, Path]:
    """Section 7: Live h3c-mcp interacting with Lantern Pier + Interactive Feature Wizard tour."""
    demo = load_demo_project_state()
    proj_before = api_json(f"/h3c/projects/{demo['project_id']}")["project"]
    cli = _run_mcp_on_demo(demo["project_id"])
    proj_after = api_json(f"/h3c/projects/{demo['project_id']}")["project"]

    wf = load_reference_workflow(
        project_id=demo["project_id"],
        sequence_name=demo["sequence"],
        timeline_obj=proj_after["timeline"],
        width=demo["width"],
        height=demo["height"],
        context_frames=demo["context_frames"],
        graph_seed="lantern-pier",
    )

    # 1. Split/live recording: Studio reacting to live MCP marker + h3c-mcp terminal overlay
    with Recorder("sec_07_mcp_studio") as r:
        r.load_comfy_workflow(wf)
        st = r.open_studio()
        r.mark_ready()
        r.pause(1.2)
        # Show the live Studio project with MCP-added marker, then display an embedded live MCP readout panel
        r.page.evaluate("""(cli) => {
          const box = document.createElement('div');
          box.id = 'h3rec-mcp-panel';
          box.style.cssText = (
            'position:fixed;right:24px;top:64px;width:720px;z-index:2000;border-radius:14px;'
            + 'background:rgba(12,16,24,0.96);border:2px solid #40dcc8;box-shadow:0 20px 60px rgba(0,0,0,0.7);'
            + 'color:#f5f1e9;font:500 14px/1.5 Consolas,monospace;padding:18px 22px;'
          );
          box.innerHTML = `<div style="color:#40dcc8;font:700 13px system-ui;letter-spacing:.08em;margin-bottom:8px">LIVE MCP ADAPTER (h3c-mcp · 65 tools · 8 skills)</div>`
            + `<div style="color:#ffb74d">$ h3c-mcp --check</div><div style="color:#8cde80;margin-bottom:8px">${cli.check}</div>`
            + `<div style="color:#ffb74d">$ h3c-mcp --call h3_get_project</div><pre style="margin:2px 0 8px;color:#dfe6f2;white-space:pre-wrap">${cli.project}</pre>`
            + `<div style="color:#ffb74d">$ h3c-mcp --call h3_timeline_edit (add_marker)</div><pre style="margin:2px 0;color:#40dcc8;white-space:pre-wrap">${cli.edit}</pre>`;
          document.body.appendChild(box);
        }""", cli)
        r.pause(7.5)
        r.page.evaluate("() => document.getElementById('h3rec-mcp-panel')?.remove()")
        r.pause(1.5)
    mcp_path = r.video_path

    # 2. Concise tour of the Interactive Feature Wizard served from .tmp/site
    assert (SITE_DIR / "wizard" / "index.html").is_file(), "Missing .tmp/site/wizard/index.html; build mkdocs first."
    handler = functools.partial(_SubpathHandler, directory=str(SITE_DIR))
    server = _Server(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    wizard_url = f"http://127.0.0.1:{port}{SUBPATH}/wizard/"

    try:
        with Recorder("sec_07_wizard") as r:
            r.page.goto(wizard_url, wait_until="networkidle")
            r.mark_ready()
            r.pause(1.4)
            r.safe_click(r.page.locator('button.h3w-choice[data-goal-id]').first, 0.9)
            r.safe_click(r.page.locator('button[data-wizard-next="true"]'), 0.9)
            r.safe_click(r.page.locator('button[data-wizard-next="true"]'), 1.2)

            r.safe_click(r.page.locator("#h3w-tab-nodes"), 1.2)
            r.safe_click(r.page.locator('button.h3w-chip[data-stage="continuity"]'), 1.0)
            r.safe_click(r.page.locator('[data-node-list="true"] button.h3w-item-row').first, 1.2)

            r.safe_click(r.page.locator("#h3w-tab-matrix"), 1.3)
            r.safe_click(r.page.locator('button.h3w-chip[data-scenario-id]').nth(1), 1.3)

            r.safe_click(r.page.locator("#h3w-tab-mcp"), 1.2)
            r.safe_click(r.page.locator('button.h3w-chip[data-client-id="antigravity"]'), 1.0)
            r.safe_click(r.page.locator('[data-tool-list="true"] button[data-tool-name="h3_timeline_edit"]'), 1.5)
        wiz_path = r.video_path
    finally:
        server.shutdown()
        server.server_close()

    return mcp_path, wiz_path


RECORDERS = {
    "sec_01": record_sec_01_workflow,
    "sec_02": record_sec_02_studio_start,
    "sec_03": record_sec_03_clips_and_live_render,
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
