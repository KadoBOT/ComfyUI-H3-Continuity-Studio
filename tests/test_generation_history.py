"""Unit tests for SQLite generation_history indexing, FTS5 search, backfill, and pagination."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_folder_paths_stub(tmp_dir: str) -> None:
    if "folder_paths" not in sys.modules:
        mod = types.ModuleType("folder_paths")
        mod.get_system_user_directory = lambda name="": os.path.join(tmp_dir, name)
        mod.get_output_directory = lambda: os.path.join(tmp_dir, "output")
        sys.modules["folder_paths"] = mod


def _write_fake_safetensors(path: str, entry: dict) -> None:
    header = {
        "__metadata__": {"h3c": json.dumps(entry, ensure_ascii=False)},
        "dummy": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
    }
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(header_bytes)))
        fh.write(header_bytes)
        fh.write(b"\x00\x00\x00\x00")


class GenerationHistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="h3c_gen_hist_")
        self.tmp_dir = self._tmp.name
        _ensure_folder_paths_stub(self.tmp_dir)
        from h3_continuity import generation_history, studio_db

        self.studio_db = studio_db
        self.gh = generation_history
        self.db_path = os.path.join(self.tmp_dir, "studio.sqlite3")
        self.studio_db._MIGRATED_PATHS.add(self.studio_db._canonical_path(self.db_path))
        self.seq_root = os.path.join(self.tmp_dir, "output", "h3_sequences")
        os.makedirs(self.seq_root, exist_ok=True)

    def tearDown(self) -> None:
        for cache_name in ("_SCHEMA_READY", "_MIGRATED_PATHS", "_WAL_PATHS"):
            cache = getattr(self.studio_db, cache_name, None)
            if isinstance(cache, set):
                cache.discard(self.db_path)
        self._tmp.cleanup()

    def test_upsert_search_filters_and_rating_update(self) -> None:
        self.studio_db.generation_history_upsert(
            {
                "sequence": "neon_alley",
                "project_id": "proj-1",
                "project_title": "Neon Alley",
                "box_id": "box_a",
                "created": "2026-06-01T10:00:00",
                "description": "Rain-slicked cyberpunk alley with crimson neon reflections",
                "seed": "9876543210987654321",
                "thumb_path": "h3_sequences/neon_alley/001_last.png",
                "video_path": "h3_sequences/neon_alley/001.mp4",
                "models": ["minimax_h3_v2.safetensors"],
                "loras": [{"name": "anamorphic_flare.safetensors", "strength": 0.75}],
                "width": 1280,
                "height": 720,
                "frames": 73,
                "fps": 24.0,
                "rating": 2,
                "tag": "draft",
            },
            path=self.db_path,
        )
        self.studio_db.generation_history_upsert(
            {
                "sequence": "desert_dawn",
                "project_id": "proj-2",
                "project_title": "Desert Dawn",
                "box_id": "box_b",
                "created": "2026-06-02T12:00:00",
                "description": "Golden hour dunes with lone traveler walking toward horizon",
                "seed": "42",
                "thumb_path": "h3_sequences/desert_dawn/001_last.png",
                "video_path": "h3_sequences/desert_dawn/001.mp4",
                "models": ["minimax_h3_turbo.safetensors"],
                "loras": ["film_grain.safetensors"],
                "rating": 5,
                "tag": "hero",
            },
            path=self.db_path,
        )

        # FTS5 search by prompt text
        res_prompt = self.studio_db.generation_history_query(q="crimson neon", path=self.db_path)
        self.assertEqual(res_prompt["total"], 1)
        self.assertEqual(res_prompt["items"][0]["sequence"], "neon_alley")
        self.assertEqual(res_prompt["items"][0]["seed_text"], "9876543210987654321")
        self.assertEqual(res_prompt["items"][0]["thumb"]["filename"], "001_last.png")
        self.assertEqual(res_prompt["items"][0]["thumb"]["subfolder"], "h3_sequences/neon_alley")

        # FTS5 search by seed
        res_seed = self.studio_db.generation_history_query(q="9876543210987654321", path=self.db_path)
        self.assertEqual(res_seed["total"], 1)
        self.assertEqual(res_seed["items"][0]["box_id"], "box_a")

        # Filter by min_rating and model/LoRA
        res_rated = self.studio_db.generation_history_query(min_rating=4, path=self.db_path)
        self.assertEqual(res_rated["total"], 1)
        self.assertEqual(res_rated["items"][0]["project_id"], "proj-2")

        res_model = self.studio_db.generation_history_query(model="anamorphic_flare", path=self.db_path)
        self.assertEqual(res_model["total"], 1)
        self.assertEqual(res_model["items"][0]["sequence"], "neon_alley")

        # Update rating & tag and verify FTS5 search finds the new tag
        updated = self.studio_db.generation_history_update_mark(
            "neon_alley", "2026-06-01T10:00:00", 5, "best_lighting", path=self.db_path
        )
        self.assertTrue(updated)
        res_tag = self.studio_db.generation_history_query(q="best_lighting", min_rating=5, path=self.db_path)
        self.assertEqual(res_tag["total"], 1)
        self.assertEqual(res_tag["items"][0]["tag"], "best_lighting")
        self.assertEqual(res_tag["items"][0]["rating"], 5)

    def test_lazy_backfill_from_manifest_marks_and_archived_takes(self) -> None:
        seq_dir = os.path.join(self.seq_root, "chase_scene")
        takes_sub = os.path.join(seq_dir, "takes", "2026-05-01T09-00-00")
        os.makedirs(takes_sub, exist_ok=True)

        # Active segment thumbnail & manifest
        Path(os.path.join(seq_dir, "001_last.png")).write_bytes(b"PNG")
        manifest = {
            "version": 1,
            "segments": [
                {
                    "index": 1,
                    "stem": "001",
                    "frames": 73,
                    "created": "2026-05-02T10:00:00",
                    "description": "High-speed motorcycle chase through wet tunnel",
                    "timeline": {"box": "clip_1", "seed": 111222},
                    "video": {"file": "001.mp4", "width": 1280, "height": 720, "frames": 73, "fps": 24.0},
                    "generation": {
                        "models": ["h3_base.safetensors"],
                        "loras": [{"name": "motion_blur.safetensors", "strength": 0.6}],
                    },
                }
            ],
            "takes": [{"index": 1, "folder": "takes/2026-05-01T09-00-00"}],
        }
        with open(os.path.join(seq_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)

        # Archived take safetensors + thumbnail
        Path(os.path.join(takes_sub, "001_last.png")).write_bytes(b"PNG")
        archived_entry = {
            "index": 1,
            "stem": "001",
            "frames": 73,
            "created": "2026-05-01T09:00:00",
            "description": "Earlier foggy tunnel take with headlight beams",
            "timeline": {"box": "clip_1", "seed": 999888},
            "video": {"file": "001.mp4", "width": 1280, "height": 720, "frames": 73, "fps": 24.0},
            "generation": {"models": ["h3_base.safetensors"], "loras": []},
        }
        _write_fake_safetensors(os.path.join(takes_sub, "001.safetensors"), archived_entry)

        # takes_marks.json
        with open(os.path.join(seq_dir, "takes_marks.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "version": 1,
                    "takes": {
                        "2026-05-01T09:00:00": {"rating": 4, "tag": "moody"},
                    },
                },
                fh,
            )

        res = self.gh.query_history(
            {"sequence": "chase_scene"},
            sequences_root_dir=self.seq_root,
            path=self.db_path,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["items"][0]["created"], "2026-05-02T10:00:00")
        self.assertEqual(res["items"][0]["take_folder"], "")
        self.assertEqual(res["items"][1]["created"], "2026-05-01T09:00:00")
        self.assertEqual(res["items"][1]["take_folder"], "takes/2026-05-01T09-00-00")
        self.assertEqual(res["items"][1]["rating"], 4)
        self.assertEqual(res["items"][1]["tag"], "moody")
        self.assertEqual(
            res["items"][1]["thumb"]["subfolder"],
            "h3_sequences/chase_scene/takes/2026-05-01T09-00-00",
        )

    def test_cursor_pagination_and_query_performance_under_100ms(self) -> None:
        records = []
        base_ts = 1750000000.0
        for i in range(2000):
            records.append(
                {
                    "sequence": f"seq_{i % 10}",
                    "project_id": f"proj_{i % 10}",
                    "project_title": f"Project {i % 10}",
                    "box_id": f"box_{i % 5}",
                    "created": f"2026-07-01T00:00:{i:05d}",
                    "created_ts": base_ts + i,
                    "description": f"Cinematic tracking shot #{i} with warm tungsten lighting",
                    "seed": str(100000 + i),
                    "models": ["h3_model.safetensors"],
                    "rating": i % 6,
                    "tag": "fav" if i % 20 == 0 else "",
                }
            )
        inserted = self.studio_db.generation_history_upsert_many(records, path=self.db_path)
        self.assertEqual(inserted, 2000)

        t0 = time.perf_counter()
        page1 = self.studio_db.generation_history_query(
            q="tungsten lighting", min_rating=4, limit=25, path=self.db_path
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 100.0, f"Paginated FTS5 query took {elapsed_ms:.1f} ms")
        self.assertEqual(len(page1["items"]), 25)
        self.assertIsNotNone(page1["next_cursor"])

        page2 = self.studio_db.generation_history_query(
            q="tungsten lighting",
            min_rating=4,
            limit=25,
            cursor=page1["next_cursor"],
            path=self.db_path,
        )
        self.assertEqual(len(page2["items"]), 25)
        ids1 = {item["id"] for item in page1["items"]}
        ids2 = {item["id"] for item in page2["items"]}
        self.assertTrue(ids1.isdisjoint(ids2))


if __name__ == "__main__":
    unittest.main()
