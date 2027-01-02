"""Playwright + axe-core WCAG 2.2 SC 2.5.3 (Label in Name) audit for Cast, Expanded Timeline, and Reference Pictures.

Verifies zero `label-content-name-mismatch` violations across:
- Cast / Reference Preparation category tabs (#h3cr-1-tab-all, -cast, -locations, -props), prompt-part switches,
  include checkbox, and visual description textarea
- Expanded Timeline clip cards (.h3cet-clip-card) and bridge/clip prompt cells (button.h3cet-prompt-cell),
  plus zero childList mutations during _updatePromptCardTexts()
- Reference Pictures previewable .h3cp-image-chip elements

Set H3C_SCREENSHOT_DIR to capture inspection screenshots.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from expanded_timeline import TINY_MP4, attach_routes as attach_expanded_routes
from studio_fixture import FIXTURE as STUDIO_BASE

ROOT = Path(__file__).resolve().parents[2]
SHOT_DIR = Path(os.environ["H3C_SCREENSHOT_DIR"]) if os.environ.get("H3C_SCREENSHOT_DIR") else None

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg=="
)

CAST_SETUP = r"""
window.referenceRows = [
  {
    key: 'mara',
    name: 'Mara',
    category: 'cast',
    role: 'character',
    status: 'missing',
    included: true,
    input_fingerprint: 'mara-v1',
    prompt: 'A traveler in a weathered coat, carrying a canvas satchel.',
    clips: ['a1', 'b2'],
    candidates: [],
    existing_images: [],
    prompt_parts: [
      { id: 'layout', label: 'Character sheet layout', where: 'before', text: 'A 16:9 sheet.', default: 'A 16:9 sheet.', enabled: true, edited: false },
      { id: 'style', label: 'Visual style', where: 'after', text: 'Visual style: Painted.', default: 'Visual style: Painted.', enabled: true, edited: false }
    ]
  },
  {
    key: 'field',
    name: 'The field',
    category: 'locations',
    role: 'place',
    status: 'approved',
    included: true,
    input_fingerprint: 'field-v1',
    prompt: 'Sunlit dry grass beneath the overpass. One open view.',
    clips: ['a1', 'b2', 'c3'],
    candidates: [],
    existing_images: [{ file: { type: 'input', filename: 'field.png' } }]
  }
];
host.referenceContext = () => 'fixture';
host.hasStillImageInput = () => true;
host.stillControls = async () => ({ adapter: 'pixels', width: 1024, height: 1024 });
host.openStillGenerator = async () => {};
host.referenceCatalog = async () => window.referenceRows.map(
  (row) => ({ ...row, ...JSON.parse(stored).reference_preparation?.assets.find((a) => a.key === row.key) })
);
host.generateReference = async () => {};
host.generateSelectedReferences = async () => {};
"""

CAST_FIXTURE = STUDIO_BASE.replace(
    "const editor=new TimelineEditor(host);",
    CAST_SETUP + "const editor=new TimelineEditor(host);",
)

CHIP_FIXTURE = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <style>
    body { margin: 24px; background: #15171b; color: #ddd; font: 14px system-ui, sans-serif; }
    #host { display: flex; gap: 12px; align-items: center; }
  </style>
</head>
<body>
  <main>
    <h1>Reference Pictures</h1>
    <div id="host"></div>
  </main>
  <script type="module">
    import { referenceChip } from '/web/h3c_reference_pictures.mjs';
    const svg = 'data:image/svg+xml;utf8,' + encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">'
      + '<rect width="96" height="96" fill="#233044"/><circle cx="48" cy="40" r="20" fill="#7da7e8"/>'
      + '</svg>'
    );
    const chip = referenceChip({
      name: 'image1',
      title: 'Hero Front',
      preview: svg,
    });
    document.getElementById('host').append(chip);
    window.ready = true;
  </script>
</body>
</html>
"""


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
            if "mp4" in request.request.url:
                return request.fulfill(body=TINY_MP4, content_type="video/mp4")
            return request.fulfill(body=PNG_1X1, content_type="image/png")
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT in target.parents and target.is_file():
            ctype = "text/javascript" if target.suffix in (".js", ".mjs") else "text/plain"
            return request.fulfill(body=target.read_text(encoding="utf-8"), content_type=ctype)
        return request.abort()

    return route


def run_label_in_name_axe(axe: Axe, page, selector: str | None = None) -> list[dict]:
    options = {"runOnly": {"type": "rule", "values": ["label-content-name-mismatch"]}}
    results = axe.run(page, context=selector, options=options)
    return results.response.get("violations", [])


def audit_wrapped_labeled_controls(page, selector: str = "body") -> list[dict]:
    """Audit all visible <label>-associated (wrapped and explicit <label for="id">) input, textarea, and select
    controls for WCAG 2.2 SC 2.5.3 Label in Name.

    Complements axe-core's `label-content-name-mismatch` rule, which marks wrapped <label> form inputs inapplicable.
    Fails whenever a manual `aria-label` omits or alters the normalized visible label text.
    """
    return page.evaluate(
        """(rootSelector) => {
          const root = document.querySelector(rootSelector) || document.body;
          const isVisible = (el) => {
            if (!el || el.hidden || el.getAttribute('aria-hidden') === 'true') return false;
            if (el.closest('[hidden], [aria-hidden="true"]')) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
            const rect = el.getBoundingClientRect();
            return rect.width > 0 || rect.height > 0;
          };
          const visibleLabelText = (node, skipEl) => {
            if (!node || node === skipEl) return '';
            if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
            if (node.nodeType !== Node.ELEMENT_NODE) return '';
            if (node.hidden || node.getAttribute('aria-hidden') === 'true') return '';
            if (node.classList?.contains('h3c-sr-only')) return '';
            const tag = node.tagName;
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON') return '';
            const style = window.getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden') return '';
            return [...node.childNodes].map((child) => visibleLabelText(child, skipEl)).join(' ').replace(/\\s+/g, ' ').trim();
          };
          const norm = (s) => String(s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
          const controlSelector = 'input:not([type="hidden"]), textarea, select';
          const violations = [];
          for (const label of root.querySelectorAll('label')) {
            if (!isVisible(label)) continue;
            const controls = new Set(label.querySelectorAll(controlSelector));
            const forId = (label.getAttribute('for') || label.htmlFor || '').trim();
            if (forId) {
              const target = document.getElementById(forId);
              if (target && root.contains(target) && target.matches(controlSelector)) {
                controls.add(target);
              }
            }
            for (const control of controls) {
              if (!isVisible(control)) continue;
              const ariaLabel = control.getAttribute('aria-label');
              if (ariaLabel === null) continue;
              const visible = visibleLabelText(label, control);
              const normVisible = norm(visible);
              const normAria = norm(ariaLabel);
              if (normVisible && !normAria.includes(normVisible)) {
                violations.push({
                  tag: control.tagName.toLowerCase(),
                  type: control.getAttribute('type'),
                  className: control.className || '',
                  visibleLabel: visible,
                  ariaLabel,
                });
              }
            }
          }
          return violations;
        }""",
        selector,
    )


def main() -> None:
    axe = Axe()
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if not executable and Path("/usr/bin/google-chrome").is_file():
        executable = "/usr/bin/google-chrome"
    launch_kwargs = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-gpu"],
    }
    if executable:
        launch_kwargs["executable_path"] = executable
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)

        # 1. Cast / Reference Preparation audit
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(CAST_FIXTURE))
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("showStudio()")
        page.get_by_role("tab", name="References", exact=True).click()
        page.wait_for_function("editor.cast.preparation.rows.length === 2")

        panel = page.locator(".h3cr-preparation")
        # Open the "Also sent with this prompt" details so prompt-part switches are visible and audited.
        panel.locator("details.h3cr-parts > summary").click()

        # Verify category tabs: accessible name matches visible label, badge aria-hidden, count in aria-description.
        for tab_id, expected_name, expected_desc in [
            ("#h3cr-1-tab-all", "All", "2 references"),
            ("#h3cr-1-tab-cast", "Characters", "1 reference"),
            ("#h3cr-1-tab-locations", "Locations", "1 reference"),
            ("#h3cr-1-tab-props", "Objects", "0 references"),
        ]:
            tab = panel.locator(tab_id)
            assert tab.count() == 1, f"missing {tab_id}"
            assert tab.get_attribute("aria-label") is None, f"{tab_id} should not set manual aria-label"
            assert tab.get_attribute("aria-description") == expected_desc, (
                f"{tab_id} aria-description={tab.get_attribute('aria-description')!r}"
            )
            assert tab.locator(".h3cr-tab-count").get_attribute("aria-hidden") == "true"
            assert panel.get_by_role("tab", name=expected_name, exact=True).count() == 1

        # Verify include checkbox, prompt textarea, and prompt-part switches
        include_cb = panel.get_by_role("checkbox", name="Include in batch", exact=True)
        assert include_cb.count() == 1
        assert include_cb.get_attribute("aria-label") is None
        assert include_cb.get_attribute("aria-description") == "Include Mara in batch"

        prompt_ta = panel.get_by_role("textbox", name="Visual description", exact=True)
        assert prompt_ta.count() == 1
        assert prompt_ta.get_attribute("aria-label") is None
        assert prompt_ta.get_attribute("aria-description") == "Mara image prompt"

        style_sw = panel.get_by_role("switch", name="Visual style (after the description)", exact=True)
        assert style_sw.count() == 1
        assert style_sw.get_attribute("aria-label") is None
        assert style_sw.get_attribute("aria-description") == "Send visual style with Mara"

        cast_violations = run_label_in_name_axe(axe, page, ".h3cr-preparation")
        assert not cast_violations, f"Cast label-content-name-mismatch violations: {json.dumps(cast_violations, indent=2)}"
        cast_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3cr-preparation")
        assert not cast_wrapped_violations, f"Cast wrapped-label SC 2.5.3 violations: {json.dumps(cast_wrapped_violations, indent=2)}"
        if SHOT_DIR:
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "a11y_cast_reference_prep.png"))
        assert not errors, f"Cast page errors: {errors}"
        page.close()

        # 2. Expanded Timeline audit
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        attach_expanded_routes(page)
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("window.mountStudio()")
        page.locator("button.h3cx-expand-track").click()
        page.wait_for_selector(".h3cet-clip-card")
        page.wait_for_selector("button.h3cet-prompt-cell")

        et_checks = page.evaluate("""() => {
          const cards = [...document.querySelectorAll('.h3cet-clip-card')];
          const selectBtns = [...document.querySelectorAll('.h3cet-clip-card > button.h3cet-clip-select')];
          const cells = [...document.querySelectorAll('button.h3cet-prompt-cell')];
          return {
            cardCount: cards.length,
            selectBtnCount: selectBtns.length,
            cellCount: cells.length,
            cardsAreGroups: cards.every((el) => el.getAttribute('role') === 'group'),
            cellsHaveManualAriaLabel: cells.some((el) => el.hasAttribute('aria-label')),
            selectBtnLabels: selectBtns.map((el) => el.getAttribute('aria-label')),
            cellDescs: cells.map((el) => el.getAttribute('aria-description')),
          };
        }""")
        assert et_checks["cardCount"] >= 5, et_checks
        assert et_checks["selectBtnCount"] == et_checks["cardCount"], et_checks
        assert et_checks["cellCount"] >= 5, et_checks
        assert et_checks["cardsAreGroups"], et_checks
        assert not et_checks["cellsHaveManualAriaLabel"], et_checks
        assert all(lbl and lbl.startswith("Select Clip ") for lbl in et_checks["selectBtnLabels"]), et_checks
        assert all(d and d.startswith("Edit ") for d in et_checks["cellDescs"]), et_checks

        # Verify zero childList mutations during _updatePromptCardTexts()
        child_mutations = page.evaluate("""() => {
          const grid = document.querySelector('.h3cet-prompt-grid');
          let count = 0;
          const obs = new MutationObserver((records) => {
            for (const r of records) {
              if (r.type === 'childList') count += r.addedNodes.length + r.removedNodes.length;
            }
          });
          obs.observe(grid, { childList: true, subtree: true });
          window.studio?.expanded?._updatePromptCardTexts?.();
          window.editor?.select?.(1);
          window.studio?.expanded?._updatePromptCardTexts?.();
          obs.disconnect();
          return count;
        }""")
        assert child_mutations == 0, f"Expected 0 childList mutations in _updatePromptCardTexts, got {child_mutations}"

        et_violations = run_label_in_name_axe(axe, page, ".h3cet-root")
        assert not et_violations, f"Expanded Timeline label-content-name-mismatch violations: {json.dumps(et_violations, indent=2)}"
        et_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3cet-root")
        assert not et_wrapped_violations, f"Expanded Timeline wrapped-label SC 2.5.3 violations: {json.dumps(et_wrapped_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_expanded_timeline.png"))
        assert not errors, f"Expanded Timeline page errors: {errors}"
        page.close()

        # 3. Reference Pictures chip audit
        page = browser.new_page(viewport={"width": 800, "height": 400})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(CHIP_FIXTURE))
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")

        chip = page.locator(".h3cp-image-chip.is-previewable")
        assert chip.count() == 1
        assert chip.get_attribute("aria-label") is None
        assert chip.get_attribute("aria-description") == "Preview image in lightbox"
        assert page.get_by_role("button", name="@image1 Hero Front", exact=True).count() == 1

        chip_violations = run_label_in_name_axe(axe, page)
        assert not chip_violations, f"Reference Pictures label-content-name-mismatch violations: {json.dumps(chip_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_reference_chip.png"))
        assert not errors, f"Reference Pictures page errors: {errors}"
        page.close()

        # 4. Studio wrapped form controls SC 2.5.3 audit:
        #    retimePitchInput ("Preserve pitch"), descInput ("Description (optional)"),
        #    stillPromptEl ("Still edit prompt"), and autoCastInput ("Auto-create & update Cast")
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(CAST_FIXTURE))
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("""() => {
          showStudio();
          // Seed a keyframe_chunk patch and an audio_patch on clip b2 so PatchInspector can mount Edit, Settings, and Audio views.
          const box = editor.state.boxes[1];
          box.patches = [
            {
              id: 'p_kf',
              kind: 'keyframe_chunk',
              start: 12,
              end: 60,
              prompt: 'Fix hand motion.',
              keyframe_guides: [{ frame: 36, image: null, retouch_prompt: '' }],
            },
            {
              id: 'p_aud',
              kind: 'audio_patch',
              audio_mode: 'duck',
              start: 12,
              end: 48,
              gain_db: -12,
            },
          ];
          editor.commit();
        }""")

        # 4a. Timeline retiming checkbox: retimePitchInput -> "Preserve pitch"
        page.evaluate("""() => {
          editor.setTab('prompt');
          editor.retimeSettings.set(true);
        }""")
        pitch_cb = page.get_by_role("checkbox", name="Preserve pitch", exact=True)
        assert pitch_cb.count() == 1, f"expected 1 'Preserve pitch' checkbox, got {pitch_cb.count()}"
        assert pitch_cb.get_attribute("aria-label") is None
        assert "Preserve audio pitch" in (pitch_cb.get_attribute("aria-description") or "")
        clip_enabled_cb = page.get_by_role("checkbox", name="Clip enabled", exact=True)
        assert clip_enabled_cb.count() == 1, f"expected 1 'Clip enabled' checkbox, got {clip_enabled_cb.count()}"
        assert clip_enabled_cb.get_attribute("aria-label") is None
        clip_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3cx-studio")
        assert not clip_wrapped_violations, f"Clip inspector wrapped-label violations: {json.dumps(clip_wrapped_violations, indent=2)}"

        # 4b. Prompt Presets save form: descInput -> "Description (optional)"
        page.evaluate("""() => {
          editor.setTab('prompt');
          editor.promptPresetsBar.open('save');
        }""")
        desc_input = page.get_by_role("textbox", name="Description (optional)", exact=True)
        assert desc_input.count() == 1, f"expected 1 'Description (optional)' textbox, got {desc_input.count()}"
        assert desc_input.get_attribute("aria-label") is None
        assert desc_input.get_attribute("aria-description") == "Moodboard description"
        presets_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3pf-presets-popover")
        assert not presets_wrapped_violations, f"Presets popover wrapped-label violations: {json.dumps(presets_wrapped_violations, indent=2)}"
        if SHOT_DIR:
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "a11y_presets_save_form.png"))
        page.evaluate("editor.promptPresetsBar.close()")

        # 4c. Patch Inspector: Edit tab (stillPromptEl), Settings tab (exitSelect/audioSelect/fade/loosen), and audio_patch
        page.evaluate("studio.inspect({ kind: 'patch', boxId: 'b2', patchId: 'p_kf' })")
        page.wait_for_selector("textarea.h3cp-kf-prompt")
        still_ta = page.get_by_role("textbox", name="Still edit prompt", exact=True)
        assert still_ta.count() == 1, f"expected 1 'Still edit prompt' textbox, got {still_ta.count()}"
        assert still_ta.get_attribute("aria-label") is None
        patch_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3cp-root")
        assert not patch_wrapped_violations, f"PatchInspector Edit wrapped-label violations: {json.dumps(patch_wrapped_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_patch_inspector_still_prompt.png"))

        page.evaluate("studio.patchInspector.setTab('settings')")
        exit_select = page.get_by_role("combobox", name="After this patch", exact=True)
        assert exit_select.count() == 1, f"expected 1 'After this patch' combobox, got {exit_select.count()}"
        assert exit_select.get_attribute("aria-label") is None
        soundtrack_select = page.get_by_role("combobox", name="Soundtrack", exact=True)
        assert soundtrack_select.count() == 1, f"expected 1 'Soundtrack' combobox, got {soundtrack_select.count()}"
        assert soundtrack_select.get_attribute("aria-label") is None
        patch_settings_violations = audit_wrapped_labeled_controls(page, ".h3cp-root")
        assert not patch_settings_violations, f"PatchInspector Settings wrapped-label violations: {json.dumps(patch_settings_violations, indent=2)}"

        page.evaluate("studio.inspect({ kind: 'patch', boxId: 'b2', patchId: 'p_aud' })")
        audio_action_select = page.get_by_role("combobox", name="Audio action", exact=True)
        assert audio_action_select.count() == 1, f"expected 1 'Audio action' combobox, got {audio_action_select.count()}"
        assert audio_action_select.get_attribute("aria-label") is None
        patch_audio_violations = audit_wrapped_labeled_controls(page, ".h3cp-root")
        assert not patch_audio_violations, f"PatchInspector audio_patch wrapped-label violations: {json.dumps(patch_audio_violations, indent=2)}"

        # 4d. Story Brief checkbox: autoCastInput -> "Auto-create & update Cast"
        page.evaluate("studio.openFocus('story')")
        page.wait_for_selector("label.h3cx-ai-check")
        auto_cast_cb = page.get_by_role("checkbox", name="Auto-create & update Cast", exact=True)
        assert auto_cast_cb.count() == 1, f"expected 1 'Auto-create & update Cast' checkbox, got {auto_cast_cb.count()}"
        assert auto_cast_cb.get_attribute("aria-label") is None
        story_wrapped_violations = audit_wrapped_labeled_controls(page, ".h3cx-story-page")
        assert not story_wrapped_violations, f"Story Brief wrapped-label violations: {json.dumps(story_wrapped_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_story_brief_form.png"))

        # 4e. Regression self-check: injecting a mismatched aria-label on wrapped AND explicit <label for> controls must be caught
        regression_violations = page.evaluate("""() => {
          const cb = document.querySelector('label.h3cx-ai-check input[type="checkbox"]');
          cb.setAttribute('aria-label', 'Auto-create and update Cast');
          const probeWrap = document.createElement('div');
          probeWrap.id = 'h3c-a11y-for-probe';
          const lbl = document.createElement('label');
          lbl.setAttribute('for', 'h3c-a11y-for-select');
          lbl.textContent = 'Starter template';
          const sel = document.createElement('select');
          sel.id = 'h3c-a11y-for-select';
          sel.setAttribute('aria-label', 'Starter sequence template');
          probeWrap.append(lbl, sel);
          document.querySelector('.h3cx-story-page').append(probeWrap);
          return true;
        }""")
        assert regression_violations is True
        caught = audit_wrapped_labeled_controls(page, ".h3cx-story-page")
        caught_pairs = {(v["visibleLabel"], v["ariaLabel"]) for v in caught}
        assert ("Auto-create & update Cast", "Auto-create and update Cast") in caught_pairs, caught
        assert ("Starter template", "Starter sequence template") in caught_pairs, caught
        page.evaluate("""() => {
          document.querySelector('label.h3cx-ai-check input[type="checkbox"]').removeAttribute('aria-label');
          document.getElementById('h3c-a11y-for-probe')?.remove();
        }""")

        assert not errors, f"Studio wrapped-controls page errors: {errors}"
        page.close()

        browser.close()

    print(json.dumps({
        "cast_label_in_name_violations": 0,
        "expanded_timeline_label_in_name_violations": 0,
        "expanded_timeline_prompt_childList_mutations": 0,
        "reference_chip_label_in_name_violations": 0,
        "wrapped_form_controls_label_in_name_violations": 0,
        "status": "pass",
    }))


if __name__ == "__main__":
    main()
