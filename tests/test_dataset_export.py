"""Unit tests for the built-in Studio dataset exporter service and CLI."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from h3_continuity import dataset_export, prompt_spec


def _write_fake_safetensors(path: str, entry: dict, tensors: dict[str, bytes] | None = None) -> None:
    """Write a valid safetensors v1 binary file containing `__metadata__.h3c` and dummy tensor payloads."""
    tensor_map = tensors if tensors is not None else {"video": b"\x00" * 16, "audio": b"\x01" * 8}
    header: dict = {"__metadata__": {"h3c": json.dumps(entry)}}
    offset = 0
    payload_parts: list[bytes] = []
    for name, raw in tensor_map.items():
        header[name] = {
            "dtype": "U8",
            "shape": [len(raw)],
            "data_offsets": [offset, offset + len(raw)],
        }
        offset += len(raw)
        payload_parts.append(raw)
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(header_bytes)))
        handle.write(header_bytes)
        for part in payload_parts:
            handle.write(part)


def _sample_prompt_spec() -> dict:
    return {
        "version": 1,
        "advanced": False,
        "mode": "base",
        "shots": [
            {
                "number": 1,
                "composition": {"shot_size": "Medium close-up"},
                "subject_state": {"summary": "A violinist stands on a rainy cobblestone alley"},
                "action_chain": {"primary_action": "She lifts the bow and plays a slow melancholic note"},
                "camera_chain": {"movement": "push in", "speed": "slow"},
            }
        ],
    }


def _build_fixture_sequence(root: str) -> tuple[str, dict, dict]:
    """Create a realistic sequence folder with active segments, archived takes, marks, video, and overlap sidecars."""
    seq_dir = os.path.join(root, "h3_sequences", "demo_seq")
    os.makedirs(seq_dir, exist_ok=True)

    spec = _sample_prompt_spec()
    timeline = {
        "version": 1,
        "requires": ["structured-prompts-1"],
        "boxes": [
            {
                "id": "b1",
                "frames": 81,
                "seed": 111,
                "prompt_spec": spec,
                "prompt": "stale raw prompt that should be compiled from prompt_spec",
            },
            {
                "id": "b2",
                "frames": 81,
                "seed": 222,
                "prompt": "Raindrops splash as the camera follows her footsteps.",
            },
            {
                "id": "b3",
                "frames": 45,
                "seed": 333,
                "prompt": "Imported stock footage clip.",
            },
        ],
    }

    seg1 = {
        "index": 1,
        "stem": "seg_0001",
        "frames": 81,
        "context_frames": 0,
        "played": 81,
        "carried_audio": False,
        "latent_width": 832,
        "latent_height": 480,
        "audio_sample_rate": 48000,
        "created": "2026-11-04T07:30:00",
        "timeline": {"box": "b1", "seed": 111},
        "generation": {"models": ["h3_base.safetensors"], "loras": [{"name": "style.safetensors", "strength": 0.7}]},
        "video": {"file": "seg_0001.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
    }
    seg2 = {
        "index": 2,
        "stem": "seg_0002",
        "frames": 97,
        "context_frames": 16,
        "played": 81,
        "carried_audio": True,
        "carried_from": "2026-11-04T07:30:00",
        "latent_width": 832,
        "latent_height": 480,
        "audio_sample_rate": 48000,
        "created": "2026-11-04T07:31:00",
        "timeline": {"box": "b2", "seed": 222},
        "generation": {"models": ["h3_base.safetensors"], "loras": []},
        "video": {
            "file": "seg_0002.mp4",
            "fps": 24,
            "width": 832,
            "height": 480,
            "frames": 81,
            "overlap": {"file": "seg_0002_overlap.mp4", "frames": 4, "fps": 24},
        },
    }
    seg3_imported = {
        "index": 3,
        "stem": "seg_0003",
        "frames": 45,
        "context_frames": 0,
        "played": 45,
        "imported": True,
        "created": "2026-11-04T07:32:00",
        "timeline": {"box": "b3", "seed": 333},
        "video": {"file": "seg_0003.mp4", "fps": 24, "width": 832, "height": 480, "frames": 45},
    }

    manifest = {"version": 1, "name": "demo_seq", "segments": [seg1, seg2, seg3_imported], "takes": []}
    with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)

    _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg1)
    _write_fake_safetensors(
        os.path.join(seq_dir, "seg_0002.safetensors"),
        seg2,
        {"video": b"\x02" * 16, "audio": b"\x03" * 8, "waveform": b"\x04" * 8},
    )
    _write_fake_safetensors(os.path.join(seq_dir, "seg_0003.safetensors"), seg3_imported, {"_imported": b""})
    with open(os.path.join(seq_dir, "seg_0001.mp4"), "wb") as handle:
        handle.write(b"MP4_SEG1")
    with open(os.path.join(seq_dir, "seg_0002.mp4"), "wb") as handle:
        handle.write(b"MP4_SEG2")
    with open(os.path.join(seq_dir, "seg_0002_overlap.mp4"), "wb") as handle:
        handle.write(b"MP4_SEG2_OVERLAP")
    with open(os.path.join(seq_dir, "seg_0003.mp4"), "wb") as handle:
        handle.write(b"MP4_SEG3")

    # Archived takes: one high-rated keeper continuation, one low-rated blurry take
    take1_dir = os.path.join(seq_dir, "takes", "2026-11-04T07-29-00")
    take1_entry = {
        "index": 2,
        "stem": "seg_0002",
        "frames": 97,
        "context_frames": 16,
        "played": 81,
        "carried_audio": True,
        "carried_from": "2026-11-04T07:30:00",
        "latent_width": 832,
        "latent_height": 480,
        "audio_sample_rate": 48000,
        "created": "2026-11-04T07:29:00",
        "timeline": {"box": "b2", "seed": 999},
        "generation": {"models": ["h3_base.safetensors"], "loras": [{"name": "rain.safetensors", "strength": 0.5}]},
        "video": {
            "file": "seg_0002.mp4",
            "fps": 24,
            "width": 832,
            "height": 480,
            "frames": 81,
            "overlap": {"file": "seg_0002_overlap.mp4", "frames": 4, "fps": 24},
        },
    }
    _write_fake_safetensors(os.path.join(take1_dir, "seg_0002.safetensors"), take1_entry)
    with open(os.path.join(take1_dir, "seg_0002.mp4"), "wb") as handle:
        handle.write(b"MP4_TAKE1")
    with open(os.path.join(take1_dir, "seg_0002_overlap.mp4"), "wb") as handle:
        handle.write(b"MP4_TAKE1_OVERLAP")

    take2_dir = os.path.join(seq_dir, "takes", "2026-11-04T07-28-00")
    take2_entry = {
        "index": 1,
        "stem": "seg_0001",
        "frames": 81,
        "context_frames": 0,
        "played": 81,
        "created": "2026-11-04T07:28:00",
        "timeline": {"box": "b1", "seed": 888},
        "generation": {"models": ["h3_base.safetensors"], "loras": []},
    }
    _write_fake_safetensors(os.path.join(take2_dir, "seg_0001.safetensors"), take2_entry)

    marks = {
        "version": 1,
        "takes": {
            "2026-11-04T07:30:00": {"rating": 5, "tag": "keeper, hero"},
            "2026-11-04T07:31:00": {"rating": 4, "tag": "keeper"},
            "2026-11-04T07:29:00": {"rating": 4, "tag": "alt, keeper"},
            "2026-11-04T07:28:00": {"rating": 2, "tag": "blurry"},
        },
    }
    with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
        json.dump(marks, handle, indent=1)

    project_meta = {"id": "proj_demo", "title": "Rainy Violinist", "sequence": "demo_seq", "revision": 7}
    return seq_dir, project_meta, timeline


class DatasetExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seq_dir, self.project_meta, self.timeline = _build_fixture_sequence(self.tmp.name)

    def _read_jsonl(self, path: str) -> list[dict]:
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def test_full_export_preserves_latents_prompts_lineage_overlap_and_provenance(self):
        out_dir = os.path.join(self.tmp.name, "exports", "full")
        res = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_dir,
            project_metadata=self.project_meta,
            timeline=self.timeline,
            min_rating=4,
            required_tags=["keeper"],
            excluded_tags=["blurry"],
            link_mode="hardlink",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["sample_count"], 3)
        self.assertEqual(res["skipped_count"], 2)  # seg3 imported + take2 low rating
        skip_reasons = {item["reason"] for item in res["skipped"]}
        self.assertEqual(skip_reasons, {"imported_no_latents", "rating_below_min"})

        records = self._read_jsonl(res["manifest_path"])
        self.assertEqual(len(records), 3)

        # Record 1: active seg_0001 with validated & compiled prompt_spec
        r1 = records[0]
        self.assertEqual(r1["source"], "active")
        self.assertEqual(r1["created"], "2026-11-04T07:30:00")
        self.assertIsNone(r1["carried_from"])
        self.assertEqual(r1["context_frames"], 0)
        self.assertEqual(r1["played"], 81)
        self.assertEqual(r1["rating"], 5)
        self.assertEqual(r1["tag"], "keeper, hero")
        expected_spec = prompt_spec.validate_prompt_spec(_sample_prompt_spec())
        self.assertEqual(r1["prompt_spec"], expected_spec)
        self.assertEqual(r1["prompt"], prompt_spec.compile_prompt_spec(expected_spec))
        self.assertEqual(r1["generation"]["models"], ["h3_base.safetensors"])
        self.assertIn("video", r1["tensors"])
        self.assertIn("audio", r1["tensors"])
        self.assertTrue(os.path.isfile(os.path.join(out_dir, r1["files"]["latent"])))
        self.assertTrue(os.path.isfile(os.path.join(out_dir, r1["files"]["video"])))
        self.assertNotIn("overlap", r1["files"])

        # Record 2: active continuation seg_0002 with carried_from + overlap sidecar + raw prompt
        r2 = records[1]
        self.assertEqual(r2["source"], "active")
        self.assertEqual(r2["created"], "2026-11-04T07:31:00")
        self.assertEqual(r2["carried_from"], "2026-11-04T07:30:00")
        self.assertEqual(r2["context_frames"], 16)
        self.assertEqual(r2["played"], 81)
        self.assertEqual(r2["rating"], 4)
        self.assertEqual(r2["prompt"], "Raindrops splash as the camera follows her footsteps.")
        self.assertNotIn("prompt_spec", r2)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, r2["files"]["overlap"])))
        self.assertEqual(r2["tensors"], ["audio", "video", "waveform"])

        # Record 3: archived continuation take with overlap sidecar and generation provenance
        r3 = records[2]
        self.assertEqual(r3["source"], "take")
        self.assertEqual(r3["created"], "2026-11-04T07:29:00")
        self.assertEqual(r3["carried_from"], "2026-11-04T07:30:00")
        self.assertEqual(r3["generation"]["loras"][0]["name"], "rain.safetensors")
        self.assertTrue(os.path.isfile(os.path.join(out_dir, r3["files"]["overlap"])))

        # Verify hardlink actually linked inode on POSIX
        src_stat = os.stat(os.path.join(self.seq_dir, "seg_0001.safetensors"))
        dst_stat = os.stat(os.path.join(out_dir, r1["files"]["latent"]))
        self.assertEqual(src_stat.st_ino, dst_stat.st_ino)

    def test_active_only_continuation_only_and_tag_filters(self):
        out_cont = os.path.join(self.tmp.name, "exports", "cont_active")
        res = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_cont,
            timeline=self.timeline,
            active_only=True,
            continuation_only=True,
            include_video=False,
            include_overlap=True,
            link_mode="copy",
        )
        # Default include_lineage_parents=True pulls in seg_0001 as context-only lineage_parent
        self.assertEqual(res["sample_count"], 2)
        self.assertEqual(res["lineage_parent_count"], 1)
        self.assertEqual(res["verified_pair_count"], 1)
        self.assertEqual(res["orphaned_continuation_count"], 0)
        records = self._read_jsonl(res["manifest_path"])
        by_created = {r["created"]: r for r in records}
        child_rec = by_created["2026-11-04T07:31:00"]
        parent_rec = by_created["2026-11-04T07:30:00"]
        self.assertEqual(child_rec["sample_role"], "primary")
        self.assertEqual(parent_rec["sample_role"], "lineage_parent")
        self.assertNotIn("video", child_rec["files"])
        self.assertIn("overlap", child_rec["files"])
        # Context-only parent skips optional video and overlap sidecars
        self.assertNotIn("video", parent_rec["files"])
        self.assertNotIn("overlap", parent_rec["files"])
        # Copy mode creates a distinct inode
        src_stat = os.stat(os.path.join(self.seq_dir, "seg_0002.safetensors"))
        dst_stat = os.stat(os.path.join(out_cont, child_rec["files"]["latent"]))
        self.assertNotEqual(src_stat.st_ino, dst_stat.st_ino)

        # include_lineage_parents=False restores strict single-clip export and reports orphan
        out_strict = os.path.join(self.tmp.name, "exports", "cont_active_strict")
        res_strict = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_strict,
            timeline=self.timeline,
            active_only=True,
            continuation_only=True,
            include_lineage_parents=False,
            include_video=False,
            include_overlap=True,
            link_mode="copy",
        )
        self.assertEqual(res_strict["sample_count"], 1)
        self.assertEqual(res_strict["lineage_parent_count"], 0)
        self.assertEqual(res_strict["verified_pair_count"], 0)
        self.assertEqual(res_strict["orphaned_continuation_count"], 1)
        strict_records = self._read_jsonl(res_strict["manifest_path"])
        self.assertEqual(strict_records[0]["created"], "2026-11-04T07:31:00")
        self.assertEqual(strict_records[0]["sample_role"], "primary")

        # Excluded tag filters out alt take
        out_exc = os.path.join(self.tmp.name, "exports", "excluded")
        res_exc = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_exc,
            timeline=self.timeline,
            min_rating=4,
            excluded_tags=["alt"],
        )
        self.assertEqual(res_exc["sample_count"], 2)
        self.assertTrue(any(s["reason"] == "excluded_tag" for s in res_exc["skipped"]))

    def test_path_traversal_and_overwrite_guard(self):
        allowed_root = os.path.join(self.tmp.name, "h3_datasets")
        os.makedirs(allowed_root, exist_ok=True)

        # Traversal rejected
        for bad in ("../escape", "sub/../../escape", os.path.join(self.tmp.name, "outside"), "bad\x00path"):
            with self.assertRaises(ValueError):
                dataset_export.export_sequence_dataset(
                    self.seq_dir,
                    bad,
                    allowed_root=allowed_root,
                )

        # Exporting into sequence folder itself rejected
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(self.seq_dir, os.path.join(self.seq_dir, "nested"))

        # First export succeeds; second without overwrite fails; with overwrite=True succeeds
        res1 = dataset_export.export_sequence_dataset(
            self.seq_dir,
            "run_a",
            allowed_root=allowed_root,
            min_rating=5,
        )
        self.assertEqual(res1["sample_count"], 1)
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                "run_a",
                allowed_root=allowed_root,
                min_rating=5,
                overwrite=False,
            )
        res2 = dataset_export.export_sequence_dataset(
            self.seq_dir,
            "run_a",
            allowed_root=allowed_root,
            min_rating=4,
            overwrite=True,
        )
        self.assertEqual(res2["sample_count"], 3)

    def test_atomic_staging_leaves_no_partial_bundle_on_error(self):
        out_dir = os.path.join(self.tmp.name, "exports", "atomic_fail")
        with mock.patch.object(dataset_export, "_link_or_copy", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                dataset_export.export_sequence_dataset(self.seq_dir, out_dir, min_rating=4)
        self.assertFalse(os.path.exists(out_dir))
        exports_parent = os.path.dirname(out_dir)
        self.assertEqual(os.listdir(exports_parent), [])

    def test_export_project_dataset_acquires_sequence_read_lock(self):
        datasets_dir = os.path.join(self.tmp.name, "h3_datasets")
        lock_events: list[tuple[str, str]] = []

        @contextlib.contextmanager
        def _fake_read_lock(folder: str):
            lock_events.append(("enter", folder))
            try:
                yield
            finally:
                lock_events.append(("exit", folder))

        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: {
                "id": pid,
                "title": self.project_meta["title"],
                "sequence": "demo_seq",
                "revision": 7,
                "timeline": self.timeline,
            },
        )
        fake_nodes = types.SimpleNamespace(
            sequences_root=lambda: os.path.join(self.tmp.name, "h3_sequences"),
            sequence_read_lock=_fake_read_lock,
        )
        fake_store = types.SimpleNamespace(
            sequence_dir=lambda root, name: os.path.join(root, name),
        )
        fake_folder_paths = types.SimpleNamespace(
            get_output_directory=lambda: self.tmp.name,
        )

        import h3_continuity

        with mock.patch.dict(
            sys.modules,
            {
                "folder_paths": fake_folder_paths,
                "h3_continuity.project_store": fake_project_store,
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.store": fake_store,
            },
        ), mock.patch.object(
            h3_continuity, "project_store", fake_project_store, create=True
        ), mock.patch.object(
            h3_continuity, "nodes", fake_nodes, create=True
        ), mock.patch.object(
            h3_continuity, "store", fake_store, create=True
        ):
            res = dataset_export.export_project_dataset(
                "proj_demo",
                output_dir="curated_v1",
                min_rating=4,
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["sample_count"], 3)
        self.assertEqual(res["output_dir"], os.path.realpath(os.path.join(datasets_dir, "curated_v1")))
        self.assertEqual(lock_events, [("enter", self.seq_dir), ("exit", self.seq_dir)])

    def test_cli_produces_identical_bundle_and_manifest(self):
        proj_json_path = os.path.join(self.tmp.name, "project.json")
        with open(proj_json_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "format": "h3c-project-json",
                    "version": 1,
                    "metadata": {
                        "source_id": self.project_meta["id"],
                        "title": self.project_meta["title"],
                        "sequence": self.project_meta["sequence"],
                        "revision": self.project_meta["revision"],
                    },
                    "timeline": self.timeline,
                },
                handle,
            )

        api_out = os.path.join(self.tmp.name, "exports", "via_api")
        cli_out = os.path.join(self.tmp.name, "exports", "via_cli")

        dataset_export.export_sequence_dataset(
            self.seq_dir,
            api_out,
            project_metadata=self.project_meta,
            timeline=self.timeline,
            min_rating=4,
            required_tags=["keeper"],
            link_mode="copy",
        )

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(repo_root, "tools", "export_dataset.py"),
                "--sequence-dir",
                self.seq_dir,
                "--project-json",
                proj_json_path,
                "--output",
                cli_out,
                "--min-rating",
                "4",
                "--require-tag",
                "keeper",
                "--link-mode",
                "copy",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        cli_summary = json.loads(proc.stdout)
        self.assertTrue(cli_summary["ok"])
        self.assertEqual(cli_summary["sample_count"], 3)

        # Deterministic manifest.jsonl must be byte-for-byte identical
        with open(os.path.join(api_out, "manifest.jsonl"), encoding="utf-8") as f1, open(
            os.path.join(cli_out, "manifest.jsonl"), encoding="utf-8"
        ) as f2:
            self.assertEqual(f1.read(), f2.read())

        self.assertEqual(
            sorted(os.listdir(os.path.join(api_out, "samples"))),
            sorted(os.listdir(os.path.join(cli_out, "samples"))),
        )

    def test_render_time_prompt_precedence_and_prompt_spec_divergence(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "prompt_seq")
        os.makedirs(seq_dir, exist_ok=True)

        current_spec = _sample_prompt_spec()
        compiled_current = prompt_spec.compile_prompt_spec(prompt_spec.validate_prompt_spec(current_spec))
        recorded_spec = {
            "version": 1,
            "advanced": False,
            "mode": "base",
            "shots": [
                {
                    "number": 1,
                    "subject_state": {"summary": "A cellist tuning in a sunlit attic"},
                }
            ],
        }
        compiled_recorded = prompt_spec.compile_prompt_spec(prompt_spec.validate_prompt_spec(recorded_spec))

        timeline = {
            "version": 1,
            "boxes": [
                {
                    "id": "b1",
                    "frames": 81,
                    "seed": 111,
                    "prompt_spec": current_spec,
                    "prompt": "Edited newer timeline prompt.",
                }
            ],
        }

        # Active segment whose description matches the compiled current prompt_spec
        seg_matching = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": compiled_current,
            "created": "2026-11-05T10:00:00",
            "timeline": {"box": "b1", "seed": 111},
        }
        manifest = {"version": 1, "name": "prompt_seq", "segments": [seg_matching], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg_matching)

        # Archived take 1: rendered before box prompt was edited -> description differs from current timeline
        take_diverged = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Original render-time violinist caption before edit.",
            "created": "2026-11-05T09:58:00",
            "timeline": {"box": "b1", "seed": 100},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T09-58-00", "seg_0001.safetensors"),
            take_diverged,
        )

        # Archived take 2: has its own recorded timeline.prompt_spec
        take_recorded_spec = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Fallback description ignored because timeline.prompt_spec exists.",
            "created": "2026-11-05T09:59:00",
            "timeline": {"box": "b1", "seed": 101, "prompt_spec": recorded_spec},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T09-59-00", "seg_0001.safetensors"),
            take_recorded_spec,
        )

        out_dir = os.path.join(self.tmp.name, "exports", "prompt_precedence")
        res = dataset_export.export_sequence_dataset(seq_dir, out_dir, timeline=timeline)
        self.assertEqual(res["sample_count"], 3)
        by_created = {rec["created"]: rec for rec in self._read_jsonl(res["manifest_path"])}

        # Matching active segment keeps current prompt_spec
        self.assertEqual(by_created["2026-11-05T10:00:00"]["prompt"], compiled_current)
        self.assertEqual(
            by_created["2026-11-05T10:00:00"]["prompt_spec"],
            prompt_spec.validate_prompt_spec(current_spec),
        )

        # Diverged archived take preserves render-time description and omits newer prompt_spec
        self.assertEqual(
            by_created["2026-11-05T09:58:00"]["prompt"],
            "Original render-time violinist caption before edit.",
        )
        self.assertNotIn("prompt_spec", by_created["2026-11-05T09:58:00"])

        # Recorded timeline.prompt_spec wins over both description and current timeline
        self.assertEqual(by_created["2026-11-05T09:59:00"]["prompt"], compiled_recorded)
        self.assertEqual(
            by_created["2026-11-05T09:59:00"]["prompt_spec"],
            prompt_spec.validate_prompt_spec(recorded_spec),
        )

    def test_malformed_and_legacy_prompt_spec_fall_back_across_all_branches(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "legacy_prompt_seq")
        os.makedirs(seq_dir, exist_ok=True)

        legacy_spec = {
            "version": 1,
            "legacy_unknown_key": "deprecated",
            "shots": [{"number": 1, "subject_state": {"summary": "Legacy shot"}}],
        }
        invalid_version_spec = {
            "version": 99,
            "shots": [{"number": 1, "subject_state": {"summary": "Future version"}}],
        }
        non_iterable_speakers_spec = {
            "version": 1,
            "shots": [{"dialogue": [{"speakers": 1, "text": "hi"}]}],
        }
        valid_spec = _sample_prompt_spec()
        compiled_valid = prompt_spec.compile_prompt_spec(prompt_spec.validate_prompt_spec(valid_spec))

        timeline = {
            "version": 1,
            "boxes": [
                {
                    "id": "b_branch1",
                    "frames": 81,
                    "seed": 1,
                    "prompt_spec": legacy_spec,
                    "prompt": "Box fallback for branch 1",
                },
                {
                    "id": "b_branch2",
                    "frames": 81,
                    "seed": 2,
                    "prompt_spec": legacy_spec,
                    "prompt": "Newer box prompt ignored in branch 2",
                },
                {
                    "id": "b_branch3_legacy",
                    "frames": 81,
                    "seed": 3,
                    "prompt_spec": legacy_spec,
                    "prompt": "Branch 3 box plain-text fallback.",
                },
                {
                    "id": "b_branch3_empty",
                    "frames": 81,
                    "seed": 4,
                    "prompt_spec": ["not", "a", "dict"],
                    "prompt": "   ",
                },
                {
                    "id": "b_valid",
                    "frames": 81,
                    "seed": 5,
                    "prompt_spec": valid_spec,
                    "prompt": "Ignored when valid spec compiles",
                },
            ],
        }

        segments = [
            # Branch 1: malformed legacy dict on entry falls back to timeline.prompt
            {
                "index": 1,
                "stem": "seg_0001",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "description": "Description lower priority than timeline.prompt",
                "created": "2026-11-06T01:00:00",
                "timeline": {
                    "box": "b_branch1",
                    "seed": 1,
                    "prompt_spec": legacy_spec,
                    "prompt": "Recorded timeline.prompt fallback.",
                },
            },
            # Branch 1: non-dict prompt_spec on entry falls back to description
            {
                "index": 2,
                "stem": "seg_0002",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "description": "Recorded description fallback for non-dict spec.",
                "created": "2026-11-06T02:00:00",
                "timeline": {
                    "box": "b_branch1",
                    "seed": 2,
                    "prompt_spec": "not-a-dict",
                },
            },
            # Branch 2: recorded text with malformed box prompt_spec keeps recorded text
            {
                "index": 3,
                "stem": "seg_0003",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "description": "Branch 2 recorded caption.",
                "created": "2026-11-06T03:00:00",
                "timeline": {"box": "b_branch2", "seed": 3},
            },
            # Branch 3: no recorded text, malformed box prompt_spec falls back to box prompt
            {
                "index": 4,
                "stem": "seg_0004",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "created": "2026-11-06T04:00:00",
                "timeline": {"box": "b_branch3_legacy", "seed": 4},
            },
            # Branch 3: no recorded text, non-dict box prompt_spec + empty box prompt -> ("", None)
            {
                "index": 5,
                "stem": "seg_0005",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "created": "2026-11-06T05:00:00",
                "timeline": {"box": "b_branch3_empty", "seed": 5, "prompt_spec": invalid_version_spec},
            },
            # Control: valid prompt_spec still compiles and attaches validated spec
            {
                "index": 6,
                "stem": "seg_0006",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "created": "2026-11-06T06:00:00",
                "timeline": {"box": "b_valid", "seed": 6},
            },
            # Branch 1: non-iterable truthy dialogue[].speakers raises TypeError in validate_prompt_spec
            {
                "index": 7,
                "stem": "seg_0007",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "description": "Description lower priority than timeline.prompt",
                "created": "2026-11-06T07:00:00",
                "timeline": {
                    "box": "b_branch1",
                    "seed": 7,
                    "prompt_spec": non_iterable_speakers_spec,
                    "prompt": "Fallback for non-iterable dialogue speakers.",
                },
            },
        ]

        manifest = {"version": 1, "name": "legacy_prompt_seq", "segments": segments, "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for seg in segments:
            _write_fake_safetensors(os.path.join(seq_dir, f"{seg['stem']}.safetensors"), seg)

        out_dir = os.path.join(self.tmp.name, "exports", "legacy_prompt_fallback")
        res = dataset_export.export_sequence_dataset(seq_dir, out_dir, timeline=timeline)
        self.assertEqual(res["sample_count"], 7)
        by_created = {rec["created"]: rec for rec in self._read_jsonl(res["manifest_path"])}

        self.assertEqual(by_created["2026-11-06T01:00:00"]["prompt"], "Recorded timeline.prompt fallback.")
        self.assertNotIn("prompt_spec", by_created["2026-11-06T01:00:00"])

        self.assertEqual(
            by_created["2026-11-06T02:00:00"]["prompt"],
            "Recorded description fallback for non-dict spec.",
        )
        self.assertNotIn("prompt_spec", by_created["2026-11-06T02:00:00"])

        self.assertEqual(by_created["2026-11-06T03:00:00"]["prompt"], "Branch 2 recorded caption.")
        self.assertNotIn("prompt_spec", by_created["2026-11-06T03:00:00"])

        self.assertEqual(by_created["2026-11-06T04:00:00"]["prompt"], "Branch 3 box plain-text fallback.")
        self.assertNotIn("prompt_spec", by_created["2026-11-06T04:00:00"])

        self.assertEqual(by_created["2026-11-06T05:00:00"]["prompt"], "")
        self.assertNotIn("prompt_spec", by_created["2026-11-06T05:00:00"])

        self.assertEqual(by_created["2026-11-06T06:00:00"]["prompt"], compiled_valid)
        self.assertEqual(
            by_created["2026-11-06T06:00:00"]["prompt_spec"],
            prompt_spec.validate_prompt_spec(valid_spec),
        )

        self.assertEqual(
            by_created["2026-11-06T07:00:00"]["prompt"],
            "Fallback for non-iterable dialogue speakers.",
        )
        self.assertNotIn("prompt_spec", by_created["2026-11-06T07:00:00"])

    def test_pass2_lineage_parent_promotion_guards_malformed_prompt_spec(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "legacy_lineage_seq")
        os.makedirs(seq_dir, exist_ok=True)

        legacy_spec = {
            "version": 1,
            "deprecated_camera_rig": "handheld",
            "shots": [{"number": 1, "subject_state": {"summary": "Legacy parent"}}],
        }
        timeline = {
            "version": 1,
            "boxes": [
                {
                    "id": "b_parent_entry",
                    "frames": 81,
                    "seed": 10,
                    "prompt": "Box fallback for parent 1",
                },
                {
                    "id": "b_parent_box",
                    "frames": 81,
                    "seed": 20,
                    "prompt_spec": legacy_spec,
                    "prompt": "Parent 2 box text fallback.",
                },
                {"id": "b_child1", "frames": 81, "seed": 11, "prompt": "Child 1 prompt."},
                {"id": "b_child2", "frames": 81, "seed": 21, "prompt": "Child 2 prompt."},
            ],
        }

        # Archived unrated parent 1: malformed entry timeline.prompt_spec (Branch 1)
        parent1 = {
            "index": 1,
            "stem": "seg_0001_old",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Archived parent 1 fallback caption.",
            "created": "2026-11-07T01:00:00",
            "timeline": {"box": "b_parent_entry", "seed": 10, "prompt_spec": legacy_spec},
        }
        # Active unrated parent 2: no recorded caption, malformed box prompt_spec (Branch 3)
        parent2 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-07T02:00:00",
            "timeline": {"box": "b_parent_box", "seed": 20},
        }
        child1 = {
            "index": 3,
            "stem": "seg_0003",
            "frames": 97,
            "context_frames": 16,
            "played": 81,
            "description": "Child 1 prompt.",
            "created": "2026-11-07T01:05:00",
            "carried_from": "2026-11-07T01:00:00",
            "timeline": {"box": "b_child1", "seed": 11},
        }
        child2 = {
            "index": 4,
            "stem": "seg_0004",
            "frames": 97,
            "context_frames": 16,
            "played": 81,
            "description": "Child 2 prompt.",
            "created": "2026-11-07T02:05:00",
            "carried_from": "2026-11-07T02:00:00",
            "timeline": {"box": "b_child2", "seed": 21},
        }

        manifest = {
            "version": 1,
            "name": "legacy_lineage_seq",
            "segments": [parent2, child1, child2],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for seg in (parent2, child1, child2):
            _write_fake_safetensors(os.path.join(seq_dir, f"{seg['stem']}.safetensors"), seg)
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-07T01-00-00", "seg_0001_old.safetensors"),
            parent1,
        )

        marks = {
            "version": 1,
            "takes": {
                "2026-11-07T01:05:00": {"rating": 5, "tag": "keeper"},
                "2026-11-07T02:05:00": {"rating": 5, "tag": "keeper"},
            },
        }
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(marks, handle)

        out_dir = os.path.join(self.tmp.name, "exports", "legacy_lineage")
        res = dataset_export.export_sequence_dataset(
            seq_dir,
            out_dir,
            timeline=timeline,
            min_rating=4,
            include_lineage_parents=True,
        )
        self.assertEqual(res["sample_count"], 4)
        by_created = {rec["created"]: rec for rec in self._read_jsonl(res["manifest_path"])}

        self.assertEqual(by_created["2026-11-07T01:00:00"]["sample_role"], "lineage_parent")
        self.assertEqual(by_created["2026-11-07T01:00:00"]["prompt"], "Archived parent 1 fallback caption.")
        self.assertNotIn("prompt_spec", by_created["2026-11-07T01:00:00"])

        self.assertEqual(by_created["2026-11-07T02:00:00"]["sample_role"], "lineage_parent")
        self.assertEqual(by_created["2026-11-07T02:00:00"]["prompt"], "Parent 2 box text fallback.")
        self.assertNotIn("prompt_spec", by_created["2026-11-07T02:00:00"])

    def test_corrupt_truncated_and_videoless_safetensors_rejected(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "corrupt_seq")
        os.makedirs(seq_dir, exist_ok=True)

        seg_ok = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T11:00:00",
            "timeline": {"box": "b1", "seed": 1},
        }
        seg_corrupt = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T11:01:00",
            "timeline": {"box": "b2", "seed": 2},
        }
        seg_trunc_payload = {
            "index": 3,
            "stem": "seg_0003",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T11:02:00",
            "timeline": {"box": "b3", "seed": 3},
        }
        seg_no_video = {
            "index": 4,
            "stem": "seg_0004",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T11:03:00",
            "timeline": {"box": "b4", "seed": 4},
        }
        manifest = {
            "version": 1,
            "name": "corrupt_seq",
            "segments": [seg_ok, seg_corrupt, seg_trunc_payload, seg_no_video],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)

        # Valid active segment
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg_ok)

        # Corrupt active segment (invalid header bytes)
        with open(os.path.join(seq_dir, "seg_0002.safetensors"), "wb") as handle:
            handle.write(b"\x10\x00\x00\x00\x00\x00\x00\x00not-valid-json!!")

        # Active segment with valid JSON header but truncated tensor payload (offset out of bounds)
        bad_header = json.dumps(
            {
                "__metadata__": {"h3c": json.dumps(seg_trunc_payload)},
                "video": {"dtype": "U8", "shape": [1024], "data_offsets": [0, 1024]},
            },
            separators=(",", ":"),
        ).encode("utf-8")
        with open(os.path.join(seq_dir, "seg_0003.safetensors"), "wb") as handle:
            handle.write(struct.pack("<Q", len(bad_header)))
            handle.write(bad_header)
            handle.write(b"\x00" * 16)  # shorter than 1024

        # Active segment with valid header/offsets but missing "video" tensor
        _write_fake_safetensors(
            os.path.join(seq_dir, "seg_0004.safetensors"),
            seg_no_video,
            tensors={"audio": b"\x01" * 8},
        )

        # Corrupt archived take (truncated header)
        take_corrupt_dir = os.path.join(seq_dir, "takes", "2026-11-05T10-58-00")
        os.makedirs(take_corrupt_dir, exist_ok=True)
        with open(os.path.join(take_corrupt_dir, "seg_0001.safetensors"), "wb") as handle:
            handle.write(b"\xff\x00\x00")

        # Video-less archived take
        take_no_video = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T10-59-00",
            "timeline": {"box": "b1", "seed": 9},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T10-59-00", "seg_0001.safetensors"),
            take_no_video,
            tensors={"audio": b"\x02" * 8},
        )

        out_dir = os.path.join(self.tmp.name, "exports", "corrupt_check")
        res = dataset_export.export_sequence_dataset(seq_dir, out_dir)
        self.assertEqual(res["sample_count"], 1)
        self.assertEqual(res["skipped_count"], 5)

        records = self._read_jsonl(res["manifest_path"])
        self.assertEqual([r["created"] for r in records], ["2026-11-05T11:00:00"])
        self.assertEqual(os.listdir(os.path.join(out_dir, "samples")), ["0001_seg_0001.safetensors"])

        with open(res["metadata_path"], encoding="utf-8") as handle:
            meta = json.load(handle)
        skipped_by_key = {
            (item["source"], item["source_folder"], item["stem"]): item["reason"]
            for item in meta["skipped"]
        }
        self.assertEqual(skipped_by_key[("active", "", "seg_0002")], "invalid_safetensors_header")
        self.assertEqual(skipped_by_key[("active", "", "seg_0003")], "invalid_safetensors_header")
        self.assertEqual(skipped_by_key[("active", "", "seg_0004")], "missing_video_tensor")
        self.assertEqual(
            skipped_by_key[("take", "takes/2026-11-05T10-58-00", None)],
            "invalid_safetensors_header",
        )
        self.assertEqual(
            skipped_by_key[("take", "takes/2026-11-05T10-59-00", "seg_0001")],
            "missing_video_tensor",
        )

    def test_take_kind_filtering_and_partial_patch_exclusion(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "kinds_seq")
        os.makedirs(seq_dir, exist_ok=True)

        seg_box = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Box clip",
            "created": "2026-11-05T12:00:00",
            "timeline": {"box": "b1", "seed": 1},
        }
        manifest = {"version": 1, "name": "kinds_seq", "segments": [seg_box], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg_box)

        take_layer = {
            "index": 1,
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Layer clip",
            "created": "2026-11-05T12:01:00",
            "timeline": {"box": "b1", "layer": "l1", "seed": 2},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-01-00", "layer_l1.safetensors"),
            take_layer,
        )

        take_bridge = {
            "box": "b2",
            "stem": "bridge@b2",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "trim_start_frames": 2,
            "description": "Bridge clip",
            "created": "2026-11-05T12:02:00",
            "timeline": {"bridge": "b2", "seed": 3},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-02-00", "bridge@b2.safetensors"),
            take_bridge,
        )

        take_patch_full = {
            "patch": "p_full",
            "box": "b1",
            "stem": "patch_p_full",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "latent_is_full_clip": True,
            "description": "Full clip patch",
            "created": "2026-11-05T12:03:00",
            "timeline": {"box": "b1", "patch": "p_full", "seed": 4},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-03-00", "patch_p_full.safetensors"),
            take_patch_full,
        )

        take_patch_partial = {
            "patch": "p_partial",
            "box": "b1",
            "stem": "patch_p_partial",
            "frames": 33,
            "context_frames": 8,
            "played": 81,
            "latent_is_full_clip": False,
            "description": "Partial window patch",
            "created": "2026-11-05T12:04:00",
            "timeline": {"box": "b1", "patch": "p_partial", "seed": 5},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-04-00", "patch_p_partial.safetensors"),
            take_patch_partial,
        )

        # Default export: only box and layer; bridge & full patch -> excluded_kind; partial patch -> partial_patch_latent
        out_default = os.path.join(self.tmp.name, "exports", "kinds_default")
        res_default = dataset_export.export_sequence_dataset(seq_dir, out_default)
        self.assertEqual(res_default["sample_count"], 2)
        default_records = self._read_jsonl(res_default["manifest_path"])
        self.assertEqual([(r["kind"], r["latent_is_full_clip"]) for r in default_records], [("box", True), ("layer", True)])
        skip_map = {item["stem"]: item["reason"] for item in res_default["skipped"]}
        self.assertEqual(
            skip_map,
            {
                "bridge@b2": "excluded_kind",
                "patch_p_full": "excluded_kind",
                "patch_p_partial": "partial_patch_latent",
            },
        )

        # Opting into bridge & patch without partial patches still skips partial_patch_latent
        out_full_patch = os.path.join(self.tmp.name, "exports", "kinds_full_patch")
        res_full_patch = dataset_export.export_sequence_dataset(
            seq_dir,
            out_full_patch,
            include_kinds=["box", "layer", "bridge", "patch"],
        )
        self.assertEqual(res_full_patch["sample_count"], 4)
        self.assertEqual(
            [item["reason"] for item in res_full_patch["skipped"]],
            ["partial_patch_latent"],
        )

        # Opting into all kinds + partial patches exports all 5 and records latent_is_full_clip=False
        out_all = os.path.join(self.tmp.name, "exports", "kinds_all")
        res_all = dataset_export.export_sequence_dataset(
            seq_dir,
            out_all,
            include_kinds=["box", "layer", "bridge", "patch"],
            include_partial_patches=True,
        )
        self.assertEqual(res_all["sample_count"], 5)
        by_stem = {r["stem"]: r for r in self._read_jsonl(res_all["manifest_path"])}
        self.assertEqual(by_stem["bridge@b2"]["kind"], "bridge")
        self.assertEqual(by_stem["patch_p_full"]["kind"], "patch")
        self.assertTrue(by_stem["patch_p_full"]["latent_is_full_clip"])
        self.assertEqual(by_stem["patch_p_partial"]["kind"], "patch")
        self.assertFalse(by_stem["patch_p_partial"]["latent_is_full_clip"])

        # CLI forwards --include-kind and --include-partial-patches identically
        cli_out = os.path.join(self.tmp.name, "exports", "kinds_cli")
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(repo_root, "tools", "export_dataset.py"),
                "--sequence-dir",
                seq_dir,
                "--output",
                cli_out,
                "--include-kind",
                "box",
                "--include-kind",
                "bridge",
                "--include-kind",
                "patch",
                "--include-partial-patches",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        cli_summary = json.loads(proc.stdout)
        self.assertEqual(cli_summary["sample_count"], 4)

        # Invalid include_kinds rejected
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(seq_dir, os.path.join(self.tmp.name, "exports", "bad_kind"), include_kinds=["invalid"])
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(seq_dir, os.path.join(self.tmp.name, "exports", "empty_kind"), include_kinds=[])

    def test_is_full_clip_latent_helper_explicit_and_legacy_inference(self):
        # Explicit booleans take precedence, even when partial window metadata is present (spliced patch)
        self.assertIs(
            dataset_export._entry_latent_is_full_clip(
                {
                    "latent_is_full_clip": True,
                    "patch_window": {"is_full_clip": False},
                    "patch_origin_frame": 34,
                }
            ),
            True,
        )
        self.assertIs(dataset_export._entry_latent_is_full_clip({"latent_is_full_clip": False}), False)

        # Legacy entries without latent_is_full_clip infer partial status from window dicts and origin frame
        self.assertIs(dataset_export._entry_latent_is_full_clip({"patch_window": {"is_full_clip": False}}), False)
        self.assertIs(dataset_export._entry_latent_is_full_clip({"audio_window": {"is_full_clip": False}}), False)
        self.assertIs(
            dataset_export._entry_latent_is_full_clip({"timeline": {"patch_window": {"is_full_clip": False}}}),
            False,
        )
        self.assertIs(
            dataset_export._entry_latent_is_full_clip({"timeline": {"audio_window": {"is_full_clip": False}}}),
            False,
        )
        self.assertIs(dataset_export._entry_latent_is_full_clip({"patch_origin_frame": 17}), False)

        # Full-clip boxes, layers, bridges, and full-window patches resolve to True
        self.assertIs(dataset_export._entry_latent_is_full_clip({"timeline": {"box": "b1"}}), True)
        self.assertIs(
            dataset_export._entry_latent_is_full_clip(
                {"patch_window": {"is_full_clip": True}, "patch_origin_frame": 0}
            ),
            True,
        )

    def test_legacy_unspliced_partial_patches_filtered_and_labeled_accurately(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "legacy_patches_seq")
        os.makedirs(seq_dir, exist_ok=True)

        # 1. Legacy unspliced partial patch (no latent_is_full_clip key, patch_window.is_full_clip=False, origin > 0)
        patch_legacy_unspliced = {
            "patch": "p_legacy_partial",
            "box": "b1",
            "stem": "patch_legacy_partial",
            "frames": 35,
            "context_frames": 0,
            "patch_origin_frame": 34,
            "patch_window": {"is_full_clip": False, "output_start_l": 34, "context_frames": 0},
            "description": "Legacy unspliced partial patch",
            "created": "2026-11-05T12:10:00",
            "timeline": {
                "box": "b1",
                "patch": "p_legacy_partial",
                "patch_window": {"is_full_clip": False, "output_start_l": 34, "context_frames": 0},
            },
        }
        # 2. Legacy partial patch with partial marker only inside timeline.audio_window
        patch_legacy_audio_partial = {
            "patch": "p_legacy_audio",
            "box": "b1",
            "stem": "patch_legacy_audio",
            "frames": 35,
            "context_frames": 0,
            "description": "Legacy partial audio window patch",
            "created": "2026-11-05T12:11:00",
            "timeline": {
                "box": "b1",
                "patch": "p_legacy_audio",
                "audio_window": {"is_full_clip": False, "output_start_l": 17},
            },
        }
        # 3. Spliced partial patch with explicit latent_is_full_clip=True despite partial patch_window & origin > 0
        patch_spliced = {
            "patch": "p_spliced",
            "box": "b1",
            "stem": "patch_spliced",
            "frames": 35,
            "context_frames": 0,
            "played": 81,
            "patch_origin_frame": 34,
            "latent_is_full_clip": True,
            "patch_window": {"is_full_clip": False, "output_start_l": 34, "context_frames": 0},
            "description": "Spliced full-clip patch",
            "created": "2026-11-05T12:12:00",
            "timeline": {"box": "b1", "patch": "p_spliced"},
        }
        # 4. Full-window patch without explicit latent_is_full_clip
        patch_full_window = {
            "patch": "p_full_win",
            "box": "b1",
            "stem": "patch_full_win",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "patch_window": {"is_full_clip": True, "output_start_l": 0, "context_frames": 0},
            "description": "Full-window patch",
            "created": "2026-11-05T12:13:00",
            "timeline": {"box": "b1", "patch": "p_full_win"},
        }

        patches = [
            ("2026-11-05T12-10-00", patch_legacy_unspliced),
            ("2026-11-05T12-11-00", patch_legacy_audio_partial),
            ("2026-11-05T12-12-00", patch_spliced),
            ("2026-11-05T12-13-00", patch_full_window),
        ]
        manifest = {"version": 1, "name": "legacy_patches_seq", "segments": [], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for take_dir_name, p_entry in patches:
            _write_fake_safetensors(
                os.path.join(seq_dir, "takes", take_dir_name, f"{p_entry['stem']}.safetensors"),
                p_entry,
            )

        # With include_partial_patches=False, only spliced and full-window patches are admitted
        out_strict = os.path.join(self.tmp.name, "exports", "legacy_patches_strict")
        res_strict = dataset_export.export_sequence_dataset(
            seq_dir,
            out_strict,
            include_kinds=("patch",),
            include_partial_patches=False,
        )
        self.assertEqual(res_strict["sample_count"], 2)
        strict_records = {r["stem"]: r for r in self._read_jsonl(res_strict["manifest_path"])}
        self.assertEqual(set(strict_records.keys()), {"patch_spliced", "patch_full_win"})
        self.assertIs(strict_records["patch_spliced"]["latent_is_full_clip"], True)
        self.assertIs(strict_records["patch_full_win"]["latent_is_full_clip"], True)
        skip_map = {item["stem"]: item["reason"] for item in res_strict["skipped"]}
        self.assertEqual(
            skip_map,
            {
                "patch_legacy_partial": "partial_patch_latent",
                "patch_legacy_audio": "partial_patch_latent",
            },
        )

        # With include_partial_patches=True, all 4 export with accurate latent_is_full_clip booleans
        out_all = os.path.join(self.tmp.name, "exports", "legacy_patches_all")
        res_all = dataset_export.export_sequence_dataset(
            seq_dir,
            out_all,
            include_kinds=("patch",),
            include_partial_patches=True,
        )
        self.assertEqual(res_all["sample_count"], 4)
        self.assertEqual(res_all["skipped_count"], 0)
        all_records = {r["stem"]: r for r in self._read_jsonl(res_all["manifest_path"])}
        self.assertIs(all_records["patch_legacy_partial"]["latent_is_full_clip"], False)
        self.assertIs(all_records["patch_legacy_audio"]["latent_is_full_clip"], False)
        self.assertIs(all_records["patch_spliced"]["latent_is_full_clip"], True)
        self.assertIs(all_records["patch_full_win"]["latent_is_full_clip"], True)

    def test_pass2_lineage_parent_excludes_legacy_partial_patch_unless_allowed(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "lineage_partial_seq")
        os.makedirs(seq_dir, exist_ok=True)

        # Active continuation clip referencing an archived legacy unspliced partial patch take
        seg_child = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 97,
            "context_frames": 16,
            "played": 81,
            "carried_from": "2026-11-05T12:20:00",
            "description": "Continuation from legacy partial patch",
            "created": "2026-11-05T12:21:00",
            "timeline": {"box": "b2", "seed": 22},
        }
        manifest = {"version": 1, "name": "lineage_partial_seq", "segments": [seg_child], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0002.safetensors"), seg_child)

        # Archived legacy unspliced partial patch take (omits latent_is_full_clip; skipped in Pass 1 via active_only)
        take_legacy_partial = {
            "patch": "p_archived_partial",
            "box": "b1",
            "stem": "patch_archived_partial",
            "frames": 35,
            "context_frames": 0,
            "patch_origin_frame": 34,
            "patch_window": {"is_full_clip": False, "output_start_l": 34, "context_frames": 0},
            "description": "Archived legacy unspliced partial patch",
            "created": "2026-11-05T12:20:00",
            "timeline": {"box": "b1", "patch": "p_archived_partial"},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-20-00", "patch_archived_partial.safetensors"),
            take_legacy_partial,
        )

        # With active_only=True and include_partial_patches=False, Pass 2 must NOT promote the legacy partial patch
        out_strict = os.path.join(self.tmp.name, "exports", "lineage_partial_strict")
        res_strict = dataset_export.export_sequence_dataset(
            seq_dir,
            out_strict,
            active_only=True,
            include_lineage_parents=True,
            include_kinds=("box", "patch"),
            include_partial_patches=False,
        )
        self.assertEqual(res_strict["sample_count"], 1)
        self.assertEqual(res_strict["lineage_parent_count"], 0)
        self.assertEqual(res_strict["orphaned_continuation_count"], 1)
        strict_records = self._read_jsonl(res_strict["manifest_path"])
        self.assertEqual([r["stem"] for r in strict_records], ["seg_0002"])

        # With include_partial_patches=True, Pass 2 promotes the parent with latent_is_full_clip=False
        out_allowed = os.path.join(self.tmp.name, "exports", "lineage_partial_allowed")
        res_allowed = dataset_export.export_sequence_dataset(
            seq_dir,
            out_allowed,
            active_only=True,
            include_lineage_parents=True,
            include_kinds=("box", "patch"),
            include_partial_patches=True,
        )
        self.assertEqual(res_allowed["sample_count"], 2)
        self.assertEqual(res_allowed["lineage_parent_count"], 1)
        self.assertEqual(res_allowed["orphaned_continuation_count"], 0)
        by_stem = {r["stem"]: r for r in self._read_jsonl(res_allowed["manifest_path"])}
        self.assertEqual(by_stem["patch_archived_partial"]["sample_role"], "lineage_parent")
        self.assertIs(by_stem["patch_archived_partial"]["latent_is_full_clip"], False)

    def test_active_manifest_arrays_exported_and_excluded_kinds_accounted(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "active_arrays_seq")
        os.makedirs(seq_dir, exist_ok=True)

        seg_box = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Active box clip",
            "created": "2026-11-06T10:00:00",
            "timeline": {"box": "b1", "seed": 11},
        }
        active_layer = {
            "layer": "l1",
            "box": "b1",
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Active layer clip",
            "created": "2026-11-06T10:01:00",
            "timeline": {"box": "b1", "layer": "l1", "seed": 12},
        }
        active_bridge = {
            "box": "b2",
            "stem": "bridge@b2",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "trim_start_frames": 2,
            "description": "Active bridge clip",
            "created": "2026-11-06T10:02:00",
            "timeline": {"bridge": "b2", "seed": 13},
        }
        active_patch_full = {
            "patch": "p_full",
            "box": "b1",
            "stem": "patch_p_full",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "latent_is_full_clip": True,
            "description": "Active full patch",
            "created": "2026-11-06T10:03:00",
            "timeline": {"box": "b1", "patch": "p_full", "seed": 14},
        }
        active_patch_partial = {
            "patch": "p_partial",
            "box": "b1",
            "stem": "patch_p_partial",
            "frames": 33,
            "context_frames": 8,
            "played": 81,
            "latent_is_full_clip": False,
            "description": "Active partial patch",
            "created": "2026-11-06T10:04:00",
            "timeline": {"box": "b1", "patch": "p_partial", "seed": 15},
        }
        manifest = {
            "version": 1,
            "name": "active_arrays_seq",
            "segments": [seg_box],
            "layers": [active_layer],
            "bridges": [active_bridge],
            "patches": [active_patch_full, active_patch_partial],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)

        for entry in (seg_box, active_layer, active_bridge, active_patch_full, active_patch_partial):
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        archived_layer = {
            "layer": "l1",
            "box": "b1",
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Archived layer take",
            "created": "2026-11-06T09:55:00",
            "timeline": {"box": "b1", "layer": "l1", "seed": 10},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-06T09-55-00", "layer_l1.safetensors"),
            archived_layer,
        )

        marks = {
            "version": 1,
            "takes": {
                "2026-11-06T10:00:00": {"rating": 5, "tag": "keeper"},
                "2026-11-06T10:01:00": {"rating": 4, "tag": "keeper"},
                "2026-11-06T10:02:00": {"rating": 5, "tag": "keeper"},
                "2026-11-06T10:03:00": {"rating": 5, "tag": "keeper"},
                "2026-11-06T10:04:00": {"rating": 5, "tag": "keeper"},
                "2026-11-06T09:55:00": {"rating": 4, "tag": "keeper"},
            },
        }
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(marks, handle)

        # 1. Default export (box, layer) matches active box + active layer + archived layer,
        # and reports active bridge & active full patch as excluded_kind.
        out_default = os.path.join(self.tmp.name, "exports", "active_default")
        res_default = dataset_export.export_sequence_dataset(
            seq_dir,
            out_default,
            min_rating=4,
            required_tags=["keeper"],
        )
        self.assertEqual(res_default["sample_count"], 3)
        default_records = self._read_jsonl(res_default["manifest_path"])
        self.assertEqual(
            [(r["source"], r["stem"], r["kind"], r["box_id"], r["layer_id"]) for r in default_records],
            [
                ("active", "seg_0001", "box", "b1", None),
                ("active", "layer_l1", "layer", "b1", "l1"),
                ("take", "layer_l1", "layer", "b1", "l1"),
            ],
        )
        skipped_by_stem = {item["stem"]: item for item in res_default["skipped"]}
        self.assertEqual(set(skipped_by_stem), {"bridge@b2", "patch_p_full", "patch_p_partial"})
        self.assertEqual(skipped_by_stem["bridge@b2"]["reason"], "excluded_kind")
        self.assertEqual(skipped_by_stem["bridge@b2"]["source"], "active")
        self.assertEqual(skipped_by_stem["bridge@b2"]["kind"], "bridge")
        self.assertEqual(skipped_by_stem["bridge@b2"]["box_id"], "b2")
        self.assertEqual(skipped_by_stem["patch_p_full"]["reason"], "excluded_kind")
        self.assertEqual(skipped_by_stem["patch_p_full"]["source"], "active")
        self.assertEqual(skipped_by_stem["patch_p_full"]["kind"], "patch")
        self.assertEqual(skipped_by_stem["patch_p_full"]["box_id"], "b1")
        self.assertEqual(skipped_by_stem["patch_p_partial"]["reason"], "partial_patch_latent")

        # 2. Active-only export for ("layer", "bridge", "patch") returns all three active non-box samples.
        out_non_box = os.path.join(self.tmp.name, "exports", "active_non_box")
        res_non_box = dataset_export.export_sequence_dataset(
            seq_dir,
            out_non_box,
            active_only=True,
            include_kinds=("layer", "bridge", "patch"),
        )
        self.assertEqual(res_non_box["sample_count"], 3)
        non_box_records = self._read_jsonl(res_non_box["manifest_path"])
        self.assertEqual(
            [(r["source"], r["stem"], r["kind"], r["box_id"], r["layer_id"]) for r in non_box_records],
            [
                ("active", "layer_l1", "layer", "b1", "l1"),
                ("active", "bridge@b2", "bridge", "b2", None),
                ("active", "patch_p_full", "patch", "b1", None),
            ],
        )
        for rec in non_box_records:
            self.assertTrue(os.path.isfile(os.path.join(out_non_box, rec["files"]["latent"])))
        non_box_skips = {(item["source"], item["stem"]): item["reason"] for item in res_non_box["skipped"]}
        self.assertEqual(
            non_box_skips,
            {
                ("active", "seg_0001"): "excluded_kind",
                ("active", "patch_p_partial"): "partial_patch_latent",
                ("take", "layer_l1"): "active_only",
            },
        )

        # 3. Active-only export for ("bridge", "patch") with partial patches enabled includes both patches.
        out_bp = os.path.join(self.tmp.name, "exports", "active_bridge_patch")
        res_bp = dataset_export.export_sequence_dataset(
            seq_dir,
            out_bp,
            active_only=True,
            include_kinds=("bridge", "patch"),
            include_partial_patches=True,
        )
        self.assertEqual(res_bp["sample_count"], 3)
        bp_records = self._read_jsonl(res_bp["manifest_path"])
        self.assertEqual(
            [(r["stem"], r["kind"], r["latent_is_full_clip"]) for r in bp_records],
            [
                ("bridge@b2", "bridge", True),
                ("patch_p_full", "patch", True),
                ("patch_p_partial", "patch", False),
            ],
        )

    def test_active_manifest_entries_without_timeline_classify_by_collection_and_fallback_keys(self):
        # Direct unit checks on _classify_take_kind with top-level keys and default_kind
        self.assertEqual(dataset_export._classify_take_kind({"layer": "l1"}), "layer")
        self.assertEqual(dataset_export._classify_take_kind({"patch": "p1"}), "patch")
        self.assertEqual(dataset_export._classify_take_kind({"box": "b2"}, default_kind="bridge"), "bridge")
        self.assertEqual(dataset_export._classify_take_kind({"box": "b1"}, default_kind="layer"), "layer")
        self.assertEqual(dataset_export._classify_take_kind({"box": "b1"}, default_kind="patch"), "patch")
        self.assertEqual(dataset_export._classify_take_kind({"box": "b1"}), "box")

        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "no_timeline_seq")
        os.makedirs(seq_dir, exist_ok=True)

        layer_top = {
            "layer": "l1",
            "box": "b1",
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-06T11:01:00",
        }
        layer_bare = {
            "box": "b1",
            "stem": "layer_bare",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-06T11:02:00",
        }
        bridge_bare = {
            "box": "b2",
            "stem": "bridge@b2",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "created": "2026-11-06T11:03:00",
        }
        patch_top = {
            "patch": "p1",
            "box": "b1",
            "stem": "patch_p1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "latent_is_full_clip": True,
            "created": "2026-11-06T11:04:00",
        }
        patch_bare = {
            "box": "b3",
            "stem": "patch_bare",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "latent_is_full_clip": True,
            "created": "2026-11-06T11:05:00",
        }
        manifest = {
            "version": 1,
            "name": "no_timeline_seq",
            "segments": [],
            "layers": [layer_top, layer_bare],
            "bridges": [bridge_bare],
            "patches": [patch_top, patch_bare],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for entry in (layer_top, layer_bare, bridge_bare, patch_top, patch_bare):
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        # Default export keeps only the two layers and skips bridge + patches as excluded_kind (not box!)
        out_default = os.path.join(self.tmp.name, "exports", "no_tl_default")
        res_default = dataset_export.export_sequence_dataset(seq_dir, out_default, active_only=True)
        self.assertEqual(res_default["sample_count"], 2)
        default_records = self._read_jsonl(res_default["manifest_path"])
        self.assertEqual(
            [(r["stem"], r["kind"], r["box_id"], r["layer_id"]) for r in default_records],
            [
                ("layer_l1", "layer", "b1", "l1"),
                ("layer_bare", "layer", "b1", None),
            ],
        )
        skipped_map = {item["stem"]: (item["kind"], item["box_id"], item["reason"]) for item in res_default["skipped"]}
        self.assertEqual(
            skipped_map,
            {
                "bridge@b2": ("bridge", "b2", "excluded_kind"),
                "patch_p1": ("patch", "b1", "excluded_kind"),
                "patch_bare": ("patch", "b3", "excluded_kind"),
            },
        )

        # Exporting all non-box kinds preserves collection kind and top-level box/layer metadata
        out_all = os.path.join(self.tmp.name, "exports", "no_tl_all")
        res_all = dataset_export.export_sequence_dataset(
            seq_dir,
            out_all,
            active_only=True,
            include_kinds=("layer", "bridge", "patch"),
        )
        self.assertEqual(res_all["sample_count"], 5)
        all_records = self._read_jsonl(res_all["manifest_path"])
        self.assertEqual(
            [(r["stem"], r["kind"], r["box_id"], r["layer_id"]) for r in all_records],
            [
                ("layer_l1", "layer", "b1", "l1"),
                ("layer_bare", "layer", "b1", None),
                ("bridge@b2", "bridge", "b2", None),
                ("patch_p1", "patch", "b1", None),
                ("patch_bare", "patch", "b3", None),
            ],
        )

    def test_active_non_box_deduplication_and_lineage_parent_promotion(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "active_non_box_lineage_seq")
        os.makedirs(seq_dir, exist_ok=True)

        active_layer = {
            "layer": "l1",
            "box": "b1",
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-06T12:00:00",
        }
        # Low-rated active bridge parent without timeline dict
        bridge_parent = {
            "box": "b2",
            "stem": "bridge@b2",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "created": "2026-11-06T12:01:00",
        }
        # High-rated active bridge continuation referencing bridge_parent
        bridge_child = {
            "box": "b3",
            "stem": "bridge@b3",
            "frames": 55,
            "context_frames": 16,
            "played": 39,
            "carried_from": "2026-11-06T12:01:00",
            "created": "2026-11-06T12:02:00",
        }
        manifest = {
            "version": 1,
            "name": "active_non_box_lineage_seq",
            "segments": [],
            "layers": [active_layer],
            "bridges": [bridge_parent, bridge_child],
            "patches": [],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for entry in (active_layer, bridge_parent, bridge_child):
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        # Duplicate archived take sharing active_layer's created timestamp
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-06T12-00-00", "layer_l1.safetensors"),
            active_layer,
        )

        marks = {
            "version": 1,
            "takes": {
                "2026-11-06T12:00:00": {"rating": 5, "tag": "keeper"},
                "2026-11-06T12:01:00": {"rating": 1, "tag": "draft"},
                "2026-11-06T12:02:00": {"rating": 5, "tag": "keeper"},
            },
        }
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(marks, handle)

        out_dir = os.path.join(self.tmp.name, "exports", "non_box_lineage")
        res = dataset_export.export_sequence_dataset(
            seq_dir,
            out_dir,
            min_rating=4,
            include_kinds=("layer", "bridge"),
            include_lineage_parents=True,
        )
        self.assertEqual(res["sample_count"], 3)
        self.assertEqual(res["lineage_parent_count"], 1)
        self.assertEqual(res["verified_pair_count"], 1)
        records = self._read_jsonl(res["manifest_path"])
        by_created = {r["created"]: r for r in records}
        self.assertEqual(by_created["2026-11-06T12:00:00"]["source"], "active")
        self.assertEqual(by_created["2026-11-06T12:00:00"]["kind"], "layer")
        self.assertEqual(by_created["2026-11-06T12:02:00"]["sample_role"], "primary")
        self.assertEqual(by_created["2026-11-06T12:02:00"]["kind"], "bridge")
        self.assertEqual(by_created["2026-11-06T12:01:00"]["sample_role"], "lineage_parent")
        self.assertEqual(by_created["2026-11-06T12:01:00"]["kind"], "bridge")
        self.assertEqual(by_created["2026-11-06T12:01:00"]["box_id"], "b2")
        self.assertEqual(
            [(s["source"], s["stem"], s["reason"]) for s in res["skipped"]],
            [("take", "layer_l1", "duplicate_created")],
        )

    def test_unspliced_active_visual_patch_partial_detection_and_export(self):
        # Direct helper checks covering explicit bool, patch_window/audio_window, and patch_origin_frame
        self.assertTrue(dataset_export._entry_latent_is_full_clip({"stem": "seg_0001"}))
        self.assertTrue(
            dataset_export._entry_latent_is_full_clip(
                {
                    "patch": "p_spliced",
                    "patch_window": {"is_full_clip": False, "output_start_l": 16},
                    "patch_origin_frame": 16,
                    "latent_is_full_clip": True,
                }
            )
        )
        self.assertFalse(dataset_export._entry_latent_is_full_clip({"latent_is_full_clip": False}))
        self.assertFalse(
            dataset_export._entry_latent_is_full_clip(
                {"patch": "p_unspliced", "patch_window": {"is_full_clip": False, "output_start_l": 16}}
            )
        )
        self.assertFalse(
            dataset_export._entry_latent_is_full_clip(
                {"patch": "p_tl_pw", "timeline": {"patch_window": {"is_full_clip": False}}}
            )
        )
        self.assertFalse(
            dataset_export._entry_latent_is_full_clip(
                {"patch": "p_aw", "audio_window": {"is_full_clip": False}}
            )
        )
        self.assertFalse(
            dataset_export._entry_latent_is_full_clip(
                {"patch": "p_tl_aw", "timeline": {"audio_window": {"is_full_clip": False}}}
            )
        )
        self.assertFalse(
            dataset_export._entry_latent_is_full_clip({"patch": "p_origin", "patch_origin_frame": 16})
        )

        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "unspliced_visual_patch_seq")
        os.makedirs(seq_dir, exist_ok=True)

        # Matches nodes.py:1455-1475 for an unspliced active visual patch (omits latent_is_full_clip)
        unspliced_patch = {
            "patch": "p_unspliced",
            "box": "b1",
            "stem": "patch_p_unspliced",
            "frames": 33,
            "context_frames": 0,
            "played": 33,
            "patch_window": {"is_full_clip": False, "output_start_l": 16, "context_frames": 0},
            "patch_origin_frame": 16,
            "created": "2026-11-06T13:00:00",
            "timeline": {"box": "b1", "patch": "p_unspliced", "seed": 41},
        }
        # Matches nodes.py:1455-1475 for a spliced visual patch (explicit latent_is_full_clip=True)
        spliced_patch = {
            "patch": "p_spliced",
            "box": "b1",
            "stem": "patch_p_spliced",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "patch_window": {"is_full_clip": False, "output_start_l": 16, "context_frames": 0},
            "patch_origin_frame": 16,
            "latent_is_full_clip": True,
            "created": "2026-11-06T13:01:00",
            "timeline": {"box": "b1", "patch": "p_spliced", "seed": 42},
        }
        manifest = {
            "version": 1,
            "name": "unspliced_visual_patch_seq",
            "segments": [],
            "layers": [],
            "bridges": [],
            "patches": [unspliced_patch, spliced_patch],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for entry in (unspliced_patch, spliced_patch):
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        # Default export (include_partial_patches=False, include_kinds=("box", "layer")):
        # unspliced patch must report partial_patch_latent, spliced patch reports excluded_kind.
        res_default = dataset_export.export_sequence_dataset(
            seq_dir,
            os.path.join(self.tmp.name, "exports", "unspliced_default"),
            active_only=True,
        )
        self.assertEqual(res_default["sample_count"], 0)
        self.assertEqual(
            {s["stem"]: s["reason"] for s in res_default["skipped"]},
            {
                "patch_p_unspliced": "partial_patch_latent",
                "patch_p_spliced": "excluded_kind",
            },
        )

        # Exporting patches with include_partial_patches=False skips unspliced and keeps spliced
        res_full_only = dataset_export.export_sequence_dataset(
            seq_dir,
            os.path.join(self.tmp.name, "exports", "unspliced_full_only"),
            active_only=True,
            include_kinds=("patch",),
            include_partial_patches=False,
        )
        self.assertEqual(res_full_only["sample_count"], 1)
        full_records = self._read_jsonl(res_full_only["manifest_path"])
        self.assertEqual(full_records[0]["stem"], "patch_p_spliced")
        self.assertTrue(full_records[0]["latent_is_full_clip"])
        self.assertEqual(
            [(s["stem"], s["reason"]) for s in res_full_only["skipped"]],
            [("patch_p_unspliced", "partial_patch_latent")],
        )

        # Exporting patches with include_partial_patches=True exports both with accurate flags
        res_with_partial = dataset_export.export_sequence_dataset(
            seq_dir,
            os.path.join(self.tmp.name, "exports", "unspliced_with_partial"),
            active_only=True,
            include_kinds=("patch",),
            include_partial_patches=True,
        )
        self.assertEqual(res_with_partial["sample_count"], 2)
        by_stem = {r["stem"]: r for r in self._read_jsonl(res_with_partial["manifest_path"])}
        self.assertFalse(by_stem["patch_p_unspliced"]["latent_is_full_clip"])
        self.assertTrue(by_stem["patch_p_spliced"]["latent_is_full_clip"])

    def test_active_layer_bridge_patch_prompt_and_trim_resolution_and_malformed_index(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "prompt_trim_resolution_seq")
        os.makedirs(seq_dir, exist_ok=True)

        timeline = {
            "version": 1,
            "boxes": [
                {
                    "id": "b1",
                    "frames": 81,
                    "seed": 1,
                    "prompt": "Parent box prompt.",
                    "trim_in": 6,
                    "trim_out": 64,
                    "layers": [
                        {"id": "l1", "prompt": "Layer L1 prompt."},
                    ],
                },
            ],
        }
        # Active layer without timeline dict and with malformed non-integer index
        active_layer = {
            "index": "not_an_int",
            "box": "b1",
            "layer": "l1",
            "stem": "layer_l1",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-06T14:00:00",
        }
        # Active bridge with only tl["bridge"] (no top-level box, no recorded prompt)
        active_bridge = {
            "stem": "bridge@b1",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "created": "2026-11-06T14:01:00",
            "timeline": {"bridge": "b1", "seed": 5},
        }
        # Active unspliced partial patch on trimmed box b1 (must NOT inherit trim_in/trim_out)
        active_partial_patch = {
            "patch": "p_partial",
            "box": "b1",
            "stem": "patch_p_partial",
            "frames": 33,
            "context_frames": 0,
            "played": 33,
            "patch_window": {"is_full_clip": False, "output_start_l": 16},
            "patch_origin_frame": 16,
            "created": "2026-11-06T14:02:00",
            "timeline": {"box": "b1", "patch": "p_partial", "seed": 6},
        }
        # Active full-clip spliced patch on trimmed box b1 (DOES inherit trim_in/trim_out)
        active_full_patch = {
            "patch": "p_full",
            "box": "b1",
            "stem": "patch_p_full",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "patch_window": {"is_full_clip": False, "output_start_l": 16},
            "patch_origin_frame": 16,
            "latent_is_full_clip": True,
            "created": "2026-11-06T14:03:00",
            "timeline": {"box": "b1", "patch": "p_full", "seed": 7},
        }
        manifest = {
            "version": 1,
            "name": "prompt_trim_resolution_seq",
            "segments": [],
            "layers": [active_layer],
            "bridges": [active_bridge],
            "patches": [active_partial_patch, active_full_patch],
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for entry in (active_layer, active_bridge, active_partial_patch, active_full_patch):
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        res = dataset_export.export_sequence_dataset(
            seq_dir,
            os.path.join(self.tmp.name, "exports", "prompt_trim_resolution"),
            timeline=timeline,
            active_only=True,
            include_kinds=("layer", "bridge", "patch"),
            include_partial_patches=True,
        )
        self.assertEqual(res["sample_count"], 4)
        by_stem = {r["stem"]: r for r in self._read_jsonl(res["manifest_path"])}

        # Active layer without timeline dict resolves layer prompt & parent box trims
        self.assertIsNone(by_stem["layer_l1"]["index"])
        self.assertEqual(by_stem["layer_l1"]["prompt"], "Layer L1 prompt.")
        self.assertEqual(by_stem["layer_l1"]["trim_in"], 6)
        self.assertEqual(by_stem["layer_l1"]["trim_out"], 64)

        # Active bridge uses tl["bridge"] fallback for box_id, does NOT inherit before-box prompt or trims
        self.assertIsNone(by_stem["bridge@b1"]["index"])
        self.assertEqual(by_stem["bridge@b1"]["box_id"], "b1")
        self.assertEqual(by_stem["bridge@b1"]["prompt"], "")
        self.assertNotIn("trim_in", by_stem["bridge@b1"])
        self.assertNotIn("trim_out", by_stem["bridge@b1"])

        # Active partial patch does NOT inherit parent box trims
        self.assertFalse(by_stem["patch_p_partial"]["latent_is_full_clip"])
        self.assertNotIn("trim_in", by_stem["patch_p_partial"])
        self.assertNotIn("trim_out", by_stem["patch_p_partial"])

        # Active full-clip patch DOES inherit parent box trims
        self.assertTrue(by_stem["patch_p_full"]["latent_is_full_clip"])
        self.assertEqual(by_stem["patch_p_full"]["trim_in"], 6)
        self.assertEqual(by_stem["patch_p_full"]["trim_out"], 64)

    def test_exported_manifest_normalizes_non_int_bool_container_and_missing_index(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "normalize_index_seq")
        os.makedirs(seq_dir, exist_ok=True)

        cases = [
            ("seg_neg", -1, -1, "2026-11-06T15:00:00"),
            ("seg_zero", 0, 0, "2026-11-06T15:01:00"),
            ("seg_pos", 2, 2, "2026-11-06T15:02:00"),
            ("seg_str_bad", "seg_0", None, "2026-11-06T15:03:00"),
            ("seg_str_num", "5", None, "2026-11-06T15:04:00"),
            ("seg_bool_true", True, None, "2026-11-06T15:05:00"),
            ("seg_bool_false", False, None, "2026-11-06T15:06:00"),
            ("seg_float", 1.5, None, "2026-11-06T15:07:00"),
            ("seg_list", [1], None, "2026-11-06T15:08:00"),
            ("seg_dict", {"i": 1}, None, "2026-11-06T15:09:00"),
            ("seg_null", None, None, "2026-11-06T15:10:00"),
        ]
        segments = []
        for stem, raw_idx, _expected, created in cases:
            segments.append(
                {
                    "index": raw_idx,
                    "stem": stem,
                    "frames": 81,
                    "context_frames": 0,
                    "played": 81,
                    "created": created,
                }
            )
        # Also include an entry with the "index" key omitted altogether
        segments.append(
            {
                "stem": "seg_missing",
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "created": "2026-11-06T15:11:00",
            }
        )

        manifest = {
            "version": 1,
            "name": "normalize_index_seq",
            "segments": segments,
            "takes": [],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for entry in segments:
            _write_fake_safetensors(os.path.join(seq_dir, f"{entry['stem']}.safetensors"), entry)

        res = dataset_export.export_sequence_dataset(
            seq_dir,
            os.path.join(self.tmp.name, "exports", "normalize_index"),
            active_only=True,
        )
        self.assertEqual(res["sample_count"], len(segments))
        records = self._read_jsonl(res["manifest_path"])
        by_stem = {r["stem"]: r for r in records}

        for stem, _raw_idx, expected, _created in cases:
            actual = by_stem[stem]["index"]
            if expected is None:
                self.assertIsNone(actual, f"Expected None for {stem}, got {actual!r}")
            else:
                self.assertIs(type(actual), int, f"Expected exact int for {stem}, got {type(actual)}")
                self.assertEqual(actual, expected)
        self.assertIsNone(by_stem["seg_missing"]["index"])

        # Exact int sorting preserved: -1 first, 0/fallback group in the middle, 2 last
        stems_in_order = [r["stem"] for r in records]
        self.assertEqual(stems_in_order[0], "seg_neg")
        self.assertEqual(stems_in_order[-1], "seg_pos")

    def test_trim_metadata_fields_exported_from_active_box_and_entries(self):
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "trim_seq")
        os.makedirs(seq_dir, exist_ok=True)

        timeline = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 81, "seed": 1, "prompt": "Trimmed box.", "trim_in": 6, "trim_out": 64},
                {"id": "b2", "frames": 81, "seed": 2, "prompt": "Untrimmed box."},
            ],
        }
        seg1 = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T13:00:00",
            "timeline": {"box": "b1", "seed": 1},
        }
        seg2 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "created": "2026-11-05T13:01:00",
            "timeline": {"box": "b2", "seed": 2},
        }
        manifest = {"version": 1, "name": "trim_seq", "segments": [seg1, seg2], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg1)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0002.safetensors"), seg2)

        # Archived box take for b1 without trim fields should NOT inherit active box trims
        take_box = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "description": "Archived untrimmed take.",
            "created": "2026-11-05T12:59:00",
            "timeline": {"box": "b1", "seed": 99},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T12-59-00", "seg_0001.safetensors"),
            take_box,
        )

        # Archived bridge take with trim_start_frames stored on entry
        take_bridge = {
            "box": "b2",
            "stem": "bridge@b2",
            "frames": 39,
            "context_frames": 0,
            "played": 37,
            "trim_start_frames": 2,
            "description": "Trimmed bridge.",
            "created": "2026-11-05T13:02:00",
            "timeline": {"bridge": "b2", "seed": 5, "trim_start_frames": 2},
        }
        _write_fake_safetensors(
            os.path.join(seq_dir, "takes", "2026-11-05T13-02-00", "bridge@b2.safetensors"),
            take_bridge,
        )

        out_dir = os.path.join(self.tmp.name, "exports", "trims")
        res = dataset_export.export_sequence_dataset(
            seq_dir,
            out_dir,
            timeline=timeline,
            include_kinds=["box", "bridge"],
        )
        self.assertEqual(res["sample_count"], 4)
        by_created = {r["created"]: r for r in self._read_jsonl(res["manifest_path"])}

        # Active trimmed box gets trim_in and trim_out
        self.assertEqual(by_created["2026-11-05T13:00:00"]["trim_in"], 6)
        self.assertEqual(by_created["2026-11-05T13:00:00"]["trim_out"], 64)
        self.assertNotIn("trim_start_frames", by_created["2026-11-05T13:00:00"])

        # Active untrimmed box omits trim fields
        for key in ("trim_in", "trim_out", "trim_start_frames"):
            self.assertNotIn(key, by_created["2026-11-05T13:01:00"])

        # Archived take does not inherit active box trims
        for key in ("trim_in", "trim_out", "trim_start_frames"):
            self.assertNotIn(key, by_created["2026-11-05T12:59:00"])

        # Bridge entry exports trim_start_frames
        self.assertEqual(by_created["2026-11-05T13:02:00"]["trim_start_frames"], 2)
        self.assertEqual(by_created["2026-11-05T13:02:00"]["kind"], "bridge")

    def _build_extra_sequence(self, seq_name: str, *, rating: int = 5, tag: str = "keeper") -> tuple[str, dict, dict]:
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", seq_name)
        os.makedirs(seq_dir, exist_ok=True)
        seg1 = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "carried_audio": False,
            "latent_width": 832,
            "latent_height": 480,
            "audio_sample_rate": 48000,
            "created": f"2026-11-05T08:00:00_{seq_name}",
            "timeline": {"box": "b1", "seed": 444},
            "generation": {"models": ["h3_base.safetensors"], "loras": []},
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
        }
        seg2 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 97,
            "context_frames": 16,
            "played": 81,
            "carried_audio": True,
            "carried_from": seg1["created"],
            "latent_width": 832,
            "latent_height": 480,
            "audio_sample_rate": 48000,
            "created": f"2026-11-05T08:01:00_{seq_name}",
            "timeline": {"box": "b2", "seed": 555},
            "generation": {"models": ["h3_base.safetensors"], "loras": []},
            "video": {
                "file": "seg_0002.mp4",
                "fps": 24,
                "width": 832,
                "height": 480,
                "frames": 81,
                "overlap": {"file": "seg_0002_overlap.mp4", "frames": 4, "fps": 24},
            },
        }
        manifest = {"version": 1, "name": seq_name, "segments": [seg1, seg2], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg1)
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0002.safetensors"), seg2)
        with open(os.path.join(seq_dir, "seg_0001.mp4"), "wb") as handle:
            handle.write(b"MP4_EXTRA_1")
        with open(os.path.join(seq_dir, "seg_0002.mp4"), "wb") as handle:
            handle.write(b"MP4_EXTRA_2")
        with open(os.path.join(seq_dir, "seg_0002_overlap.mp4"), "wb") as handle:
            handle.write(b"MP4_EXTRA_OVERLAP")
        marks = {
            "version": 1,
            "takes": {
                seg1["created"]: {"rating": rating, "tag": tag},
                seg2["created"]: {"rating": rating, "tag": tag},
            },
        }
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(marks, handle, indent=1)
        timeline = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 81, "prompt": f"Opening shot for {seq_name}."},
                {"id": "b2", "frames": 81, "prompt": f"Continuation shot for {seq_name}."},
            ],
        }
        meta = {"id": f"proj_{seq_name}", "title": f"Project {seq_name}", "sequence": seq_name, "revision": 3}
        return seq_dir, meta, timeline

    def test_assign_sequence_splits_matches_training_dataset_module(self):
        from tools.training.dataset import assign_sequence_splits as train_assign

        for names in (
            [],
            ["only_one"],
            ["alpha", "beta"],
            ["seq_a", "seq_b", "seq_c", "seq_d", "seq_e"],
        ):
            for frac in (0.0, 0.25, 0.4, 0.5):
                for seed in (0, 42, 999):
                    self.assertEqual(
                        dataset_export.assign_sequence_splits(names, test_fraction=frac, seed=seed),
                        train_assign(names, held_out_sequences=(), test_fraction=frac, seed=seed),
                    )

    def test_export_corpus_dataset_is_deterministic_leak_free_and_acquires_sorted_locks(self):
        seq_a_dir, meta_a, tl_a = self._build_extra_sequence("alpha_seq")
        seq_z_dir, meta_z, tl_z = self._build_extra_sequence("zeta_seq")
        datasets_dir = os.path.join(self.tmp.name, "h3_datasets")

        projects_by_id = {
            "proj_z": {"id": "proj_z", "title": "Zeta", "sequence": "zeta_seq", "revision": 2, "timeline": tl_z},
            "proj_demo": {
                "id": "proj_demo",
                "title": self.project_meta["title"],
                "sequence": "demo_seq",
                "revision": 7,
                "timeline": self.timeline,
            },
            "proj_a": {"id": "proj_a", "title": "Alpha", "sequence": "alpha_seq", "revision": 1, "timeline": tl_a},
        }
        lock_events: list[tuple[str, str]] = []

        @contextlib.contextmanager
        def _fake_read_lock(folder: str):
            lock_events.append(("enter", os.path.basename(folder)))
            try:
                yield
            finally:
                lock_events.append(("exit", os.path.basename(folder)))

        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: projects_by_id.get(pid),
        )
        fake_nodes = types.SimpleNamespace(
            sequences_root=lambda: os.path.join(self.tmp.name, "h3_sequences"),
            sequence_read_lock=_fake_read_lock,
        )
        fake_store = types.SimpleNamespace(
            sequence_dir=lambda root, name: os.path.join(root, name),
        )
        fake_folder_paths = types.SimpleNamespace(
            get_output_directory=lambda: self.tmp.name,
        )
        fake_library_service = types.SimpleNamespace(
            list_projects=lambda **kwargs: {"projects": [{"id": "proj_z"}, {"id": "proj_a"}]},
        )

        h3_pkg = sys.modules["h3_continuity"]
        with mock.patch.dict(
            sys.modules,
            {
                "folder_paths": fake_folder_paths,
                "h3_continuity.project_store": fake_project_store,
                "h3_continuity.nodes": fake_nodes,
                "h3_continuity.store": fake_store,
                "h3_continuity.library_service": fake_library_service,
            },
        ), mock.patch.object(h3_pkg, "project_store", fake_project_store, create=True), \
            mock.patch.object(h3_pkg, "nodes", fake_nodes, create=True), \
            mock.patch.object(h3_pkg, "store", fake_store, create=True), \
            mock.patch.object(h3_pkg, "library_service", fake_library_service, create=True):
            # Pass project_ids in reverse sequence order to verify sorted lock acquisition and determinism
            res1 = dataset_export.export_corpus_dataset(
                project_ids=["proj_z", "proj_demo", "proj_a"],
                output_dir="corpus_1",
                min_rating=4,
                test_fraction=0.34,
                split_seed=42,
            )
            entered = [name for ev, name in lock_events if ev == "enter"]
            exited = [name for ev, name in lock_events if ev == "exit"]
            self.assertEqual(entered, ["alpha_seq", "demo_seq", "zeta_seq"])
            self.assertEqual(exited, ["alpha_seq", "demo_seq", "zeta_seq"])
            self.assertEqual(
                lock_events[:6],
                [
                    ("enter", "alpha_seq"),
                    ("exit", "alpha_seq"),
                    ("enter", "demo_seq"),
                    ("exit", "demo_seq"),
                    ("enter", "zeta_seq"),
                    ("exit", "zeta_seq"),
                ],
            )

            res2 = dataset_export.export_corpus_dataset(
                project_ids=["proj_a", "proj_z", "proj_demo"],
                output_dir="corpus_2",
                min_rating=4,
                test_fraction=0.34,
                split_seed=42,
            )

            # Folder export packages all active projects in the folder
            res_folder = dataset_export.export_corpus_dataset(
                folder="Curated",
                output_dir="corpus_folder",
                min_rating=4,
            )

        self.assertTrue(res1["ok"])
        self.assertEqual(res1["output_dir"], os.path.realpath(os.path.join(datasets_dir, "corpus_1")))
        self.assertEqual(res1["sample_count"], 7)  # 2 alpha + 3 demo + 2 zeta
        self.assertEqual(res_folder["folder"], "Curated")
        self.assertEqual(res_folder["sample_count"], 4)

        # Manifests must be byte-for-byte identical regardless of project_ids input order
        with open(res1["manifest_path"], encoding="utf-8") as f1, open(res2["manifest_path"], encoding="utf-8") as f2:
            self.assertEqual(f1.read(), f2.read())

        records = self._read_jsonl(res1["manifest_path"])
        sample_ids = [r["sample_id"] for r in records]
        self.assertEqual(len(sample_ids), len(set(sample_ids)), "sample_id must have zero collisions")
        for r in records:
            self.assertTrue(r["sample_id"].startswith(f"{r['sequence']}_"))
            self.assertIn(r["project_id"], ("proj_a", "proj_demo", "proj_z"))
            self.assertIn(r["split"], ("train", "test"))

        # Verify zero sequence leakage across train/test splits
        train_seqs = {r["sequence"] for r in records if r["split"] == "train"}
        test_seqs = {r["sequence"] for r in records if r["split"] == "test"}
        self.assertTrue(train_seqs, "train split must be non-empty")
        self.assertTrue(test_seqs, "test split must be non-empty")
        self.assertEqual(train_seqs & test_seqs, set(), "zero sequence leakage between train and test")

        # Verify dataset.json preserves h3c-dataset-v1 compatibility + projects & splits
        with open(res1["metadata_path"], encoding="utf-8") as handle:
            meta_json = json.load(handle)
        self.assertEqual(meta_json["format"], dataset_export.DATASET_FORMAT)
        self.assertEqual(meta_json["version"], dataset_export.DATASET_VERSION)
        self.assertIn("project", meta_json)
        self.assertEqual(len(meta_json["projects"]), 3)
        self.assertEqual(sorted(meta_json["splits"]["train_sequences"]), sorted(train_seqs))
        self.assertEqual(sorted(meta_json["splits"]["test_sequences"]), sorted(test_seqs))
        self.assertEqual(meta_json["splits"]["counts"]["train"] + meta_json["splits"]["counts"]["test"], 7)

    def test_cli_multi_sequence_dir_produces_valid_corpus_bundle(self):
        seq_b_dir, _, _ = self._build_extra_sequence("beta_seq")
        cli_out = os.path.join(self.tmp.name, "exports", "cli_multi_seq")
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(repo_root, "tools", "export_dataset.py"),
                "--sequence-dir",
                self.seq_dir,
                "--sequence-dir",
                seq_b_dir,
                "--output",
                cli_out,
                "--min-rating",
                "4",
                "--test-fraction",
                "0.5",
                "--split-seed",
                "7",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        summary = json.loads(proc.stdout)
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["sample_count"], 5)
        self.assertEqual(len(summary["splits"]["train_sequences"]), 1)
        self.assertEqual(len(summary["splits"]["test_sequences"]), 1)
        records = self._read_jsonl(summary["manifest_path"])
        self.assertEqual(len(records), 5)
        self.assertEqual(len({r["sample_id"] for r in records}), 5)

    def test_corpus_deduplicates_two_projects_sharing_one_sequence_folder(self):
        """Two projects pointing at the same sequence folder must not export duplicate samples."""
        seq_b_dir, _, timeline_b = self._build_extra_sequence("beta_seq")
        out_dir = os.path.join(self.tmp.name, "exports", "shared_seq_corpus")

        # Pass two projects referencing self.seq_dir (including a non-normalized path with ./),
        # plus a distinct second sequence so splits are also exercised.
        alt_seq_dir = os.path.join(self.seq_dir, ".")
        res = dataset_export.export_sequences_dataset(
            [
                {
                    "sequence_folder": self.seq_dir,
                    "project_metadata": {"id": "proj_orig", "title": "Original", "sequence": "demo_seq", "revision": 1},
                    "timeline": self.timeline,
                },
                {
                    "sequence_folder": alt_seq_dir,
                    "project_metadata": {"id": "proj_branch", "title": "Branched", "sequence": "demo_seq", "revision": 2},
                    "timeline": self.timeline,
                },
                {
                    "sequence_folder": seq_b_dir,
                    "project_metadata": {"id": "proj_beta", "title": "Beta", "sequence": "beta_seq", "revision": 1},
                    "timeline": timeline_b,
                },
            ],
            out_dir,
            min_rating=4,
            test_fraction=0.5,
            split_seed=42,
        )

        self.assertTrue(res["ok"])
        # demo_seq has 3 samples (min_rating=4) and beta_seq has 2 -> 5 total, NOT 8
        self.assertEqual(res["sample_count"], 5)
        records = self._read_jsonl(res["manifest_path"])
        self.assertEqual(len(records), 5)
        created_values = [r["created"] for r in records]
        self.assertEqual(len(created_values), len(set(created_values)), "manifest must not contain duplicate created timestamps")

        # proj_branch sorts before proj_orig alphabetically, so proj_branch exports 3 and proj_orig skips them as duplicates
        orig_dups = [
            s for s in res["skipped"]
            if s.get("project_id") == "proj_orig" and s.get("reason") == "duplicate_created"
        ]
        self.assertGreaterEqual(len(orig_dups), 3)

        by_pid = {p["id"]: p for p in res["projects"]}
        self.assertEqual(by_pid["proj_branch"]["sample_count"], 3)
        self.assertEqual(by_pid["proj_orig"]["sample_count"], 0)
        self.assertEqual(by_pid["proj_beta"]["sample_count"], 2)

    def test_corpus_preserves_359_kind_and_partial_patch_hardening(self):
        """Corpus exports must enforce #359 include_kinds, include_partial_patches, video-tensor validation, and metadata."""
        seq_b_dir, _, timeline_b = self._build_extra_sequence("hardened_seq")

        # Add a bridge take and a partial-window patch take to seq_b_dir/takes/
        bridge_entry = {
            "index": 1,
            "stem": "bridge_0001",
            "frames": 33,
            "context_frames": 16,
            "played": 17,
            "created": "2026-12-27T11:00:00Z",
            "timeline": {"box": "b1", "bridge": "br1", "seed": 77, "prompt": "Bridge prompt"},
        }
        _write_fake_safetensors(
            os.path.join(seq_b_dir, "takes", "20261227_110000_bridge", "bridge_0001.safetensors"),
            bridge_entry,
        )
        partial_patch_entry = {
            "index": 1,
            "stem": "patch_0001",
            "frames": 25,
            "context_frames": 0,
            "played": 25,
            "latent_is_full_clip": False,
            "created": "2026-12-27T11:01:00Z",
            "timeline": {"box": "b1", "patch": "p1", "seed": 88, "prompt": "Partial patch prompt"},
        }
        _write_fake_safetensors(
            os.path.join(seq_b_dir, "takes", "20261227_110100_patch", "patch_0001.safetensors"),
            partial_patch_entry,
        )
        # Add a corrupt/audio-only safetensors missing the "video" tensor
        no_video_entry = {
            "index": 1,
            "stem": "novid_0001",
            "frames": 49,
            "context_frames": 0,
            "played": 49,
            "created": "2026-12-27T11:02:00Z",
            "timeline": {"box": "b1", "seed": 99, "prompt": "Missing video tensor"},
        }
        _write_fake_safetensors(
            os.path.join(seq_b_dir, "takes", "20261227_110200_novid", "novid_0001.safetensors"),
            no_video_entry,
            tensors={"audio": b"\x01" * 8},
        )

        # Default export excludes bridges, partial patches, and missing-video-tensor takes
        out_default = os.path.join(self.tmp.name, "exports", "corpus_359_default")
        res_default = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": self.seq_dir, "project_metadata": {"id": "p1", "sequence": "demo_seq"}, "timeline": self.timeline},
                {"sequence_folder": seq_b_dir, "project_metadata": {"id": "p2", "sequence": "hardened_seq"}, "timeline": timeline_b},
            ],
            out_default,
        )
        default_records = self._read_jsonl(res_default["manifest_path"])
        default_stems = {r["stem"] for r in default_records}
        self.assertNotIn("bridge_0001", default_stems)
        self.assertNotIn("patch_0001", default_stems)
        self.assertNotIn("novid_0001", default_stems)
        for rec in default_records:
            self.assertIn("kind", rec)
            self.assertIn("latent_is_full_clip", rec)
        skip_reasons = {s["stem"]: s["reason"] for s in res_default["skipped"] if s.get("stem")}
        self.assertEqual(skip_reasons.get("bridge_0001"), "excluded_kind")
        self.assertEqual(skip_reasons.get("patch_0001"), "partial_patch_latent")
        self.assertEqual(skip_reasons.get("novid_0001"), "missing_video_tensor")

        # Opting into bridge + patch + partial patches exports them while still rejecting missing_video_tensor
        out_all = os.path.join(self.tmp.name, "exports", "corpus_359_all")
        res_all = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": self.seq_dir, "project_metadata": {"id": "p1", "sequence": "demo_seq"}, "timeline": self.timeline},
                {"sequence_folder": seq_b_dir, "project_metadata": {"id": "p2", "sequence": "hardened_seq"}, "timeline": timeline_b},
            ],
            out_all,
            include_kinds=["box", "layer", "bridge", "patch"],
            include_partial_patches=True,
        )
        all_records = {r["stem"]: r for r in self._read_jsonl(res_all["manifest_path"])}
        self.assertEqual(all_records["bridge_0001"]["kind"], "bridge")
        self.assertEqual(all_records["patch_0001"]["kind"], "patch")
        self.assertIs(all_records["patch_0001"]["latent_is_full_clip"], False)
        self.assertNotIn("novid_0001", all_records)

    @staticmethod
    def _load_sequence_rw_lock_cls():
        """Load the real _SequenceRWLock class from h3_continuity/nodes.py without importing torch."""
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        nodes_path = os.path.join(repo_root, "h3_continuity", "nodes.py")
        with open(nodes_path, encoding="utf-8") as handle:
            src = handle.read()
        start = src.index("class _SequenceRWLock:")
        end = src.index("_SEQUENCE_LOCKS = {}")
        ns: dict = {"threading": threading}
        exec(src[start:end], ns)
        return ns["_SequenceRWLock"]

    def _make_real_rw_nodes_stub(self):
        rw_cls = self._load_sequence_rw_lock_cls()
        locks: dict[str, object] = {}
        locks_guard = threading.Lock()

        def _get_lock(folder: str):
            key = os.path.normcase(os.path.realpath(os.path.abspath(folder)))
            with locks_guard:
                lock = locks.get(key)
                if lock is None:
                    lock = rw_cls()
                    locks[key] = lock
                return lock

        return types.SimpleNamespace(
            sequences_root=lambda: os.path.join(self.tmp.name, "h3_sequences"),
            sequence_lock=_get_lock,
            sequence_read_lock=lambda folder: _get_lock(folder).read_context(),
        )

    def test_copy_mode_export_releases_read_lock_before_file_copies(self):
        """Concurrent writer and subsequent reader must complete before a slowed copy-mode export finishes."""
        fake_nodes = self._make_real_rw_nodes_stub()
        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: {
                "id": pid,
                "title": self.project_meta["title"],
                "sequence": "demo_seq",
                "revision": 7,
                "timeline": self.timeline,
            },
        )
        fake_store = types.SimpleNamespace(sequence_dir=lambda root, name: os.path.join(root, name))
        fake_folder_paths = types.SimpleNamespace(get_output_directory=lambda: self.tmp.name)

        copy_started = threading.Event()
        allow_copy_finish = threading.Event()
        real_copy2 = shutil.copy2

        def slowed_copy2(src, dst, *args, **kwargs):
            if not copy_started.is_set():
                copy_started.set()
                if not allow_copy_finish.wait(timeout=5.0):
                    raise TimeoutError("Timed out waiting for concurrent lock checks")
            return real_copy2(src, dst, *args, **kwargs)

        export_result: dict = {}
        export_errors: list[BaseException] = []

        import h3_continuity

        def run_export():
            try:
                with mock.patch.dict(
                    sys.modules,
                    {
                        "folder_paths": fake_folder_paths,
                        "h3_continuity.project_store": fake_project_store,
                        "h3_continuity.nodes": fake_nodes,
                        "h3_continuity.store": fake_store,
                    },
                ), mock.patch.object(
                    h3_continuity, "project_store", fake_project_store, create=True
                ), mock.patch.object(
                    h3_continuity, "nodes", fake_nodes, create=True
                ), mock.patch.object(
                    h3_continuity, "store", fake_store, create=True
                ), mock.patch.object(dataset_export.shutil, "copy2", side_effect=slowed_copy2):
                    export_result["res"] = dataset_export.export_project_dataset(
                        "proj_demo",
                        output_dir="concurrent_copy_out",
                        min_rating=4,
                        link_mode="copy",
                    )
            except BaseException as exc:
                export_errors.append(exc)

        t_export = threading.Thread(target=run_export)
        t_export.start()
        try:
            self.assertTrue(copy_started.wait(timeout=5.0), "export did not reach copy stage")

            writer_done = threading.Event()
            reader_done = threading.Event()

            def run_writer():
                with fake_nodes.sequence_lock(self.seq_dir):
                    writer_done.set()

            def run_reader():
                writer_done.wait(timeout=5.0)
                with fake_nodes.sequence_read_lock(self.seq_dir):
                    reader_done.set()

            t_writer = threading.Thread(target=run_writer)
            t_reader = threading.Thread(target=run_reader)
            t_writer.start()
            t_reader.start()

            self.assertTrue(
                writer_done.wait(timeout=2.0),
                "concurrent sequence_lock writer blocked during copy-mode export",
            )
            self.assertTrue(
                reader_done.wait(timeout=2.0),
                "subsequent sequence_read_lock reader blocked during copy-mode export",
            )
            t_writer.join(timeout=2.0)
            t_reader.join(timeout=2.0)
            self.assertTrue(t_export.is_alive(), "export should still be waiting in slowed copy hook")
        finally:
            allow_copy_finish.set()
            t_export.join(timeout=5.0)

        self.assertEqual(export_errors, [])
        self.assertTrue(export_result["res"]["ok"])
        self.assertEqual(export_result["res"]["sample_count"], 3)

    def test_corpus_export_locks_one_sequence_at_a_time_and_stages_unlocked(self):
        """Corpus export must never hold multiple sequence locks together and must stage unlocked."""
        seq_a_dir, _, tl_a = self._build_extra_sequence("alpha_seq")
        seq_z_dir, _, tl_z = self._build_extra_sequence("zeta_seq")
        projects_by_id = {
            "proj_z": {"id": "proj_z", "title": "Zeta", "sequence": "zeta_seq", "revision": 2, "timeline": tl_z},
            "proj_demo": {
                "id": "proj_demo",
                "title": self.project_meta["title"],
                "sequence": "demo_seq",
                "revision": 7,
                "timeline": self.timeline,
            },
            "proj_a": {"id": "proj_a", "title": "Alpha", "sequence": "alpha_seq", "revision": 1, "timeline": tl_a},
        }

        real_rw_nodes = self._make_real_rw_nodes_stub()
        active_locks: set[str] = set()
        max_concurrent_locks = 0

        @contextlib.contextmanager
        def tracking_read_lock(folder: str):
            nonlocal max_concurrent_locks
            with real_rw_nodes.sequence_read_lock(folder):
                active_locks.add(folder)
                max_concurrent_locks = max(max_concurrent_locks, len(active_locks))
                try:
                    yield
                finally:
                    active_locks.discard(folder)

        fake_nodes = types.SimpleNamespace(
            sequences_root=real_rw_nodes.sequences_root,
            sequence_lock=real_rw_nodes.sequence_lock,
            sequence_read_lock=tracking_read_lock,
        )
        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: projects_by_id.get(pid),
        )
        fake_store = types.SimpleNamespace(sequence_dir=lambda root, name: os.path.join(root, name))
        fake_folder_paths = types.SimpleNamespace(get_output_directory=lambda: self.tmp.name)

        copy_started = threading.Event()
        allow_copy_finish = threading.Event()
        real_copy2 = shutil.copy2

        def slowed_copy2(src, dst, *args, **kwargs):
            if not copy_started.is_set():
                copy_started.set()
                if not allow_copy_finish.wait(timeout=5.0):
                    raise TimeoutError("Timed out waiting for corpus concurrent lock checks")
            return real_copy2(src, dst, *args, **kwargs)

        result_box: dict = {}
        errors: list[BaseException] = []

        import h3_continuity
        fake_lib_svc = types.SimpleNamespace()

        def run_corpus():
            try:
                with mock.patch.dict(
                    sys.modules,
                    {
                        "folder_paths": fake_folder_paths,
                        "h3_continuity.project_store": fake_project_store,
                        "h3_continuity.nodes": fake_nodes,
                        "h3_continuity.store": fake_store,
                        "h3_continuity.library_service": fake_lib_svc,
                    },
                ), mock.patch.object(
                    h3_continuity, "project_store", fake_project_store, create=True
                ), mock.patch.object(
                    h3_continuity, "nodes", fake_nodes, create=True
                ), mock.patch.object(
                    h3_continuity, "store", fake_store, create=True
                ), mock.patch.object(
                    h3_continuity, "library_service", fake_lib_svc, create=True
                ), mock.patch.object(dataset_export.shutil, "copy2", side_effect=slowed_copy2):
                    result_box["res"] = dataset_export.export_corpus_dataset(
                        project_ids=["proj_z", "proj_demo", "proj_a"],
                        output_dir="corpus_concurrent_copy",
                        min_rating=4,
                        link_mode="copy",
                    )
            except BaseException as exc:
                errors.append(exc)

        t_export = threading.Thread(target=run_corpus)
        t_export.start()
        try:
            self.assertTrue(copy_started.wait(timeout=5.0), f"corpus export did not reach copy stage: {errors!r}")
            for folder in (seq_a_dir, self.seq_dir, seq_z_dir):
                writer_ok = threading.Event()
                reader_ok = threading.Event()

                def _check(f=folder, w=writer_ok, r=reader_ok):
                    with real_rw_nodes.sequence_lock(f):
                        w.set()
                    with real_rw_nodes.sequence_read_lock(f):
                        r.set()

                t_chk = threading.Thread(target=_check)
                t_chk.start()
                self.assertTrue(writer_ok.wait(timeout=2.0), f"writer blocked on {folder}")
                self.assertTrue(reader_ok.wait(timeout=2.0), f"reader blocked on {folder}")
                t_chk.join(timeout=2.0)
        finally:
            allow_copy_finish.set()
            t_export.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(max_concurrent_locks, 1)
        self.assertTrue(result_box["res"]["ok"])
        self.assertEqual(result_box["res"]["sample_count"], 7)

    def test_concurrent_delete_and_replace_after_snapshot_succeeds_cleanly(self):
        """Deleting or replacing source take paths after snapshot must not corrupt or fail the export."""
        seg1_latent = os.path.join(self.seq_dir, "seg_0001.safetensors")
        seg1_video = os.path.join(self.seq_dir, "seg_0001.mp4")
        take1_dir = os.path.join(self.seq_dir, "takes", "2026-11-04T07-29-00")
        take1_latent = os.path.join(take1_dir, "seg_0002.safetensors")
        take1_video = os.path.join(take1_dir, "seg_0002.mp4")
        take1_overlap = os.path.join(take1_dir, "seg_0002_overlap.mp4")

        with open(seg1_latent, "rb") as h:
            orig_seg1_latent = h.read()
        with open(seg1_video, "rb") as h:
            orig_seg1_video = h.read()
        with open(take1_latent, "rb") as h:
            orig_take1_latent = h.read()
        with open(take1_video, "rb") as h:
            orig_take1_video = h.read()
        with open(take1_overlap, "rb") as h:
            orig_take1_overlap = h.read()

        mutated = False
        real_link_or_copy = dataset_export._link_or_copy

        def mutate_then_stage(src, dst, link_mode, **kwargs):
            nonlocal mutated
            if not mutated:
                mutated = True
                # Simulate a concurrent writer atomically replacing active files and deleting an archived take.
                tmp_rep = seg1_latent + ".new"
                with open(tmp_rep, "wb") as h:
                    h.write(b"REPLACED_LATENT_BYTES")
                os.replace(tmp_rep, seg1_latent)

                tmp_vid = seg1_video + ".new"
                with open(tmp_vid, "wb") as h:
                    h.write(b"REPLACED_VIDEO_BYTES")
                os.replace(tmp_vid, seg1_video)

                shutil.rmtree(take1_dir)
            return real_link_or_copy(src, dst, link_mode, **kwargs)

        out_dir = os.path.join(self.tmp.name, "exports", "after_delete")
        with mock.patch.object(dataset_export, "_link_or_copy", side_effect=mutate_then_stage):
            res = dataset_export.export_sequence_dataset(
                self.seq_dir,
                out_dir,
                project_metadata=self.project_meta,
                timeline=self.timeline,
                min_rating=4,
                link_mode="copy",
            )

        self.assertTrue(mutated)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sample_count"], 3)
        by_created = {r["created"]: r for r in self._read_jsonl(res["manifest_path"])}

        with open(os.path.join(out_dir, by_created["2026-11-04T07:30:00"]["files"]["latent"]), "rb") as h:
            self.assertEqual(h.read(), orig_seg1_latent)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:30:00"]["files"]["video"]), "rb") as h:
            self.assertEqual(h.read(), orig_seg1_video)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:29:00"]["files"]["latent"]), "rb") as h:
            self.assertEqual(h.read(), orig_take1_latent)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:29:00"]["files"]["video"]), "rb") as h:
            self.assertEqual(h.read(), orig_take1_video)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:29:00"]["files"]["overlap"]), "rb") as h:
            self.assertEqual(h.read(), orig_take1_overlap)

        # Ensure no temporary pin directories leaked into destination or sequence folder
        self.assertFalse(os.path.exists(os.path.join(out_dir, ".pins")))
        self.assertFalse(any(name.startswith(".h3_export_pin.") for name in os.listdir(self.seq_dir)))

    def test_cross_volume_fallback_copies_under_lock_caches_exdev_and_survives_delete(self):
        """Cross-volume EXDEV must copy under lock with zero open FDs, cache EXDEV, and survive deletes."""
        seg1_latent = os.path.join(self.seq_dir, "seg_0001.safetensors")
        seg1_video = os.path.join(self.seq_dir, "seg_0001.mp4")
        take1_dir = os.path.join(self.seq_dir, "takes", "2026-11-04T07-29-00")
        take1_latent = os.path.join(take1_dir, "seg_0002.safetensors")
        take1_overlap = os.path.join(take1_dir, "seg_0002_overlap.mp4")

        with open(seg1_latent, "rb") as h:
            orig_seg1_latent = h.read()
        with open(seg1_video, "rb") as h:
            orig_seg1_video = h.read()
        with open(take1_latent, "rb") as h:
            orig_take1_latent = h.read()
        with open(take1_overlap, "rb") as h:
            orig_take1_overlap = h.read()

        lock_held = False
        copy_lock_states: list[bool] = []
        link_attempts = 0
        real_copy2 = shutil.copy2
        real_replace = os.replace
        deleted = False

        @contextlib.contextmanager
        def tracking_lock(folder: str):
            nonlocal lock_held
            lock_held = True
            try:
                yield
            finally:
                lock_held = False

        def exdev_link(src, dst):
            nonlocal link_attempts
            link_attempts += 1
            raise OSError(errno.EXDEV, "cross-device")

        def track_copy2(src, dst, *args, **kwargs):
            copy_lock_states.append(lock_held)
            return real_copy2(src, dst, *args, **kwargs)

        def delete_before_phase2_replace(src, dst):
            nonlocal deleted
            if not deleted:
                deleted = True
                # Entire source sequence folder can be removed after Phase 1 without WinError 32
                # because no open source FDs are held across unlocked Phase 2.
                self.assertFalse(lock_held)
                shutil.rmtree(self.seq_dir)
            return real_replace(src, dst)

        out_dir = os.path.join(self.tmp.name, "exports", "cross_vol_ok")
        with mock.patch.object(dataset_export.os, "link", side_effect=exdev_link), \
             mock.patch.object(dataset_export.shutil, "copy2", side_effect=track_copy2), \
             mock.patch.object(dataset_export.os, "replace", side_effect=delete_before_phase2_replace):
            res = dataset_export.export_sequence_dataset(
                self.seq_dir,
                out_dir,
                project_metadata=self.project_meta,
                timeline=self.timeline,
                min_rating=4,
                link_mode="hardlink",
                lock_factory=tracking_lock,
            )

        self.assertTrue(deleted)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sample_count"], 3)
        # Per-volume EXDEV cache must avoid repeated os.link calls across all 7 matched files.
        self.assertEqual(link_attempts, 1)
        self.assertGreaterEqual(len(copy_lock_states), 5)
        self.assertTrue(all(copy_lock_states), "all cross-volume fallback copies must run under lock")
        self.assertFalse(os.path.exists(os.path.join(out_dir, ".pins")))
        self.assertEqual(os.listdir(os.path.dirname(out_dir)), ["cross_vol_ok"])

        with open(res["metadata_path"], encoding="utf-8") as h:
            meta = json.load(h)
        self.assertEqual(meta["link_modes_used"], ["copy"])

        by_created = {r["created"]: r for r in self._read_jsonl(res["manifest_path"])}
        with open(os.path.join(out_dir, by_created["2026-11-04T07:30:00"]["files"]["latent"]), "rb") as h:
            self.assertEqual(h.read(), orig_seg1_latent)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:30:00"]["files"]["video"]), "rb") as h:
            self.assertEqual(h.read(), orig_seg1_video)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:29:00"]["files"]["latent"]), "rb") as h:
            self.assertEqual(h.read(), orig_take1_latent)
        with open(os.path.join(out_dir, by_created["2026-11-04T07:29:00"]["files"]["overlap"]), "rb") as h:
            self.assertEqual(h.read(), orig_take1_overlap)

    def test_cross_volume_fallback_scales_past_64_files_without_unpinned_toctou(self):
        """More than 64 files under EXDEV must all be copied under lock with no silent unpinned TOCTOU."""
        big_seq = os.path.join(self.tmp.name, "h3_sequences", "big_seq")
        os.makedirs(big_seq, exist_ok=True)
        num_samples = 70
        segments = []
        expected_bytes: dict[str, bytes] = {}
        for i in range(1, num_samples + 1):
            stem = f"seg_{i:04d}"
            created = f"2026-11-05T00:{i // 60:02d}:{i % 60:02d}"
            entry = {
                "index": i,
                "stem": stem,
                "frames": 81,
                "context_frames": 0,
                "played": 81,
                "created": created,
                "timeline": {"box": f"b{i}", "kind": "box"},
            }
            segments.append(entry)
            latent_path = os.path.join(big_seq, f"{stem}.safetensors")
            payload = f"SAMPLE_{i:04d}_BYTES".encode("utf-8")
            _write_fake_safetensors(latent_path, entry, tensors={"video": payload})
            with open(latent_path, "rb") as h:
                expected_bytes[created] = h.read()

        with open(os.path.join(big_seq, "manifest.json"), "w", encoding="utf-8") as h:
            json.dump({"version": 1, "name": "big_seq", "segments": segments, "takes": []}, h)

        link_attempts = 0

        def exdev_link(src, dst):
            nonlocal link_attempts
            link_attempts += 1
            raise OSError(errno.EXDEV, "cross-device")

        mutated = False
        real_replace = os.replace

        def wipe_sources_in_phase2(src, dst):
            nonlocal mutated
            if not mutated:
                mutated = True
                # Overwrite every live source file after Phase 1; none should leak into export.
                for i in range(1, num_samples + 1):
                    p = os.path.join(big_seq, f"seg_{i:04d}.safetensors")
                    with open(p, "wb") as h:
                        h.write(b"CORRUPTED_AFTER_LOCK")
            return real_replace(src, dst)

        out_dir = os.path.join(self.tmp.name, "exports", "big_cross_vol")
        with mock.patch.object(dataset_export.os, "link", side_effect=exdev_link), \
             mock.patch.object(dataset_export.os, "replace", side_effect=wipe_sources_in_phase2):
            res = dataset_export.export_sequence_dataset(
                big_seq,
                out_dir,
                link_mode="copy",
            )

        self.assertTrue(mutated)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sample_count"], num_samples)
        self.assertEqual(link_attempts, 1)
        records = self._read_jsonl(res["manifest_path"])
        self.assertEqual(len(records), num_samples)
        for rec in records:
            with open(os.path.join(out_dir, rec["files"]["latent"]), "rb") as h:
                self.assertEqual(h.read(), expected_bytes[rec["created"]])

    def test_phase1_pin_exception_releases_lock_and_cleans_temp_dirs(self):
        """If pin() raises mid-snapshot in Phase 1, the lock must be released and temp dirs cleaned."""
        real_rw_nodes = self._make_real_rw_nodes_stub()
        real_pin = dataset_export._PinManager.pin
        pin_calls = 0

        def fail_on_second_pin(pin_mgr, src_path, sequence_folder):
            nonlocal pin_calls
            pin_calls += 1
            if pin_calls == 2:
                raise OSError(errno.ENOSPC, "disk full during phase 1")
            return real_pin(pin_mgr, src_path, sequence_folder)

        out_fail = os.path.join(self.tmp.name, "exports_phase1_fail", "failed_bundle")
        with mock.patch.object(dataset_export._PinManager, "pin", autospec=True, side_effect=fail_on_second_pin):
            with self.assertRaises(OSError):
                dataset_export.export_sequence_dataset(
                    self.seq_dir,
                    out_fail,
                    project_metadata=self.project_meta,
                    timeline=self.timeline,
                    min_rating=4,
                    link_mode="copy",
                    lock_factory=real_rw_nodes.sequence_read_lock,
                )

        self.assertEqual(pin_calls, 2)
        # Sequence read lock must have been released so a writer acquires immediately.
        writer_acquired = threading.Event()

        def try_write():
            with real_rw_nodes.sequence_lock(self.seq_dir):
                writer_acquired.set()

        t = threading.Thread(target=try_write)
        t.start()
        self.assertTrue(writer_acquired.wait(timeout=2.0), "sequence read lock leaked after Phase 1 exception")
        t.join(timeout=2.0)

        # Both staging_dir and sibling pin dir must be removed from parent_dir.
        self.assertEqual(os.listdir(os.path.dirname(out_fail)), [])
        self.assertFalse(any(name.startswith(".h3_export_pin.") for name in os.listdir(self.seq_dir)))

    def test_export_sequences_dataset_locks_manifest_probe_when_sequence_omitted(self):
        """When project_metadata['sequence'] is omitted, the manifest probe must acquire lock_factory."""
        lock_held = False
        probe_lock_states: list[bool] = []
        real_load_manifest = dataset_export._load_sequence_manifest

        @contextlib.contextmanager
        def tracking_lock(folder: str):
            nonlocal lock_held
            lock_held = True
            try:
                yield
            finally:
                lock_held = False

        def tracked_load_manifest(folder: str):
            probe_lock_states.append(lock_held)
            return real_load_manifest(folder)

        out_dir = os.path.join(self.tmp.name, "exports", "locked_probe")
        with mock.patch.object(dataset_export, "_load_sequence_manifest", side_effect=tracked_load_manifest):
            res = dataset_export.export_sequences_dataset(
                [{"sequence_folder": self.seq_dir, "project_metadata": {}, "timeline": self.timeline}],
                out_dir,
                min_rating=4,
                lock_factory=tracking_lock,
            )

        self.assertTrue(res["ok"])
        self.assertGreaterEqual(len(probe_lock_states), 2)
        self.assertTrue(all(probe_lock_states), "manifest probe and snapshot reads must both run under lock")

    def test_sibling_pin_dir_never_leaks_into_committed_destination(self):
        """Even if pin_manager.close() cannot delete the pin dir (e.g. AV lock), destination stays clean."""
        created_pin_dirs: list[str] = []
        real_ensure = dataset_export._PinManager._ensure_primary_dir

        def track_pin_dir(pin_mgr):
            d = real_ensure(pin_mgr)
            if d not in created_pin_dirs:
                created_pin_dirs.append(d)
            return d

        out_dir = os.path.join(self.tmp.name, "exports", "sibling_pin_check")
        # Simulate Windows AV/indexer preventing rmtree of the pin dir during close().
        with mock.patch.object(dataset_export._PinManager, "_ensure_primary_dir", autospec=True, side_effect=track_pin_dir), \
             mock.patch.object(dataset_export._PinManager, "close", return_value=None):
            res = dataset_export.export_sequence_dataset(
                self.seq_dir,
                out_dir,
                project_metadata=self.project_meta,
                timeline=self.timeline,
                min_rating=4,
                link_mode="copy",
            )

        self.assertTrue(res["ok"])
        self.assertEqual(len(created_pin_dirs), 1)
        pin_dir = created_pin_dirs[0]
        # Pin dir must be a sibling inside parent_dir, never inside committed destination.
        self.assertEqual(os.path.dirname(pin_dir), os.path.dirname(out_dir))
        self.assertFalse(os.path.exists(os.path.join(out_dir, ".pins")))
        self.assertEqual(sorted(os.listdir(out_dir)), ["dataset.json", "manifest.jsonl", "samples"])
        # Clean up simulated locked pin dir.
        shutil.rmtree(pin_dir, ignore_errors=True)

    def test_lineage_parent_closure_across_curation_filters_and_deduplication(self):
        """Pulls in immediate parent across rating/tag/active_only/excluded_tag, deduplicates, and skips parent sidecars."""
        seq_dir = os.path.join(self.tmp.name, "h3_sequences", "lineage_seq")
        os.makedirs(seq_dir, exist_ok=True)

        # Chain: seg1 (root, rating 1, excluded tag) -> seg2 (cont, rating 2) -> seg3 (cont, rating 5, keeper)
        # Plus archived take parent_take (rating 1) -> seg4 (active cont, rating 5, keeper)
        # Plus orphaned seg5 (active cont, rating 5, keeper, carried_from missing)
        seg1 = {
            "index": 1, "stem": "seg_0001", "frames": 81, "context_frames": 0, "played": 81,
            "created": "2026-11-05T01:00:00", "timeline": {"box": "b1", "seed": 1},
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
        }
        seg2 = {
            "index": 2, "stem": "seg_0002", "frames": 97, "context_frames": 16, "played": 81,
            "created": "2026-11-05T01:01:00", "carried_from": "2026-11-05T01:00:00",
            "timeline": {"box": "b2", "seed": 2},
            "video": {
                "file": "seg_0002.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81,
                "overlap": {"file": "seg_0002_overlap.mp4", "frames": 4, "fps": 24},
            },
        }
        seg3 = {
            "index": 3, "stem": "seg_0003", "frames": 97, "context_frames": 16, "played": 81,
            "created": "2026-11-05T01:02:00", "carried_from": "2026-11-05T01:01:00",
            "timeline": {"box": "b3", "seed": 3},
            "video": {"file": "seg_0003.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
        }
        seg3_alt = {
            "index": 3, "stem": "seg_0003_alt", "frames": 97, "context_frames": 16, "played": 81,
            "created": "2026-11-05T01:02:30", "carried_from": "2026-11-05T01:01:00",
            "timeline": {"box": "b3", "seed": 30},
        }
        parent_take = {
            "index": 4, "stem": "seg_0004_old", "frames": 81, "context_frames": 0, "played": 81,
            "created": "2026-11-05T01:03:00", "timeline": {"box": "b4", "seed": 4},
            "video": {"file": "seg_0004_old.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
        }
        seg4 = {
            "index": 5, "stem": "seg_0005", "frames": 97, "context_frames": 16, "played": 81,
            "created": "2026-11-05T01:04:00", "carried_from": "2026-11-05T01:03:00",
            "timeline": {"box": "b5", "seed": 5},
        }
        seg5_orphan = {
            "index": 6, "stem": "seg_0006", "frames": 97, "context_frames": 16, "played": 81,
            "created": "2026-11-05T01:05:00", "carried_from": "2026-11-05T99:99:99",
            "timeline": {"box": "b6", "seed": 6},
        }

        manifest = {"version": 1, "name": "lineage_seq", "segments": [seg1, seg2, seg3, seg3_alt, seg4, seg5_orphan], "takes": []}
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        for seg in (seg1, seg2, seg3, seg3_alt, seg4, seg5_orphan):
            _write_fake_safetensors(os.path.join(seq_dir, f"{seg['stem']}.safetensors"), seg)
        with open(os.path.join(seq_dir, "seg_0002.mp4"), "wb") as handle:
            handle.write(b"MP4_SEG2")
        with open(os.path.join(seq_dir, "seg_0002_overlap.mp4"), "wb") as handle:
            handle.write(b"MP4_SEG2_OVL")
        with open(os.path.join(seq_dir, "seg_0003.mp4"), "wb") as handle:
            handle.write(b"MP4_SEG3")

        take_dir = os.path.join(seq_dir, "takes", "2026-11-05T01-03-00")
        _write_fake_safetensors(os.path.join(take_dir, "seg_0004_old.safetensors"), parent_take)
        with open(os.path.join(take_dir, "seg_0004_old.mp4"), "wb") as handle:
            handle.write(b"MP4_TAKE4")

        marks = {
            "version": 1,
            "takes": {
                "2026-11-05T01:00:00": {"rating": 1, "tag": "blurry"},
                "2026-11-05T01:01:00": {"rating": 2, "tag": "blurry"},
                "2026-11-05T01:02:00": {"rating": 5, "tag": "keeper"},
                "2026-11-05T01:02:30": {"rating": 4, "tag": "keeper"},
                "2026-11-05T01:03:00": {"rating": 1, "tag": "draft"},
                "2026-11-05T01:04:00": {"rating": 5, "tag": "keeper"},
                "2026-11-05T01:05:00": {"rating": 5, "tag": "keeper"},
            },
        }
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(marks, handle)

        out_dir = os.path.join(self.tmp.name, "exports", "lineage_closure")
        res = dataset_export.export_sequence_dataset(
            seq_dir,
            out_dir,
            min_rating=4,
            required_tags=["keeper"],
            excluded_tags=["blurry"],
            active_only=True,
            continuation_only=True,
            include_video=True,
            include_overlap=True,
        )
        self.assertTrue(res["ok"])
        # Primary: seg3, seg3_alt, seg4, seg5_orphan (4)
        # Lineage parents: seg2 (deduplicated for seg3 & seg3_alt, NOT seg1!) + parent_take (from archived take!) (2)
        self.assertEqual(res["sample_count"], 6)
        self.assertEqual(res["lineage_parent_count"], 2)
        self.assertEqual(res["verified_pair_count"], 3)
        self.assertEqual(res["orphaned_continuation_count"], 1)

        records = self._read_jsonl(res["manifest_path"])
        by_created = {r["created"]: r for r in records}
        # Non-recursive: seg1 is NOT pulled in
        self.assertNotIn("2026-11-05T01:00:00", by_created)
        self.assertEqual(by_created["2026-11-05T01:01:00"]["sample_role"], "lineage_parent")
        self.assertEqual(by_created["2026-11-05T01:03:00"]["sample_role"], "lineage_parent")
        # Context-only parents omit video and overlap sidecars even when include_video/include_overlap=True
        self.assertNotIn("video", by_created["2026-11-05T01:01:00"]["files"])
        self.assertNotIn("overlap", by_created["2026-11-05T01:01:00"]["files"])
        self.assertNotIn("video", by_created["2026-11-05T01:03:00"]["files"])
        # Primary keeps its video sidecar
        self.assertIn("video", by_created["2026-11-05T01:02:00"]["files"])

        with open(res["metadata_path"], encoding="utf-8") as handle:
            meta = json.load(handle)
        self.assertEqual(meta["counts"]["lineage_parent_count"], 2)
        self.assertEqual(meta["counts"]["verified_pair_count"], 3)
        self.assertEqual(meta["counts"]["orphaned_continuation_count"], 1)
        self.assertTrue(meta["filters"]["include_lineage_parents"])

    def test_corpus_export_keeps_lineage_parents_in_child_sequence_split_and_cli_flag(self):
        """Pulled-in parents share their child's sequence split and CLI --no-include-lineage-parents works."""
        sources = []
        for idx in range(4):
            seq_name = f"corp_seq_{idx:02d}"
            seq_dir = os.path.join(self.tmp.name, "h3_sequences", seq_name)
            os.makedirs(seq_dir, exist_ok=True)
            t1 = f"2026-11-0{idx + 1}T10:00:00"
            t2 = f"2026-11-0{idx + 1}T10:01:00"
            seg1 = {"index": 1, "stem": "seg_0001", "frames": 81, "context_frames": 0, "played": 81, "created": t1}
            seg2 = {
                "index": 2, "stem": "seg_0002", "frames": 97, "context_frames": 22, "played": 75,
                "created": t2, "carried_from": t1,
            }
            with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "name": seq_name, "segments": [seg1, seg2], "takes": []}, handle)
            _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg1)
            _write_fake_safetensors(os.path.join(seq_dir, "seg_0002.safetensors"), seg2)
            with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "takes": {t1: {"rating": 2, "tag": ""}, t2: {"rating": 5, "tag": ""}}}, handle)
            sources.append({"sequence_folder": seq_dir, "project_metadata": {"id": f"p_{idx}", "sequence": seq_name}})

        out_dir = os.path.join(self.tmp.name, "exports", "corpus_lineage")
        res = dataset_export.export_sequences_dataset(
            sources,
            out_dir,
            min_rating=4,
            continuation_only=True,
            test_fraction=0.25,
            split_seed=42,
        )
        self.assertEqual(res["sample_count"], 8)
        self.assertEqual(res["lineage_parent_count"], 4)
        self.assertEqual(res["verified_pair_count"], 4)
        self.assertEqual(res["orphaned_continuation_count"], 0)
        records = self._read_jsonl(res["manifest_path"])
        by_seq_role: dict[str, dict[str, str]] = {}
        for r in records:
            by_seq_role.setdefault(r["sequence"], {})[r["sample_role"]] = r["split"]
        for seq_name, role_splits in by_seq_role.items():
            self.assertEqual(role_splits["primary"], role_splits["lineage_parent"], f"Split mismatch for {seq_name}")

        # Verify CLI --no-include-lineage-parents disables parent closure
        cli_out = os.path.join(self.tmp.name, "exports", "cli_no_parents")
        script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "export_dataset.py")
        proc = subprocess.run(
            [
                sys.executable,
                script,
                "--sequence-dir",
                sources[0]["sequence_folder"],
                "--output",
                cli_out,
                "--min-rating",
                "4",
                "--continuation-only",
                "--no-include-lineage-parents",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        cli_res = json.loads(proc.stdout)
        self.assertEqual(cli_res["sample_count"], 1)
        self.assertEqual(cli_res["lineage_parent_count"], 0)
        self.assertEqual(cli_res["verified_pair_count"], 0)
        self.assertEqual(cli_res["orphaned_continuation_count"], 1)

    def test_lineage_closure_whitespace_context_frames_dry_run_parity_and_non_bool_rejection(self):
        """Whitespace-padded IDs match, context_frames==0 skips parent closure, dry_run matches real counts, and non-bool is rejected."""
        # 1. Non-bool include_lineage_parents is rejected
        for bad_val in ("false", "true", 1, 0, None):
            with self.assertRaises(ValueError):
                dataset_export.export_sequence_dataset(
                    self.seq_dir,
                    os.path.join(self.tmp.name, "exports", "bad_bool"),
                    include_lineage_parents=bad_val,  # type: ignore[arg-type]
                    dry_run=True,
                )

        # 2. Whitespace-padded created / carried_from resolves in Pass 2 and _summarize_lineage_counts
        ws_seq = os.path.join(self.tmp.name, "h3_sequences", "ws_lineage_seq")
        os.makedirs(ws_seq, exist_ok=True)
        seg1 = {
            "index": 1, "stem": "seg_0001", "frames": 81, "context_frames": 0, "played": 81,
            "created": "  2026-12-01T10:00:00  ",
        }
        seg2 = {
            "index": 2, "stem": "seg_0002", "frames": 97, "context_frames": 22, "played": 75,
            "created": " 2026-12-01T10:01:00 ",
            "carried_from": "\t2026-12-01T10:00:00 ",
        }
        with open(os.path.join(ws_seq, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "name": "ws_lineage_seq", "segments": [seg1, seg2], "takes": []}, handle)
        _write_fake_safetensors(os.path.join(ws_seq, "seg_0001.safetensors"), seg1)
        _write_fake_safetensors(os.path.join(ws_seq, "seg_0002.safetensors"), seg2)
        with open(os.path.join(ws_seq, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(
                {"version": 1, "takes": {seg1["created"]: {"rating": 1, "tag": ""}, seg2["created"]: {"rating": 5, "tag": ""}}},
                handle,
            )

        ws_out = os.path.join(self.tmp.name, "exports", "ws_lineage_out")
        dry_ws = dataset_export.export_sequence_dataset(
            ws_seq, ws_out, min_rating=4, continuation_only=True, dry_run=True
        )
        real_ws = dataset_export.export_sequence_dataset(
            ws_seq, ws_out, min_rating=4, continuation_only=True, dry_run=False
        )
        for key in ("sample_count", "lineage_parent_count", "verified_pair_count", "orphaned_continuation_count"):
            self.assertEqual(dry_ws[key], real_ws[key], f"dry_run parity mismatch on {key}")
        self.assertEqual(real_ws["sample_count"], 2)
        self.assertEqual(real_ws["lineage_parent_count"], 1)
        self.assertEqual(real_ws["verified_pair_count"], 1)
        self.assertEqual(real_ws["orphaned_continuation_count"], 0)

        # 3. Primary with context_frames == 0 and non-empty carried_from does NOT pull in unused lineage_parent
        zctx_seq = os.path.join(self.tmp.name, "h3_sequences", "zero_ctx_seq")
        os.makedirs(zctx_seq, exist_ok=True)
        z1 = {"index": 1, "stem": "seg_0001", "frames": 81, "context_frames": 0, "played": 81, "created": "2026-12-02T10:00:00"}
        z2 = {
            "index": 2, "stem": "seg_0002", "frames": 81, "context_frames": 0, "played": 81,
            "created": "2026-12-02T10:01:00", "carried_from": "2026-12-02T10:00:00",
        }
        with open(os.path.join(zctx_seq, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "name": "zero_ctx_seq", "segments": [z1, z2], "takes": []}, handle)
        _write_fake_safetensors(os.path.join(zctx_seq, "seg_0001.safetensors"), z1)
        _write_fake_safetensors(os.path.join(zctx_seq, "seg_0002.safetensors"), z2)
        with open(os.path.join(zctx_seq, "takes_marks.json"), "w", encoding="utf-8") as handle:
            json.dump(
                {"version": 1, "takes": {z1["created"]: {"rating": 1, "tag": ""}, z2["created"]: {"rating": 5, "tag": ""}}},
                handle,
            )

        zctx_out = os.path.join(self.tmp.name, "exports", "zctx_out")
        res_zctx = dataset_export.export_sequence_dataset(zctx_seq, zctx_out, min_rating=4, continuation_only=True)
        self.assertEqual(res_zctx["sample_count"], 1)
        self.assertEqual(res_zctx["lineage_parent_count"], 0)
        self.assertEqual(res_zctx["verified_pair_count"], 0)
        self.assertEqual(res_zctx["orphaned_continuation_count"], 0)

        # 4. Corpus dry_run vs real export lineage-count parity
        corpus_sources = [
            {"sequence_folder": ws_seq, "project_metadata": {"id": "p_ws", "sequence": "ws_lineage_seq"}},
            {"sequence_folder": zctx_seq, "project_metadata": {"id": "p_zctx", "sequence": "zero_ctx_seq"}},
        ]
        corpus_out = os.path.join(self.tmp.name, "exports", "corpus_parity")
        dry_corp = dataset_export.export_sequences_dataset(
            corpus_sources, corpus_out, min_rating=4, continuation_only=True, dry_run=True
        )
        real_corp = dataset_export.export_sequences_dataset(
            corpus_sources, corpus_out, min_rating=4, continuation_only=True, dry_run=False
        )
        for key in ("sample_count", "lineage_parent_count", "verified_pair_count", "orphaned_continuation_count"):
            self.assertEqual(dry_corp[key], real_corp[key], f"corpus dry_run parity mismatch on {key}")
        self.assertEqual(real_corp["lineage_parent_count"], 1)
        self.assertEqual(real_corp["verified_pair_count"], 1)
        self.assertEqual(real_corp["orphaned_continuation_count"], 0)

    def test_folder_corpus_skips_unrendered_projects_while_explicit_ids_stay_strict(self):
        """Folder export skips draft/unrendered projects and reports skipped_projects; explicit project_ids fails fast."""
        _seq_a_dir, _meta_a, tl_a = self._build_extra_sequence("alpha_seq")
        datasets_dir = os.path.join(self.tmp.name, "h3_datasets")

        projects_by_id = {
            "proj_a": {"id": "proj_a", "title": "Alpha Rendered", "sequence": "alpha_seq", "revision": 1, "timeline": tl_a},
            "proj_draft_no_seq": {"id": "proj_draft_no_seq", "title": "Draft Idea", "sequence": "", "revision": 1, "timeline": {}},
            "proj_missing_dir": {"id": "proj_missing_dir", "title": "Imported Plan", "sequence": "never_rendered_seq", "revision": 1, "timeline": {}},
        }

        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: projects_by_id.get(pid),
        )
        fake_nodes = types.SimpleNamespace(
            sequences_root=lambda: os.path.join(self.tmp.name, "h3_sequences"),
            sequence_read_lock=lambda folder: contextlib.nullcontext(),
        )
        fake_store = types.SimpleNamespace(
            sequence_dir=lambda root, name: os.path.join(root, name),
        )
        fake_folder_paths = types.SimpleNamespace(
            get_output_directory=lambda: self.tmp.name,
        )

        folder_listings = {
            "General": [{"id": "proj_a"}, {"id": "proj_draft_no_seq"}, {"id": "proj_missing_dir"}],
            "DraftsOnly": [{"id": "proj_draft_no_seq"}, {"id": "proj_missing_dir"}],
        }
        fake_library_service = types.SimpleNamespace(
            list_projects=lambda **kwargs: {"projects": folder_listings.get(kwargs.get("folder"), [])},
        )

        pkg = sys.modules["h3_continuity"]
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "folder_paths": fake_folder_paths,
                    "h3_continuity.project_store": fake_project_store,
                    "h3_continuity.nodes": fake_nodes,
                    "h3_continuity.store": fake_store,
                    "h3_continuity.library_service": fake_library_service,
                },
            ),
            mock.patch.object(pkg, "project_store", fake_project_store, create=True),
            mock.patch.object(pkg, "nodes", fake_nodes, create=True),
            mock.patch.object(pkg, "store", fake_store, create=True),
            mock.patch.object(pkg, "library_service", fake_library_service, create=True),
        ):
            res = dataset_export.export_corpus_dataset(
                folder="General",
                output_dir="general_corpus",
                min_rating=4,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["dry_run"])
            self.assertEqual(res["sample_count"], 2)
            self.assertEqual(res["project_ids"], ["proj_a"])
            self.assertEqual(len(res["skipped_projects"]), 2)
            skipped_by_id = {p["id"]: p for p in res["skipped_projects"]}
            self.assertEqual(skipped_by_id["proj_draft_no_seq"]["reason"], "no_sequence")
            self.assertEqual(skipped_by_id["proj_missing_dir"]["reason"], "missing_sequence_folder")
            self.assertEqual(skipped_by_id["proj_missing_dir"]["sequence"], "never_rendered_seq")

            with open(os.path.join(datasets_dir, "general_corpus", "dataset.json"), encoding="utf-8") as handle:
                meta = json.load(handle)
            self.assertEqual(len(meta["skipped_projects"]), 2)

            # Folder with zero exportable projects raises ValueError
            with self.assertRaises(ValueError):
                dataset_export.export_corpus_dataset(folder="DraftsOnly", output_dir="drafts_only")

            # Explicit project_ids remains strict and fails fast on missing sequence directory
            with self.assertRaises(ValueError):
                dataset_export.export_corpus_dataset(
                    project_ids=["proj_a", "proj_missing_dir"],
                    output_dir="strict_fail",
                )

    def test_splits_assigned_after_filtering_exclude_empty_sequences(self):
        """With 3 populated sequences and 1 empty sequence (test_fraction=0.25, split_seed=1), a populated sequence gets test."""
        seq_a_dir, meta_a, tl_a = self._build_extra_sequence("seq_alpha")
        seq_b_dir, meta_b, tl_b = self._build_extra_sequence("seq_beta")
        seq_c_dir, meta_c, tl_c = self._build_extra_sequence("seq_gamma")

        # Create an empty sequence folder (no rendered segments)
        empty_seq_dir = os.path.join(self.tmp.name, "h3_sequences", "seq_empty")
        os.makedirs(empty_seq_dir, exist_ok=True)
        with open(os.path.join(empty_seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "name": "seq_empty", "segments": [], "takes": []}, handle)

        out_dir = os.path.join(self.tmp.name, "exports", "post_filter_splits")
        res = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": seq_a_dir, "project_metadata": {"id": "p_a", "title": "A", "sequence": "seq_alpha"}, "timeline": tl_a},
                {"sequence_folder": seq_b_dir, "project_metadata": {"id": "p_b", "title": "B", "sequence": "seq_beta"}, "timeline": tl_b},
                {"sequence_folder": seq_c_dir, "project_metadata": {"id": "p_c", "title": "C", "sequence": "seq_gamma"}, "timeline": tl_c},
                {"sequence_folder": empty_seq_dir, "project_metadata": {"id": "p_e", "title": "Empty", "sequence": "seq_empty"}, "timeline": {}},
            ],
            out_dir,
            min_rating=4,
            test_fraction=0.25,
            split_seed=1,
        )

        self.assertTrue(res["ok"])
        splits = res["splits"]
        self.assertEqual(len(splits["test_sequences"]), 1)
        self.assertNotIn("seq_empty", splits["test_sequences"])
        self.assertNotIn("seq_empty", splits["train_sequences"])
        self.assertNotIn("seq_empty", splits["sequence_splits"])
        self.assertGreater(splits["counts"]["test"], 0)
        self.assertGreater(splits["counts"]["train"], 0)

        by_pid = {p["id"]: p for p in res["projects"]}
        self.assertIsNone(by_pid["p_e"]["split"])
        self.assertEqual(by_pid["p_e"]["sample_count"], 0)
        for pid in ("p_a", "p_b", "p_c"):
            self.assertIn(by_pid[pid]["split"], ("train", "test"))

    def test_dry_run_writes_no_files_skips_overwrite_check_and_locks_sequences(self):
        """dry_run=True across single, project, corpus, and CLI creates no files/temp dirs and works when output_dir exists."""
        seq_b_dir, _meta_b, tl_b = self._build_extra_sequence("beta_seq")
        exports_parent = os.path.join(self.tmp.name, "dry_run_parent")
        existing_out = os.path.join(exports_parent, "already_exists")
        os.makedirs(existing_out, exist_ok=True)
        sentinel = os.path.join(existing_out, "keep.txt")
        with open(sentinel, "w", encoding="utf-8") as handle:
            handle.write("do not touch")

        # 1. Single sequence dry_run on existing non-empty destination without overwrite=True
        lock_calls: list[str] = []

        @contextlib.contextmanager
        def _track_lock(folder: str):
            lock_calls.append(os.path.basename(folder))
            yield

        res_single = dataset_export.export_sequence_dataset(
            self.seq_dir,
            existing_out,
            project_metadata=self.project_meta,
            timeline=self.timeline,
            min_rating=4,
            overwrite=False,
            dry_run=True,
            lock_factory=_track_lock,
        )
        self.assertTrue(res_single["ok"])
        self.assertTrue(res_single["dry_run"])
        self.assertEqual(res_single["sample_count"], 3)
        self.assertGreater(res_single["skipped_count"], 0)
        self.assertEqual(res_single["skipped_projects"], [])
        self.assertIsNone(res_single["manifest_path"])
        self.assertIsNone(res_single["metadata_path"])
        self.assertEqual(lock_calls, ["demo_seq"])
        self.assertEqual(os.listdir(exports_parent), ["already_exists"])
        self.assertEqual(os.listdir(existing_out), ["keep.txt"])

        # 2. Multi-sequence dry_run against a brand-new parent dir must not even create parent_dir
        uncreated_parent = os.path.join(self.tmp.name, "never_created_parent")
        uncreated_out = os.path.join(uncreated_parent, "bundle")
        lock_calls.clear()
        res_multi = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": self.seq_dir, "project_metadata": self.project_meta, "timeline": self.timeline},
                {"sequence_folder": seq_b_dir, "project_metadata": {"id": "proj_b", "title": "Beta", "sequence": "beta_seq"}, "timeline": tl_b},
            ],
            uncreated_out,
            min_rating=4,
            dry_run=True,
            lock_factory=_track_lock,
        )
        self.assertTrue(res_multi["ok"])
        self.assertTrue(res_multi["dry_run"])
        self.assertEqual(res_multi["sample_count"], 5)
        self.assertEqual(res_multi["skipped_projects"], [])
        self.assertEqual(len(res_multi["projects"]), 2)
        self.assertGreater(res_multi["splits"]["counts"]["train"], 0)
        self.assertGreater(res_multi["splits"]["counts"]["test"], 0)
        self.assertEqual(lock_calls, ["beta_seq", "demo_seq"])
        self.assertFalse(os.path.exists(uncreated_parent))

        # 3. CLI --dry-run without --output succeeds and writes nothing
        cli_script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools", "export_dataset.py"))
        proc = subprocess.run(
            [sys.executable, cli_script, "--sequence-dir", self.seq_dir, "--min-rating", "4", "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        cli_data = json.loads(proc.stdout)
        self.assertTrue(cli_data["ok"])
        self.assertTrue(cli_data["dry_run"])
        self.assertEqual(cli_data["sample_count"], 3)
        self.assertIsNone(cli_data["output_dir"])

    def test_single_project_dry_run_and_real_export_share_identical_schema(self):
        """export_sequence_dataset returns identical keys, projects summary, splits=None, and skipped provenance in both modes."""
        out_dir = os.path.join(self.tmp.name, "exports", "schema_parity")
        dry_res = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_dir,
            project_metadata=self.project_meta,
            timeline=self.timeline,
            min_rating=4,
            dry_run=True,
        )
        real_res = dataset_export.export_sequence_dataset(
            self.seq_dir,
            out_dir,
            project_metadata=self.project_meta,
            timeline=self.timeline,
            min_rating=4,
            dry_run=False,
        )

        self.assertEqual(set(dry_res.keys()), set(real_res.keys()))
        self.assertTrue(dry_res["dry_run"])
        self.assertFalse(real_res["dry_run"])
        self.assertIsNone(dry_res["splits"])
        self.assertIsNone(real_res["splits"])
        self.assertEqual(dry_res["projects"], real_res["projects"])
        self.assertEqual(len(real_res["projects"]), 1)
        self.assertEqual(real_res["projects"][0]["id"], self.project_meta["id"])
        self.assertEqual(real_res["projects"][0]["sequence"], self.project_meta["sequence"])
        self.assertEqual(real_res["projects"][0]["sample_count"], real_res["sample_count"])
        self.assertEqual(dry_res["skipped"], real_res["skipped"])
        self.assertGreater(len(real_res["skipped"]), 0)
        for item in real_res["skipped"]:
            self.assertEqual(item.get("project_id"), self.project_meta["id"])
            self.assertEqual(item.get("sequence"), self.project_meta["sequence"])

    def test_post_filter_splits_edge_cases_zero_matched_and_single_populated(self):
        """Post-filter splits handle 0 matched samples total and 1 populated + empty sequences cleanly."""
        seq_a_dir, _meta_a, tl_a = self._build_extra_sequence("seq_only_one")
        empty_seq_1 = os.path.join(self.tmp.name, "h3_sequences", "seq_empty_1")
        empty_seq_2 = os.path.join(self.tmp.name, "h3_sequences", "seq_empty_2")
        for folder, name in ((empty_seq_1, "seq_empty_1"), (empty_seq_2, "seq_empty_2")):
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "name": name, "segments": [], "takes": []}, handle)

        # (a) 0 matched samples total across all sequences
        res_zero = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": empty_seq_1, "project_metadata": {"id": "p_e1", "title": "E1", "sequence": "seq_empty_1"}, "timeline": {}},
                {"sequence_folder": empty_seq_2, "project_metadata": {"id": "p_e2", "title": "E2", "sequence": "seq_empty_2"}, "timeline": {}},
            ],
            os.path.join(self.tmp.name, "exports", "zero_matched"),
            test_fraction=0.25,
            split_seed=42,
            dry_run=True,
        )
        self.assertTrue(res_zero["ok"])
        self.assertEqual(res_zero["sample_count"], 0)
        self.assertEqual(res_zero["splits"]["sequence_splits"], {})
        self.assertEqual(res_zero["splits"]["train_sequences"], [])
        self.assertEqual(res_zero["splits"]["test_sequences"], [])
        self.assertEqual(res_zero["splits"]["counts"], {"train": 0, "test": 0})
        for proj in res_zero["projects"]:
            self.assertIsNone(proj["split"])
            self.assertEqual(proj["sample_count"], 0)

        # (b) 1 populated + 2 empty sequences: sole populated gets "train", empties get None
        res_one = dataset_export.export_sequences_dataset(
            [
                {"sequence_folder": seq_a_dir, "project_metadata": {"id": "p_one", "title": "One", "sequence": "seq_only_one"}, "timeline": tl_a},
                {"sequence_folder": empty_seq_1, "project_metadata": {"id": "p_e1", "title": "E1", "sequence": "seq_empty_1"}, "timeline": {}},
                {"sequence_folder": empty_seq_2, "project_metadata": {"id": "p_e2", "title": "E2", "sequence": "seq_empty_2"}, "timeline": {}},
            ],
            os.path.join(self.tmp.name, "exports", "one_populated"),
            min_rating=4,
            test_fraction=0.25,
            split_seed=1,
            dry_run=True,
        )
        self.assertTrue(res_one["ok"])
        self.assertEqual(res_one["splits"]["sequence_splits"], {"seq_only_one": "train"})
        self.assertEqual(res_one["splits"]["train_sequences"], ["seq_only_one"])
        self.assertEqual(res_one["splits"]["test_sequences"], [])
        self.assertGreater(res_one["splits"]["counts"]["train"], 0)
        self.assertEqual(res_one["splits"]["counts"]["test"], 0)
        by_pid = {p["id"]: p for p in res_one["projects"]}
        self.assertEqual(by_pid["p_one"]["split"], "train")
        self.assertIsNone(by_pid["p_e1"]["split"])
        self.assertIsNone(by_pid["p_e2"]["split"])

    def test_dry_run_rejects_invalid_destinations_and_folder_corpus_dry_run_reports_skipped_projects(self):
        """dry_run=True still enforces path safety / non-dir checks, and folder dry_run returns skipped_projects without writing."""
        allowed_root = os.path.join(self.tmp.name, "safe_root")
        os.makedirs(allowed_root, exist_ok=True)

        # Path traversal / allowed_root escape rejected in dry_run
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                "../escape_dir",
                allowed_root=allowed_root,
                dry_run=True,
            )
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                os.path.join(self.tmp.name, "outside_root"),
                allowed_root=allowed_root,
                dry_run=True,
            )

        # Sequence-folder overlap rejected in dry_run
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                os.path.join(self.seq_dir, "nested_out"),
                dry_run=True,
            )
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                os.path.dirname(self.seq_dir),
                dry_run=True,
            )

        # Existing regular file at destination rejected even in dry_run
        existing_file = os.path.join(allowed_root, "not_a_dir.txt")
        with open(existing_file, "w", encoding="utf-8") as handle:
            handle.write("blocker")
        with self.assertRaises(ValueError):
            dataset_export.export_sequence_dataset(
                self.seq_dir,
                "not_a_dir.txt",
                allowed_root=allowed_root,
                dry_run=True,
            )

        # Folder corpus dry_run returns skipped_projects without creating output files or parent dirs
        _seq_a_dir, _meta_a, tl_a = self._build_extra_sequence("dry_folder_seq")
        dry_output_root = os.path.join(self.tmp.name, "dry_corpus_out_root")
        projects_by_id = {
            "proj_ok": {"id": "proj_ok", "title": "Rendered", "sequence": "dry_folder_seq", "revision": 1, "timeline": tl_a},
            "proj_draft": {"id": "proj_draft", "title": "Draft", "sequence": "", "revision": 1, "timeline": {}},
        }
        fake_project_store = types.SimpleNamespace(
            LOCK=contextlib.nullcontext(),
            _validate_id=lambda pid, label="project_id": pid,
            load_current=lambda pid: projects_by_id.get(pid),
        )
        fake_nodes = types.SimpleNamespace(
            sequences_root=lambda: os.path.join(self.tmp.name, "h3_sequences"),
            sequence_read_lock=lambda folder: contextlib.nullcontext(),
        )
        fake_store = types.SimpleNamespace(
            sequence_dir=lambda root, name: os.path.join(root, name),
        )
        fake_folder_paths = types.SimpleNamespace(
            get_output_directory=lambda: dry_output_root,
        )
        fake_library_service = types.SimpleNamespace(
            list_projects=lambda **kwargs: {"projects": [{"id": "proj_ok"}, {"id": "proj_draft"}]},
        )

        pkg = sys.modules["h3_continuity"]
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "folder_paths": fake_folder_paths,
                    "h3_continuity.project_store": fake_project_store,
                    "h3_continuity.nodes": fake_nodes,
                    "h3_continuity.store": fake_store,
                    "h3_continuity.library_service": fake_library_service,
                },
            ),
            mock.patch.object(pkg, "project_store", fake_project_store, create=True),
            mock.patch.object(pkg, "nodes", fake_nodes, create=True),
            mock.patch.object(pkg, "store", fake_store, create=True),
            mock.patch.object(pkg, "library_service", fake_library_service, create=True),
        ):
            res = dataset_export.export_corpus_dataset(
                folder="General",
                output_dir="dry_general",
                min_rating=4,
                dry_run=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["sample_count"], 2)
            self.assertEqual(res["project_ids"], ["proj_ok"])
            self.assertEqual(len(res["skipped_projects"]), 1)
            self.assertEqual(res["skipped_projects"][0]["id"], "proj_draft")
            self.assertEqual(res["skipped_projects"][0]["reason"], "no_sequence")
            self.assertIsNone(res["manifest_path"])
            self.assertIsNone(res["metadata_path"])
            self.assertFalse(os.path.exists(dry_output_root))


class BatchedCorpusSnapshotTest(unittest.TestCase):
    """Regression and edge-case tests for batched SQLite project snapshot loading and unlocked validation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-corpus-snapshot-")
        self.seq_root = os.path.join(self.tmp.name, "output", "h3_sequences")
        os.makedirs(self.seq_root, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _create_rendered_sequence(self, seq_name: str, *, seed: int = 101, prompt: str = "A calm rain shot.") -> dict:
        seq_dir = os.path.join(self.seq_root, seq_name)
        os.makedirs(seq_dir, exist_ok=True)
        seg = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 81,
            "context_frames": 0,
            "played": 81,
            "carried_audio": False,
            "latent_width": 832,
            "latent_height": 480,
            "audio_sample_rate": 48000,
            "created": "2026-11-04T07:30:00",
            "timeline": {"box": "b1", "seed": seed},
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 832, "height": 480, "frames": 81},
        }
        _write_fake_safetensors(os.path.join(seq_dir, "seg_0001.safetensors"), seg)
        with open(os.path.join(seq_dir, "seg_0001.mp4"), "wb") as handle:
            handle.write(b"\x00" * 64)
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "name": seq_name, "segments": [seg], "takes": []}, handle)
        return {
            "version": 1,
            "boxes": [{"id": "b1", "frames": 81, "seed": seed, "prompt": prompt}],
        }

    @contextlib.contextmanager
    def _real_sqlite_project_env(self):
        """Provide real studio_db and project_store backed by an isolated temp SQLite DB."""
        import importlib

        tmp_root = self.tmp.name
        seq_root = self.seq_root
        h3_pkg = sys.modules["h3_continuity"]

        had_folder_paths = "folder_paths" in sys.modules
        had_nodes = "h3_continuity.nodes" in sys.modules
        had_store = "h3_continuity.store" in sys.modules
        had_takes = "h3_continuity.takes" in sys.modules
        had_studio_db = "h3_continuity.studio_db" in sys.modules
        had_project_store = "h3_continuity.project_store" in sys.modules

        with contextlib.ExitStack() as stack:
            if not had_folder_paths:
                fp_stub = types.SimpleNamespace(
                    get_system_user_directory=lambda name: os.path.join(tmp_root, name),
                    get_user_directory=lambda: os.path.join(tmp_root, "user"),
                    get_output_directory=lambda: os.path.join(tmp_root, "output"),
                )
                stack.enter_context(mock.patch.dict(sys.modules, {"folder_paths": fp_stub}))
            else:
                fp_mod = sys.modules["folder_paths"]
                stack.enter_context(
                    mock.patch.object(
                        fp_mod,
                        "get_system_user_directory",
                        side_effect=lambda name: os.path.join(tmp_root, name),
                        create=True,
                    )
                )
                stack.enter_context(
                    mock.patch.object(
                        fp_mod,
                        "get_user_directory",
                        return_value=os.path.join(tmp_root, "user"),
                        create=True,
                    )
                )
                stack.enter_context(
                    mock.patch.object(
                        fp_mod,
                        "get_output_directory",
                        return_value=os.path.join(tmp_root, "output"),
                        create=True,
                    )
                )

            if not had_nodes:
                nodes_stub = types.SimpleNamespace(
                    sequences_root=lambda: seq_root,
                    sequence_read_lock=lambda folder: contextlib.nullcontext(),
                )
                stack.enter_context(mock.patch.dict(sys.modules, {"h3_continuity.nodes": nodes_stub}))
                stack.enter_context(mock.patch.object(h3_pkg, "nodes", nodes_stub, create=True))
            else:
                nodes_mod = sys.modules["h3_continuity.nodes"]
                stack.enter_context(mock.patch.object(nodes_mod, "sequences_root", return_value=seq_root, create=True))
                stack.enter_context(
                    mock.patch.object(
                        nodes_mod,
                        "sequence_read_lock",
                        side_effect=lambda folder: contextlib.nullcontext(),
                        create=True,
                    )
                )

            if not had_store:
                store_stub = types.SimpleNamespace(
                    MANIFEST="manifest.json",
                    validate_name=lambda name: name,
                    sequence_dir=lambda root, name: os.path.join(root, name),
                )
                stack.enter_context(mock.patch.dict(sys.modules, {"h3_continuity.store": store_stub}))
                stack.enter_context(mock.patch.object(h3_pkg, "store", store_stub, create=True))

            if not had_takes:
                takes_stub = types.SimpleNamespace()
                stack.enter_context(mock.patch.dict(sys.modules, {"h3_continuity.takes": takes_stub}))
                stack.enter_context(mock.patch.object(h3_pkg, "takes", takes_stub, create=True))

            studio_db = importlib.import_module("h3_continuity.studio_db")
            project_store = importlib.import_module("h3_continuity.project_store")

            def _cleanup_imported():
                if not had_project_store:
                    sys.modules.pop("h3_continuity.project_store", None)
                    if hasattr(h3_pkg, "project_store"):
                        delattr(h3_pkg, "project_store")
                if not had_studio_db:
                    sys.modules.pop("h3_continuity.studio_db", None)
                    if hasattr(h3_pkg, "studio_db"):
                        delattr(h3_pkg, "studio_db")

            stack.callback(_cleanup_imported)
            yield studio_db, project_store

    def test_folder_dry_run_uses_single_sqlite_connect_and_zero_scandir_for_discovery(self):
        with self._real_sqlite_project_env() as (studio_db, project_store):
            for i in range(6):
                folder = "corpus_a" if i < 4 else "corpus_b"
                seq_name = f"seq_{i:02d}"
                tl = self._create_rendered_sequence(seq_name, seed=200 + i)
                project_store.save_current(
                    f"proj_{i:02d}",
                    title=f"Project {i}",
                    sequence=seq_name,
                    timeline=tl,
                    folder=folder,
                )

            connect_calls = 0
            scandir_calls = 0
            discovery_snapshot: dict[str, int] = {}

            real_connect = studio_db.connect
            real_scandir = os.scandir
            real_export_sequences = dataset_export.export_sequences_dataset

            @contextlib.contextmanager
            def _spied_connect(*args, **kwargs):
                nonlocal connect_calls
                connect_calls += 1
                with real_connect(*args, **kwargs) as conn:
                    yield conn

            def _spied_scandir(*args, **kwargs):
                nonlocal scandir_calls
                scandir_calls += 1
                return real_scandir(*args, **kwargs)

            def _spied_export_sequences(*args, **kwargs):
                discovery_snapshot["connect_calls"] = connect_calls
                discovery_snapshot["scandir_calls"] = scandir_calls
                return real_export_sequences(*args, **kwargs)

            with (
                mock.patch.object(studio_db, "connect", side_effect=_spied_connect),
                mock.patch.object(os, "scandir", side_effect=_spied_scandir),
                mock.patch.object(dataset_export, "export_sequences_dataset", side_effect=_spied_export_sequences),
            ):
                res = dataset_export.export_corpus_dataset(
                    folder="corpus_a",
                    output_dir="dry_batched_out",
                    dry_run=True,
                )

            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["sample_count"], 4)
            self.assertEqual(sorted(res["project_ids"]), ["proj_00", "proj_01", "proj_02", "proj_03"])
            self.assertLessEqual(discovery_snapshot["connect_calls"], 1)
            self.assertEqual(discovery_snapshot["scandir_calls"], 0)
            self.assertLessEqual(connect_calls, 1)

    def test_project_store_lock_is_not_held_during_os_path_isdir_validation(self):
        with self._real_sqlite_project_env() as (_studio_db, project_store):
            for idx in range(3):
                seq_name = f"lock_seq_{idx}"
                tl = self._create_rendered_sequence(seq_name, seed=300 + idx)
                project_store.save_current(
                    f"lock_proj_{idx}",
                    title=f"Lock Project {idx}",
                    sequence=seq_name,
                    timeline=tl,
                    folder="LockFolder",
                )

            real_isdir = os.path.isdir
            checked_paths: list[str] = []
            lock_held_paths: list[str] = []

            def _probe_isdir(path):
                if isinstance(path, str) and os.path.abspath(path).startswith(os.path.abspath(self.seq_root)):
                    checked_paths.append(path)
                    acquired_box: list[bool] = []

                    def _try_acquire():
                        got = project_store.LOCK.acquire(blocking=False)
                        acquired_box.append(got)
                        if got:
                            project_store.LOCK.release()

                    probe = threading.Thread(target=_try_acquire)
                    probe.start()
                    probe.join(timeout=2.0)
                    if not acquired_box or not acquired_box[0]:
                        lock_held_paths.append(path)
                return real_isdir(path)

            with mock.patch.object(dataset_export.os.path, "isdir", side_effect=_probe_isdir):
                res_folder = dataset_export.export_corpus_dataset(
                    folder="LockFolder",
                    output_dir="lock_folder_out",
                    dry_run=True,
                )
                res_ids = dataset_export.export_corpus_dataset(
                    project_ids=["lock_proj_2", "lock_proj_0"],
                    output_dir="lock_ids_out",
                    dry_run=True,
                )

            self.assertTrue(res_folder["ok"])
            self.assertTrue(res_ids["ok"])
            self.assertGreaterEqual(len(checked_paths), 5)
            self.assertEqual(lock_held_paths, [], f"project_store.LOCK was held during os.path.isdir: {lock_held_paths}")

    def test_edge_cases_unindexed_legacy_empty_trashed_archived_missing_and_ordering(self):
        with self._real_sqlite_project_env() as (studio_db, project_store):
            tl_active = self._create_rendered_sequence("seq_active", seed=401)
            tl_older = self._create_rendered_sequence("seq_older", seed=402)
            tl_archived = self._create_rendered_sequence("seq_archived", seed=403)
            tl_trashed = self._create_rendered_sequence("seq_trashed", seed=404)
            tl_legacy = self._create_rendered_sequence("seq_legacy", seed=405)

            project_store.save_current("p_active", title="Active", sequence="seq_active", timeline=tl_active, folder="Curated")
            project_store.save_current("p_older", title="Older", sequence="seq_older", timeline=tl_older, folder="Curated")
            project_store.save_current("p_archived", title="Archived", sequence="seq_archived", timeline=tl_archived, folder="Curated")
            project_store.save_current("p_trashed", title="Trashed", sequence="seq_trashed", timeline=tl_trashed, folder="Curated")
            project_store.save_current("p_no_seq", title="No Seq", sequence="tmp_no_seq", timeline={}, folder="Curated")
            project_store.save_current(
                "p_missing_dir", title="Missing Dir", sequence="never_created_seq", timeline={}, folder="Curated"
            )

            # Set explicit timestamps, archived/trashed flags, clear sequence for p_no_seq,
            # and insert an unindexed legacy project missing library_meta
            with studio_db.transaction() as db:
                db.execute("UPDATE projects SET updated = 200.0 WHERE id = 'p_active'")
                db.execute("UPDATE projects SET updated = 100.0 WHERE id = 'p_older'")
                db.execute("UPDATE projects SET sequence = '', updated = 100.0 WHERE id = 'p_no_seq'")
                db.execute("UPDATE projects SET updated = 50.0 WHERE id = 'p_missing_dir'")
                db.execute("UPDATE library_meta SET archived = 1 WHERE project_key = 'p_archived'")
                db.execute("UPDATE library_meta SET trashed_at = 999.0 WHERE project_key = 'p_trashed'")
                db.execute(
                    """
                    INSERT INTO projects
                        (id, title, sequence, revision, disk_sig, box_count, duration_s,
                         checkpoint_name, timeline_json, story_settings_json, created, updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "p_legacy_unindexed",
                        "Legacy Project",
                        "seq_legacy",
                        1,
                        "",
                        1,
                        3.375,
                        "",
                        json.dumps(tl_legacy),
                        "{}",
                        10.0,
                        150.0,
                    ),
                )

            # 1. Ordering matches updated DESC, id ASC; archived and trashed are excluded
            curated_loaded = project_store.load_corpus_projects(folder="Curated")
            self.assertEqual(
                [p["id"] for p in curated_loaded],
                ["p_active", "p_no_seq", "p_older", "p_missing_dir"],
            )

            # 2. Unindexed legacy project was synced into library_meta and appears in General
            with studio_db.connect() as db:
                meta_row = db.execute(
                    "SELECT folder, archived, trashed_at FROM library_meta WHERE project_key = 'p_legacy_unindexed'"
                ).fetchone()
            self.assertIsNotNone(meta_row)
            self.assertEqual(meta_row["folder"], studio_db.DEFAULT_FOLDER)
            self.assertEqual(meta_row["archived"], 0)
            self.assertIsNone(meta_row["trashed_at"])

            res_general = dataset_export.export_corpus_dataset(
                folder=studio_db.DEFAULT_FOLDER,
                output_dir="general_legacy_out",
                dry_run=True,
            )
            self.assertTrue(res_general["ok"])
            self.assertEqual(res_general["project_ids"], ["p_legacy_unindexed"])
            self.assertEqual(res_general["sample_count"], 1)

            # 3. Folder mode reports no_sequence and missing_sequence_folder in skipped_projects
            res_curated = dataset_export.export_corpus_dataset(
                folder="Curated",
                output_dir="curated_out",
                dry_run=True,
            )
            self.assertTrue(res_curated["ok"])
            self.assertEqual(sorted(res_curated["project_ids"]), ["p_active", "p_older"])
            skipped_by_id = {entry["id"]: entry for entry in res_curated["skipped_projects"]}
            self.assertEqual(set(skipped_by_id.keys()), {"p_no_seq", "p_missing_dir"})
            self.assertEqual(skipped_by_id["p_no_seq"]["reason"], "no_sequence")
            self.assertEqual(skipped_by_id["p_missing_dir"]["reason"], "missing_sequence_folder")
            self.assertEqual(skipped_by_id["p_missing_dir"]["sequence"], "never_created_seq")

            # 4. Empty folder raises exact ValueError
            with self.assertRaisesRegex(ValueError, "No active projects found in folder 'EmptyFolder'."):
                dataset_export.export_corpus_dataset(folder="EmptyFolder", output_dir="empty_out", dry_run=True)

            # 5. Explicit project_ids preserves input order, deduplication, single connect, and strict errors
            connect_calls = 0
            real_connect = studio_db.connect

            @contextlib.contextmanager
            def _counted_connect(*args, **kwargs):
                nonlocal connect_calls
                connect_calls += 1
                with real_connect(*args, **kwargs) as conn:
                    yield conn

            with mock.patch.object(studio_db, "connect", side_effect=_counted_connect):
                explicit_loaded = project_store.load_corpus_projects(
                    project_ids=["p_older", "p_active", "p_older", "p_does_not_exist"]
                )
            self.assertEqual(connect_calls, 1)
            self.assertEqual([p["id"] for p in explicit_loaded], ["p_older", "p_active"])

            with self.assertRaisesRegex(ValueError, "Project 'p_does_not_exist' not found."):
                dataset_export.export_corpus_dataset(
                    project_ids=["p_active", "p_does_not_exist"],
                    output_dir="missing_id_out",
                    dry_run=True,
                )
            with self.assertRaisesRegex(ValueError, "Project 'p_no_seq' has no associated sequence folder."):
                dataset_export.export_corpus_dataset(
                    project_ids=["p_active", "p_no_seq"],
                    output_dir="no_seq_id_out",
                    dry_run=True,
                )
            with self.assertRaisesRegex(
                ValueError, "Sequence folder for project 'p_missing_dir' \\('never_created_seq'\\) does not exist."
            ):
                dataset_export.export_corpus_dataset(
                    project_ids=["p_active", "p_missing_dir"],
                    output_dir="missing_dir_id_out",
                    dry_run=True,
                )

    def test_load_corpus_projects_chunking_parity_whitespace_and_validation(self):
        with self._real_sqlite_project_env() as (studio_db, project_store):
            # 1. Input validation
            with self.assertRaisesRegex(ValueError, "Specify either folder or project_ids, not both."):
                project_store.load_corpus_projects(folder="Curated", project_ids=["p1"])
            with self.assertRaisesRegex(ValueError, "Specify folder or project_ids."):
                project_store.load_corpus_projects()
            with self.assertRaisesRegex(ValueError, "folder must be a non-empty string."):
                project_store.load_corpus_projects(folder="   ")
            with self.assertRaisesRegex(ValueError, "project_ids must be a list or tuple of project IDs."):
                project_store.load_corpus_projects(project_ids="p1")

            connect_calls = 0
            real_connect = studio_db.connect

            @contextlib.contextmanager
            def _counted_connect(*args, **kwargs):
                nonlocal connect_calls
                connect_calls += 1
                with real_connect(*args, **kwargs) as conn:
                    yield conn

            with mock.patch.object(studio_db, "connect", side_effect=_counted_connect):
                self.assertEqual(project_store.load_corpus_projects(project_ids=[]), [])
            self.assertEqual(connect_calls, 0)

            # 2. Folder whitespace collapsing and disk_sig / dict parity with load_current
            tl_a = {"version": 1, "boxes": [{"id": "b1", "frames": 81, "seed": 501, "prompt": "alpha"}]}
            tl_b = {"version": 1, "boxes": [{"id": "b2", "frames": 81, "seed": 502, "prompt": "beta"}]}
            project_store.save_current(
                "p_space_a",
                title="Space A",
                sequence="seq_space_a",
                timeline=tl_a,
                story_settings={"tone": "noir"},
                folder="My Folder",
            )
            project_store.save_current(
                "p_space_b",
                title="Space B",
                sequence="seq_space_b",
                timeline=tl_b,
                story_settings={"tone": "bright"},
                folder="My Folder",
            )

            loaded_by_folder = project_store.load_corpus_projects(folder="  My   Folder \t\n ")
            self.assertEqual({p["id"] for p in loaded_by_folder}, {"p_space_a", "p_space_b"})
            for snap in loaded_by_folder:
                self.assertEqual(snap, project_store.load_current(snap["id"]))

            # 3. IN (...) chunking (> 400 IDs) in a single SQLite connection with order & deduplication
            chunk_targets = ["p_chunk_000", "p_chunk_399", "p_chunk_400", "p_chunk_449"]
            for idx, pid in enumerate(chunk_targets):
                project_store.save_current(
                    pid,
                    title=f"Chunk {idx}",
                    sequence=f"seq_chunk_{idx}",
                    timeline={"version": 1, "boxes": [{"id": f"c{idx}", "frames": 81, "seed": 600 + idx}]},
                    folder="Chunked",
                )

            many_ids = [f"p_chunk_{i:03d}" for i in range(450)]
            # Duplicate an earlier target at the tail to verify deduplication preserves first position
            many_ids.append("p_chunk_000")

            connect_calls = 0
            with mock.patch.object(studio_db, "connect", side_effect=_counted_connect):
                chunked_loaded = project_store.load_corpus_projects(project_ids=many_ids)
            self.assertEqual(connect_calls, 1)
            self.assertEqual([p["id"] for p in chunked_loaded], chunk_targets)
            for snap in chunked_loaded:
                self.assertEqual(snap, project_store.load_current(snap["id"]))


if __name__ == "__main__":
    unittest.main()
