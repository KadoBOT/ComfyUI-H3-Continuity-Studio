import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STARTER_WORKFLOW = ROOT / "examples" / "h3c_first_sequence_starter.json"
TIMELINE_NODE_PY = ROOT / "h3_continuity" / "timeline_node.py"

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
    "VAEDecode",
    "VAEDecodeAudio",
    "H3C_Timeline",
    "H3C_ClipLoraRouter",
    "H3C_SaveSegment",
}

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _extract_timeline_schema_inputs():
    tree = ast.parse(TIMELINE_NODE_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "H3C_Timeline":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "define_schema":
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call):
                            for kw in sub.keywords:
                                if kw.arg == "inputs" and isinstance(kw.value, ast.List):
                                    return kw.value.elts
    raise AssertionError("Could not find H3C_Timeline.define_schema inputs list")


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


class StarterWorkflowGuardrailTest(unittest.TestCase):
    def test_starter_workflow_has_two_continuing_clips_and_only_core_nodes(self):
        self.assertTrue(STARTER_WORKFLOW.is_file(), "examples/h3c_first_sequence_starter.json must exist")
        wf = json.loads(STARTER_WORKFLOW.read_text(encoding="utf-8"))
        nodes = wf.get("nodes", [])
        self.assertGreater(len(nodes), 0)

        types = [n["type"] for n in nodes]
        self.assertIn("H3C_Timeline", types)
        self.assertIn("H3C_SaveSegment", types)
        for node_type in types:
            self.assertIsNone(UUID_RE.match(node_type), f"Opaque UUID subgraph not allowed: {node_type}")
            self.assertIn(node_type, ALLOWED_STARTER_NODE_TYPES, f"Disallowed starter node type: {node_type}")

        tl = next(n for n in nodes if n["type"] == "H3C_Timeline")
        timeline_raw = tl.get("widgets_values_named", {}).get("timeline")
        self.assertIsInstance(timeline_raw, str)
        doc = json.loads(timeline_raw)
        boxes = doc.get("boxes", [])
        self.assertGreaterEqual(len(boxes), 2)
        self.assertFalse(boxes[0].get("cut", False))
        self.assertFalse(boxes[1].get("cut", False))
        self.assertEqual((boxes[1].get("join") or {}).get("kind", "continue"), "continue")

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


if __name__ == "__main__":
    unittest.main()
