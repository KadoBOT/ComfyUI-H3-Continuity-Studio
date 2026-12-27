"""What a take keeps of the run that made it: the workflow in its video, where ComfyUI reads it from a dropped file,
and the models and LoRAs the run loaded, which the Takes list shows beside the video's size and length."""
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import av
import torch
from safetensors import safe_open

from h3_continuity import latents, media, nodes, run_record, store, takes, timeline as rules, timing
from .helpers import box, document

KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match",
             audio_context_frames=0)


def link(node, output=0):
    return [str(node), output]


def prompt():
    """A Timeline workflow: two LoRAs on the model, a third for continuations only, and a loader nothing reads."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3_video.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": link(1), "lora_name": "h3\\detail.safetensors", "strength_model": 0.8}},
        "3": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": link(2), "lora_name": "style.safetensors", "strength_model": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": link(3), "lora_name": "continuation.safetensors", "strength_model": 1.0}},
        "5": {"class_type": "H3C_ContinuationModel",
              "inputs": {"model": link(3), "segment": link(6, 3), "continuation_model": link(4)}},
        "6": {"class_type": "H3C_Timeline", "inputs": {"timeline": "{}", "width": 64}},
        "7": {"class_type": "SamplerCustomAdvanced", "inputs": {"model": link(5), "latent_image": link(6)}},
        "8": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": link(1), "lora_name": "unused.safetensors", "strength_model": 1.0}},
        "9": {"class_type": "H3C_SaveSegment", "inputs": {"segment": link(6, 3), "latent": link(7), "fps": 24.0}},
    }


def names(found):
    return [lora["name"] for lora in found["loras"]]


class GenerationTest(unittest.TestCase):
    def test_lists_the_models_and_loras_the_save_reads_from_in_the_order_they_load(self):
        found = run_record.generation(prompt(), "9")
        self.assertEqual(found, {"models": ["h3_video.safetensors"], "loras": [
            {"name": "h3\\detail.safetensors", "strength": 0.8}, {"name": "style.safetensors", "strength": 1.0}],
            "weight_dtypes": ["default"]})

    def test_a_continuing_clip_lists_the_continuation_model_s_loras(self):
        self.assertEqual(names(run_record.generation(prompt(), "9", continues=True)),
                         ["h3\\detail.safetensors", "style.safetensors", "continuation.safetensors"])

    def test_a_continuing_clip_without_a_continuation_model_lists_the_model_s(self):
        graph = prompt()
        del graph["5"]["inputs"]["continuation_model"]
        self.assertEqual(names(run_record.generation(graph, "9", continues=True)),
                         ["h3\\detail.safetensors", "style.safetensors"])

    def test_a_lora_at_strength_zero_or_switched_off_is_left_out(self):
        graph = prompt()
        graph["2"]["inputs"]["strength_model"] = 0
        graph["3"] = {"class_type": "Power Lora Loader (rgthree)", "inputs": {
            "model": link(2), "PowerLoraLoaderHeaderWidget": {"type": "PowerLoraLoaderHeaderWidget"},
            "lora_1": {"on": True, "lora": "on.safetensors", "strength": 0.5},
            "lora_2": {"on": False, "lora": "off.safetensors", "strength": 1.0},
            "lora_3": {"on": True, "lora": "None", "strength": 1.0}}}
        self.assertEqual(run_record.generation(graph, "9")["loras"], [{"name": "on.safetensors", "strength": 0.5}])

    def test_a_loader_that_stacks_loras_lists_each_with_its_own_strength(self):
        graph = prompt()
        graph["3"] = {"class_type": "CR LoRA Stack", "inputs": {
            "switch_1": "On", "lora_name_1": "one.safetensors", "model_weight_1": 0.7, "clip_weight_1": 1.0,
            "switch_2": "Off", "lora_name_2": "two.safetensors", "model_weight_2": 1.0, "clip_weight_2": 1.0,
            "switch_3": "On", "lora_name_3": "None", "model_weight_3": 1.0, "clip_weight_3": 1.0,
            "lora_stack": link(2)}}
        self.assertEqual(run_record.generation(graph, "9")["loras"], [
            {"name": "h3\\detail.safetensors", "strength": 0.8}, {"name": "one.safetensors", "strength": 0.7}])

    def test_a_strength_that_comes_from_another_node_lists_the_lora_without_it(self):
        graph = prompt()
        graph["10"] = {"class_type": "PrimitiveFloat", "inputs": {"value": 0.0}}
        graph["2"]["inputs"]["strength_model"] = link(10)
        self.assertEqual(run_record.generation(graph, "9")["loras"][0], {"name": "h3\\detail.safetensors"})

    def test_a_save_that_is_not_in_the_prompt_lists_every_node_s(self):
        for node_id in (None, "12:9"):
            found = run_record.generation(prompt(), node_id)
            self.assertEqual(sorted(names(found)), ["continuation.safetensors", "h3\\detail.safetensors",
                                                    "style.safetensors", "unused.safetensors"])

    def test_a_checkpoint_and_odd_values_are_read_without_failing(self):
        graph = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "all_in_one.safetensors"}},
                 "2": {"class_type": "Odd", "inputs": {"model": link(1), "lora_name": 7, "list": [1, 2, 3]}},
                 "3": "not a node", "4": {"class_type": "NoInputs"}, "5": {"inputs": {"model": ["missing", 0]}}}
        self.assertEqual(run_record.generation(graph, "2"), {"models": ["all_in_one.safetensors"], "loras": []})
        self.assertEqual(run_record.generation(graph), {"models": ["all_in_one.safetensors"], "loras": []})

    def test_records_vae_clip_weight_dtype_and_fingerprints_when_present_and_resolved(self):
        weights = tempfile.mkdtemp(prefix="h3c-prov-")
        self.addCleanup(shutil.rmtree, weights, True)
        for folder, name, data in (
            ("diffusion_models", "h3_video.safetensors", b"unet-bytes"),
            ("loras", "detail.safetensors", b"lora-bytes"),
            ("vae", "h3_vae.safetensors", b"vae-bytes"),
            ("text_encoders", "t5.safetensors", b"clip-bytes"),
        ):
            path = os.path.join(weights, folder, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(data)

        graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3_video.safetensors", "weight_dtype": "fp8_e4m3fn"}},
            "2": {"class_type": "LoraLoaderModelOnly",
                  "inputs": {"model": link(1), "lora_name": "detail.safetensors", "strength_model": 0.8}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "h3_vae.safetensors"}},
            "4": {"class_type": "DualCLIPLoader",
                  "inputs": {"clip_name1": "t5.safetensors", "clip_name2": "missing_clip.safetensors"}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": link(4), "text": "hello"}},
            "6": {"class_type": "SamplerCustomAdvanced",
                  "inputs": {"model": link(2), "positive": link(5), "vae": link(3)}},
            "7": {"class_type": "H3C_SaveSegment", "inputs": {"latent": link(6)}},
        }

        def resolve(folder, filename):
            path = os.path.join(weights, folder, filename)
            return path if os.path.isfile(path) else None

        from h3_continuity import disk_cache
        with mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=resolve):
            found = run_record.generation(graph, "7")

        self.assertEqual(found["models"], ["h3_video.safetensors"])
        self.assertEqual(found["loras"], [{"name": "detail.safetensors", "strength": 0.8}])
        self.assertEqual(found["vaes"], ["h3_vae.safetensors"])
        self.assertEqual(found["clips"], ["t5.safetensors", "missing_clip.safetensors"])
        self.assertEqual(found["weight_dtypes"], ["fp8_e4m3fn"])
        self.assertEqual(
            set(found["fingerprints"].keys()),
            {"h3_video.safetensors", "detail.safetensors", "h3_vae.safetensors", "t5.safetensors"},
        )
        for digest in found["fingerprints"].values():
            self.assertEqual(len(digest), 16)

        with mock.patch.object(disk_cache.folder_paths, "get_full_path", return_value=None):
            unresolved = run_record.generation(graph, "7")
        self.assertNotIn("fingerprints", unresolved)
        self.assertEqual(unresolved["vaes"], ["h3_vae.safetensors"])
        self.assertEqual(unresolved["clips"], ["t5.safetensors", "missing_clip.safetensors"])
        self.assertEqual(unresolved["weight_dtypes"], ["fp8_e4m3fn"])


class Node:
    """An executing node, as ComfyUI sets it up: its hidden inputs are on `hidden`."""

    def __init__(self, **hidden):
        self.hidden = types.SimpleNamespace(**{"prompt": None, "extra_pnginfo": None, "unique_id": None, **hidden})


class RunTest(unittest.TestCase):
    def test_the_video_gets_the_workflow_and_the_prompt_only(self):
        workflow = {"nodes": [{"id": 9, "type": "H3C_SaveSegment"}], "links": []}
        run = run_record.of(Node(prompt=prompt(), unique_id="9",
                                 extra_pnginfo={"workflow": workflow, "h3c_api": {"project_id": "p", "job_id": "j"}}))
        self.assertEqual(run.metadata, {"workflow": workflow, "prompt": prompt()})
        self.assertEqual(names(run.generation), ["h3\\detail.safetensors", "style.safetensors"])

    def test_a_run_queued_without_a_workflow_still_records_its_prompt(self):
        run = run_record.of(Node(prompt=prompt(), unique_id="9", extra_pnginfo={"h3c_api": {"project_id": "p"}}))
        self.assertEqual(run.metadata, {"prompt": prompt()})

    def test_a_continuing_segment_follows_the_continuation_model(self):
        segment = types.SimpleNamespace(carried_video=torch.zeros(1))
        run = run_record.of(Node(prompt=prompt(), unique_id="9"), segment)
        self.assertIn("continuation.safetensors", names(run.generation))

    def test_a_node_called_outside_a_run_records_nothing(self):
        self.assertEqual(run_record.of(object()), run_record.Run(None, None))
        self.assertEqual(run_record.of(Node()), run_record.Run(None, None))

    def test_disable_metadata_keeps_the_workflow_out_of_the_video(self):
        from comfy.cli_args import args
        with mock.patch.object(args, "disable_metadata", True):
            run = run_record.of(Node(prompt=prompt(), unique_id="9", extra_pnginfo={"workflow": {"nodes": []}}))
        self.assertIsNone(run.metadata)
        # The Takes list still says what the run loaded: that stays in the sequence folder.
        self.assertEqual(names(run.generation), ["h3\\detail.safetensors", "style.safetensors"])


def tags(path):
    with av.open(path) as container:
        return dict(container.metadata)


class Saving(nodes.H3C_SaveSegment):
    """H3 Save Segment as ComfyUI runs it from a Timeline workflow."""
    WORKFLOW = {"nodes": [{"id": 9, "type": "H3C_SaveSegment"}, {"id": 6, "type": "H3C_Timeline"}], "links": [],
                "extra": {"note": "naïve café ☕"}}
    hidden = types.SimpleNamespace(prompt=prompt(), unique_id="9", extra_pnginfo={"workflow": WORKFLOW})


class SavedVideoTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-run-record-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_a_written_video_carries_its_tags_as_comfyui_reads_them(self):
        path = os.path.join(self.folder, "a.mp4")
        workflow = {"nodes": [{"id": 1, "type": "H3C_Timeline", "widgets_values": ["x" * 200_000]}]}
        media.write_segment_video(path, torch.rand(22, 32, 48, 3), 24, 16,
                                  metadata={"workflow": workflow, "prompt": prompt(), "note": "plain text"})
        found = tags(path)
        self.assertEqual(json.loads(found["workflow"]), workflow)
        self.assertEqual(json.loads(found["prompt"]), prompt())
        self.assertEqual(found["note"], "plain text")
        with av.open(path) as container:
            self.assertEqual(container.streams.video[0].frames, 22)

    def test_a_video_written_without_tags_has_no_workflow(self):
        path = os.path.join(self.folder, "a.mp4")
        media.write_segment_video(path, torch.rand(22, 32, 48, 3), 24, 16)
        self.assertNotIn("workflow", tags(path))
        self.assertNotIn("prompt", tags(path))

    def save(self, node, box_id="a"):
        sequence = nodes.SequenceRef("seq", self.folder, 1, None, None, None)
        segment = nodes.SegmentPlan(sequence=sequence, context_frames=0, carried_ticks=0, frames=22, latent_size=(2, 3),
                                    carried_video=None, carried_audio=None, box_order=[box_id],
                                    timeline={"box": box_id, "seed": 7})
        video = torch.zeros(1, 24, timing.tokens_for_frames(22), 2, 3)
        audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(22))
        with mock.patch.object(latents, "split_h3_latent", return_value=(video, audio)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            node.execute(segment, {}, 24.0, False, 16, images=torch.rand(22, 32, 48, 3))
        return store.load_manifest(self.folder)["segments"][0]

    def test_a_saved_clip_s_video_loads_its_workflow_and_its_entry_says_what_made_it(self):
        entry = self.save(Saving)
        found = tags(os.path.join(self.folder, entry["video"]["file"]))
        self.assertEqual(json.loads(found["workflow"]), Saving.WORKFLOW)
        self.assertEqual(json.loads(found["prompt"]), prompt())
        self.assertEqual(entry["generation"], {"models": ["h3_video.safetensors"], "loras": [
            {"name": "h3\\detail.safetensors", "strength": 0.8}, {"name": "style.safetensors", "strength": 1.0}],
            "weight_dtypes": ["default"]})
        # The take's own record, which the Takes list reads once the take is archived, says the same.
        with safe_open(os.path.join(self.folder, entry["stem"] + ".safetensors"), framework="pt") as handle:
            self.assertEqual(json.loads(handle.metadata()["h3c"])["generation"], entry["generation"])

    def test_a_save_outside_a_run_writes_the_video_as_before(self):
        entry = self.save(nodes.H3C_SaveSegment)
        self.assertNotIn("generation", entry)
        self.assertNotIn("workflow", tags(os.path.join(self.folder, entry["video"]["file"])))


class ListedGenerationTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-run-record-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.seq = "seq_generation"
        self.folder = os.path.join(self.root, self.seq)
        os.makedirs(self.folder)
        self.line = document([box("a", 107, seed=42)])
        self.parsed = rules.parse(json.dumps(self.line))
        patcher = mock.patch.object(nodes, "sequences_root", return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def entry(self, created, **extra):
        settings = rules.box_settings(
            rules.is_fresh(self.parsed, 0), rules.box_slots(self.parsed, 0, KNOWN["context_frames"]).mode,
            KNOWN["width"], KNOWN["height"], KNOWN["context_frames"], KNOWN["carry_audio"], KNOWN["ref_image_size"],
            audio_context_frames=KNOWN["audio_context_frames"])
        found = {"index": 1, "stem": store.stem(1), "frames": 107, "context_frames": 0, "carried_audio": False,
                 "latent_width": 64, "latent_height": 64, "audio_sample_rate": 24000, "created": created,
                 "video": {"file": "seg_0001.mp4", "width": 1280, "height": 720, "frames": 107, "fps": 24.0},
                 "timeline": {"box": "a", "seed": 42, "settings": settings,
                              "layout": rules.layout_key(self.parsed, 0, KNOWN["context_frames"])}, **extra}
        store.save_segment(self.folder, found, torch.zeros(1, 24, timing.tokens_for_frames(107), 4, 4),
                           torch.zeros(1, 32, 2, timing.ticks_for_frames(107)), None)
        with open(os.path.join(self.folder, "seg_0001.mp4"), "wb") as handle:
            handle.write(b"video")
        manifest = store.load_manifest(self.folder) if os.path.exists(os.path.join(self.folder, store.MANIFEST)) \
            else store.empty_manifest(self.seq)
        manifest["segments"].append(found)
        store.write_manifest(self.folder, manifest)
        return found

    def body(self, **extra):
        return {"name": self.seq, "timeline": json.dumps(self.line), "settings": KNOWN, **extra}

    def test_the_list_says_how_the_take_in_use_and_each_saved_take_were_made(self):
        # The earlier take was saved before runs were recorded: it has only its video's size and length.
        self.entry("2026-12-19T10:00:00")
        self.assertTrue(takes.clear(self.body(box="a"))["ok"])
        run = {"models": ["h3_video.safetensors"], "loras": [{"name": "detail.safetensors", "strength": 0.8}]}
        self.entry("2026-12-19T11:00:00", generation=run)

        found = takes.listing(self.body(box="a"))
        self.assertTrue(found["ok"], found)
        video = {"width": 1280, "height": 720, "frames": 107, "fps": 24.0}
        self.assertEqual(found["box"]["in_use"]["generation"], {**video, **run})
        self.assertEqual([take["generation"] for take in found["box"]["takes"]], [video])

    def test_a_take_without_a_video_or_a_recorded_run_has_no_generation(self):
        self.assertEqual(takes._generation({"video": None}), {})
        self.assertEqual(takes._generation({"video": {"file": "a.mp4"}, "generation": "unreadable"}), {})
        self.assertNotIn("generation", takes._in_use({"created": "c1", "timeline": {"seed": 7}}, {}))
        self.assertEqual(takes._generation({"generation": {"models": [], "loras": [], "other": 1}}),
                         {"generation": {"models": [], "loras": []}})

    def test_takes_generation_includes_optional_provenance_fields(self):
        run = {
            "models": ["h3_video.safetensors"],
            "loras": [{"name": "detail.safetensors", "strength": 0.8}],
            "vaes": ["h3_vae.safetensors"],
            "clips": ["t5.safetensors"],
            "weight_dtypes": ["fp8_e4m3fn"],
            "fingerprints": {"h3_video.safetensors": "0123456789abcdef"},
        }
        self.assertEqual(takes._generation({"generation": run}), {"generation": run})
        self.assertEqual(
            takes._generation({"generation": {"models": ["m.safetensors"], "loras": [], "vaes": [], "fingerprints": {}}}),
            {"generation": {"models": ["m.safetensors"], "loras": []}},
        )


if __name__ == "__main__":
    unittest.main()
