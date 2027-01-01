# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "playwright",
#   "axe-playwright-python",
# ]
# ///
"""Playwright + axe-core WCAG 2.2 SC 2.5.8 Target Size (Minimum) regression audit.

Verifies zero `axe-core` `target-size` violations and >= 24x24 CSS px DOM geometry across:
1. CameraPickerModal (.h3cam-slot-rm and .h3cam-pill button)
2. PatchInspector spatial mask (Invert spatial mask checkbox + clearance from .h3cp-mask-actions & Render patch)
3. fillReferenceSwitches (Enable reference audio1/audio2/image1 checkboxes and .h3cr-card-act buttons)

Set H3C_SCREENSHOT_DIR=/tmp to save verification screenshots.
"""
from __future__ import annotations

import base64
import json
import math
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    from axe_playwright_python.sync_playwright import Axe
except ImportError:
    Axe = None

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE as STUDIO_BASE

ROOT = Path.cwd().resolve()
SHOT_DIR = Path(os.environ["H3C_SCREENSHOT_DIR"]) if os.environ.get("H3C_SCREENSHOT_DIR") else None
MIN_TARGET_PX = 24.0
MIN_GAP_PX = 4.0

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg=="
)

REF_PREVIEW_SVG = (
    "data:image/svg+xml;utf8,"
    + "<svg xmlns='http://www.w3.org/2000/svg' width='160' height='120' viewBox='0 0 160 120'>"
    + "<rect width='160' height='120' fill='%23233044'/>"
    + "<circle cx='80' cy='52' r='26' fill='%237da7e8'/>"
    + "<rect x='34' y='88' width='92' height='16' rx='6' fill='%23486492'/>"
    + "</svg>"
)

# Extend Studio fixture with connected image/audio references and a clip patch with spatial_mask.
FIXTURE = STUDIO_BASE.replace(
    "<head>",
    '<head><meta charset="utf-8">',
).replace(
    "connected:()=>({images:[],audios:[],videos:[],video_audios:[]})",
    "connected:()=>({"
    f"images:[{{name:'image1',title:'Hero Front',preview:{json.dumps(REF_PREVIEW_SVG)},replaced:true,replacementSource:'custom.png'}}],"
    "audios:[{name:'audio1',title:'Dialogue Stem'},{name:'audio2',title:'Ambient Wind'}],"
    "videos:[],video_audios:[]})",
)


def make_router(fixture_html: str):
    def route(request):
        path = unquote(urlparse(request.request.url).path)
        if path == "/fixture":
            return request.fulfill(body=fixture_html, content_type="text/html")
        if path == "/scripts/app.js":
            return request.fulfill(body="export const app=window.fixtureApp;", content_type="text/javascript")
        if path == "/scripts/api.js":
            return request.fulfill(
                body=(
                    "export const api={apiURL:path=>path,addEventListener(){},"
                    "fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};"
                ),
                content_type="text/javascript",
            )
        if path == "/view":
            return request.fulfill(body=PNG_1X1, content_type="image/png")
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT in target.parents and target.is_file():
            suffix = target.suffix.lower()
            if suffix in (".js", ".mjs"):
                ctype = "text/javascript"
            elif suffix == ".css":
                ctype = "text/css"
            elif suffix == ".svg":
                ctype = "image/svg+xml"
            elif suffix == ".png":
                ctype = "image/png"
            elif suffix == ".webp":
                ctype = "image/webp"
            elif suffix in (".jpg", ".jpeg"):
                ctype = "image/jpeg"
            elif suffix == ".json":
                ctype = "application/json"
            else:
                ctype = "application/octet-stream"
            return request.fulfill(body=target.read_bytes(), content_type=ctype)
        return request.abort()

    return route


def run_target_size_axe(axe, page, selector: str) -> list[dict]:
    if axe is None:
        return []
    options = {"runOnly": {"type": "rule", "values": ["target-size"]}}
    results = axe.run(page, context=selector, options=options)
    return results.response.get("violations", [])


def rect_gap(a: dict, b: dict) -> float:
    dx = max(0.0, a["left"] - b["right"], b["left"] - a["right"])
    dy = max(0.0, a["top"] - b["bottom"], b["top"] - a["bottom"])
    return math.hypot(dx, dy)


def circles_intersect(a: dict, b: dict, diameter: float = 24.0) -> bool:
    """True when the 24px-diameter circle centered on `a` intersects rect `b`."""
    cx = (a["left"] + a["right"]) / 2.0
    cy = (a["top"] + a["bottom"]) / 2.0
    nearest_x = min(max(cx, b["left"]), b["right"])
    nearest_y = min(max(cy, b["top"]), b["bottom"])
    return math.hypot(cx - nearest_x, cy - nearest_y) < (diameter / 2.0)


def check_no_horizontal_overflow(page, container_selector: str) -> list[str]:
    return page.evaluate(
        """(sel) => {
            const pane = document.querySelector(sel);
            if (!pane) return [`missing ${sel}`];
            const paneRect = pane.getBoundingClientRect();
            const edge = paneRect.right - (pane.offsetWidth - pane.clientWidth);
            const issues = [];
            for (const el of pane.querySelectorAll('button, input, label, select')) {
                const style = getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden') continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.right > edge + 1.5 || r.left < paneRect.left - 1.5) {
                    issues.push(`${el.tagName.toLowerCase()}.${[...el.classList].join('.')} left=${r.left.toFixed(1)} right=${r.right.toFixed(1)} pane=[${paneRect.left.toFixed(1)},${edge.toFixed(1)}]`);
                }
            }
            return issues;
        }""",
        container_selector,
    )


def audit_camera_picker(page, axe: Axe) -> dict:
    page.evaluate(
        """async () => {
            const { CameraPickerModal } = await import('/web/h3c_camera_picker.mjs');
            const { default: CAMERA_CATALOG } = await import('/web/h3c_camera_catalog.mjs');
            const framing = CAMERA_CATALOG.framing[0];
            const recipe = CAMERA_CATALOG.comboRecipes[0];
            window._camModal?.close?.();
            window._camModal = new CameraPickerModal({
                onApply: () => ({ ok: true }),
            });
            window._camModal.open({
                shotNumber: 1,
                initialMode: 'movement',
                initialSelection: {
                    framingId: framing.id,
                    movementId: recipe.primary.movementId,
                    variantId: recipe.primary.variantId,
                    secondaryMovementId: recipe.secondary.movementId,
                    secondaryVariantId: recipe.secondary.variantId,
                },
            });
        }"""
    )
    page.wait_for_selector(".h3cam-dialog", state="visible")
    page.wait_for_timeout(120)

    metrics = page.evaluate(
        """() => {
            const box = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    label: el.getAttribute('aria-label') || el.textContent?.trim() || el.tagName,
                    cls: [...el.classList].join('.'),
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            return {
                slotRm: [...document.querySelectorAll('.h3cam-dialog .h3cam-slot-rm')].map(box),
                pillBtns: [...document.querySelectorAll('.h3cam-dialog .h3cam-pill button')].map(box),
            };
        }"""
    )
    assert len(metrics["slotRm"]) >= 2, f"Expected >= 2 .h3cam-slot-rm buttons, got {metrics['slotRm']}"
    assert len(metrics["pillBtns"]) >= 3, f"Expected >= 3 .h3cam-pill buttons, got {metrics['pillBtns']}"

    for item in metrics["slotRm"] + metrics["pillBtns"]:
        assert item["width"] >= MIN_TARGET_PX - 0.1 and item["height"] >= MIN_TARGET_PX - 0.1, (
            f"CameraPickerModal target below 24x24px: {item}"
        )

    violations = run_target_size_axe(axe, page, ".h3cam-dialog")
    assert not violations, f"CameraPickerModal axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, ".h3cam-dialog")
    assert not overflow, f"CameraPickerModal horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator(".h3cam-dialog").screenshot(
            path=str(SHOT_DIR / "target-size-camera-picker.png"), animations="disabled"
        )

    page.evaluate("window._camModal?.close?.()")
    page.wait_for_timeout(80)
    return metrics


def audit_patch_inspector(page, axe: Axe) -> dict:
    page.evaluate(
        """() => {
            const doc = window.stored();
            const b2 = doc.boxes.find((b) => b.id === 'b2');
            b2.patches = [{
                id: 'p1',
                kind: 'ai_chunk',
                in_frame: 0,
                out_frame: 48,
                prompt: 'Replace the mug on the counter.',
                spatial_mask: {
                    file: { filename: 'mask.png', subfolder: 'h3_continuity', type: 'output' },
                    feather_px: 12,
                    dilation_px: 4,
                    invert: false,
                },
            }];
            window.editor.host.write(JSON.stringify(doc));
            window.editor.load();
            window.studio.inspect({ kind: 'patch', boxId: 'b2', patchId: 'p1', reveal: true });
            window.studio.refresh();
        }"""
    )
    page.wait_for_selector('.h3cp-root input[aria-label="Invert spatial mask"]', state="visible")
    page.locator('.h3cp-root input[aria-label="Invert spatial mask"]').scroll_into_view_if_needed()
    page.wait_for_timeout(120)

    metrics = page.evaluate(
        """() => {
            const rectOf = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            const invertInput = document.querySelector('.h3cp-root input[aria-label="Invert spatial mask"]');
            const invertLabel = invertInput?.closest('label');
            const renderBtn = document.querySelector('.h3cp-root .h3cp-render-btn');
            const maskActionBtns = [...document.querySelectorAll('.h3cp-root .h3cp-mask-actions button')];
            const takesSelect = document.querySelector('.h3cp-root select[aria-label="Patch takes"]');
            const takesLabel = takesSelect?.closest('label');
            return {
                invertInput: invertInput ? rectOf(invertInput) : null,
                invertLabel: invertLabel ? rectOf(invertLabel) : null,
                invertLabelClasses: invertLabel ? [...invertLabel.classList] : [],
                renderBtn: renderBtn ? rectOf(renderBtn) : null,
                maskActionBtns: maskActionBtns.map((b) => ({
                    label: b.textContent?.trim(),
                    rect: rectOf(b),
                })),
                takesLabelClasses: takesLabel ? [...takesLabel.classList] : [],
            };
        }"""
    )
    assert metrics["invertInput"] is not None, "Missing Invert spatial mask checkbox"
    assert metrics["invertLabel"] is not None, "Missing Invert spatial mask label"
    assert metrics["renderBtn"] is not None, "Missing Render patch button"
    assert "h3c-checkbox-target" in metrics["invertLabelClasses"], metrics["invertLabelClasses"]
    assert "h3c-checkbox-target" not in metrics["takesLabelClasses"], (
        f"takesField should not receive .h3c-checkbox-target: {metrics['takesLabelClasses']}"
    )

    for name in ("invertInput", "invertLabel"):
        r = metrics[name]
        assert r["width"] >= MIN_TARGET_PX - 0.1 and r["height"] >= MIN_TARGET_PX - 0.1, (
            f"PatchInspector {name} below 24x24px: {r}"
        )

    for btn in metrics["maskActionBtns"]:
        gap = rect_gap(metrics["invertInput"], btn["rect"])
        assert gap >= MIN_GAP_PX - 0.1, (
            f"Invert spatial mask clearance to {btn['label']} is {gap:.2f}px (< {MIN_GAP_PX}px)"
        )

    assert not circles_intersect(metrics["invertInput"], metrics["renderBtn"], diameter=24.0), (
        f"Invert spatial mask 24px spacing circle intersects Render patch: "
        f"invert={metrics['invertInput']} render={metrics['renderBtn']}"
    )

    violations = run_target_size_axe(axe, page, ".h3cp-root")
    assert not violations, f"PatchInspector axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, ".h3cx-inspector")
    assert not overflow, f"PatchInspector horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator(".h3cx-inspector").screenshot(
            path=str(SHOT_DIR / "target-size-patch-inspector.png"), animations="disabled"
        )

    return metrics


def audit_reference_switches(page, axe: Axe) -> dict:
    page.evaluate(
        """async () => {
            const { fillReferenceSwitches } = await import('/web/h3c_reference_switches.mjs');
            document.getElementById('target-size-refs-host')?.remove();
            const host = document.createElement('div');
            host.id = 'target-size-refs-host';
            host.className = 'h3cx-studio';
            host.style.cssText = 'position:fixed;top:24px;right:24px;width:360px;z-index:10050;background:#1a1c22;padding:10px;border:1px solid #343a46;border-radius:8px;';
            const details = document.createElement('details');
            details.open = true;
            host.append(details);
            document.body.append(host);
            const refs = window.editor.host.connected();
            const allRefs = [...refs.images, ...refs.audios];
            fillReferenceSwitches(details, allRefs, [], () => {}, {
                replace: () => {},
                restore: () => {},
                preview: () => {},
            });
        }"""
    )
    page.wait_for_selector('#target-size-refs-host input[aria-label="Enable reference audio1"]', state="visible")
    # Hover the replaced image card so both Replace and Restore .h3cr-card-act controls are visible
    page.locator('#target-size-refs-host .h3cr-card[data-name="image1"]').hover()
    page.wait_for_timeout(150)

    metrics = page.evaluate(
        """() => {
            const box = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    label: el.getAttribute('aria-label') || el.textContent?.trim() || el.tagName,
                    cls: [...el.classList].join('.'),
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            return {
                checkboxes: [...document.querySelectorAll('#target-size-refs-host .h3cr-enable input[type="checkbox"]')].map(box),
                labels: [...document.querySelectorAll('#target-size-refs-host .h3cr-enable')].map(box),
                actions: [...document.querySelectorAll('#target-size-refs-host .h3cr-card-act')].map(box),
            };
        }"""
    )

    cb_labels = {item["label"] for item in metrics["checkboxes"]}
    for required in ("Enable reference audio1", "Enable reference audio2", "Enable reference image1"):
        assert required in cb_labels, f"Missing checkbox {required}; found {cb_labels}"
    assert len(metrics["actions"]) >= 4, f"Expected >= 4 .h3cr-card-act buttons, got {metrics['actions']}"

    for item in metrics["checkboxes"] + metrics["labels"] + metrics["actions"]:
        assert item["width"] >= MIN_TARGET_PX - 0.1 and item["height"] >= MIN_TARGET_PX - 0.1, (
            f"fillReferenceSwitches target below 24x24px: {item}"
        )

    violations = run_target_size_axe(axe, page, "#target-size-refs-host")
    assert not violations, f"fillReferenceSwitches axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, "#target-size-refs-host")
    assert not overflow, f"fillReferenceSwitches horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator("#target-size-refs-host").screenshot(
            path=str(SHOT_DIR / "target-size-reference-switches.png"), animations="disabled"
        )

    page.evaluate("document.getElementById('target-size-refs-host')?.remove()")
    return metrics


def audit_inspector_overflow_and_mobile_bar(page) -> dict:
    """Verify Clip Inspector 0px overflow & Delete visibility at 1440x1000 & 1280x800,
    plus clean 2-item mobile header at 430x932 and projectActions->paneToggles ordering."""
    results = {}
    # Confirm duplicate Inspect seam button is removed from clipActions and return inspector to Clip view
    page.evaluate("window.studio.inspect({ kind: 'clip', box: window.editor.box()?.id, reveal: true }); window.editor.setTab('prompt'); window.studio.refresh();")
    page.wait_for_selector(".h3ct-clip-actions", state="visible")
    assert page.evaluate('window.editor.inspectSeamButton === undefined || window.editor.inspectSeamButton === null'), (
        'Duplicate inspectSeamButton must not exist on Clip Inspector clipActions'
    )
    for width, height in ((1440, 1000), (1280, 800)):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(120)
        metrics = page.evaluate(
            """() => {
                const insp = document.querySelector('.h3cx-inspector');
                const actions = document.querySelector('.h3ct-clip-actions');
                const delBtn = actions?.querySelector('button[aria-label*="Delete"], button[title*="Delete"], button:last-of-type');
                const ir = insp?.getBoundingClientRect();
                const dr = delBtn?.getBoundingClientRect();
                return {
                    inspectorOverflow: insp ? Math.max(0, insp.scrollWidth - insp.clientWidth) : -1,
                    actionsOverflow: actions ? Math.max(0, actions.scrollWidth - actions.clientWidth) : -1,
                    deleteVisible: Boolean(dr && ir && dr.width > 0 && dr.right <= ir.right + 1.5),
                    deleteRight: dr ? Number(dr.right.toFixed(1)) : null,
                    inspectorRight: ir ? Number(ir.right.toFixed(1)) : null,
                };
            }"""
        )
        assert metrics["inspectorOverflow"] == 0, f"Clip Inspector horizontal overflow at {width}x{height}: {metrics}"
        assert metrics["actionsOverflow"] == 0, f"Clip actions horizontal overflow at {width}x{height}: {metrics}"
        assert metrics["deleteVisible"] is True, f"Delete button clipped at {width}x{height}: {metrics}"
        results[f"desktop_{width}x{height}"] = metrics

    # Verify desktop bar ordering: projectActions precedes paneToggles
    bar_order = page.evaluate(
        """() => {
            const pa = document.querySelector('.h3cx-project-actions');
            const pt = document.querySelector('.h3cx-pane-toggles');
            return Boolean(pa && pt && (pa.compareDocumentPosition(pt) & Node.DOCUMENT_POSITION_FOLLOWING));
        }"""
    )
    assert bar_order is True, "Expected .h3cx-project-actions before .h3cx-pane-toggles on desktop"

    # Mobile 430x932: clean 2-item header (Close, Title) + 0px horizontal overflow
    page.set_viewport_size({"width": 430, "height": 932})
    page.wait_for_timeout(120)
    mobile = page.evaluate(
        """() => {
            const bar = document.querySelector('.h3cx-bar');
            const visibleChildren = bar
                ? [...bar.children].filter((c) => {
                    if (c.hidden) return false;
                    const s = getComputedStyle(c);
                    if (s.display === 'none' || s.visibility === 'hidden') return false;
                    const r = c.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                  })
                : [];
            return {
                docOverflow: Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth),
                visibleCount: visibleChildren.length,
                visibleClasses: visibleChildren.map((c) => c.className || c.tagName),
            };
        }"""
    )
    assert mobile["docOverflow"] == 0, f"Mobile 430x932 overflow: {mobile}"
    assert mobile["visibleCount"] == 2, f"Expected clean 2-item mobile header (Close + Title), got: {mobile}"
    results["mobile_430x932"] = mobile

    # Restore desktop viewport and confirm bar order stays preserved across resize
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(120)
    bar_order_after = page.evaluate(
        """() => {
            const pa = document.querySelector('.h3cx-project-actions');
            const pt = document.querySelector('.h3cx-pane-toggles');
            return Boolean(pa && pt && (pa.compareDocumentPosition(pt) & Node.DOCUMENT_POSITION_FOLLOWING));
        }"""
    )
    assert bar_order_after is True, "Bar ordering projectActions -> paneToggles broke after mobile round-trip"
    return results


def audit_rc1_targets(page, axe: Axe) -> dict:
    """Verify >= 24x24px target sizes & axe-core target-size on consolidated RC.1 modals and badges."""
    out = {}

    # 1. Unified inline ComparePlayer controls >= 24x24px & zero axe target-size violations
    page.evaluate(
        """async () => {
            const { ComparePlayer } = await import('/web/h3c_compare_player.mjs');
            const wrap = document.createElement('div');
            wrap.id = 'rc1-inline-compare-host';
            wrap.style.cssText = 'position:fixed;inset:48px;z-index:2000;display:flex;background:var(--h3c-bg-base,#121216);';
            document.body.appendChild(wrap);
            const candidates = [
                { key: 'in_use', label: 'Active (seed 101)', isActive: true, usable: true, video: { filename: 'a.mp4', subfolder: 'h3_continuity', type: 'output' }, src: '' },
                { key: 'takes/t1', label: 'Take 1 (seed 202)', isActive: false, usable: true, video: { filename: 'b.mp4', subfolder: 'h3_continuity', type: 'output' }, src: '' },
            ];
            window.__rc1Cmp = new ComparePlayer({
                srcA: '',
                srcB: '',
                labelA: 'A · Active',
                labelB: 'B · Take 1',
                candidates,
                indexA: 0,
                indexB: 1,
                leadIn: { available: true, url: '', startSec: 0, endSec: 1.0, durationSec: 1.0, label: 'Pre-roll Clip 1 (1.0s)' },
                leadInEnabled: true,
            });
            wrap.appendChild(window.__rc1Cmp.root);
        }"""
    )
    page.wait_for_selector("#rc1-inline-compare-host .h3ccmp-root", state="visible")
    page.wait_for_timeout(100)
    tc_metrics = page.evaluate(
        """() => {
            const items = [...document.querySelectorAll('#rc1-inline-compare-host button, #rc1-inline-compare-host select')]
                .filter((el) => !el.hidden && el.offsetParent !== null)
                .map((el) => {
                    const r = el.getBoundingClientRect();
                    return { tag: el.tagName, text: (el.textContent || el.getAttribute('aria-label') || '').trim(), width: Number(r.width.toFixed(2)), height: Number(r.height.toFixed(2)) };
                });
            return { count: items.length, items };
        }"""
    )
    assert tc_metrics["count"] >= 8, tc_metrics
    for item in tc_metrics["items"]:
        assert item["width"] >= MIN_TARGET_PX - 0.1 and item["height"] >= MIN_TARGET_PX - 0.1, f"ComparePlayer control < 24px: {item}"
    tc_viol = run_target_size_axe(axe, page, "#rc1-inline-compare-host")
    assert not tc_viol, f"ComparePlayer axe target-size violations: {json.dumps(tc_viol, indent=2)}"
    page.evaluate("window.__rc1Cmp?.release?.(); document.getElementById('rc1-inline-compare-host')?.remove();")
    page.wait_for_timeout(60)
    out["compare_player_controls"] = {
        "count": tc_metrics["count"],
        "minWidth": min(i["width"] for i in tc_metrics["items"]),
        "minHeight": min(i["height"] for i in tc_metrics["items"]),
    }

    # 2. SeamInspectorModal wipe range slider >= 24px height & zero axe target-size violations
    page.evaluate(
        """async () => {
            const { SeamInspectorModal } = await import('/web/h3c_seam_inspector.mjs');
            const mk = (v) => ({ width: 16, height: 16, data: new Uint8ClampedArray(16 * 16 * 4).fill(v) });
            window.__rc1Seam = new SeamInspectorModal(window.editor, { mount: document.body, frameLoader: async () => mk(140) });
            window.__rc1Seam.open({ index: 1 });
        }"""
    )
    page.wait_for_selector("dialog.h3csi-dialog[open]", state="visible")
    page.wait_for_timeout(120)
    wipe_rect = page.evaluate(
        """() => {
            const el = document.querySelector('dialog.h3csi-dialog .h3csi-wipe-range, dialog.h3csi-dialog input[type="range"]');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return { width: Number(r.width.toFixed(2)), height: Number(r.height.toFixed(2)) };
        }"""
    )
    assert wipe_rect is not None and wipe_rect["height"] >= MIN_TARGET_PX - 0.1, f"SeamInspector wipe slider < 24px height: {wipe_rect}"
    seam_viol = run_target_size_axe(axe, page, "dialog.h3csi-dialog")
    assert not seam_viol, f"SeamInspectorModal axe target-size violations: {json.dumps(seam_viol, indent=2)}"
    page.evaluate("window.__rc1Seam?.close?.()")
    page.wait_for_timeout(60)
    out["seam_wipe_slider"] = wipe_rect

    # 3. RoughCutAdvisor .h3crc-pad-input >= 24px height
    page.evaluate(
        """async () => {
            const { openRoughCutAdvisorModal } = await import('/web/h3c_rough_cut_advisor.mjs');
            window.__rc1Rough = openRoughCutAdvisorModal({ editor: window.editor, mount: document.body });
        }"""
    )
    page.wait_for_selector("dialog.h3crc-dialog[open]", state="visible")
    page.wait_for_timeout(80)
    pad_rect = page.evaluate(
        """() => {
            const el = document.querySelector('dialog.h3crc-dialog .h3crc-pad-input');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return { width: Number(r.width.toFixed(2)), height: Number(r.height.toFixed(2)) };
        }"""
    )
    assert pad_rect is not None and pad_rect["height"] >= MIN_TARGET_PX - 0.1, f"RoughCut pad input < 24px: {pad_rect}"
    page.evaluate("window.__rc1Rough?.close?.()")
    page.wait_for_timeout(60)
    out["rough_cut_pad_input"] = pad_rect

    # 4. Expanded Timeline join pills have AT MOST ONE .h3cet-join-dot (no duplicate dot)
    page.evaluate("window.studio.setTimelineExpanded(true)")
    page.wait_for_selector(".h3cet-root", state="visible")
    page.wait_for_timeout(140)
    join_dots = page.evaluate(
        """() => {
            const pills = [...document.querySelectorAll('.h3cet-join-pill')];
            return pills.map((p) => ({
                text: p.textContent?.trim() || '',
                dotCount: p.querySelectorAll('.h3cet-join-dot, .h3c-cont-dot').length,
            }));
        }"""
    )
    for item in join_dots:
        assert item["dotCount"] <= 1, f"Duplicate continuity dot on Expanded Timeline join pill: {item}"
    page.evaluate("window.studio.setTimelineExpanded(false)")
    page.wait_for_timeout(80)
    out["expanded_join_pills"] = join_dots
    return out


def main() -> None:
    exe = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if not exe and Path("/usr/bin/google-chrome").is_file():
        exe = "/usr/bin/google-chrome"
    launch_kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-gpu"]}
    if exe:
        launch_kwargs["executable_path"] = exe

    axe = Axe() if Axe is not None else None
    if os.environ.get("H3C_REQUIRE_AXE") == "1" and axe is None:
        raise RuntimeError("axe-playwright-python is required when H3C_REQUIRE_AXE=1")
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(FIXTURE))

        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("window.showStudio()")
        page.wait_for_selector(".h3cx-studio", state="visible")

        cam = audit_camera_picker(page, axe)
        patch = audit_patch_inspector(page, axe)
        refs = audit_reference_switches(page, axe)
        layout_audit = audit_inspector_overflow_and_mobile_bar(page)
        rc1_targets = audit_rc1_targets(page, axe)

        assert not errors, f"Uncaught page errors: {errors}"
        browser.close()

    print(
        json.dumps(
            {
                "ok": True,
                "viewport": "1440x900",
                "axe_core": "verified" if axe is not None else "unavailable",
                "camera_picker": cam,
                "patch_inspector": {
                    "invertInput": patch["invertInput"],
                    "invertLabel": patch["invertLabel"],
                    "renderBtn": patch["renderBtn"],
                },
                "reference_switches": refs,
                "layout_and_mobile": layout_audit,
                "rc1_targets": rc1_targets,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
