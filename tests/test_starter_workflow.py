import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STARTER_WORKFLOW = ROOT / "examples" / "h3c_first_sequence_starter.json"
TIMELINE_NODE_PY = ROOT / "h3_continuity" / "timeline_node.py"
PROTECTION_NODE_PY = ROOT / "h3_continuity" / "protection.py"

ALLOWED_STARTER_NODE_TYPES = {
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "MiniMaxH3SigmaShift",
    "BasicGuider",
    "BasicScheduler",
    "RandomNoise",
    "KSamplerSelect",
    "SamplerCustomAdvanced",
    "H3C_ContextAVDecode",
    "H3C_ContinuityProtection",
    "H3C_Timeline",
    "H3C_SaveSegment",
}

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _extract_schema_inputs(file_path, class_name):
    tree = ast.parse(file_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "define_schema":
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call):
                            for kw in sub.keywords:
                                if kw.arg == "inputs" and isinstance(kw.value, ast.List):
                                    return kw.value.elts
    raise AssertionError(f"Could not find {class_name}.define_schema inputs list")


def _extract_timeline_schema_inputs():
    return _extract_schema_inputs(TIMELINE_NODE_PY, "H3C_Timeline")


def _input_call_info(call_node):
    assert isinstance(call_node, ast.Call)
    name = None
    if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
        name = call_node.args[0].value
    kwargs = {}
    for kw in call_node.keywords:
        if kw.arg is None:
            continue
        if isinstance(kw.value, ast.Constant):
            kwargs[kw.arg] = kw.value.value
    return name, kwargs


SEEDED_STUDIO_WORKFLOWS = (
    "h3_story_studio.json",
    "h3_story_studio_qwen_references.json",
    "minimax_h3_image_story_studio.json",
    "ph3_image_story_studio.json",
    "qwen_story_studio.json",
    "qwen_story_studio_turbo.json",
)

OPTIONAL_SINGLE_SOCKETS = {"still_recipe", "still_image", "story", "text_generator"}
OPTIONAL_AUTOGROW_RE = re.compile(
    r"^(images(\.image\d+)?|audios(\.audio\d+)?|videos(\.video\d+)?|video_audios(\.video_audio\d+)?)$"
)


def _extract_timeline_doc(tl_node):
    wvn = tl_node.get("widgets_values_named")
    if isinstance(wvn, dict) and isinstance(wvn.get("timeline"), str):
        return json.loads(wvn["timeline"])
    wv = tl_node.get("widgets_values")
    if isinstance(wv, list):
        for val in wv:
            if isinstance(val, str) and val.strip().startswith("{"):
                return json.loads(val)
    raise AssertionError("Could not locate timeline JSON widget on H3C_Timeline node")


def _is_optional_canvas_socket(inp):
    if inp.get("widget") is not None:
        return False
    name = inp.get("name", "")
    return name in OPTIONAL_SINGLE_SOCKETS or bool(OPTIONAL_AUTOGROW_RE.match(name))


class StarterWorkflowGuardrailTest(unittest.TestCase):
    def test_starter_workflow_has_two_continuing_clips_and_only_core_nodes(self):
        self.assertTrue(STARTER_WORKFLOW.is_file(), "examples/h3c_first_sequence_starter.json must exist")
        wf = json.loads(STARTER_WORKFLOW.read_text(encoding="utf-8"))
        nodes = wf.get("nodes", [])
        self.assertEqual(len(nodes), 14, "Starter workflow should keep 14 total nodes")

        types = [n["type"] for n in nodes]
        self.assertIn("H3C_Timeline", types)
        self.assertIn("H3C_SaveSegment", types)
        self.assertIn("H3C_ContextAVDecode", types)
        self.assertIn("H3C_ContinuityProtection", types)
        self.assertNotIn("VAEDecode", types)
        self.assertNotIn("VAEDecodeAudio", types)
        for node_type in types:
            self.assertIsNone(UUID_RE.match(node_type), f"Opaque UUID subgraph not allowed: {node_type}")
            self.assertIn(node_type, ALLOWED_STARTER_NODE_TYPES, f"Disallowed starter node type: {node_type}")

        active_ctx = [n for n in nodes if n["type"] == "H3C_ContextAVDecode" and n.get("mode", 0) == 0]
        self.assertEqual(len(active_ctx), 1, "Starter workflow must have 1 active H3C_ContextAVDecode")
        self.assertEqual(active_ctx[0].get("widgets_values_named", {}).get("audio_normalize"), "raw")
        self.assertEqual(active_ctx[0].get("widgets_values_named", {}).get("video_output"), "full_clip")

        active_prot = [n for n in nodes if n["type"] == "H3C_ContinuityProtection" and n.get("mode", 0) == 0]
        self.assertEqual(len(active_prot), 1, "Starter workflow must have 1 active H3C_ContinuityProtection")
        self.assertIs(active_prot[0].get("widgets_values_named", {}).get("enabled"), True)

        tl = next(n for n in nodes if n["type"] == "H3C_Timeline")
        timeline_raw = tl.get("widgets_values_named", {}).get("timeline")
        self.assertIsInstance(timeline_raw, str)
        doc = json.loads(timeline_raw)
        boxes = doc.get("boxes", [])
        self.assertGreaterEqual(len(boxes), 2)
        self.assertFalse(boxes[0].get("cut", False))
        self.assertFalse(boxes[1].get("cut", False))
        self.assertEqual((boxes[1].get("join") or {}).get("kind", "continue"), "continue")

    def test_all_timeline_examples_ship_non_empty_starter_sequences(self):
        examples_dir = ROOT / "examples"
        timeline_files = []
        for path in sorted(examples_dir.glob("*.json")):
            wf = json.loads(path.read_text(encoding="utf-8"))
            tls = [n for n in wf.get("nodes", []) if n.get("type") == "H3C_Timeline"]
            if not tls:
                continue
            timeline_files.append(path.name)
            for tl in tls:
                doc = _extract_timeline_doc(tl)
                boxes = doc.get("boxes", [])
                self.assertGreaterEqual(
                    len(boxes),
                    1,
                    f"{path.name} ships an empty H3C_Timeline (0 clips)",
                )
        self.assertGreaterEqual(len(timeline_files), 11)

    def test_seeded_studio_workflows_have_two_continuing_clips_and_collapsed_optional_sockets(self):
        examples_dir = ROOT / "examples"
        for filename in SEEDED_STUDIO_WORKFLOWS:
            path = examples_dir / filename
            self.assertTrue(path.is_file(), f"Missing expected Studio workflow: {filename}")
            wf = json.loads(path.read_text(encoding="utf-8"))
            tl = next(n for n in wf.get("nodes", []) if n.get("type") == "H3C_Timeline")
            doc = _extract_timeline_doc(tl)
            boxes = doc.get("boxes", [])
            self.assertGreaterEqual(len(boxes), 2, f"{filename} must have at least 2 starter clips")
            self.assertFalse(boxes[0].get("cut", False), f"{filename} Clip 1 must not be a cut")
            self.assertFalse(boxes[1].get("cut", False), f"{filename} Clip 2 must continue from Clip 1")
            self.assertEqual(
                (boxes[1].get("join") or {}).get("kind"),
                "continue",
                f"{filename} Clip 2 must declare join.kind == 'continue'",
            )
            self.assertTrue(str(boxes[0].get("prompt", "")).strip(), f"{filename} Clip 1 must have a prompt")
            self.assertTrue(str(boxes[1].get("prompt", "")).strip(), f"{filename} Clip 2 must have a prompt")

            inputs = tl.get("inputs", [])
            unconnected_optional = [
                inp["name"]
                for inp in inputs
                if _is_optional_canvas_socket(inp) and inp.get("link") is None
            ]
            self.assertEqual(
                unconnected_optional,
                [],
                f"{filename} has unconnected optional sockets that should be collapsed: {unconnected_optional}",
            )

            # Verify connected still_recipe and all incoming LiteGraph link slots match
            for link in wf.get("links", []):
                if link[3] == tl["id"]:
                    slot = link[4]
                    self.assertLess(slot, len(inputs), f"{filename} link {link[0]} targets out-of-range slot {slot}")
                    self.assertEqual(
                        inputs[slot].get("link"),
                        link[0],
                        f"{filename} link {link[0]} slot {slot} does not match input link {inputs[slot].get('link')}",
                    )

    def test_timeline_schema_progressive_disclosure_and_plain_tooltips(self):
        elts = _extract_timeline_schema_inputs()
        entries = [_input_call_info(elt) for elt in elts]
        by_name = {name: kw for name, kw in entries if name}

        for adv_name in ("ref_image_size", "audio_context_frames", "project_id", "pin_target_audio"):
            self.assertIn(adv_name, by_name)
            self.assertIs(by_name[adv_name].get("advanced"), True, f"{adv_name} must have advanced=True")

        names = [name for name, _ in entries if name]
        core_sockets = ["clip", "vae", "audio_vae", "negative"]
        self.assertEqual(names[:4], core_sockets, "Core sockets must appear first in H3C_Timeline.define_schema")

        for name, kw in entries:
            tooltip = kw.get("tooltip")
            if isinstance(tooltip, str):
                for forbidden in ("noise_mask = 0.0", "Stereo-Stem Packer", "ref_audios", "truncated at layer 50"):
                    self.assertNotIn(forbidden, tooltip, f"Tooltip for {name} contains technical jargon: {forbidden}")

    def test_protection_schema_progressive_disclosure(self):
        elts = _extract_schema_inputs(PROTECTION_NODE_PY, "H3C_ContinuityProtection")
        entries = [_input_call_info(elt) for elt in elts]
        by_name = {name: kw for name, kw in entries if name}

        for visible_name in ("enabled", "strength", "mode"):
            self.assertIn(visible_name, by_name)
            self.assertIsNot(
                by_name[visible_name].get("advanced"),
                True,
                f"{visible_name} must remain visible by default on H3C_ContinuityProtection",
            )

        for adv_name in (
            "attention_balance",
            "attention_blocks",
            "feature_guard",
            "tail_noise_aug",
            "seam_adapter_strength",
        ):
            self.assertIn(adv_name, by_name)
            self.assertIs(
                by_name[adv_name].get("advanced"),
                True,
                f"{adv_name} must have advanced=True on H3C_ContinuityProtection",
            )


if __name__ == "__main__":
    unittest.main()
