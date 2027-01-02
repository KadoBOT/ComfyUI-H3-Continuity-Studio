"""Unit tests for Project Media Pool SQLite persistence and library_service logic."""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_fake_folder_paths(base_dir: str):
    user_dir = os.path.join(base_dir, "user_projects")
    os.makedirs(user_dir, exist_ok=True)
    fp = types.ModuleType("folder_paths")
    fp.get_input_directory = lambda: base_dir
    fp.get_output_directory = lambda: base_dir
    fp.get_temp_directory = lambda: base_dir
    fp.get_system_user_directory = lambda name="h3c_projects": user_dir
    return fp, user_dir


class MediaPoolBackendTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self._saved_modules = {}
        for mod_name in (
            "folder_paths",
            "h3_continuity",
            "h3_continuity.studio_db",
            "h3_continuity.library_service",
            "h3_continuity.nodes",
            "h3_continuity.project_store",
            "h3_continuity.store",
            "h3_continuity.timeline_api",
            "h3_continuity.timeline_api.contracts",
        ):
            self._saved_modules[mod_name] = sys.modules.get(mod_name)

        def _restore():
            for name, prev in self._saved_modules.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev

        self.addCleanup(_restore)

        fake_fp, user_dir = _make_fake_folder_paths(self.tmpdir.name)
        sys.modules["folder_paths"] = fake_fp

        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg

        fake_nodes = types.ModuleType("h3_continuity.nodes")
        fake_nodes.sequences_root = lambda: os.path.join(self.tmpdir.name, "seqs")
        sys.modules["h3_continuity.nodes"] = fake_nodes

        fake_store = types.ModuleType("h3_continuity.store")
        fake_store.MANIFEST = "manifest.json"
        fake_store.sequence_dir = lambda root, seq: os.path.join(root, seq)
        fake_store.load_manifest = lambda seq_dir: {"segments": []}
        sys.modules["h3_continuity.store"] = fake_store

        fake_ps = types.ModuleType("h3_continuity.project_store")
        fake_ps.LOCK = threading.RLock()
        fake_ps.projects_root = lambda: user_dir
        fake_ps.sync_project_index = lambda pid, db=None: None
        fake_ps.migrate_h3c_projects_if_needed = lambda target=None: None
        sys.modules["h3_continuity.project_store"] = fake_ps

        fake_tapi = types.ModuleType("h3_continuity.timeline_api")
        fake_tapi.__path__ = []
        sys.modules["h3_continuity.timeline_api"] = fake_tapi
        fake_contracts = types.ModuleType("h3_continuity.timeline_api.contracts")

        class _APIError(Exception):
            pass

        fake_contracts.APIError = _APIError
        sys.modules["h3_continuity.timeline_api.contracts"] = fake_contracts

        self.studio_db = importlib.import_module("h3_continuity.studio_db")
        self.library_service = importlib.import_module("h3_continuity.library_service")
        self.db_path = os.path.join(user_dir, "studio.sqlite3")

    def _insert_project(self, pid: str, timeline: dict, story_settings: dict | None = None):
        now = time.time()
        with self.studio_db.transaction(self.db_path) as db:
            db.execute(
                """
                INSERT INTO projects
                    (id, title, sequence, revision, disk_sig, box_count, duration_s,
                     checkpoint_name, timeline_json, story_settings_json, created, updated)
                VALUES (?, ?, ?, 1, '', ?, 0.0, '', ?, ?, ?, ?)
                """,
                (
                    pid,
                    f"Project {pid}",
                    f"seq_{pid}",
                    len(timeline.get("boxes") or []),
                    json.dumps(timeline),
                    json.dumps(story_settings or {}),
                    now,
                    now,
                ),
            )

    def test_auto_migration_unifies_all_four_media_sources_and_usage_counts(self):
        timeline = {
            "boxes": [
                {"id": "b1", "frames": 49, "imported": True, "import_name": "broll_city.mp4"},
                {"id": "b2", "frames": 49, "imported": True, "import_name": "broll_city.mp4"},
                {
                    "id": "b3",
                    "frames": 49,
                    "previews": [
                        {"guide": {"filename": "guide_01.png", "type": "input", "subfolder": "guides"}}
                    ],
                },
            ],
            "audio_clips": [
                {"slot": "audio4", "file": {"filename": "vo_intro.wav", "type": "input", "subfolder": ""}, "duration": 6.5}
            ],
            "pictures": [
                {"slot": "image17", "title": "Hero Still", "file": {"filename": "hero_still.png", "type": "input", "subfolder": ""}}
            ],
            "plates": [
                {"id": "pl1", "name": "Studio Plate", "image": {"filename": "plate_bg.png", "type": "input", "subfolder": ""}}
            ],
        }
        self._insert_project("proj_1", timeline)
        self.studio_db.cast_asset_insert(
            "cast_ada",
            name="Ada",
            kind="character",
            description="Lead",
            voice="",
            tags=[],
            pictures=[{"filename": "ada_ref.png", "type": "input", "subfolder": ""}],
            voice_clip=None,
            source_project_id="proj_1",
            source_entity_id="ent_ada",
            path=self.db_path,
        )

        pool = self.library_service.get_project_media_pool("proj_1", db_path=self.db_path)
        self.assertTrue(pool["ok"])
        self.assertEqual(len(pool["bins"]), 1)
        self.assertEqual(pool["bins"][0]["name"], "Master")
        self.assertTrue(pool["bins"][0]["is_master"])

        by_kind = {}
        for asset in pool["assets"]:
            by_kind.setdefault(asset["kind"], []).append(asset)

        self.assertEqual(len(by_kind["video"]), 1)
        self.assertEqual(by_kind["video"][0]["filename"], "broll_city.mp4")
        self.assertEqual(by_kind["video"][0]["usage_count"], 2)

        self.assertEqual(len(by_kind["audio"]), 1)
        self.assertEqual(by_kind["audio"][0]["filename"], "vo_intro.wav")
        self.assertEqual(by_kind["audio"][0]["usage_count"], 1)

        self.assertEqual(len(by_kind["still"]), 3)
        self.assertEqual(len(by_kind["cast"]), 1)
        self.assertEqual(by_kind["cast"][0]["label"], "Ada")
        self.assertEqual(by_kind["cast"][0]["usage_count"], 0)

        self.assertEqual(pool["counts"]["all"], 6)
        self.assertEqual(pool["counts"]["unused"], 1)

    def test_bin_crud_nesting_cycle_guard_and_delete_moves_assets_to_master(self):
        self._insert_project("proj_bins", {"boxes": []})
        pool0 = self.library_service.get_project_media_pool("proj_bins", db_path=self.db_path)
        master_id = pool0["master_bin_id"]

        res_broll = self.library_service.manage_project_media_bin(
            "proj_bins", "create", name="B-Roll", db_path=self.db_path
        )
        broll_id = res_broll["bin"]["id"]
        self.assertEqual(res_broll["bin"]["parent_id"], master_id)

        res_sub = self.library_service.manage_project_media_bin(
            "proj_bins", "create", name="Night", parent_id=broll_id, db_path=self.db_path
        )
        sub_id = res_sub["bin"]["id"]
        self.assertEqual(res_sub["bin"]["parent_id"], broll_id)

        # Cycle detection: cannot nest parent inside its own child
        with self.assertRaises(ValueError):
            self.library_service.manage_project_media_bin(
                "proj_bins", "nest", bin_id=broll_id, parent_id=sub_id, db_path=self.db_path
            )

        # Master bin is protected from rename/delete/nest
        with self.assertRaises(ValueError):
            self.library_service.manage_project_media_bin(
                "proj_bins", "delete", bin_id=master_id, db_path=self.db_path
            )
        with self.assertRaises(ValueError):
            self.library_service.manage_project_media_bin(
                "proj_bins", "rename", bin_id=master_id, new_name="Other", db_path=self.db_path
            )

        # Stage an unused video directly into B-Roll
        staged = self.library_service.index_project_media_assets(
            "proj_bins",
            assets=[
                {
                    "kind": "video",
                    "label": "Drone Shot",
                    "filename": "drone_01.mp4",
                    "source_key": "video:drone_01.mp4",
                    "meta": {"frames": 73, "width": 1280, "height": 720},
                }
            ],
            bin_id=broll_id,
            db_path=self.db_path,
        )
        asset_id = staged["indexed"][0]["id"]
        self.assertEqual(staged["indexed"][0]["bin_id"], broll_id)
        self.assertEqual(staged["assets"][0]["usage_count"], 0)

        # Rename bin
        renamed = self.library_service.manage_project_media_bin(
            "proj_bins", "rename", bin_id=broll_id, new_name="Aerial B-Roll", db_path=self.db_path
        )
        self.assertEqual(renamed["bin"]["name"], "Aerial B-Roll")

        # Move asset to nested sub-bin and back
        moved = self.library_service.move_project_media_assets(
            "proj_bins", [asset_id], sub_id, db_path=self.db_path
        )
        self.assertEqual(moved["moved_count"], 1)
        filtered_parent = self.library_service.get_project_media_pool(
            "proj_bins", bin_id=broll_id, db_path=self.db_path
        )
        self.assertEqual(len(filtered_parent["assets"]), 1)

        # Deleting sub-bin moves its asset to Master (not deleted!)
        deleted = self.library_service.manage_project_media_bin(
            "proj_bins", "delete", bin_id=sub_id, db_path=self.db_path
        )
        self.assertEqual(deleted["moved_assets"], 1)
        self.assertEqual(deleted["moved_to_bin_id"], master_id)
        after = self.library_service.get_project_media_pool("proj_bins", db_path=self.db_path)
        self.assertEqual(len(after["assets"]), 1)
        self.assertEqual(after["assets"][0]["bin_id"], master_id)

    def test_filters_search_and_cascade_delete_on_project_removal(self):
        self._insert_project("proj_cascade", {"boxes": []})
        self.library_service.index_project_media_assets(
            "proj_cascade",
            assets=[
                {"kind": "video", "label": "Street Cutaway", "filename": "street.mp4", "source_key": "video:street.mp4"},
                {"kind": "audio", "label": "Voiceover Take 2", "filename": "vo_take2.wav", "source_key": "file:input//vo_take2.wav"},
            ],
            db_path=self.db_path,
        )
        q_res = self.library_service.get_project_media_pool("proj_cascade", q="voiceover", db_path=self.db_path)
        self.assertEqual(len(q_res["assets"]), 1)
        self.assertEqual(q_res["assets"][0]["kind"], "audio")

        k_res = self.library_service.get_project_media_pool("proj_cascade", kind="video", db_path=self.db_path)
        self.assertEqual(len(k_res["assets"]), 1)
        self.assertEqual(k_res["assets"][0]["filename"], "street.mp4")

        # Delete project -> ON DELETE CASCADE cleans up project_bins and project_media_assets
        with self.studio_db.transaction(self.db_path) as db:
            db.execute("DELETE FROM projects WHERE id = ?", ("proj_cascade",))
            bins_left = db.execute("SELECT COUNT(*) FROM project_bins WHERE project_id = ?", ("proj_cascade",)).fetchone()[0]
            assets_left = db.execute("SELECT COUNT(*) FROM project_media_assets WHERE project_id = ?", ("proj_cascade",)).fetchone()[0]
        self.assertEqual(bins_left, 0)
        self.assertEqual(assets_left, 0)

    def test_file_reference_path_confinement_and_type_validation(self):
        self._insert_project("proj_sec", {"boxes": []})
        bad_files = [
            {"filename": "../secret.png", "type": "input"},
            {"filename": "sub/escape.png", "type": "input"},
            {"filename": "sub\\escape.png", "type": "input"},
            {"filename": "bad\x00.png", "type": "input"},
            {"filename": "C:evil.png", "type": "input"},
            {"filename": "ok.png", "subfolder": "../outside", "type": "input"},
            {"filename": "ok.png", "subfolder": "/abs/path", "type": "input"},
            {"filename": "ok.png", "subfolder": "win\\path", "type": "input"},
            {"filename": "ok.png", "subfolder": "bad\x00sub", "type": "input"},
            {"filename": "ok.png", "type": "custom_dir"},
            {"subfolder": "only_sub", "type": "input"},
            "not-a-dict",
        ]
        for bad_file in bad_files:
            with self.subTest(bad_file=bad_file):
                with self.assertRaises(ValueError):
                    self.library_service.index_project_media_assets(
                        "proj_sec",
                        assets=[
                            {
                                "kind": "still",
                                "label": "Bad File",
                                "filename": "ok.png",
                                "file": bad_file,
                            }
                        ],
                        db_path=self.db_path,
                    )

        # Valid confined file reference succeeds and normalizes subfolder/type
        ok_res = self.library_service.index_project_media_assets(
            "proj_sec",
            assets=[
                {
                    "kind": "still",
                    "label": "Good Plate",
                    "filename": "plate.png",
                    "file": {"filename": "plate.png", "subfolder": "broll/day1/", "type": "INPUT"},
                }
            ],
            db_path=self.db_path,
        )
        self.assertEqual(
            ok_res["indexed"][0]["file"],
            {"filename": "plate.png", "subfolder": "broll/day1", "type": "input"},
        )

    def test_cross_project_asset_id_collision_raises_conflict(self):
        self._insert_project("proj_a", {"boxes": []})
        self._insert_project("proj_b", {"boxes": []})
        res_a = self.library_service.index_project_media_assets(
            "proj_a",
            assets=[
                {
                    "id": "mpa_shared_id_01",
                    "kind": "still",
                    "label": "Project A Plate",
                    "filename": "a.png",
                    "file": {"filename": "a.png", "type": "input"},
                }
            ],
            db_path=self.db_path,
        )
        self.assertEqual(res_a["indexed"][0]["id"], "mpa_shared_id_01")

        # Passing Project A's asset ID into Project B must raise MediaPoolConflictError (HTTP 409), not 500 IntegrityError
        with self.assertRaises(self.studio_db.MediaPoolConflictError):
            self.library_service.index_project_media_assets(
                "proj_b",
                assets=[
                    {
                        "id": "mpa_shared_id_01",
                        "kind": "still",
                        "label": "Project B Collision",
                        "filename": "b.png",
                        "file": {"filename": "b.png", "type": "input"},
                    }
                ],
                db_path=self.db_path,
            )


if __name__ == "__main__":
    unittest.main()
