"""A user's own image workflow, bound by the names of its inputs (web/h3c_stills.mjs captureWorkflow)."""
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import nodes  # noqa: E402

from h3_continuity import image_recipe, still_prompt_preparation  # noqa: E402


def node_class(required=(), optional=()):
    return type("Node", (), {"INPUT_TYPES": classmethod(lambda cls: {
        "required": {name: (kind,) for name, kind in required}, "optional": {name: (kind,) for name, kind in optional}})})


CLASSES = {
    "Encode": node_class([("text", "STRING")], [("image1", "IMAGE"), ("image2", "IMAGE")]),
    "Scale": node_class([("image", "IMAGE")]),
    "Grow": type("Grow", (), {"INPUT_TYPES": classmethod(lambda cls: {"required": {"prompt": ("STRING",)}, "optional": {"images": (
        "COMFY_AUTOGROW_V3", {"template": {"input": {"required": {"image": ("IMAGE", {})}}, "prefix": "image_", "min": 0, "max": 100}})}})}),
    "MiniMaxH3ImageConditioning": node_class([("prompt", "STRING")], [("image1", "IMAGE"), ("image2", "IMAGE")]),
}


def at(node, input):
    return {"node": node, "input": input}


def recipe(references, size=True, label="image {index}"):
    return {"version": 2, "adapter": "pixels", "auto": True, "label": "Mine", "reference_limit": len(references),
            "reference_label": label, "output": ["9:5", 0],
            "bindings": {"prompt": at("9:3", "text"), "seed": at("9:4", "seed"),
                         "size": {"width": [at("9:4", "width")] if size else [], "height": [at("9:4", "height")] if size else []},
                         "references": references}}


def workflow(encoder="Encode"):
    return {"api": {
        "9:3": {"class_type": encoder, "inputs": {"text" if encoder == "Encode" else "prompt": "old"}},
        "9:2": {"class_type": "Scale", "inputs": {}},
        "9:4": {"class_type": "Sample", "inputs": {"seed": 1, "width": 1024, "height": 576, "steps": 30,
                                                   "positive": ["9:3", 0], "extra": ["9:2", 0]}},
        "9:5": {"class_type": "Decode", "inputs": {"samples": ["9:4", 0]}}}}


def reference(slot, roles, digest):
    return {"slot": slot, "roles": roles, "sha256": digest, "file": {"type": "input", "filename": slot + ".png"}}


def prepare(made, references=(), graph=None, **request):
    body = {"request_id": "r1", "target": {"kind": "first"}, "prompt": "She pours coffee near @image17.", "seed": 42,
            "size": {"width": 1280, "height": 704}, "frame": 0, **request}
    with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, CLASSES):
        return image_recipe.prepare(made, graph or workflow(), body, list(references))


class StillWorkflowTest(unittest.TestCase):
    def test_the_users_settings_are_left_alone(self):
        result = prepare(recipe([at("9:3", "image1"), at("9:3", "image2")]), [reference("image17", ["image17"], "a" * 64)])
        graph = result["prompt"]
        self.assertEqual((graph["9:4"]["inputs"]["seed"], graph["9:4"]["inputs"]["width"], graph["9:4"]["inputs"]["height"]), (42, 1280, 704))
        self.assertEqual(graph["9:4"]["inputs"]["steps"], 30)
        self.assertEqual(graph["9:3"]["inputs"]["image1"], ["h3c_still_source_0", 0])
        self.assertNotIn("image2", graph["9:3"]["inputs"])
        self.assertIn("image 1", graph["9:3"]["inputs"]["text"])
        self.assertNotIn("@image17", graph["9:3"]["inputs"]["text"])
        self.assertEqual(result["provenance"]["generator"], "Mine")
        self.assertEqual(result["outputs"], ["h3c_still_output"])

    def test_a_workflow_without_size_inputs_keeps_its_own_size(self):
        result = prepare(recipe([], size=False), size=None)
        self.assertEqual((result["prompt"]["9:4"]["inputs"]["width"], result["provenance"]["width"]), (1024, None))
        with self.assertRaisesRegex(ValueError, "no width and height inputs"):
            prepare(recipe([], size=False))

    def test_one_input_feeding_several_nodes_sets_them_all(self):
        port = {**at("9:3", "image1"), "more": [at("9:2", "image")]}
        graph = prepare(recipe([port]), [reference("image17", ["image17"], "a" * 64)])["prompt"]
        self.assertEqual(graph["9:2"]["inputs"]["image"], ["h3c_still_source_0", 0])
        self.assertEqual(graph["9:3"]["inputs"]["image1"], ["h3c_still_source_0", 0])

    def test_an_empty_required_picture_is_reported_before_comfyui_refuses_it(self):
        ports = [at("9:3", "image1"), at("9:2", "image")]
        with self.assertRaisesRegex(ValueError, "needs 2 reference pictures, and this still has 1"):
            prepare(recipe(ports), [reference("image17", ["image17"], "a" * 64)])
        with self.assertRaisesRegex(ValueError, "needs 2 reference pictures, and this still has 0"):
            prepare(recipe(ports), prompt="She pours coffee.")
        # An optional picture input may stay empty.
        prepare(recipe([at("9:3", "image1"), at("9:3", "image2")]), prompt="She pours coffee.")

    def test_native_minimax_nodes_get_the_scene_prompt_without_the_ready_made_node(self):
        made = recipe([at("9:3", "image1"), at("9:3", "image2")], label="<Picture {index}>")
        made["bindings"]["prompt"] = at("9:3", "prompt")
        result = prepare(made, [reference("image17", ["image17", "location: Kitchen"], "a" * 64)], workflow("MiniMaxH3ImageConditioning"))
        text = result["prompt"]["9:3"]["inputs"]["prompt"]
        self.assertIn("<Picture 1>", text)
        self.assertIn("Requested visible state:", text)
        self.assertEqual(result["provenance"]["environment_reference"], "<Picture 1>")
        self.assertNotIn("reference_resize_megapixels", result["provenance"])
        self.assertNotIn("h3c_ph3_size", result["prompt"])

    def test_numbered_autogrow_sockets_are_optional_reference_inputs(self):
        made = recipe([at("9:3", "images.image_0"), at("9:3", "images.image_1")])
        made["bindings"]["prompt"] = at("9:3", "prompt")
        graph = prepare(made, [reference("image17", ["image17"], "a" * 64)], workflow("Grow"))["prompt"]
        self.assertEqual(graph["9:3"]["inputs"]["images.image_0"], ["h3c_still_source_0", 0])
        made["bindings"]["references"] = [at("9:3", "images.other_0")]
        with self.assertRaisesRegex(ValueError, "must be a native IMAGE input"):
            prepare(made, graph=workflow("Grow"))

    def test_story_recognises_a_connected_workflow_and_its_native_model(self):
        prompt = {"1": {"class_type": "H3C_Timeline", "inputs": {"still_image": ["9:5", 0]}}, **workflow("MiniMaxH3ImageConditioning")["api"]}
        self.assertEqual(still_prompt_preparation.renderer_for(prompt, "1"), "image")
        self.assertEqual(still_prompt_preparation.still_model_for(prompt, "1"), "MiniMax H3 Image")
        self.assertEqual(still_prompt_preparation.still_model_for({"1": prompt["1"], **workflow()["api"]}, "1"), "")
        self.assertEqual(still_prompt_preparation.renderer_for({"1": {"class_type": "H3C_Timeline", "inputs": {}}}, "1"), "video")

    def test_story_follows_only_the_selected_still_image_switch_branch(self):
        minimax = workflow("MiniMaxH3ImageConditioning")["api"]
        krea = {
            "10:3": {"class_type": "Encode", "inputs": {"text": "old"}},
            "10:4": {"class_type": "Sample", "inputs": {"seed": 2, "positive": ["10:3", 0]}},
            "10:5": {"class_type": "Decode", "inputs": {"samples": ["10:4", 0]}},
        }
        # CustomCombo -> easy anythingIndexSwitch
        combo_prompt = {
            "1": {"class_type": "H3C_Timeline", "inputs": {"still_image": ["20", 0]}},
            "20": {"class_type": "easy anythingIndexSwitch", "inputs": {
                "index": ["21", 1], "value0": ["9:5", 0], "value1": ["10:5", 0]}},
            "21": {"class_type": "CustomCombo", "inputs": {
                "choice": "MiniMax", "index": 0, "option1": "MiniMax", "option2": "Krea 2"}},
            **minimax, **krea,
        }
        self.assertEqual(still_prompt_preparation.renderer_for(combo_prompt, "1"), "image")
        self.assertEqual(still_prompt_preparation.still_model_for(combo_prompt, "1"), "MiniMax H3 Image")

        combo_prompt["21"]["inputs"].update(choice="Krea 2", index=-1)
        self.assertEqual(still_prompt_preparation.renderer_for(combo_prompt, "1"), "image")
        self.assertEqual(still_prompt_preparation.still_model_for(combo_prompt, "1"), "")

        # BranchNode
        branch_prompt = {
            "1": {"class_type": "H3C_Timeline", "inputs": {"still_image": ["30", 0]}},
            "30": {"class_type": "BranchNode", "inputs": {
                "branch": "MiniMax", "branch_names": ["Krea 2", "MiniMax"],
                "autogrow.branch0": ["10:5", 0], "autogrow.branch1": ["9:5", 0]}},
            **minimax, **krea,
        }
        self.assertEqual(still_prompt_preparation.still_model_for(branch_prompt, "1"), "MiniMax H3 Image")
        branch_prompt["30"]["inputs"]["branch"] = "Krea 2"
        self.assertEqual(still_prompt_preparation.still_model_for(branch_prompt, "1"), "")

        # Post-processor after switch still inspects only the selected branch
        post_prompt = {
            **branch_prompt,
            "1": {"class_type": "H3C_Timeline", "inputs": {"still_image": ["40", 0]}},
            "40": {"class_type": "ImageScale", "inputs": {"image": ["30", 0]}},
        }
        self.assertEqual(still_prompt_preparation.still_model_for(post_prompt, "1"), "")
        post_prompt["30"]["inputs"]["branch"] = "MiniMax"
        self.assertEqual(still_prompt_preparation.still_model_for(post_prompt, "1"), "MiniMax H3 Image")

        # Unconnected selected switch branch drops back to video renderer
        empty_prompt = {
            "1": {"class_type": "H3C_Timeline", "inputs": {"still_image": ["20", 0]}},
            "20": {"class_type": "easy anythingIndexSwitch", "inputs": {"index": 2, "value0": ["9:5", 0]}},
            **minimax,
        }
        self.assertEqual(still_prompt_preparation.renderer_for(empty_prompt, "1"), "video")
        self.assertEqual(still_prompt_preparation.still_model_for(empty_prompt, "1"), "")

    def test_zero_reference_capacity_skips_pixel_continuity_and_applies_vl_summary(self):
        import json
        import tempfile
        from pathlib import Path
        from PIL import Image
        import numpy as np
        from h3_continuity import stills, store

        with tempfile.TemporaryDirectory() as root:
            seq_dir = Path(root) / "seq_t2i"
            seq_dir.mkdir(parents=True, exist_ok=True)
            Image.fromarray(np.full((16, 16, 3), [180, 120, 90], dtype=np.uint8)).save(seq_dir / "seg_0001_last.png")
            store.write_manifest(str(seq_dir), {
                "version": 1, "name": "seq_t2i", "takes": [],
                "segments": [{
                    "index": 1, "stem": "seg_0001", "frames": 48, "played": 48, "context_frames": 0,
                    "created": "2026-12-02T08:00:00", "timeline": {"box": "b1", "layout": "l1"},
                }],
            })
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Inside elevator."},
            ]}
            # Plain T2I workflow (e.g. Flux) with 0 IMAGE inputs -> reference_limit == 0
            t2i_recipe = recipe([], size=True)
            body = {
                "name": "seq_t2i", "box": "b2", "target": {"kind": "first"},
                "prompt": "Inside elevator.", "timeline": json.dumps(doc),
                "workflow": workflow(), "recipe": t2i_recipe,
                "vl_summary": "Curly-haired man in charcoal grey suit holding a dark duffel in a warm marble lobby with brass elevator doors.",
            }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root), \
                 mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, CLASSES):
                result = stills.prepare(body)
        self.assertTrue(result.get("ok"), result)
        cont = result["provenance"]["continuity"]
        self.assertTrue(cont["applied"])
        self.assertEqual(cont["refs"], [])
        self.assertEqual(len(cont["skipped"]), 1)
        self.assertEqual(cont["skipped"][0]["reason"], "capacity")
        self.assertIn("Continuity details: Curly-haired man", result["provenance"]["effective_prompt"])

    def test_tight_capacity_caps_auto_continuity_refs_without_crashing(self):
        import json
        import tempfile
        from pathlib import Path
        from PIL import Image
        import numpy as np
        from h3_continuity import stills, store

        with tempfile.TemporaryDirectory() as root:
            seq_dir = Path(root) / "seq_cap"
            seq_dir.mkdir(parents=True, exist_ok=True)
            Image.fromarray(np.full((16, 16, 3), [180, 120, 90], dtype=np.uint8)).save(seq_dir / "seg_0001_last.png")
            Image.fromarray(np.full((16, 16, 3), [100, 120, 140], dtype=np.uint8)).save(seq_dir / "seg_0002_last.png")
            store.write_manifest(str(seq_dir), {
                "version": 1, "name": "seq_cap", "takes": [],
                "segments": [
                    {"index": 1, "stem": "seg_0001", "frames": 48, "played": 48, "context_frames": 0,
                     "created": "2026-12-02T08:00:00", "timeline": {"box": "b1", "layout": "l1"}},
                    {"index": 2, "stem": "seg_0002", "frames": 48, "played": 48, "context_frames": 0,
                     "created": "2026-12-02T08:01:00", "timeline": {"box": "b2", "layout": "l2"}},
                ],
            })
            # memory="scene" produces 2 sources (pre-cut closing frame b2 + scene start b1), but workflow only has 1 IMAGE slot.
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby wide."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Running to elevator."},
                {"id": "b3", "frames": 48, "cut": True, "memory": "scene", "prompt": "Inside elevator."},
            ]}
            one_slot_recipe = recipe([at("9:3", "image1")], size=True)
            body = {
                "name": "seq_cap", "box": "b3", "target": {"kind": "first"},
                "prompt": "Inside elevator.", "timeline": json.dumps(doc),
                "workflow": workflow(), "recipe": one_slot_recipe,
            }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root), \
                 mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, CLASSES):
                result = stills.prepare(body)
        self.assertTrue(result.get("ok"), result)
        cont = result["provenance"]["continuity"]
        self.assertTrue(cont["applied"])
        self.assertEqual(len(cont["refs"]), 1)
        self.assertEqual(cont["refs"][0]["box_id"], "b2")
        self.assertIn("image 1", result["provenance"]["effective_prompt"])

    def test_still_prepare_route_wires_optional_vl_continuity_and_falls_back_gracefully(self):
        import asyncio
        import json
        import tempfile
        from pathlib import Path
        from PIL import Image
        import numpy as np
        from h3_continuity import image_descriptions, routes, store

        class FakeRequest:
            def __init__(self, payload):
                self._payload = payload
            async def json(self):
                return self._payload

        with tempfile.TemporaryDirectory() as root:
            seq_dir = Path(root) / "seq_route"
            seq_dir.mkdir(parents=True, exist_ok=True)
            Image.fromarray(np.full((16, 16, 3), [180, 120, 90], dtype=np.uint8)).save(seq_dir / "seg_0001_last.png")
            store.write_manifest(str(seq_dir), {
                "version": 1, "name": "seq_route", "takes": [],
                "segments": [{
                    "index": 1, "stem": "seg_0001", "frames": 48, "played": 48, "context_frames": 0,
                    "created": "2026-12-02T08:00:00", "timeline": {"box": "b1", "layout": "l1"},
                }],
            })
            prompt_with_conflict = (
                "integrated_multimodal_description:\n"
                "35mm film; each situation keeps its own palette, the concert hall is cold steel blue with one white light bar and haze.\n"
                "[Shot 1] Inside elevator looking out.\n\n"
                "overall_soundscape:\nSilent.\n\nnon_diegetic_music:\nN/A"
            )
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby with man carrying black laptop bag."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": prompt_with_conflict},
            ]}
            wf = workflow()
            wf["api"]["story1"] = {"class_type": "H3C_Story", "inputs": {
                "base_url": "http://localhost:1234/v1", "vision_model": "qwen2.5-vl",
            }}
            payload = {
                "name": "seq_route", "box": "b2", "target": {"kind": "first"},
                "prompt": prompt_with_conflict, "timeline": json.dumps(doc),
                "workflow": wf, "recipe": recipe([], size=True),
            }
            seen_kwargs = {}
            async def fake_describe(sources, folder, wf_arg, **kwargs):
                seen_kwargs.update(kwargs)
                return {
                    "facts": "Curly-haired man in grey suit carrying dark duffel in warm marble lobby.",
                    "conflicting_phrases": ["the concert hall is cold steel blue with one white light bar and haze"],
                }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root), \
                 mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, CLASSES), \
                 mock.patch.object(image_descriptions, "describe_continuity", side_effect=fake_describe) as desc:
                resp = asyncio.run(routes.still_prepare(FakeRequest(payload)))
                data = json.loads(resp.text)
                self.assertEqual(resp.status, 200)
                self.assertTrue(data["ok"])
                self.assertEqual(desc.call_count, 1)
                self.assertIn("black laptop bag", seen_kwargs.get("previous_prompt", ""))
                self.assertIn("cold steel blue", seen_kwargs.get("target_prompt", ""))
                eff = data["provenance"]["effective_prompt"]
                self.assertIn("Curly-haired man in grey suit", eff)
                self.assertNotIn("cold steel blue", eff)
                self.assertNotIn("overall_soundscape", eff)
                self.assertIn("[Shot 1] Inside elevator looking out.", eff)
                self.assertEqual(
                    data["provenance"]["continuity"]["stripped_conflicts"],
                    ["the concert hall is cold steel blue with one white light bar and haze"],
                )
                # continuity="off" must NOT invoke VL describe_continuity and keeps clip-verbatim-v1 byte-for-byte
                resp_off = asyncio.run(routes.still_prepare(FakeRequest({**payload, "continuity": "off"})))
                data_off = json.loads(resp_off.text)
                self.assertTrue(data_off["ok"])
                self.assertEqual(desc.call_count, 1)
                self.assertEqual(data_off["provenance"]["effective_prompt"], prompt_with_conflict)

    def test_still_prepare_batch_route_parses_once_preserves_order_and_fails_fast(self):
        import asyncio
        import json
        import tempfile
        from h3_continuity import image_descriptions, routes, stills, timeline as rules

        class FakeRequest:
            def __init__(self, payload):
                self._payload = payload
            async def json(self):
                return self._payload

        with tempfile.TemporaryDirectory() as root:
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "cut": True, "prompt": "Opening lobby."},
                {"id": "b2", "frames": 48, "cut": True, "prompt": "Stairs descent."},
            ]}
            wf = workflow()
            payload = {
                "name": "seq_batch",
                "timeline": json.dumps(doc),
                "workflow": wf,
                "recipe": recipe([], size=True),
                "items": [
                    {"box": "b1", "target": {"kind": "first"}, "request_id": "req-1", "seed": 11},
                    {"box": "b1", "target": {"kind": "last"}, "request_id": "req-2", "seed": 22},
                    {"box": "b2", "target": {"kind": "first"}, "request_id": "req-3", "seed": 33},
                ],
            }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root), \
                 mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, CLASSES), \
                 mock.patch.object(rules, "parse", wraps=rules.parse) as spy_parse, \
                 mock.patch.object(image_descriptions, "has_continuity_vision", return_value=False) as spy_vl:
                resp = asyncio.run(routes.still_prepare_batch(FakeRequest(payload)))
                data = json.loads(resp.text)
                self.assertEqual(resp.status, 200, data)
                self.assertTrue(data["ok"])
                self.assertEqual(len(data["items"]), 3)
                self.assertEqual([item["provenance"]["request_id"] for item in data["items"]], ["req-1", "req-2", "req-3"])
                self.assertEqual([item["provenance"]["box"] for item in data["items"]], ["b1", "b1", "b2"])
                self.assertEqual(spy_parse.call_count, 1)
                self.assertEqual(spy_vl.call_count, 1)

                # Invalid item fails the whole batch with HTTP 400 and item_index.
                bad_payload = dict(payload, items=[
                    {"box": "b1", "target": {"kind": "first"}, "request_id": "req-1"},
                    {"box": "missing_box", "target": {"kind": "first"}, "request_id": "req-bad"},
                ])
                bad_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(bad_payload)))
                bad_data = json.loads(bad_resp.text)
                self.assertEqual(bad_resp.status, 400)
                self.assertFalse(bad_data["ok"])
                self.assertEqual(bad_data["item_index"], 1)

                # Forbidden per-item shared key rejected with HTTP 400 + item_index.
                forbid_payload = dict(payload, items=[
                    {"box": "b1", "target": {"kind": "first"}, "request_id": "req-1"},
                    {"box": "b2", "target": {"kind": "first"}, "request_id": "req-2", "timeline": "{}"},
                ])
                forbid_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(forbid_payload)))
                forbid_data = json.loads(forbid_resp.text)
                self.assertEqual(forbid_resp.status, 400)
                self.assertFalse(forbid_data["ok"])
                self.assertEqual(forbid_data["item_index"], 1)

                # Malformed recipe (non-dict) returns HTTP 400 instead of 500.
                bad_recipe_payload = dict(payload, items=[
                    {"box": "b1", "target": {"kind": "first"}, "request_id": "req-1", "recipe": ["bad"]},
                ])
                bad_recipe_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(bad_recipe_payload)))
                self.assertEqual(bad_recipe_resp.status, 400)
                self.assertFalse(json.loads(bad_recipe_resp.text)["ok"])

                # Malformed settings (non-dict) or non-integer/bool context_frames return HTTP 400 cleanly.
                for bad_settings in (["bad"], "invalid", 123, {"context_frames": "not-an-int"}, {"context_frames": True}):
                    bad_settings_payload = dict(payload, settings=bad_settings)
                    bad_settings_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(bad_settings_payload)))
                    self.assertEqual(bad_settings_resp.status, 400, bad_settings)
                    self.assertFalse(json.loads(bad_settings_resp.text)["ok"])

                # Explicit None on optional overrides (continuity, size, recipe) preserves top-level defaults.
                none_override_payload = dict(
                    payload,
                    continuity="off",
                    size={"width": 640, "height": 480},
                    items=[
                        {"box": "b1", "target": {"kind": "first"}, "request_id": "req-none",
                         "continuity": None, "size": None, "recipe": None},
                    ],
                )
                none_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(none_override_payload)))
                none_data = json.loads(none_resp.text)
                self.assertEqual(none_resp.status, 200, none_data)
                self.assertEqual(none_data["items"][0]["provenance"]["width"], 640)
                self.assertEqual(none_data["items"][0]["provenance"]["height"], 480)
                self.assertEqual(none_data["items"][0]["provenance"]["continuity"]["mode"], "off")

                # Invalid item N-1 fails fast BEFORE any VL describe_continuity calls run on items 0..N-2.
                with mock.patch.object(image_descriptions, "has_continuity_vision", return_value=True) as spy_has_vl, \
                     mock.patch.object(image_descriptions, "describe_continuity") as spy_desc:
                    invalid_last = dict(payload, items=[
                        {"box": "b1", "target": {"kind": "first"}, "request_id": "req-1"},
                        {"box": "missing_box", "target": {"kind": "first"}, "request_id": "req-2"},
                    ])
                    inv_resp = asyncio.run(routes.still_prepare_batch(FakeRequest(invalid_last)))
                    self.assertEqual(inv_resp.status, 400)
                    self.assertEqual(json.loads(inv_resp.text)["item_index"], 1)
                    self.assertEqual(spy_has_vl.call_count, 0)
                    self.assertEqual(spy_desc.call_count, 0)


if __name__ == "__main__":
    unittest.main()
