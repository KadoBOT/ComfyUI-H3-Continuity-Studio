"""Unit, equivalence, and cache-invalidation tests for backend core algorithm & caching optimizations."""

import copy
import dataclasses
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

if os.environ.get("COMFY_ROOT"):
    from tests.continuity_support import enable_comfy_cpu
    enable_comfy_cpu()

from PIL import Image

from h3_continuity import (
    image_descriptions,
    protection,
    reference_assets,
    refmods,
    scene_maps,
    still_continuity,
    stills,
    store,
    story_bible,
    takes,
    timeline as rules,
    timing,
)


def _write_png(path, color=(120, 40, 200), size=(16, 16)):
    img = Image.new("RGB", size, color)
    img.save(path, format="PNG")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _sample_bible_and_prep(pic1, pic2):
    bible = {
        "entities": [
            {
                "id": "e1",
                "kind": "character",
                "name": "Elena",
                "pictures": ["image1"],
                "description": "a woman in a navy coat",
                "looks": [{"from": "b2", "description": "a woman in a red dress", "pictures": ["image2"]}],
            },
            {
                "id": "e2",
                "kind": "place",
                "name": "Hallway",
                "pictures": [],
                "description": "a warm wood-paneled hallway",
                "looks": [],
            },
            {
                "id": "e3",
                "kind": "prop",
                "name": "Lantern",
                "pictures": [],
                "description": "a brass lantern",
                "looks": [],
            },
        ],
        "next": 4,
    }
    h1, h2, h3, h4, h5, h6 = ("1" * 64, "2" * 64, "3" * 64, "4" * 64, "5" * 64, "6" * 64)
    prep = {
        "version": 1,
        "generate": {"cast": True, "locations": True, "props": True},
        "assets": [
            {
                "key": "entity:e1",
                "category": "cast",
                "role": "identity",
                "slot": "image17",
                "approved": {"candidate_id": "c1", "revision": 1},
                "candidates": [{"id": "c1", "sha256": h1, "input_fingerprint": h1, "file": pic1}],
            },
            {
                "key": "entity:e1:look:b2",
                "category": "cast",
                "role": "appearance",
                "slot": "image18",
                "approved": {"candidate_id": "c2", "revision": 1},
                "candidates": [{"id": "c2", "sha256": h2, "input_fingerprint": h2, "file": pic2}],
            },
            {
                "key": "entity:e2",
                "category": "locations",
                "role": "location",
                "slot": "image19",
                "approved": {"candidate_id": "c3", "revision": 1},
                "candidates": [{"id": "c3", "sha256": h3, "input_fingerprint": h3, "file": pic1}],
            },
            {
                "key": "entity:e3",
                "category": "props",
                "role": "prop",
                "slot": "image20",
                "approved": {"candidate_id": "c4", "revision": 1},
                "candidates": [{"id": "c4", "sha256": h4, "input_fingerprint": h4, "file": pic2}],
            },
            {
                "key": "scene:b1",
                "category": "locations",
                "role": "scene_layout",
                "slot": "image21",
                "approved": {"candidate_id": "c5", "revision": 1},
                "candidates": [{"id": "c5", "sha256": h5, "input_fingerprint": h5, "file": pic1}],
            },
            {
                "key": "entity:e999",
                "category": "cast",
                "role": "identity",
                "slot": "image22",
                "approved": {"candidate_id": "c6", "revision": 1},
                "candidates": [{"id": "c6", "sha256": h6, "input_fingerprint": h6, "file": pic1}],
            },
        ],
    }
    raw = {
        "version": 1,
        "prompt": "",
        "bible": bible,
        "reference_preparation": prep,
        "disabled_refs": ["image20"],
        "pictures": [
            {"slot": "image17", "file": pic1},
            {"slot": "image18", "file": pic2},
            {"slot": "image19", "file": pic1},
            {"slot": "image20", "file": pic2},
            {"slot": "image21", "file": pic1},
        ],
        "boxes": [
            {
                "id": "b1",
                "frames": 56,
                "prompt": "subject_definitions:\n<Subject 1> is a woman in a navy coat, as shown in @image1.\n\ndetailed_description:\n[Shot 1] <Subject 1> walks.",
                "seed": 11,
                "cut": True,
                "cast": {"<Subject 1>": "e1"},
                "schedule": {"entities": ["e1", "e3"], "place": "e2"},
            },
            {
                "id": "b2",
                "frames": 51,
                "prompt": "subject_definitions:\n<Subject 1> is a woman in a red dress, as shown in @image2.\n\ndetailed_description:\n[Shot 1] <Subject 1> turns.",
                "seed": 22,
                "cut": False,
                "cast": {"<Subject 1>": "e1"},
                "schedule": {"entities": ["e1", "e3"], "place": "e2"},
            },
            {
                "id": "b3",
                "frames": 56,
                "prompt": "subject_definitions:\n<Subject 1> is a woman in a red dress, as shown in @image2.\n\ndetailed_description:\n[Shot 1] <Subject 1> pauses.",
                "seed": 33,
                "cut": True,
                "new_scene": True,
                "cast": {"<Subject 1>": "e1"},
                "schedule": {"entities": ["e1"], "place": None},
            },
        ],
    }
    return raw


class NativePromptAndCatalogTests(unittest.TestCase):
    def test_native_prompt_matches_catalog_exactly_without_disk_io(self):
        with tempfile.TemporaryDirectory() as tmp:
            previews = os.path.join(tmp, "h3_previews")
            os.makedirs(previews, exist_ok=True)
            p1 = os.path.join(previews, "a.png")
            p2 = os.path.join(previews, "b.png")
            _write_png(p1, (10, 20, 30))
            _write_png(p2, (200, 100, 50))
            pic1 = {"filename": "a.png", "subfolder": "h3_previews", "type": "output"}
            pic2 = {"filename": "b.png", "subfolder": "h3_previews", "type": "output"}
            raw = _sample_bible_and_prep(pic1, pic2)
            parsed = rules.parse(json.dumps(raw))

            def expected_from_catalog(index):
                doc = {
                    "bible": parsed.bible,
                    "reference_preparation": parsed.reference_preparation,
                    "pictures": parsed.pictures,
                    "reference_replacements": parsed.reference_replacements,
                    "disabled_refs": parsed.disabled_refs,
                    "boxes": [
                        {"id": box.id, "new_scene": box.new_scene, **parsed.story[i]}
                        for i, box in enumerate(parsed.boxes)
                    ],
                }
                labels = []
                for row in reference_assets.catalog(doc):
                    if (
                        reference_assets._candidate(row)
                        and parsed.boxes[index].id in row["clips"]
                        and row.get("slot") not in parsed.disabled_refs
                    ):
                        role = "scene layout" if row["role"] == "scene_layout" else row["role"]
                        labels.append(f"@{row['slot']} is the approved {role} reference for {row['name']}.")
                return "\n".join(labels)

            with mock.patch("folder_paths.get_directory_by_type", return_value=tmp):
                expected = [expected_from_catalog(i) for i in range(len(parsed.boxes))]

            with mock.patch.object(stills, "pin_image", side_effect=AssertionError("must not touch disk")), \
                 mock.patch.object(reference_assets, "catalog", side_effect=AssertionError("must not call catalog")):
                actual = [reference_assets.native_prompt(parsed, i) for i in range(len(parsed.boxes))]
                self.assertEqual(actual, expected)
                # Ensure assemble_prompt & layout_key also stay 100% disk-free
                for i in range(len(parsed.boxes)):
                    rules.layout_key(parsed, i, 39)
                # Disabled slot image20 must be excluded
                self.assertTrue(all("@image20" not in text for text in actual))
                # Approved slots image17, image19, image21 must appear in b1
                self.assertIn("@image17", actual[0])
                self.assertIn("@image19", actual[0])
                self.assertIn("@image21", actual[0])
                # Look b2 slot image18 appears in b2 & b3, not b1
                self.assertNotIn("@image18", actual[0])
                self.assertIn("@image18", actual[1])
                self.assertIn("@image18", actual[2])

    def test_require_ready_calls_catalog_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "a.png")
            _write_png(p1, (10, 20, 30))
            pic1 = {"filename": "a.png", "subfolder": "", "type": "input"}
            raw = _sample_bible_and_prep(pic1, pic1)
            raw["reference_preparation"]["assets"] = []
            raw["pictures"] = []
            raw["bible"]["entities"][0]["pictures"] = []
            raw["bible"]["entities"][0]["looks"] = []
            with mock.patch("folder_paths.get_directory_by_type", return_value=tmp):
                orig = reference_assets.catalog
                with mock.patch.object(reference_assets, "catalog", wraps=orig) as spy:
                    with self.assertRaises(ValueError):
                        reference_assets.require_ready(raw, "b1")
                    self.assertEqual(spy.call_count, 1)


class PinImageCacheTests(unittest.TestCase):
    def setUp(self):
        with stills._pin_cache_lock:
            stills._pin_cache.clear()

    def test_pin_image_caches_and_invalidates_on_overwrite_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ref.png")
            digest1 = _write_png(path, (10, 20, 30))
            descriptor = {"filename": "ref.png", "subfolder": "", "type": "input"}
            with mock.patch("folder_paths.get_directory_by_type", return_value=tmp):
                first = stills.pin_image(descriptor)
                self.assertEqual(first["sha256"], digest1)

                with mock.patch.object(Image, "open", side_effect=AssertionError("should hit cache")):
                    second = stills.pin_image(descriptor)
                    self.assertEqual(second["sha256"], digest1)

                # Overwrite with different PNG and ensure mtime advances
                st_before = os.stat(path)
                digest2 = _write_png(path, (240, 10, 10), size=(20, 20))
                os.utime(path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000))
                self.assertNotEqual(digest1, digest2)
                third = stills.pin_image(descriptor)
                self.assertEqual(third["sha256"], digest2)

                # Corrupt file must not return stale digest
                st_mid = os.stat(path)
                Path(path).write_bytes(b"not-a-valid-png-file-at-all")
                os.utime(path, ns=(st_mid.st_atime_ns, st_mid.st_mtime_ns + 2_000_000))
                with self.assertRaises(Exception):
                    stills.pin_image(descriptor)

                # Deleted file must raise ValueError
                os.unlink(path)
                with self.assertRaises(ValueError):
                    stills.pin_image(descriptor)


class TimelineCacheTests(unittest.TestCase):
    def test_asdict_excludes_cache_and_with_box_isolates_cache(self):
        raw = {
            "version": 1,
            "prompt": "Shared style.",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Box one @image1.", "seed": 100, "cut": True},
                {"id": "b2", "frames": 51, "prompt": "Box two @image1.", "seed": 200, "cut": False},
            ],
        }
        parsed = rules.parse(json.dumps(raw))
        key0_before = rules.layout_key(parsed, 0, 39)
        key1_before = rules.layout_key(parsed, 1, 39)

        # dataclasses.asdict must never include _cache or _ready
        dumped = dataclasses.asdict(parsed)
        self.assertNotIn("_cache", dumped)
        for box_dict in dumped["boxes"]:
            self.assertNotIn("_ready", box_dict)

        # with_box must isolate cache and match deepcopy + seed change
        variant = rules.with_box(parsed, 1, dataclasses.replace(parsed.boxes[1], seed=999))
        deep = copy.deepcopy(parsed)
        deep.boxes[1].seed = 999
        self.assertEqual(rules.layout_key(variant, 1, 39), rules.layout_key(deep, 1, 39))
        self.assertNotEqual(rules.layout_key(variant, 1, 39), key1_before)
        # Original parsed must be unchanged
        self.assertEqual(rules.layout_key(parsed, 0, 39), key0_before)
        self.assertEqual(rules.layout_key(parsed, 1, 39), key1_before)

    def test_in_place_box_mutation_invalidates_cache(self):
        raw = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Box one.", "seed": 1, "cut": True},
                {"id": "b2", "frames": 51, "prompt": "Box two.", "seed": 2, "cut": False},
            ],
        }
        parsed = rules.parse(json.dumps(raw))
        key_cont = rules.layout_key(parsed, 1, 39)
        self.assertFalse(rules.is_fresh(parsed, 1))
        # Mutate Box in place (as some existing tests do)
        parsed.boxes[1].cut = True
        self.assertTrue(rules.is_fresh(parsed, 1))
        key_cut = rules.layout_key(parsed, 1, 39)
        self.assertNotEqual(key_cont, key_cut)

    def test_scene_maps_video_parts_calls_assemble_prompt_once_per_probe(self):
        raw = {
            "version": 1,
            "requires": [scene_maps.FEATURE],
            "prompt": "",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "[Shot 1] Wide room.",
                    "seed": 1,
                    "cut": True,
                    "scene_map": {
                        "on": True,
                        "picture": {"filename": "map.png", "subfolder": "", "type": "input"},
                        "width": 512,
                        "height": 512,
                        "markers": [{"id": "m1", "label": "Hero"}],
                        "opening": {"camera": {"x": 0.5, "y": 0.8, "tx": 0.5, "ty": 0.2}, "markers": {"m1": [0.5, 0.3]}},
                        "end": {"camera": None, "markers": {}},
                    },
                }
            ],
        }
        parsed = rules.parse(json.dumps(raw))
        orig_assemble = rules.assemble_prompt
        with mock.patch.object(rules, "assemble_prompt", wraps=orig_assemble) as spy:
            parts = scene_maps.video_parts(parsed, 0)
            self.assertIsNotNone(parts)
            self.assertTrue(parts["blocking"])
            # Probe assemble_prompt runs once (inside _gate -> box_slots), second call hits probe._cache
            # Note: wraps counts every call, so check probe._cache hit via native_prompt/without_disabled_refs
            self.assertEqual(spy.call_count, 2)
            # Calling video_parts again hits parsed._cache immediately (0 additional assemble_prompt calls)
            parts2 = scene_maps.video_parts(parsed, 0)
            self.assertEqual(parts, parts2)
            self.assertEqual(spy.call_count, 2)


class StillsSourcesAndVisionCacheTests(unittest.TestCase):
    def test_stills_sources_reuses_single_manifest_and_saved_takes(self):
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "seq1")
            os.makedirs(seq_dir, exist_ok=True)
            manifest = {
                "version": 1,
                "name": "seq1",
                "segments": [],
                "takes": [],
            }
            store.write_manifest(seq_dir, manifest)
            raw = {
                "version": 1,
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 56, "prompt": "[Shot 1] One.", "seed": 1, "cut": True},
                    {"id": "b2", "frames": 51, "prompt": "[Shot 1] Two.", "seed": 2, "cut": False},
                ],
            }
            body = {
                "name": "seq1",
                "timeline": json.dumps(raw),
                "box": "b2",
                "target": {"kind": "first"},
                "source": {"box": "b1", "created": "2026-01-01T00:00:00", "layout": "x", "take": "y", "moment": 0},
            }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=tmp), \
                 mock.patch.object(image_descriptions, "has_continuity_vision", return_value=False), \
                 mock.patch.object(store, "load_manifest", wraps=store.load_manifest) as m_spy, \
                 mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as t_spy:
                res = stills.sources(body)
                self.assertTrue(res["ok"])
                self.assertEqual(m_spy.call_count, 1)
                self.assertEqual(t_spy.call_count, 1)

    def test_stills_sources_avoids_per_take_realpath_and_blocks_escapes(self):
        import torch

        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "seq1")
            outside_dir = os.path.join(tmp, "outside")
            os.makedirs(os.path.join(seq_dir, "takes"), exist_ok=True)
            os.makedirs(outside_dir, exist_ok=True)
            store.write_manifest(seq_dir, {"version": 1, "name": "seq1", "segments": [], "takes": []})

            # Populate 25 archived takes
            for i in range(25):
                tdir = os.path.join(seq_dir, "takes", f"seg_0001_20260101-0000{i:02d}")
                os.makedirs(tdir, exist_ok=True)
                entry = {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 56,
                    "context_frames": 0,
                    "created": f"2026-01-01T00:00:{i:02d}",
                    "timeline": {"box": "b1", "layout": "abc", "seed": i},
                }
                store.save_segment(tdir, entry, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), None)

            raw = {
                "version": 1,
                "prompt": "",
                "boxes": [{"id": "b1", "frames": 56, "prompt": "[Shot 1] One.", "seed": 1, "cut": True}],
            }
            body = {"name": "seq1", "timeline": json.dumps(raw), "box": "b1", "target": {"kind": "first"}}

            orig_realpath = os.path.realpath
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=tmp), \
                 mock.patch.object(image_descriptions, "has_continuity_vision", return_value=False), \
                 mock.patch("os.path.realpath", wraps=orig_realpath) as rp_spy:
                res = stills.sources(body)
                self.assertTrue(res["ok"])
                self.assertEqual(len(res["choices"]), 25)
                # O(1) realpath calls (not O(N) per take!)
                self.assertLessEqual(rp_spy.call_count, 8)

            # Path traversal in take folder or stem/video filename must be rejected
            with self.assertRaises(ValueError):
                list(stills._entries(seq_dir, manifest={"segments": []}, saved=[{"folder": "../outside", "entry": {"stem": "x"}}]))
            with self.assertRaises(ValueError):
                list(stills._entries(seq_dir, manifest={"segments": []}, saved=[{"folder": "takes/../../outside", "entry": {"stem": "x"}}]))
            with self.assertRaises(ValueError):
                stills._stamp_verified(os.path.realpath(seq_dir), {"stem": "../outside"})
            with self.assertRaises(ValueError):
                stills._stamp_verified(os.path.realpath(seq_dir), {"video": {"file": "..\\outside.mp4"}}, pixels=True)

            # Symlink / reparse escape inside takes/ must fall back to realpath and raise ValueError
            outside_file = os.path.join(outside_dir, "seg_0001.safetensors")
            Path(outside_file).write_bytes(b"outside")
            real_seq = os.path.realpath(seq_dir)
            tdir0 = os.path.join(real_seq, "takes", "seg_0001_20260101-000000")
            # Simulate reparse/link detection redirecting to outside_dir via realpath
            with mock.patch.object(stills, "_is_reparse_or_link", return_value=True), \
                 mock.patch("os.path.realpath", side_effect=lambda p: outside_file if p.endswith("seg_0001.safetensors") else orig_realpath(p)):
                with self.assertRaises(ValueError):
                    stills._stamp_verified(tdir0, {"stem": "seg_0001"})

            # Also test real OS symlink if host permits creating symlinks
            link_dir = os.path.join(seq_dir, "takes", "escaped_link")
            try:
                os.symlink(outside_dir, link_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                link_dir = None
            if link_dir is not None:
                try:
                    with self.assertRaises(ValueError):
                        list(stills._entries(
                            seq_dir,
                            manifest={"segments": []},
                            saved=[{"folder": "takes/escaped_link", "entry": {"stem": "seg_0001"}}],
                        ))
                finally:
                    os.unlink(link_dir)

    def test_local_vision_models_caches_by_dir_mtime_and_respects_mocks(self):
        import folder_paths

        with tempfile.TemporaryDirectory() as tmp:
            call_count = 0

            def fake_list(kind):
                nonlocal call_count
                call_count += 1
                return sorted(os.listdir(tmp))

            fake_list.__module__ = "folder_paths"
            with mock.patch.object(folder_paths, "get_filename_list", fake_list), \
                 mock.patch.object(folder_paths, "get_folder_paths", return_value=[tmp]):
                with image_descriptions._LOCAL_VL_CACHE_LOCK:
                    image_descriptions._LOCAL_VL_CACHE = (None, None)
                self.assertEqual(image_descriptions.local_vision_models(), [])
                self.assertEqual(call_count, 1)
                # Second call hits cache
                self.assertEqual(image_descriptions.local_vision_models(), [])
                self.assertEqual(call_count, 1)

                # Adding a file changes directory mtime -> cache invalidates
                st_before = os.stat(tmp)
                new_file = os.path.join(tmp, "qwen3.5_9b_w4a8_gptq.safetensors")
                Path(new_file).write_bytes(b"stub")
                os.utime(tmp, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000))
                self.assertEqual(image_descriptions.local_vision_models(), ["qwen3.5_9b_w4a8_gptq.safetensors"])
                self.assertEqual(call_count, 2)

            # Standard mock.patch (non-folder_paths module) must bypass cache cleanly
            with mock.patch("folder_paths.get_filename_list", return_value=["qwen3.5_a.safetensors"]):
                self.assertEqual(image_descriptions.local_vision_models(), ["qwen3.5_a.safetensors"])
            with mock.patch("folder_paths.get_filename_list", return_value=[]):
                self.assertEqual(image_descriptions.local_vision_models(), [])


class StoryBibleStatusTests(unittest.TestCase):
    def test_status_matches_look_transitions_and_wording(self):
        doc = {
            "version": 1,
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Elena",
                        "pictures": ["image1"],
                        "description": "a woman in blue",
                        "looks": [
                            {"from": "b2", "description": "a woman in red", "pictures": ["image2"]},
                            {"from": "b4", "description": "a woman in green", "pictures": []},
                        ],
                    }
                ],
                "next": 2,
            },
            "boxes": [
                {"id": "b1", "prompt": "subject_definitions:\n" + story_bible.line("<Subject 1>", "a woman in blue", ["image1"]), "cast": {"<Subject 1>": "e1"}},
                {"id": "b2", "prompt": "subject_definitions:\n" + story_bible.line("<Subject 1>", "a woman in red", ["image2"]), "cast": {"<Subject 1>": "e1"}},
                {"id": "b3", "prompt": "subject_definitions:\n<Subject 1> is a woman in yellow.\n<Subject 2> is a bystander.", "cast": {"<Subject 1>": "e1"}},
                {"id": "b4", "prompt": "subject_definitions:\n" + story_bible.line("<Subject 1>", "a woman in green", ["image2"]), "cast": {"<Subject 1>": "e1"}},
            ],
        }
        with mock.patch.object(story_bible, "look_at", wraps=story_bible.look_at) as spy:
            result = story_bible.status(doc)
        self.assertEqual(spy.call_count, 4)
        self.assertEqual(result["in_force"], {"e1": [0, 1, 1, 2]})
        states = {(item["box"], item["label"], item["look"]): item["state"] for item in result["subjects"]}
        self.assertEqual(states[("b1", "<Subject 1>", 0)], "linked")
        self.assertEqual(states[("b2", "<Subject 1>", 1)], "linked")
        self.assertEqual(states[("b3", "<Subject 1>", 1)], "linked")
        self.assertEqual(states[("b3", "<Subject 2>", None)], "unlinked")
        self.assertEqual(states[("b4", "<Subject 1>", 2)], "linked")


class RefmodsCacheTests(unittest.TestCase):
    def setUp(self):
        with refmods._META_CACHE_LOCK:
            refmods._META_CACHE.clear()

    def test_resolve_caches_metadata_and_invalidates_on_disk_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = os.path.join(tmp, "hero")
            Path(prefix + ".safetensors").write_bytes(b"weights-v1")
            json_path = prefix + ".json"
            Path(json_path).write_text(json.dumps({"kind": "image", "name": "Hero v1", "description": "first"}), encoding="utf-8")

            calls = 0

            class FakePack:
                def _find_mod_path(self, name):
                    return prefix

                def read_refmod_meta(self, path):
                    nonlocal calls
                    calls += 1
                    return json.loads(Path(path + ".json").read_text(encoding="utf-8"))

                def _file_stamp(self, path):
                    st = os.stat(path + ".safetensors")
                    return [st.st_mtime_ns, st.st_size]

            pack = FakePack()
            raw = {
                "version": 1,
                "prompt": "",
                "refmods": [{"slot": "image1", "name": "hero", "kind": "image", "strength": 1.0}],
                "boxes": [{"id": "b1", "frames": 56, "prompt": "@image1 stands.", "seed": 1, "cut": True}],
            }
            with mock.patch.object(refmods, "backend", return_value=(pack, None)):
                parsed1 = rules.parse(json.dumps(raw))
                refmods.resolve(parsed1)
                self.assertEqual(parsed1.refmods[0]["title"], "Hero v1")
                self.assertEqual(calls, 1)

                # Second resolve hits cache
                parsed2 = rules.parse(json.dumps(raw))
                refmods.resolve(parsed2)
                self.assertEqual(parsed2.refmods[0]["title"], "Hero v1")
                self.assertEqual(calls, 1)

                # Update metadata JSON on disk -> cache must invalidate and Timeline cache must clear
                st_before = os.stat(json_path)
                Path(json_path).write_text(json.dumps({"kind": "image", "name": "Hero v2", "description": "updated"}), encoding="utf-8")
                os.utime(json_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000))

                # Prime parsed2 cache before resolving again
                rules.assemble_prompt(parsed2, 0)
                refmods.resolve(parsed2)
                self.assertEqual(parsed2.refmods[0]["title"], "Hero v2")
                self.assertEqual(calls, 2)
                self.assertEqual(parsed2._cache, {})


def _ref_compute_per_token_rgb_mid(x_sub, spatial_mask):
    """Reference per-token loop implementation of _compute_per_token_rgb_mid."""
    import torch

    a = protection._H3_LATENT_RGB_FACTORS.to(device=x_sub.device, dtype=torch.float32)
    bias = protection._H3_LATENT_RGB_BIAS.to(device=x_sub.device, dtype=torch.float32)
    t_len = int(x_sub.shape[2])
    tok_flat = x_sub.float().permute(2, 0, 3, 4, 1).reshape(t_len, -1, 24)
    rgb = tok_flat @ a + bias
    m_tok = protection._spatial_bool_mask(spatial_mask, x_sub).permute(2, 0, 3, 4, 1).reshape(t_len, -1)
    m_all = m_tok.reshape(-1)
    if not bool(m_all.any()):
        return torch.zeros((t_len, 3), device=x_sub.device, dtype=torch.float32), 0.0
    rgb_std = float(rgb.reshape(-1, 3)[m_all].std(dim=0, unbiased=False).mean().item())
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    q = torch.tensor([0.20, 0.80], device=y.device, dtype=torch.float32)
    rgb_mid = torch.zeros((t_len, 3), device=x_sub.device, dtype=torch.float32)
    for k in range(t_len):
        mk = m_tok[k]
        if not bool(mk.any()):
            continue
        yk = y[k, mk]
        rk = rgb[k, mk]
        qsk = torch.quantile(yk, q)
        mid_k = (yk >= qsk[0] - 1e-6) & (yk <= qsk[1] + 1e-6)
        rgb_mid[k] = rk[mid_k].mean(dim=0) if bool(mid_k.any()) else rk.mean(dim=0)
    return rgb_mid, rgb_std


def _ref_apply_rgb_photometric_anchor(
    x_sub, root_mid, root_y_p15, alpha, *, ramp_sub=None, shadow_alpha=protection.PHOTO_SHADOW_ALPHA, spatial_mask=None
):
    """Reference per-token loop implementation of _apply_rgb_photometric_anchor."""
    import torch

    t_len = int(x_sub.shape[2])
    m_sp = protection._spatial_bool_mask(spatial_mask, x_sub)
    if not bool(m_sp.any()):
        return x_sub
    m_f = m_sp.to(dtype=torch.float32)
    curr_mid, rgb_std = _ref_compute_per_token_rgb_mid(x_sub, m_sp)
    if rgb_std < protection.PHOTO_MIN_RGB_STD:
        return x_sub
    tok_has_active = m_sp.permute(2, 0, 1, 3, 4).reshape(t_len, -1).any(dim=-1)
    target_mid = root_mid.to(device=x_sub.device, dtype=torch.float32)
    d_rgb = target_mid - curr_mid
    norm_d = d_rgb.norm(dim=-1)
    gate = ((protection.PHOTO_GATE_ZERO - norm_d) / max(1e-5, protection.PHOTO_GATE_ZERO - protection.PHOTO_GATE_FULL)).clamp(0.0, 1.0)
    gate = torch.where(tok_has_active, gate, torch.zeros_like(gate))
    if bool((gate <= 0.0).all()):
        return x_sub
    eff_alpha = float(alpha) * gate
    pinv = protection._H3_RGB_RIDGE_PINV.to(device=x_sub.device, dtype=torch.float32)
    out = x_sub.float()
    active_shift = tok_has_active & (norm_d >= 1e-4) & (eff_alpha > 1e-5)
    if bool(active_shift.any()):
        d_clamped = torch.where(
            active_shift.unsqueeze(-1),
            d_rgb.clamp(-protection.PHOTO_MAX_RGB_STEP, protection.PHOTO_MAX_RGB_STEP) * eff_alpha.unsqueeze(-1),
            torch.zeros_like(d_rgb),
        )
        dz = (d_clamped @ pinv).transpose(0, 1).view(1, 24, t_len, 1, 1)
        step_dz = (dz * ramp_sub if ramp_sub is not None else dz) * m_f
        out = out + step_dz
    if root_y_p15 is not None and shadow_alpha > 1e-4 and bool((gate > protection.PHOTO_SHADOW_MIN_GATE).any()):
        a = protection._H3_LATENT_RGB_FACTORS.to(device=out.device, dtype=torch.float32)
        bias = protection._H3_LATENT_RGB_BIAS.to(device=out.device, dtype=torch.float32)
        rgb_map = torch.einsum("bcthw,cd->bdthw", out, a) + bias.view(1, 3, 1, 1, 1)
        y_map = 0.299 * rgb_map[:, 0:1] + 0.587 * rgb_map[:, 1:2] + 0.114 * rgb_map[:, 2:3]
        y_tok = y_map.permute(2, 0, 1, 3, 4).reshape(t_len, -1)
        m_tok = m_sp.permute(2, 0, 1, 3, 4).reshape(t_len, -1)
        post_y_p15 = torch.zeros(t_len, device=out.device, dtype=torch.float32)
        for k in range(t_len):
            mk = m_tok[k]
            if bool(mk.any()):
                post_y_p15[k] = torch.quantile(y_tok[k, mk], 0.15)
        r_y15 = root_y_p15.to(device=out.device, dtype=torch.float32).flatten()
        r_y15 = r_y15.expand(t_len) if r_y15.numel() == 1 else r_y15[:t_len]
        crush = (r_y15 - post_y_p15 - protection.PHOTO_SHADOW_MARGIN).clamp_min(0.0)
        active_shadow = tok_has_active & (gate > protection.PHOTO_SHADOW_MIN_GATE) & (crush > 0.0)
        if bool(active_shadow.any()):
            dy = torch.where(
                active_shadow,
                (crush * float(shadow_alpha) * gate).clamp(max=protection.PHOTO_SHADOW_MAX_DY),
                torch.zeros_like(crush),
            )
            denom = (protection.PHOTO_SHADOW_Y_MID - post_y_p15).clamp_min(0.50).view(1, 1, t_len, 1, 1)
            w_dark = ((protection.PHOTO_SHADOW_Y_MID - y_map) / denom).clamp(0.0, 1.0)
            dz_gray = (dy.unsqueeze(-1).expand(-1, 3) @ pinv).transpose(0, 1).view(1, 24, t_len, 1, 1)
            delta_dark = dz_gray * w_dark
            step_dark = (delta_dark * ramp_sub if ramp_sub is not None else delta_dark) * m_f
            out = out + step_dark
    return out.to(dtype=x_sub.dtype)


def _ref_apply_rgb_photometric_anchor_global(
    x_sub, root_mid, root_y_p15, alpha, *, ramp_sub=None, shadow_alpha=protection.PHOTO_SHADOW_ALPHA, spatial_mask=None
):
    """Reference pre-rewrite global implementation of _apply_rgb_photometric_anchor."""
    import torch

    a = protection._H3_LATENT_RGB_FACTORS.to(device=x_sub.device, dtype=torch.float32)
    bias = protection._H3_LATENT_RGB_BIAS.to(device=x_sub.device, dtype=torch.float32)
    pinv = protection._H3_RGB_RIDGE_PINV.to(device=x_sub.device, dtype=torch.float32)
    m_sp = protection._spatial_bool_mask(spatial_mask, x_sub) if spatial_mask is not None else None
    if m_sp is not None and not bool(m_sp.any()):
        return x_sub
    m_f = m_sp.to(dtype=torch.float32) if m_sp is not None else None

    flat = x_sub.float().permute(0, 2, 3, 4, 1).reshape(-1, 24)
    if m_sp is not None:
        flat = flat[m_sp.expand(x_sub.shape[0], 1, x_sub.shape[2], x_sub.shape[3], x_sub.shape[4]).reshape(-1)]
    rgb = flat @ a + bias
    rgb_std = float(rgb.std().item()) if rgb.numel() > 3 else 0.0
    if rgb_std < protection.PHOTO_MIN_RGB_STD:
        return x_sub
    y = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
    q20, q80 = torch.quantile(y, torch.tensor([0.20, 0.80], device=y.device, dtype=torch.float32))
    mid_mask = (y >= q20 - 1e-6) & (y <= q80 + 1e-6)
    curr_mid = rgb[mid_mask].mean(dim=0) if bool(mid_mask.any()) else rgb.mean(dim=0)

    target_mid = root_mid.to(device=x_sub.device, dtype=torch.float32).flatten()[:3]
    d_rgb = target_mid - curr_mid
    norm_d = float(d_rgb.norm().item())
    if norm_d >= protection.PHOTO_GATE_ZERO:
        return x_sub
    gate = max(0.0, min(1.0, (protection.PHOTO_GATE_ZERO - norm_d) / max(1e-5, protection.PHOTO_GATE_ZERO - protection.PHOTO_GATE_FULL)))
    eff_alpha = float(alpha) * gate
    out = x_sub.float()
    if norm_d >= 1e-4 and eff_alpha > 1e-5:
        d_clamped = d_rgb.clamp(-protection.PHOTO_MAX_RGB_STEP, protection.PHOTO_MAX_RGB_STEP) * eff_alpha
        dz = (d_clamped @ pinv).view(1, 24, 1, 1, 1)
        step_dz = dz * ramp_sub if ramp_sub is not None else dz
        if m_f is not None:
            step_dz = step_dz * m_f
        out = out + step_dz

    if root_y_p15 is not None and shadow_alpha > 1e-4 and gate > protection.PHOTO_SHADOW_MIN_GATE:
        rgb_map = torch.einsum("bcthw,cd->bdthw", out, a) + bias.view(1, 3, 1, 1, 1)
        y_map = 0.299 * rgb_map[:, 0:1] + 0.587 * rgb_map[:, 1:2] + 0.114 * rgb_map[:, 2:3]
        if m_sp is not None:
            y_active = y_map[m_sp.expand_as(y_map)]
        else:
            y_active = y_map.reshape(-1)
        post_y_p15 = float(torch.quantile(y_active, 0.15).item())
        r_y15 = float(root_y_p15.to(device=out.device, dtype=torch.float32).flatten()[0].item())
        crush = max(0.0, r_y15 - post_y_p15 - protection.PHOTO_SHADOW_MARGIN)
        if crush > 0.0:
            dy = min(protection.PHOTO_SHADOW_MAX_DY, crush * float(shadow_alpha) * gate)
            denom = max(0.50, protection.PHOTO_SHADOW_Y_MID - post_y_p15)
            w_dark = ((protection.PHOTO_SHADOW_Y_MID - y_map) / denom).clamp(0.0, 1.0)
            dz_gray = (torch.tensor([dy, dy, dy], device=out.device, dtype=torch.float32) @ pinv).view(1, 24, 1, 1, 1)
            delta_dark = dz_gray * w_dark
            step_dark = delta_dark * ramp_sub if ramp_sub is not None else delta_dark
            if m_f is not None:
                step_dark = step_dark * m_f
            out = out + step_dark

    return out.to(dtype=x_sub.dtype)


def _ref_compute_per_token_rgb_photometric_targets(x_sub, spatial_mask):
    """Reference per-token loop implementation of _compute_per_token_rgb_photometric_targets."""
    import torch

    a = protection._H3_LATENT_RGB_FACTORS.to(device=x_sub.device, dtype=torch.float32)
    bias = protection._H3_LATENT_RGB_BIAS.to(device=x_sub.device, dtype=torch.float32)
    t_len = int(x_sub.shape[2])
    tok_flat = x_sub.float().permute(2, 0, 3, 4, 1).reshape(t_len, -1, 24)
    rgb = tok_flat @ a + bias
    y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    m_tok = protection._spatial_bool_mask(spatial_mask, x_sub).permute(2, 0, 3, 4, 1).reshape(t_len, -1)
    q = torch.tensor([0.15, 0.20, 0.80], device=y.device, dtype=torch.float32)
    rgb_mid = torch.zeros((t_len, 3), device=x_sub.device, dtype=torch.float32)
    y_p15 = torch.zeros((t_len,), device=x_sub.device, dtype=torch.float32)
    for k in range(t_len):
        mk = m_tok[k]
        if not bool(mk.any()):
            continue
        yk = y[k, mk]
        rk = rgb[k, mk]
        qsk = torch.quantile(yk, q)
        y_p15[k] = qsk[0]
        mid_k = (yk >= qsk[1] - 1e-6) & (yk <= qsk[2] + 1e-6)
        rgb_mid[k] = rk[mid_k].mean(dim=0) if bool(mid_k.any()) else rk.mean(dim=0)
    return rgb_mid, y_p15


class ProtectionSpatialMaskPerfTests(unittest.TestCase):
    def _build_masks(self, t_len, h, w):
        import torch

        masks = {
            "full": torch.ones((1, 1, t_len, h, w), dtype=torch.float32),
            "partial": torch.zeros((1, 1, t_len, h, w), dtype=torch.float32),
            "single_pixel": torch.zeros((1, 1, t_len, h, w), dtype=torch.float32),
            "empty_tokens": torch.zeros((1, 1, t_len, h, w), dtype=torch.float32),
            "all_empty": torch.zeros((1, 1, t_len, h, w), dtype=torch.float32),
        }
        masks["partial"][:, :, :, :, w // 2 :] = 1.0
        masks["single_pixel"][:, :, :, 0, 0] = 1.0
        # Mix empty tokens (0, 3), single-pixel token (1), partial tokens (2..4), full tokens (5..)
        masks["empty_tokens"][:, :, 1, 2, 3] = 1.0
        masks["empty_tokens"][:, :, 2, :, w // 2 :] = 1.0
        masks["empty_tokens"][:, :, 4, : h // 2, : w // 2] = 1.0
        if t_len > 5:
            masks["empty_tokens"][:, :, 5:] = 1.0
        return masks

    def test_compute_per_token_rgb_mid_matches_reference_loop(self):
        import torch

        torch.manual_seed(17)
        t_len, h, w = 8, 6, 6
        masks = self._build_masks(t_len, h, w)
        for batch in (1, 2):
            for dtype in (torch.float32, torch.bfloat16):
                x_sub = (torch.randn(batch, 24, t_len, h, w) * 1.1 - 0.2).to(dtype)
                for name, mask in masks.items():
                    for as_bool in (False, True):
                        m = mask > 0.5 if as_bool else mask
                        with self.subTest(batch=batch, dtype=dtype, mask=name, as_bool=as_bool):
                            ref_mid, ref_std = _ref_compute_per_token_rgb_mid(x_sub, m)
                            act_mid, act_std = protection._compute_per_token_rgb_mid(x_sub, spatial_mask=m)
                            self.assertTrue(bool(torch.isfinite(act_mid).all()))
                            self.assertTrue(torch.allclose(act_mid, ref_mid, atol=1e-5, rtol=1e-5))
                            self.assertAlmostEqual(act_std, ref_std, places=5)

    def test_compute_per_token_rgb_photometric_targets_matches_reference_and_uses_nanquantile(self):
        import torch

        torch.manual_seed(23)
        t_len, h, w = 8, 6, 6
        masks = self._build_masks(t_len, h, w)
        t1_mask = torch.zeros((1, 1, 1, h, w), dtype=torch.float32)
        t1_mask[:, :, :, :, w // 2 :] = 1.0
        masks["t1_broadcast"] = t1_mask

        for batch in (1, 2):
            for dtype in (torch.float32, torch.bfloat16):
                x_sub = (torch.randn(batch, 24, t_len, h, w) * 1.1 - 0.2).to(dtype)
                for name, mask in masks.items():
                    for as_bool in (False, True):
                        m = mask > 0.5 if as_bool else mask
                        with self.subTest(batch=batch, dtype=dtype, mask=name, as_bool=as_bool):
                            ref_mid, ref_y15 = _ref_compute_per_token_rgb_photometric_targets(x_sub, m)
                            act_mid, act_y15 = protection._compute_per_token_rgb_photometric_targets(x_sub, m)
                            self.assertTrue(bool(torch.isfinite(act_mid).all()))
                            self.assertTrue(bool(torch.isfinite(act_y15).all()))
                            self.assertTrue(torch.allclose(act_mid, ref_mid, atol=1e-5, rtol=1e-5))
                            self.assertTrue(torch.allclose(act_y15, ref_y15, atol=1e-5, rtol=1e-5))

        # Inactive NaNs must not leak into active outputs, and T=0 returns empty tensors cleanly.
        x_nan = torch.randn(1, 24, 4, h, w, dtype=torch.float32)
        partial_4 = masks["partial"][:, :, :4]
        x_nan = torch.where(partial_4 > 0.5, x_nan, torch.full_like(x_nan, float("nan")))
        act_mid_nan, act_y15_nan = protection._compute_per_token_rgb_photometric_targets(x_nan, partial_4)
        self.assertTrue(bool(torch.isfinite(act_mid_nan).all()))
        self.assertTrue(bool(torch.isfinite(act_y15_nan).all()))

        empty_mid, empty_y15 = protection._compute_per_token_rgb_photometric_targets(
            torch.zeros((1, 24, 0, h, w), dtype=torch.float32),
            torch.zeros((1, 1, 0, h, w), dtype=torch.float32),
        )
        self.assertEqual(tuple(empty_mid.shape), (0, 3))
        self.assertEqual(tuple(empty_y15.shape), (0,))

        # Verify zero torch.quantile calls and O(1) torch.nanquantile calls across 36 tokens.
        x_long = torch.randn(1, 24, 36, 8, 8, dtype=torch.float32)
        m_long = torch.zeros((1, 1, 36, 8, 8), dtype=torch.float32)
        m_long[:, :, 1:, :, 4:] = 1.0
        orig_q = torch.quantile
        orig_nq = torch.nanquantile
        with mock.patch.object(torch, "quantile", wraps=orig_q) as q_spy, \
             mock.patch.object(torch, "nanquantile", wraps=orig_nq) as nq_spy:
            targets = protection._compute_phase_rgb_photometric_targets(x_long, m_long, abs_offset=1)
        self.assertEqual(set(targets.keys()), {0, 1})
        self.assertEqual(q_spy.call_count, 0)
        self.assertEqual(nq_spy.call_count, 2)

    def test_apply_rgb_photometric_anchor_matches_reference_loop(self):
        import torch

        torch.manual_seed(29)
        t_len, h, w = 8, 6, 6
        masks = self._build_masks(t_len, h, w)
        ramp = torch.linspace(0.4, 1.0, t_len, dtype=torch.float32).view(1, 1, t_len, 1, 1)
        for batch in (1, 2):
            for dtype in (torch.float32, torch.bfloat16):
                x_sub = (torch.randn(batch, 24, t_len, h, w) * 0.9 - 0.3).to(dtype)
                # Anchor midtone within gate window and shadow floor above post_y_p15 so both passes trigger.
                base_mid, _ = _ref_compute_per_token_rgb_mid(x_sub, masks["full"])
                root_mid = base_mid + 0.08
                root_y_p15 = torch.full((t_len,), 0.40, dtype=torch.float32)
                for name, mask in masks.items():
                    for use_ramp in (False, True):
                        with self.subTest(batch=batch, dtype=dtype, mask=name, use_ramp=use_ramp):
                            r = ramp if use_ramp else None
                            ref = _ref_apply_rgb_photometric_anchor(
                                x_sub, root_mid, root_y_p15, alpha=0.8, ramp_sub=r, spatial_mask=mask
                            )
                            act = protection._apply_rgb_photometric_anchor(
                                x_sub, root_mid, root_y_p15, alpha=0.8, ramp_sub=r, spatial_mask=mask
                            )
                            self.assertEqual(act.dtype, dtype)
                            self.assertTrue(bool(torch.isfinite(act).all()))
                            tol = 2e-2 if dtype == torch.bfloat16 else 1e-5
                            self.assertTrue(torch.allclose(act, ref, atol=tol, rtol=tol))
                            frozen = (mask < 0.5).expand_as(act)
                            if bool(frozen.any()):
                                self.assertTrue(torch.equal(act.masked_select(frozen), x_sub.masked_select(frozen)))

    def test_photometric_anchor_branchless_cached_constants_and_single_projection(self):
        import torch

        torch.manual_seed(37)
        t_len, h, w = 8, 6, 6
        x_f32 = torch.randn(1, 24, t_len, h, w, dtype=torch.float32) * 0.9 - 0.3
        x_bf16 = x_f32.to(torch.bfloat16)
        x_flat = torch.full((1, 24, t_len, h, w), 0.1, dtype=torch.float32)
        ramp = torch.linspace(0.4, 1.0, t_len, dtype=torch.float32).view(1, 1, t_len, 1, 1)
        masks = self._build_masks(t_len, h, w)

        # Verify public stats helpers keep their exact return types.
        g_mid, g_y15, g_std = protection._compute_rgb_photometric_stats(x_f32)
        self.assertIsInstance(g_mid, torch.Tensor)
        self.assertIsInstance(g_y15, torch.Tensor)
        self.assertIsInstance(g_std, float)
        none_mid, none_y15, none_std = protection._compute_rgb_photometric_stats(x_f32, spatial_mask=masks["all_empty"])
        self.assertIsNone(none_mid)
        self.assertIsNone(none_y15)
        self.assertEqual(none_std, 0.0)
        pt_mid, pt_std = protection._compute_per_token_rgb_mid(x_f32)
        self.assertEqual(tuple(pt_mid.shape), (t_len, 3))
        self.assertIsInstance(pt_std, float)

        # Warm the per-device constant cache once on CPU.
        consts_a = protection._photo_device_consts(x_f32.device)
        consts_b = protection._photo_device_consts(x_f32.device)
        self.assertIs(consts_a, consts_b)
        self.assertEqual(tuple(consts_a.gray_ridge.shape), (24,))
        self.assertEqual(tuple(consts_a.ridge_y.shape), (3,))
        self.assertFalse(consts_a.a.requires_grad)

        root_mid_global = g_mid + 0.08
        root_mid_global_cut = g_mid + 0.60
        root_y15_global = g_y15 + 0.25
        root_mid_pt = pt_mid + 0.08
        root_mid_pt_cut = pt_mid + 0.60
        root_y15_pt = torch.full((t_len,), float(g_y15.item()) + 0.25, dtype=torch.float32)

        orig_item = torch.Tensor.item
        orig_to = torch.Tensor.to
        orig_bool = torch.Tensor.__bool__
        orig_einsum = torch.einsum

        const_ids = {
            id(protection._H3_LATENT_RGB_FACTORS),
            id(protection._H3_LATENT_RGB_BIAS),
            id(protection._H3_RGB_RIDGE_PINV),
        }

        cases = [
            ("global_unmasked_active", x_f32, root_mid_global, root_y15_global, ramp, None),
            ("global_unmasked_no_ramp", x_f32, root_mid_global, root_y15_global, None, None),
            ("global_unmasked_scene_cut", x_f32, root_mid_global_cut, root_y15_global, ramp, None),
            ("global_unmasked_flat", x_flat, root_mid_global, root_y15_global, ramp, None),
            ("global_masked_partial", x_f32, root_mid_global, root_y15_global, ramp, masks["partial"]),
            ("global_masked_all_empty", x_f32, root_mid_global, root_y15_global, ramp, masks["all_empty"]),
            ("per_token_unmasked_active", x_f32, root_mid_pt, root_y15_pt, ramp, None),
            ("per_token_unmasked_scene_cut", x_f32, root_mid_pt_cut, root_y15_pt, ramp, None),
            ("per_token_unmasked_flat", x_flat, root_mid_pt, root_y15_pt, ramp, None),
            ("per_token_masked_partial", x_f32, root_mid_pt, root_y15_pt, ramp, masks["partial"]),
            ("per_token_masked_empty_tokens", x_f32, root_mid_pt, root_y15_pt, ramp, masks["empty_tokens"]),
            ("per_token_masked_all_empty", x_f32, root_mid_pt, root_y15_pt, ramp, masks["all_empty"]),
            ("global_bf16_masked", x_bf16, root_mid_global, root_y15_global, ramp, masks["partial"]),
            ("per_token_bf16_masked", x_bf16, root_mid_pt, root_y15_pt, ramp, masks["partial"]),
        ]

        for label, x_in, r_mid, r_y15, r_sub, sp_mask in cases:
            counts = {"item": 0, "bool": 0, "to_all": 0, "to_const": 0, "einsum": 0}

            def spy_item(self_t, *args, **kwargs):
                counts["item"] += 1
                return orig_item(self_t, *args, **kwargs)

            def spy_bool(self_t):
                counts["bool"] += 1
                return orig_bool(self_t)

            def spy_to(self_t, *args, **kwargs):
                counts["to_all"] += 1
                if id(self_t) in const_ids or "device" in kwargs:
                    counts["to_const"] += 1
                return orig_to(self_t, *args, **kwargs)

            def spy_einsum(*args, **kwargs):
                counts["einsum"] += 1
                return orig_einsum(*args, **kwargs)

            with self.subTest(case=label):
                with mock.patch.object(torch.Tensor, "item", spy_item), \
                     mock.patch.object(torch.Tensor, "__bool__", spy_bool), \
                     mock.patch.object(torch.Tensor, "to", spy_to), \
                     mock.patch.object(torch, "einsum", spy_einsum):
                    out = protection._apply_rgb_photometric_anchor(
                        x_in, r_mid, r_y15, alpha=0.8, ramp_sub=r_sub, spatial_mask=sp_mask
                    )
                self.assertEqual(out.dtype, x_in.dtype)
                self.assertTrue(bool(torch.isfinite(out).all()))
                self.assertEqual(counts["item"], 0, f"{label}: unexpected .item() host sync")
                self.assertEqual(counts["bool"], 0, f"{label}: unexpected bool(tensor) host sync")
                self.assertEqual(counts["to_const"], 0, f"{label}: unexpected constant/device .to() transfer")
                if x_in.dtype == torch.float32:
                    self.assertEqual(counts["to_all"], 0, f"{label}: unexpected .to() call on float32 same-device path")
                self.assertEqual(counts["einsum"], 0, f"{label}: redundant torch.einsum RGB projection")
                if "scene_cut" in label or "flat" in label or "all_empty" in label:
                    self.assertTrue(torch.equal(out, x_in), f"{label}: gated-out case must be bitwise no-op")
                if sp_mask is not None:
                    frozen = (sp_mask < 0.5).expand_as(out)
                    if bool(frozen.any()):
                        self.assertTrue(torch.equal(out.masked_select(frozen), x_in.masked_select(frozen)))

        # Explicit numerical parity for the rewritten global active + shadow-lift path against reference.
        for dtype in (torch.float32, torch.bfloat16, torch.float16):
            x_in = x_f32.to(dtype)
            tol = 2e-2 if dtype == torch.bfloat16 else (5e-3 if dtype == torch.float16 else 1e-5)
            for mask_name, sp_mask in (("none", None), ("full", masks["full"]), ("partial", masks["partial"]), ("all_empty", masks["all_empty"])):
                for use_ramp in (False, True):
                    with self.subTest(global_parity=True, dtype=dtype, mask=mask_name, use_ramp=use_ramp):
                        r_sub = ramp if use_ramp else None
                        ref = _ref_apply_rgb_photometric_anchor_global(
                            x_in, root_mid_global, root_y15_global, alpha=0.8, ramp_sub=r_sub, spatial_mask=sp_mask
                        )
                        act = protection._apply_rgb_photometric_anchor(
                            x_in, root_mid_global, root_y15_global, alpha=0.8, ramp_sub=r_sub, spatial_mask=sp_mask
                        )
                        self.assertEqual(act.dtype, dtype)
                        self.assertTrue(bool(torch.isfinite(act).all()))
                        self.assertTrue(torch.allclose(act, ref, atol=tol, rtol=tol))
                        if mask_name != "all_empty":
                            # Ensure both midtone + shadow-lift actually modified active pixels.
                            self.assertFalse(torch.equal(act, x_in))

    def test_photo_device_consts_inference_mode_and_cuda_device_normalization(self):
        import torch

        torch.manual_seed(43)
        t_len, h, w = 4, 4, 4
        x_base = torch.randn(1, 24, t_len, h, w, dtype=torch.float32) * 0.9 - 0.3
        g_mid, g_y15, _ = protection._compute_rgb_photometric_stats(x_base)
        pt_mid, _ = protection._compute_per_token_rgb_mid(x_base)
        root_mid_global = g_mid + 0.08
        root_y15_global = g_y15 + 0.25
        root_mid_pt = pt_mid + 0.08
        root_y15_pt = torch.full((t_len,), float(g_y15.item()) + 0.25, dtype=torch.float32)

        # 1. Populating _PHOTO_DEVICE_CONSTS_CACHE inside torch.inference_mode() must not
        #    store inference tensors that later break autograd outside inference_mode().
        saved_cache = dict(protection._PHOTO_DEVICE_CONSTS_CACHE)
        try:
            protection._PHOTO_DEVICE_CONSTS_CACHE.clear()
            with torch.inference_mode():
                _ = protection._apply_rgb_photometric_anchor(
                    x_base, root_mid_global, root_y15_global, alpha=0.8
                )
                consts = protection._photo_device_consts(x_base.device)

            for field_name, tensor in zip(consts._fields, consts):
                self.assertFalse(tensor.is_inference(), f"cached const {field_name} must not be an inference tensor")
                self.assertFalse(tensor.requires_grad, f"cached const {field_name} must not require grad")

            for mode, r_mid, r_y15 in (
                ("global", root_mid_global, root_y15_global),
                ("per_token", root_mid_pt, root_y15_pt),
            ):
                with self.subTest(autograd_after_inference_mode=mode):
                    x_grad = x_base.clone().detach().requires_grad_(True)
                    out = protection._apply_rgb_photometric_anchor(
                        x_grad, r_mid, r_y15, alpha=0.8
                    )
                    out.sum().backward()
                    self.assertIsNotNone(x_grad.grad)
                    self.assertTrue(bool(torch.isfinite(x_grad.grad).all()))
        finally:
            protection._PHOTO_DEVICE_CONSTS_CACHE.clear()
            protection._PHOTO_DEVICE_CONSTS_CACHE.update(saved_cache)

        # 2. Unindexed "cuda" device must normalize to torch.device("cuda", torch.cuda.current_device()).
        sentinel_0 = object()
        sentinel_1 = object()
        fake_cache = {
            torch.device("cuda", 0): sentinel_0,
            torch.device("cuda", 1): sentinel_1,
        }
        with mock.patch.dict(protection._PHOTO_DEVICE_CONSTS_CACHE, fake_cache, clear=True):
            with mock.patch.object(torch.cuda, "current_device", return_value=0):
                self.assertIs(protection._photo_device_consts("cuda"), sentinel_0)
                self.assertIs(protection._photo_device_consts(torch.device("cuda")), sentinel_0)
                self.assertIs(protection._photo_device_consts(torch.device("cuda", 0)), sentinel_0)
            with mock.patch.object(torch.cuda, "current_device", return_value=1):
                self.assertIs(protection._photo_device_consts("cuda"), sentinel_1)
                self.assertIs(protection._photo_device_consts(torch.device("cuda")), sentinel_1)

    def test_masked_photometric_avoids_per_token_quantile_loops(self):
        import torch

        torch.manual_seed(41)
        t_len, h, w = 36, 8, 8
        anchor = torch.randn(1, 24, 15, h, w) * 0.4 + 0.3
        tail = torch.randn(1, 24, 12, h, w) * 0.4 + 0.25
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(tail)
        gen = torch.randn(1, 24, t_len, h, w) * 0.9 - 0.4
        mask = torch.zeros((1, 1, t_len, h, w), dtype=torch.float32)
        mask[:, :, 1:, :, w // 2 :] = 1.0  # token 0 empty, tokens 1..35 active
        mask_cache = {}
        steps = 6

        orig_q = torch.quantile
        orig_nq = torch.nanquantile
        with mock.patch.object(torch, "quantile", wraps=orig_q) as q_spy, \
             mock.patch.object(torch, "nanquantile", wraps=orig_nq) as nq_spy:
            for _ in range(steps):
                dev_mask = protection._spatial_mask_on_device(mask, 0, t_len, gen, mask_cache)
                out = protection._stabilize_video(
                    gen,
                    stats,
                    abs_offset=1,
                    strength=0.85,
                    mean_strength=0.85,
                    match_mean=False,
                    photometric=True,
                    tail_stats=tail_stats,
                    same_shot=True,
                    seam_feather=protection.SEAM_FEATHER_TOKENS,
                    seam_ramp=protection.SEAM_RAMP_TOKENS,
                    local_mean=True,
                    phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
                    spatial_mask=dev_mask,
                    spatial_mask_verified=True,
                )
                self.assertTrue(bool(torch.isfinite(out).all()))

        self.assertEqual(q_spy.call_count, 0)
        # At most 2 phases * 2 batched nanquantile calls (midtone + shadow-floor) per step.
        self.assertGreaterEqual(nq_spy.call_count, 2 * steps)
        self.assertLessEqual(nq_spy.call_count, 4 * steps)

    def test_spatial_device_caches_avoid_per_step_transfers_and_isolate_scales_and_batches(self):
        import torch
        from comfy.nested_tensor import NestedTensor

        torch.manual_seed(53)
        ctx_tok, gen_tok, h, w = 1, 36, 8, 8
        total_tok = ctx_tok + gen_tok
        frames = timing.frames_for_tokens(total_tok)

        class _FakeFormat:
            def __init__(self):
                self.calls = 0

            def process_in(self, t):
                self.calls += 1
                return t * 0.5 + 0.25

        class _FakeCore:
            def __init__(self):
                self.latent_format = _FakeFormat()

            def audio_scale(self):
                return 1.0

        class _FakeSegment:
            def __init__(self):
                self.frames = frames
                self.latent_size = (h, w)
                self.ending_video = None
                self.carried_audio = None
                self.ending_audio = None

        core = _FakeCore()
        seg = _FakeSegment()
        spatial_mask = torch.zeros((1, 1, total_tok, h, w), dtype=torch.float32)
        spatial_mask[:, :, ctx_tok:, :, w // 2 :] = 1.0
        # Keep spatial_base in float32 while target video is bfloat16 so .to() would be triggered on every cache miss.
        spatial_base = torch.randn((1, 24, total_tok, h, w), dtype=torch.float32)
        originals = spatial_base[:, :, :ctx_tok]

        video_b1 = torch.randn((1, 24, total_tok, h, w), dtype=torch.bfloat16)
        audio_b1 = torch.randn((1, 32, 2, timing.ticks_for_frames(frames)), dtype=torch.bfloat16)
        shapes_b1 = [video_b1.shape, audio_b1.shape]
        val_b1 = NestedTensor((video_b1, audio_b1))

        mask_cache = {}
        base_cache = {}
        edit_to_calls = 0
        orig_to = torch.Tensor.to
        tracked_edit_ptrs = {
            spatial_mask[:, :, ctx_tok:total_tok].data_ptr(),
            spatial_base[:, :, ctx_tok:total_tok].data_ptr(),
        }

        def spy_to(tensor, *args, **kwargs):
            nonlocal edit_to_calls
            if tensor.data_ptr() in tracked_edit_ptrs:
                edit_to_calls += 1
            return orig_to(tensor, *args, **kwargs)

        with mock.patch.object(torch.Tensor, "to", spy_to):
            # 10 repeated internal=True steps (mirrors restored_callback across denoising steps).
            for _ in range(10):
                res_int = protection._restored(
                    val_b1,
                    shapes_b1,
                    seg,
                    originals,
                    core,
                    internal=True,
                    spatial_mask=spatial_mask,
                    spatial_base=spatial_base,
                    spatial_mask_cache=mask_cache,
                    spatial_base_cache=base_cache,
                )
            # Repeated internal=False restores (mirrors post-sampler _restored + cache reuse).
            for _ in range(2):
                res_ext = protection._restored(
                    val_b1,
                    shapes_b1,
                    seg,
                    originals,
                    core,
                    internal=False,
                    spatial_mask=spatial_mask,
                    spatial_base=spatial_base,
                    spatial_mask_cache=mask_cache,
                    spatial_base_cache=base_cache,
                )
            # Batch-expanded video (B=2) reusing the same caches.
            video_b2 = torch.randn((2, 24, total_tok, h, w), dtype=torch.bfloat16)
            audio_b2 = torch.randn((2, 32, 2, timing.ticks_for_frames(frames)), dtype=torch.bfloat16)
            res_b2 = protection._restored(
                NestedTensor((video_b2, audio_b2)),
                [video_b2.shape, audio_b2.shape],
                seg,
                originals,
                core,
                internal=True,
                spatial_mask=spatial_mask,
                spatial_base=spatial_base,
                spatial_mask_cache=mask_cache,
                spatial_base_cache=base_cache,
            )

        # process_in ran once for spatial_base internal=True plus once per internal=True call for originals (11 + 1 = 12).
        self.assertEqual(core.latent_format.calls, 12)
        # Specifically verify spatial_base_cache holds separate entries for internal=True and internal=False.
        self.assertEqual(len(base_cache), 2)
        self.assertIn((str(video_b1.device), torch.bfloat16, True, ctx_tok, total_tok), base_cache)
        self.assertIn((str(video_b1.device), torch.bfloat16, False, ctx_tok, total_tok), base_cache)
        # Sliced spatial_mask (already on CPU) needed 0 .to() calls; sliced spatial_base internal=False needed
        # exactly 1 .to() (float32->bfloat16) across both internal=False calls.
        self.assertEqual(edit_to_calls, 1)

        # Verify internal=True vs internal=False did NOT mix latent scales on frozen pixels.
        frozen_edit = (spatial_mask[:, :, ctx_tok:total_tok] < 0.5).expand_as(video_b1[:, :, ctx_tok:total_tok])
        expected_int = (spatial_base[:, :, ctx_tok:total_tok] * 0.5 + 0.25).to(torch.bfloat16).masked_select(frozen_edit)
        expected_ext = spatial_base[:, :, ctx_tok:total_tok].to(torch.bfloat16).masked_select(frozen_edit)
        self.assertTrue(torch.equal(res_int.tensors[0][:, :, ctx_tok:total_tok].masked_select(frozen_edit), expected_int))
        self.assertTrue(torch.equal(res_ext.tensors[0][:, :, ctx_tok:total_tok].masked_select(frozen_edit), expected_ext))
        self.assertFalse(torch.equal(expected_int, expected_ext))

        # Verify batch=2 expansion preserved frozen pixels for both batch elements.
        frozen_b2 = (spatial_mask[:, :, ctx_tok:total_tok] < 0.5).expand_as(video_b2[:, :, ctx_tok:total_tok])
        expected_b2 = (spatial_base[:, :, ctx_tok:total_tok] * 0.5 + 0.25).to(torch.bfloat16).expand_as(
            video_b2[:, :, ctx_tok:total_tok]
        ).masked_select(frozen_b2)
        self.assertTrue(torch.equal(res_b2.tensors[0][:, :, ctx_tok:total_tok].masked_select(frozen_b2), expected_b2))

    def test_restored_one_token_edit_span_without_mask_cache(self):
        import torch
        from comfy.nested_tensor import NestedTensor

        torch.manual_seed(59)
        ctx_tok, gen_tok, h, w = 6, 1, 4, 4
        total_tok = ctx_tok + gen_tok
        frames = timing.frames_for_tokens(total_tok)
        ticks = timing.ticks_for_frames(frames)

        class _FakeFormat:
            def process_in(self, t):
                return t * 0.5 + 0.25

        class _FakeCore:
            def __init__(self):
                self.latent_format = _FakeFormat()

            def audio_scale(self):
                return 1.0

        class _FakeSegment:
            def __init__(self):
                self.frames = frames
                self.latent_size = (h, w)
                self.ending_video = None
                self.carried_audio = None
                self.ending_audio = None

        core = _FakeCore()
        seg = _FakeSegment()
        spatial_mask = torch.zeros((1, 1, total_tok, h, w), dtype=torch.float32)
        spatial_mask[:, :, ctx_tok:total_tok, :, w // 2 :] = 1.0
        spatial_base = torch.randn((1, 24, total_tok, h, w), dtype=torch.float32)
        originals = spatial_base[:, :, :ctx_tok].clone()

        for batch_size in (1, 2):
            for internal in (False, True):
                video = torch.randn((batch_size, 24, total_tok, h, w), dtype=torch.float32)
                audio = torch.randn((batch_size, 32, 2, ticks), dtype=torch.float32)
                res = protection._restored(
                    NestedTensor((video, audio)),
                    [video.shape, audio.shape],
                    seg,
                    originals,
                    core,
                    internal=internal,
                    spatial_mask=spatial_mask,
                    spatial_base=spatial_base,
                    spatial_mask_cache=None,
                    spatial_base_cache=None,
                )
                out_video = res.tensors[0]
                self.assertEqual(tuple(out_video.shape), (batch_size, 24, total_tok, h, w))
                edit_slice = out_video[:, :, ctx_tok:total_tok]
                active = (spatial_mask[:, :, ctx_tok:total_tok] > 0.5).expand_as(edit_slice)
                base_expected = spatial_base[:, :, ctx_tok:total_tok]
                if internal:
                    base_expected = core.latent_format.process_in(base_expected)
                base_expected = base_expected.expand_as(edit_slice)
                self.assertTrue(torch.equal(edit_slice.masked_select(active), video[:, :, ctx_tok:total_tok].masked_select(active)))
                self.assertTrue(torch.equal(edit_slice.masked_select(~active), base_expected.masked_select(~active)))

    def test_sample_finally_clears_spatial_device_caches_on_return_and_exception(self):
        import types
        import torch
        import comfy.model_base
        import comfy.patcher_extension as pe
        import comfy.sampler_helpers
        import comfy.utils
        from comfy.nested_tensor import NestedTensor

        torch.manual_seed(67)
        ctx_tok, gen_tok, h, w = 1, 6, 4, 4
        total_tok = ctx_tok + gen_tok
        frames = timing.frames_for_tokens(total_tok)
        ticks = timing.ticks_for_frames(frames)

        class _FakeFormat:
            def process_in(self, t):
                return t * 0.5 + 0.1

            def process_out(self, t):
                return (t - 0.1) * 2.0

        class _FakeCore(comfy.model_base.MiniMaxH3):
            def __init__(self):
                if isinstance(self, torch.nn.Module):
                    torch.nn.Module.__init__(self)
                self.latent_format = _FakeFormat()
                self.diffusion_model = types.SimpleNamespace(blocks=[])

            def _denoise_mask_values(self, denoise_mask, latent_shapes):
                return {}

            def audio_scale(self):
                return 1.0

            def process_latent_out(self, t):
                return t

        class _FakePatcher:
            def __init__(self, core, options=None):
                self.model = core
                self.model_options = dict(options or {})
                self.evaluate_fn = None
                self.post_cfg_fn = None

            def clone(self):
                return _FakePatcher(self.model, copy.deepcopy(self.model_options))

            def set_model_unet_function_wrapper(self, fn):
                self.evaluate_fn = fn

            def set_model_sampler_post_cfg_function(self, fn, disable_cfg1_optimization=False):
                self.post_cfg_fn = fn

        class _FakeSegment:
            def __init__(self):
                self.frames = frames
                self.latent_size = (h, w)
                self.ending_video = None
                self.carried_audio = None
                self.ending_audio = None
                self.protection_source = {"same_shot": True, "has_spatial_mask": True}
                self.timeline = {"has_spatial_mask": True}

        video = torch.randn((1, 24, total_tok, h, w), dtype=torch.float32)
        audio = torch.randn((1, 32, 2, ticks), dtype=torch.float32)
        video_mask = torch.zeros((1, 1, total_tok, h, w), dtype=torch.float32)
        video_mask[:, :, ctx_tok:, :, w // 2 :] = 1.0
        audio_mask = torch.ones((1, 1, 1, ticks), dtype=torch.float32)
        prepared = {
            "samples": NestedTensor((video, audio)),
            "noise_mask": NestedTensor((video_mask, audio_mask)),
        }
        originals = video[:, :, :ctx_tok].clone()
        capstone = torch.randn((1, 24, 6, h, w), dtype=torch.float32) * 0.4 + 0.2
        descriptor = {"method": protection.METHOD, "source_stamp": [1, 2]}
        core = _FakeCore()
        base_model = _FakePatcher(core)
        seg = _FakeSegment()

        captured_sample = {}
        orig_add_wrapper = pe.add_wrapper_with_key

        def spy_add_wrapper(wrapper_type, key, wrapper, model_options, is_model_options=False):
            if wrapper_type == pe.WrappersMP.OUTER_SAMPLE and key == protection.METHOD:
                captured_sample["fn"] = wrapper
            return orig_add_wrapper(wrapper_type, key, wrapper, model_options, is_model_options=is_model_options)

        with mock.patch.object(pe, "add_wrapper_with_key", side_effect=spy_add_wrapper):
            patched, receipt = protection.patch_model(
                base_model,
                prepared,
                seg,
                originals,
                capstone,
                descriptor,
                strength=0.7,
                mode="photometric",
            )

        sample_fn = captured_sample["fn"]
        expected_samples, expected_shapes = comfy.utils.pack_latents(prepared["samples"].tensors)
        expected_mask = comfy.utils.pack_latents([
            comfy.sampler_helpers.prepare_mask(mask, shape, torch.device("cpu"))
            for mask, shape in zip(prepared["noise_mask"].tensors, expected_shapes)
        ])[0].float()
        sigmas = torch.tensor([1.0, 0.5, 0.0], dtype=torch.float32)

        mask_caches = []
        base_caches = []
        seen_base_internals = set()
        orig_mask_on_dev = protection._spatial_mask_on_device
        orig_base_on_dev = protection._spatial_base_on_device

        def spy_mask_on_dev(spatial_mask, ctx_tok, gen_end, target, cache):
            if cache is not None and cache not in mask_caches:
                mask_caches.append(cache)
            return orig_mask_on_dev(spatial_mask, ctx_tok, gen_end, target, cache)

        def spy_base_on_dev(spatial_base, ctx_tok, gen_end, target, core_arg, *, internal=False, cache=None):
            if cache is not None and cache not in base_caches:
                base_caches.append(cache)
            seen_base_internals.add(bool(internal))
            return orig_base_on_dev(
                spatial_base, ctx_tok, gen_end, target, core_arg, internal=internal, cache=cache
            )

        def make_executor(*, should_raise=False):
            def _exec(noise, latent_image, sampler, sigmas_arg, denoise_mask, callback, disable_pbar, seed, latent_shapes=None):
                patched.evaluate_fn(
                    lambda inp, ts, **c: inp,
                    {
                        "input": latent_image,
                        "timestep": torch.tensor([1.0]),
                        "c": {"latent_shapes": latent_shapes, "transformer_options": {}},
                    },
                )
                patched.post_cfg_fn({"denoised": latent_image, "sigma": torch.tensor([1.0]), "model": core})
                callback(0, latent_image, latent_image, 2)
                self.assertEqual(len(mask_caches), 1)
                self.assertEqual(len(base_caches), 1)
                self.assertGreater(len(mask_caches[0]), 0)
                self.assertGreater(len(base_caches[0]), 0)
                if should_raise:
                    raise RuntimeError("simulated sampler failure")
                return latent_image.clone()

            _exec.class_obj = types.SimpleNamespace(model_options={})
            return _exec

        with mock.patch.object(protection, "_current_source"), \
             mock.patch.object(protection, "_spatial_mask_on_device", side_effect=spy_mask_on_dev), \
             mock.patch.object(protection, "_spatial_base_on_device", side_effect=spy_base_on_dev):
            # 1. Normal return must clear both spatial device caches in finally:.
            out = sample_fn(
                make_executor(should_raise=False),
                torch.zeros_like(expected_samples),
                expected_samples,
                None,
                sigmas,
                denoise_mask=expected_mask,
                seed=7,
                latent_shapes=expected_shapes,
            )
            self.assertIsNotNone(out)
            self.assertTrue(receipt.complete)
            self.assertEqual(seen_base_internals, {True, False})
            self.assertEqual(mask_caches[0], {})
            self.assertEqual(base_caches[0], {})

            # 2. Exception during sampling must also clear both spatial device caches in finally:.
            with self.assertRaisesRegex(RuntimeError, "simulated sampler failure"):
                sample_fn(
                    make_executor(should_raise=True),
                    torch.zeros_like(expected_samples),
                    expected_samples,
                    None,
                    sigmas,
                    denoise_mask=expected_mask,
                    seed=7,
                    latent_shapes=expected_shapes,
                )
            self.assertFalse(receipt.complete)
            self.assertEqual(mask_caches[0], {})
            self.assertEqual(base_caches[0], {})


if __name__ == "__main__":
    unittest.main()
