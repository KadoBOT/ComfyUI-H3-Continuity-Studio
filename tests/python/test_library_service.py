import asyncio
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

if "COMFY_ROOT" not in os.environ:
    _portable_comfy = Path.home() / "ComfyUI" / "ComfyUI_windows_portable" / "ComfyUI"
    if (_portable_comfy / "main.py").is_file():
        os.environ["COMFY_ROOT"] = str(_portable_comfy)

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    library_service,
    nodes,
    project_store,
    routes,
    store,
    studio_db,
)


class LibraryServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.seq_root = self.root / "output" / "h3_sequences"
        self.seq_root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(mock.patch.stopall)
        mock.patch(
            "folder_paths.get_system_user_directory",
            side_effect=lambda name="system": str(self.root / name),
        ).start()
        mock.patch("folder_paths.get_user_directory", return_value=str(self.root / "user")).start()
        mock.patch("folder_paths.get_output_directory", return_value=str(self.root / "output")).start()
        mock.patch.object(nodes, "sequences_root", return_value=str(self.seq_root)).start()
        mock.patch.object(project_store, "_native_workflow_sequences", return_value=(set(), None)).start()
        mock.patch("h3_continuity.takes.busy", return_value=False).start()
        mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None).start()

    def _save_project(
        self,
        pid,
        title,
        sequence,
        boxes=None,
        idea="",
        rendered_count=0,
        updated=None,
    ):
        if boxes is None:
            boxes = [{"id": "a", "frames": 22, "seed": 1, "prompt": "Quiet street at dusk"}]
        if rendered_count > 0:
            folder = self.seq_root / sequence
            folder.mkdir(parents=True, exist_ok=True)
            manifest = store.empty_manifest(sequence)
            manifest["segments"] = [
                {
                    "index": i + 1,
                    "stem": f"seg_{i + 1:04d}",
                    "timeline": {"box": f"b{i}"},
                    "video": {"file": f"seg_{i + 1:04d}.mp4"},
                }
                for i in range(rendered_count)
            ]
            store.write_manifest(str(folder), manifest)
            for i in range(rendered_count):
                (folder / f"seg_{i + 1:04d}.safetensors").write_bytes(b"latents")
                (folder / f"seg_{i + 1:04d}.mp4").write_bytes(b"video")
        tl = {
            "version": 1,
            "story": {"title": title, "premise": idea},
            "boxes": boxes,
        }
        story_settings = {"idea": idea} if idea else {}
        project_store.save_current(
            pid,
            title=title,
            sequence=sequence,
            timeline=tl,
            story_settings=story_settings,
            _notify=False,
        )
        if updated is not None:
            with studio_db.transaction() as db:
                db.execute(
                    "UPDATE projects SET created = ?, updated = ? WHERE id = ?",
                    (updated - 10, updated, pid),
                )
            studio_db.meta_upsert(pid, created=updated - 10, updated=updated)
        return pid

    def test_listing_shape_and_counts_across_all_views(self):
        p_active = self._save_project("p-active", "Alpha Story", "Seq-Alpha", updated=1000.0)
        p_pinned = self._save_project("p-pinned", "Beta Pinned", "Seq-Beta", updated=1001.0)
        p_arch = self._save_project("p-arch", "Gamma Archived", "Seq-Gamma", updated=1002.0)
        p_trash = self._save_project("p-trash", "Delta Trashed", "Seq-Delta", updated=1003.0)
        p_empty = self._save_project("p-empty", "Empty Draft", "Seq-Empty", boxes=[], updated=1004.0)

        library_service.update_meta(p_pinned, pinned=True, folder="Album")
        library_service.update_meta(p_arch, archived=True)
        library_service.trash_project(p_trash)

        res = library_service.list_projects(view="active")
        self.assertTrue(res["ok"])
        self.assertEqual(
            res["counts"],
            {
                "active": 3,
                "pinned": 1,
                "archived": 1,
                "trash": 1,
                "duplicates": 0,
                "empty": 1,
                "all": 5,
            },
        )
        # Pinned sorts first in active view even if older than Empty Draft.
        self.assertEqual([p["id"] for p in res["projects"]], [p_pinned, p_empty, p_active])

        required_keys = {
            "id",
            "title",
            "display_title",
            "sequence",
            "boxes",
            "rendered",
            "duration_s",
            "updated",
            "created",
            "folder",
            "pinned",
            "archived",
            "trashed_at",
            "is_checkpoint",
            "checkpoint_name",
            "is_duplicate",
            "duplicate_group",
            "origin",
            "status",
        }
        self.assertTrue(required_keys.issubset(res["projects"][0].keys()))

        self.assertEqual([p["id"] for p in library_service.list_projects(view="pinned")["projects"]], [p_pinned])
        self.assertEqual([p["id"] for p in library_service.list_projects(view="archived")["projects"]], [p_arch])
        self.assertEqual([p["id"] for p in library_service.list_projects(view="trash")["projects"]], [p_trash])
        self.assertEqual([p["id"] for p in library_service.list_projects(view="empty")["projects"]], [p_empty])
        self.assertEqual(len(library_service.list_projects(view="all")["projects"]), 5)

        library_service.restore_project(p_trash)
        after = library_service.list_projects(view="active")
        self.assertEqual(after["counts"]["trash"], 0)
        self.assertEqual(after["counts"]["active"], 4)
        self.assertIn(p_trash, [p["id"] for p in after["projects"]])

    def test_duplicate_detection_content_hash_and_title_boxes_and_trash_exclusion(self):
        boxes_two = [
            {"id": "b1", "frames": 22, "seed": 1, "prompt": "Shot 1"},
            {"id": "b2", "frames": 22, "seed": 2, "prompt": "Shot 2"},
        ]
        # Pair 1: different sequence & slightly different prompt, SAME normalized (title, boxes > 0)
        d1 = self._save_project("dup-a", "Stellar Jett - Heavy Things Fall Up (v3)", "Seq-Jett-1", boxes=boxes_two, updated=2000.0)
        d2 = self._save_project(
            "dup-b",
            "  stellar jett - heavy things fall up (v3) ",
            "Seq-Jett-2",
            boxes=[
                {"id": "b1", "frames": 22, "seed": 9, "prompt": "Minor edit"},
                {"id": "b2", "frames": 22, "seed": 10, "prompt": "Shot 2"},
            ],
            updated=2005.0,
        )
        # Pair 2: identical content_hash even with 0 boxes (same title + same sequence + 0 boxes)
        h1 = self._save_project("hash-a", "Zero Twin", "Same-Seq", boxes=[], updated=1500.0)
        h2 = self._save_project("hash-b", "Zero Twin", "Same-Seq", boxes=[], updated=1505.0)
        # Distinct empty project (different sequence -> NOT duplicate, only empty)
        e1 = self._save_project("empty-u", "Solo Empty", "Seq-Solo", boxes=[], updated=1600.0)

        res = library_service.list_projects(view="duplicates")
        self.assertEqual(res["counts"]["duplicates"], 4)
        by_id = {p["id"]: p for p in res["projects"]}
        self.assertEqual(set(by_id.keys()), {d1, d2, h1, h2})
        self.assertTrue(by_id[d1]["is_duplicate"])
        self.assertEqual(by_id[d1]["duplicate_group"], by_id[d2]["duplicate_group"])
        self.assertTrue(by_id[d1]["duplicate_group"])
        self.assertEqual(by_id[h1]["duplicate_group"], by_id[h2]["duplicate_group"])
        self.assertNotEqual(by_id[d1]["duplicate_group"], by_id[h1]["duplicate_group"])
        self.assertNotIn(e1, by_id)

        library_service.trash_project(d1)
        after = library_service.list_projects(view="duplicates")
        self.assertEqual(after["counts"]["duplicates"], 2)
        self.assertEqual({p["id"] for p in after["projects"]}, {h1, h2})

    def test_search_punctuation_folder_filter_and_sorting(self):
        p1 = self._save_project(
            "s1",
            "Stellar Jett - Heavy Things Fall Up (v3)",
            "audio-horizon-two-seconds-behind-v2",
            boxes=[{"id": "a", "frames": 22, "seed": 1, "prompt": "Neon observatory"}],
            updated=3000.0,
        )
        p2 = self._save_project(
            "s2",
            "Alpha Short",
            "Seq-Alpha",
            boxes=[
                {"id": "a", "frames": 22, "seed": 1, "prompt": "Coffee cup"},
                {"id": "b", "frames": 22, "seed": 2, "prompt": "Wooden porch"},
                {"id": "c", "frames": 22, "seed": 3, "prompt": "Sunrise"},
            ],
            updated=2000.0,
        )
        library_service.update_meta(p1, folder="Album")
        library_service.update_meta(p2, folder="Shorts")

        # FTS + punctuation search never crashes and matches accurately.
        self.assertIsInstance(library_service.list_projects(q='"Stellar Jett - (v3): OR *"')["projects"], list)
        self.assertEqual([p["id"] for p in library_service.list_projects(q="Stellar Jett - v3 (51)")["projects"]], [])
        self.assertEqual([p["id"] for p in library_service.list_projects(q="Stellar Jett - (v3)")["projects"]], [p1])
        self.assertEqual([p["id"] for p in library_service.list_projects(q="audio-horizon")["projects"]], [p1])
        self.assertEqual([p["id"] for p in library_service.list_projects(q="observatory")["projects"]], [p1])
        self.assertEqual([p["id"] for p in library_service.list_projects(q="Wooden porch")["projects"]], [p2])

        self.assertEqual([p["id"] for p in library_service.list_projects(folder="Album")["projects"]], [p1])
        self.assertEqual([p["id"] for p in library_service.list_projects(folder="Shorts")["projects"]], [p2])

        self.assertEqual(
            [p["id"] for p in library_service.list_projects(sort="title", direction="asc")["projects"]],
            [p2, p1],
        )
        self.assertEqual(
            [p["id"] for p in library_service.list_projects(sort="title", direction="desc")["projects"]],
            [p1, p2],
        )
        self.assertEqual(
            [p["id"] for p in library_service.list_projects(sort="clips", direction="desc")["projects"]],
            [p2, p1],
        )
        self.assertEqual(
            [p["id"] for p in library_service.list_projects(sort="clips", direction="asc")["projects"]],
            [p1, p2],
        )
        self.assertEqual(
            [p["id"] for p in library_service.list_projects(sort="updated", direction="asc")["projects"]],
            [p2, p1],
        )

    def test_bidirectional_rename_syncs_projects_story_brief_fts_and_ws(self):
        emitted = []

        class FakePromptServer:
            class _Inst:
                @staticmethod
                def send_sync(event, payload, sid=None):
                    emitted.append((event, payload))

            instance = _Inst()

        fake_server_mod = types.ModuleType("server")
        fake_server_mod.PromptServer = FakePromptServer

        p1 = self._save_project("r1", "Original Title", "Seq-R1", rendered_count=1)
        with mock.patch.dict(sys.modules, {"server": fake_server_mod}):
            # Direction 1: Library Manager rename updates custom_title, projects.title, timeline.story.title, revision, FTS, WS (forwarding client_id).
            res = library_service.update_meta(p1, title="Director Cut", client_id="tab-meta-1")
            self.assertEqual(res["project"]["display_title"], "Director Cut")
            self.assertEqual(res["project"]["title"], "Director Cut")

            loaded = project_store.load_current(p1)
            self.assertEqual(loaded["title"], "Director Cut")
            self.assertEqual(loaded["timeline"]["story"]["title"], "Director Cut")
            self.assertEqual(loaded["revision"], 2)
            self.assertEqual(studio_db.meta_get(p1)["custom_title"], "Director Cut")
            self.assertEqual([p["id"] for p in library_service.list_projects(q="Director Cut")["projects"]], [p1])
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0][0], "h3c-project-updated")
            self.assertEqual(emitted[0][1]["title"], "Director Cut")
            self.assertEqual(emitted[0][1]["revision"], 2)
            self.assertEqual(emitted[0][1]["client_id"], "tab-meta-1")

            # Direction 2: Editing Story -> Brief Title via save_current clears/syncs custom_title immediately!
            tl2 = dict(loaded["timeline"])
            tl2["story"] = {"title": "Brief Updated Title"}
            project_store.save_current(
                p1,
                title="Brief Updated Title",
                sequence="Seq-R1",
                timeline=tl2,
                _notify=False,
            )
            items = {p["id"]: p for p in library_service.list_projects()["projects"]}
            self.assertEqual(items[p1]["title"], "Brief Updated Title")
            self.assertEqual(items[p1]["display_title"], "Brief Updated Title")
            self.assertEqual(studio_db.meta_get(p1)["custom_title"], "")
            self.assertEqual([p["id"] for p in library_service.list_projects(q="Brief Updated")["projects"]], [p1])

    def test_folder_management_preserves_projects_on_delete(self):
        p1 = self._save_project("f1", "Foldered Story", "Seq-F1")
        library_service.manage_folder("create", "Clients")
        library_service.manage_folder("create", "Empty Folder")
        library_service.update_meta(p1, folder="Clients")

        res = library_service.list_projects()
        folder_map = {f["name"]: f["count"] for f in res["folders"]}
        self.assertEqual(folder_map, {"Clients": 1, "Empty Folder": 0, "General": 0})

        library_service.manage_folder("rename", "Clients", "Client Work")
        res = library_service.list_projects()
        self.assertEqual(
            {f["name"]: f["count"] for f in res["folders"]},
            {"Client Work": 1, "Empty Folder": 0, "General": 0},
        )
        self.assertEqual(res["projects"][0]["folder"], "Client Work")

        library_service.manage_folder("delete", "Client Work")
        res = library_service.list_projects()
        self.assertEqual(
            {f["name"]: f["count"] for f in res["folders"]},
            {"Empty Folder": 0, "General": 1},
        )
        self.assertEqual(len(res["projects"]), 1)
        self.assertEqual(res["projects"][0]["id"], p1)
        self.assertEqual(res["projects"][0]["folder"], "General")

    def test_duplicate_and_bulk_actions_with_partial_failure_and_delete_media(self):
        p1 = self._save_project("b1", "One", "Seq-B1", rendered_count=1)
        p2 = self._save_project("b2", "Two", "Seq-B2", rendered_count=1)
        library_service.update_meta(p1, folder="Batch")

        dup = library_service.duplicate_project(p1)
        self.assertTrue(dup["ok"])
        p3 = dup["project"]["id"]
        p3_seq = dup["project"]["sequence"]
        self.assertNotEqual(p3, p1)
        self.assertEqual(dup["project"]["folder"], "Batch")
        self.assertIn("Copy", dup["project"]["title"])

        # Bulk move + archive + unarchive + trash + restore
        mv = library_service.bulk_action([p1, p2, "not-a-valid-id!"], "move", folder="Moved")
        self.assertTrue(mv["ok"])
        self.assertEqual(mv["succeeded"], [p1, p2])
        self.assertEqual(len(mv["failed"]), 1)
        self.assertEqual(mv["failed"][0]["id"], "not-a-valid-id!")

        arch = library_service.bulk_action([p1, p2], "archive")
        self.assertEqual(arch["succeeded"], [p1, p2])
        self.assertEqual(library_service.list_projects(view="archived")["counts"]["archived"], 2)

        unarch = library_service.bulk_action([p1, p2], "unarchive")
        self.assertEqual(unarch["succeeded"], [p1, p2])

        tr = library_service.bulk_action([p1, p2], "trash")
        self.assertEqual(tr["succeeded"], [p1, p2])
        self.assertEqual(library_service.list_projects(view="trash")["counts"]["trash"], 2)

        rst = library_service.bulk_action([p1], "restore")
        self.assertEqual(rst["succeeded"], [p1])
        self.assertEqual(library_service.list_projects(view="trash")["counts"]["trash"], 1)

        # Bulk permanent delete with delete_media=False keeps media safe & reports partial failure cleanly.
        missing_id = "missing-proj-id"
        deleted = library_service.bulk_action([p2, missing_id], "delete", delete_media=False)
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["succeeded"], [p2])
        self.assertEqual(len(deleted["failed"]), 1)
        self.assertEqual(deleted["failed"][0]["id"], missing_id)
        self.assertTrue((self.seq_root / "Seq-B2").is_dir(), "delete_media=False must keep sequence dir")

        # Bulk permanent delete with delete_media=True deletes unreferenced sequence dir.
        deleted_media = library_service.bulk_action([p3], "delete", delete_media=True)
        self.assertEqual(deleted_media["succeeded"], [p3])
        self.assertFalse((self.seq_root / p3_seq).exists(), "delete_media=True removes unreferenced sequence dir")
        self.assertEqual([p["id"] for p in library_service.list_projects(view="all")["projects"]], [p1])

    def test_http_routes_roundtrip(self):
        p1 = self._save_project("h1", "HTTP Story", "Seq-HTTP", rendered_count=1)

        class FakeRequest:
            def __init__(self, *, query=None, match_info=None, payload=None):
                self.query = query or {}
                self.match_info = match_info or {}
                self._payload = payload

            async def json(self):
                if self._payload is None:
                    raise ValueError("no body")
                return self._payload

        async def call_routes():
            resp = await routes.library_projects_list(FakeRequest(query={"view": "active", "q": "HTTP"}))
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.text)
            self.assertEqual([p["id"] for p in data["projects"]], [p1])

            resp_meta = await routes.library_project_meta(
                FakeRequest(match_info={"id": p1}, payload={"title": "Renamed HTTP", "pinned": True, "folder": "Web"})
            )
            self.assertEqual(resp_meta.status, 200)
            self.assertEqual(json.loads(resp_meta.text)["project"]["display_title"], "Renamed HTTP")

            resp_folder = await routes.library_folders_manage(
                FakeRequest(payload={"action": "create", "name": "Extra"})
            )
            self.assertEqual(resp_folder.status, 200)
            self.assertIn("Extra", [f["name"] for f in json.loads(resp_folder.text)["folders"]])

            resp_trash = await routes.library_project_trash(FakeRequest(match_info={"id": p1}))
            self.assertEqual(resp_trash.status, 200)
            self.assertIsNotNone(json.loads(resp_trash.text)["project"]["trashed_at"])

            resp_restore = await routes.library_project_restore(FakeRequest(match_info={"id": p1}))
            self.assertEqual(resp_restore.status, 200)
            self.assertIsNone(json.loads(resp_restore.text)["project"]["trashed_at"])

            resp_dup = await routes.library_project_duplicate(FakeRequest(match_info={"id": p1}))
            self.assertEqual(resp_dup.status, 200)
            dup_proj = json.loads(resp_dup.text)["project"]

            resp_bulk = await routes.library_bulk_action(
                FakeRequest(payload={"ids": [p1, "bad!"], "action": "archive"})
            )
            self.assertEqual(resp_bulk.status, 200)
            bulk_data = json.loads(resp_bulk.text)
            self.assertEqual(bulk_data["succeeded"], [p1])
            self.assertEqual(len(bulk_data["failed"]), 1)

            resp_del = await routes.library_project_delete(
                FakeRequest(match_info={"id": dup_proj["id"]}, payload={"delete_media": True})
            )
            self.assertEqual(resp_del.status, 200)
            del_data = json.loads(resp_del.text)
            self.assertTrue(del_data["ok"])
            self.assertTrue(del_data["media_deleted"])
            self.assertFalse((self.seq_root / dup_proj["sequence"]).exists())

        asyncio.run(call_routes())

    def test_include_projects_false_returns_folders_and_counts_without_manifest_reads(self):
        self._save_project("g1", "General One", "Seq-G1", rendered_count=1, updated=1001.0)
        self._save_project("g2", "General Two", "Seq-G2", rendered_count=2, updated=1002.0)
        self._save_project("g3", "General Three", "Seq-G3", rendered_count=1, updated=1003.0)
        s1 = self._save_project("s1", "Short One", "Seq-S1", rendered_count=1, updated=1004.0)
        s2 = self._save_project("s2", "Short Two", "Seq-S2", rendered_count=2, updated=1005.0)
        library_service.update_meta(s1, folder="Shorts")
        library_service.update_meta(s2, folder="Shorts")
        with library_service._RENDERED_CACHE_LOCK:
            library_service._RENDERED_CACHE.clear()

        real_load_manifest = store.load_manifest
        calls = []

        def counting_load(folder_path):
            calls.append(folder_path)
            return real_load_manifest(folder_path)

        with mock.patch.object(store, "load_manifest", side_effect=counting_load):
            res = library_service.list_projects(view="active", include_projects=False)

        self.assertTrue(res["ok"])
        self.assertEqual(res["projects"], [])
        self.assertEqual(res["default_folder"], "General")
        self.assertEqual(res["counts"]["active"], 5)
        self.assertEqual({f["name"]: f["count"] for f in res["folders"]}, {"General": 3, "Shorts": 2})
        self.assertEqual(len(calls), 0, f"Expected 0 manifest reads, got: {calls}")

        # Per-view folder counts stay accurate when projects are archived without reading manifests.
        library_service.update_meta(s2, archived=True)
        with mock.patch.object(store, "load_manifest", side_effect=counting_load):
            arch_res = library_service.list_projects(view="archived", include_projects=False)
        self.assertEqual(arch_res["projects"], [])
        self.assertEqual(arch_res["counts"]["archived"], 1)
        self.assertEqual({f["name"]: f["count"] for f in arch_res["folders"]}, {"General": 0, "Shorts": 1})
        self.assertEqual(len(calls), 0)

    def test_list_projects_folder_reads_only_that_folder_manifests_and_invalidates_cache(self):
        self._save_project("g1", "General One", "Seq-Gen-1", rendered_count=1, updated=1001.0)
        self._save_project("g2", "General Two", "Seq-Gen-2", rendered_count=1, updated=1002.0)
        s1 = self._save_project("s1", "Short One", "Seq-Sh-1", rendered_count=1, updated=1003.0)
        s2 = self._save_project("s2", "Short Two", "Seq-Sh-2", rendered_count=1, updated=1004.0)
        library_service.update_meta(s1, folder="Shorts")
        library_service.update_meta(s2, folder="Shorts")
        with library_service._RENDERED_CACHE_LOCK:
            library_service._RENDERED_CACHE.clear()

        real_load_manifest = store.load_manifest
        calls = []

        def tracking_load(folder_path):
            calls.append(os.path.basename(folder_path))
            return real_load_manifest(folder_path)

        with mock.patch.object(store, "load_manifest", side_effect=tracking_load):
            first = library_service.list_projects(folder="Shorts", include_projects=True)
            self.assertEqual({p["id"] for p in first["projects"]}, {s1, s2})
            self.assertEqual({p["id"]: p["rendered"] for p in first["projects"]}, {s1: 1, s2: 1})
            self.assertEqual(sorted(calls), ["Seq-Sh-1", "Seq-Sh-2"])

            # Repeat call hits mtime/size cache: 0 additional load_manifest reads.
            calls.clear()
            second = library_service.list_projects(folder="Shorts", include_projects=True)
            self.assertEqual({p["id"]: p["rendered"] for p in second["projects"]}, {s1: 1, s2: 1})
            self.assertEqual(calls, [])

            # Modify manifest.json on disk (add a rendered segment) -> invalidates cache for that sequence only.
            sh1_dir = self.seq_root / "Seq-Sh-1"
            manifest = real_load_manifest(str(sh1_dir))
            manifest["segments"].append(
                {
                    "index": 2,
                    "stem": "seg_0002",
                    "timeline": {"box": "b1"},
                    "video": {"file": "seg_0002.mp4"},
                }
            )
            store.write_manifest(str(sh1_dir), manifest)

            calls.clear()
            third = library_service.list_projects(folder="Shorts", include_projects=True)
            self.assertEqual({p["id"]: p["rendered"] for p in third["projects"]}, {s1: 2, s2: 1})
            self.assertEqual(calls, ["Seq-Sh-1"])

            # Removing manifest.json evicts stale cache and reports rendered == 0 without calling load_manifest.
            (sh1_dir / store.MANIFEST).unlink()
            calls.clear()
            fourth = library_service.list_projects(folder="Shorts", include_projects=True)
            self.assertEqual({p["id"]: p["rendered"] for p in fourth["projects"]}, {s1: 0, s2: 1})
            self.assertEqual(calls, [])

    def test_get_item_and_bulk_action_are_single_row_not_full_scan(self):
        boxes = [{"id": "b1", "frames": 22, "seed": 1, "prompt": "Shot 1"}]
        p1 = self._save_project("sr1", "Twin Story", "Seq-SR1", boxes=boxes, rendered_count=1, updated=2001.0)
        p2 = self._save_project("sr2", "Twin Story", "Seq-SR2", boxes=boxes, rendered_count=1, updated=2002.0)
        p3 = self._save_project("sr3", "Unique Story", "Seq-SR3", boxes=boxes, rendered_count=1, updated=2003.0)

        with mock.patch.object(
            library_service,
            "_load_scalar_rows",
            side_effect=AssertionError("Single-row mutation must not call _load_scalar_rows"),
        ):
            meta_res = library_service.update_meta(p1, pinned=True, folder="Client A")
            self.assertTrue(meta_res["ok"])
            self.assertEqual(meta_res["project"]["folder"], "Client A")
            self.assertTrue(meta_res["project"]["pinned"])
            self.assertTrue(meta_res["project"]["is_duplicate"])
            self.assertTrue(meta_res["project"]["duplicate_group"])

            unique_res = library_service.update_meta(p3, pinned=True)
            self.assertFalse(unique_res["project"]["is_duplicate"])
            self.assertEqual(unique_res["project"]["duplicate_group"], "")

            trashed = library_service.trash_project(p1)
            self.assertIsNotNone(trashed["project"]["trashed_at"])
            self.assertFalse(trashed["project"]["is_duplicate"])

            restored = library_service.restore_project(p1)
            self.assertIsNone(restored["project"]["trashed_at"])
            self.assertTrue(restored["project"]["is_duplicate"])

            bulk_res = library_service.bulk_action([p1, p2], "move", folder="Client B")
            self.assertEqual(bulk_res["succeeded"], [p1, p2])
            self.assertEqual(bulk_res["failed"], [])

            arch_res = library_service.bulk_action([p3], "archive")
            self.assertEqual(arch_res["succeeded"], [p3])

    def test_update_meta_and_bulk_move_reject_empty_folder(self):
        pid = self._save_project("ef1", "Mandatory Folder Story", "Seq-EF1")
        with self.assertRaises(ValueError):
            library_service.update_meta(pid, folder="")
        with self.assertRaises(ValueError):
            library_service.update_meta(pid, folder="   ")

        mv_empty = library_service.bulk_action([pid], "move", folder="")
        self.assertTrue(mv_empty["ok"])
        self.assertEqual(mv_empty["succeeded"], [])
        self.assertEqual(len(mv_empty["failed"]), 1)
        self.assertEqual(mv_empty["failed"][0]["id"], pid)

        mv_spaces = library_service.bulk_action([pid], "move", folder="   ")
        self.assertEqual(mv_spaces["succeeded"], [])
        self.assertEqual(len(mv_spaces["failed"]), 1)
        mv_none = library_service.bulk_action([pid], "move", folder=None)
        self.assertEqual(mv_none["succeeded"], [])
        self.assertEqual(len(mv_none["failed"]), 1)
        self.assertEqual(studio_db.meta_get(pid)["folder"], "General")

    def test_manage_folder_delete_moves_to_destination_without_sync_all_fts(self):
        p1 = self._save_project("mf1", "Move Folder Story", "Seq-MF1")
        library_service.manage_folder("create", "Shorts")
        library_service.manage_folder("create", "Client A")
        library_service.update_meta(p1, folder="Shorts")

        with mock.patch.object(
            project_store,
            "sync_all_fts",
            side_effect=AssertionError("manage_folder must not call sync_all_fts"),
        ), mock.patch.object(
            library_service,
            "_load_scalar_rows",
            side_effect=AssertionError("manage_folder must compute folder counts via SQL"),
        ):
            renamed = library_service.manage_folder("rename", "Shorts", "Short Clips")
            self.assertTrue(renamed["ok"])
            self.assertEqual(renamed["folder"], "Short Clips")
            self.assertEqual(
                {f["name"]: f["count"] for f in renamed["folders"]},
                {"Client A": 0, "General": 0, "Short Clips": 1},
            )
            self.assertIn(p1, studio_db.fts_search("Short Clips"))

            deleted = library_service.manage_folder("delete", "Short Clips", move_to="Client A")
            self.assertTrue(deleted["ok"])
            self.assertEqual(deleted["moved_to"], "Client A")
            self.assertEqual(
                {f["name"]: f["count"] for f in deleted["folders"]},
                {"Client A": 1, "General": 0},
            )
            self.assertEqual(studio_db.meta_get(p1)["folder"], "Client A")
            self.assertIn(p1, studio_db.fts_search("Client A"))

            with self.assertRaises(ValueError):
                library_service.manage_folder("rename", "General", "Other")
            with self.assertRaises(ValueError):
                library_service.manage_folder("delete", "General")

    def test_http_routes_include_projects_move_to_save_import_and_agent_save_folder(self):
        from h3_continuity.agent_api import projects as agent_projects
        from h3_continuity.timeline_api.contracts import APIError

        p1 = self._save_project("rt1", "Route Folder Story", "Seq-RT1", rendered_count=1)

        class FakeRequest:
            def __init__(self, *, query=None, match_info=None, payload=None):
                self.query = query or {}
                self.match_info = match_info or {}
                self._payload = payload

            async def json(self):
                if self._payload is None:
                    raise ValueError("no body")
                return self._payload

        async def run_checks():
            # GET /h3c/library/projects?include_projects=0
            resp = await routes.library_projects_list(
                FakeRequest(query={"view": "active", "include_projects": "0"})
            )
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.text)
            self.assertEqual(data["projects"], [])
            self.assertEqual(data["default_folder"], "General")
            self.assertEqual(data["counts"]["active"], 1)

            # POST /h3c/projects/{id}/save with folder
            resp_save = await routes.project_save(
                FakeRequest(
                    match_info={"id": p1},
                    payload={
                        "title": "Route Folder Story",
                        "sequence": "Seq-RT1",
                        "timeline": {"version": 1, "boxes": []},
                        "folder": "Saved Folder",
                    },
                )
            )
            self.assertEqual(resp_save.status, 200)
            self.assertEqual(studio_db.meta_get(p1)["folder"], "Saved Folder")

            # POST /h3c/projects/{id}/save rejects empty folder
            resp_bad_save = await routes.project_save(
                FakeRequest(
                    match_info={"id": p1},
                    payload={
                        "title": "Route Folder Story",
                        "sequence": "Seq-RT1",
                        "timeline": {"version": 1, "boxes": []},
                        "folder": "",
                    },
                )
            )
            self.assertEqual(resp_bad_save.status, 400)

            # POST /h3c/library/folders delete with move_to
            resp_del = await routes.library_folders_manage(
                FakeRequest(payload={"action": "delete", "name": "Saved Folder", "move_to": "Dest Folder"})
            )
            self.assertEqual(resp_del.status, 200)
            del_data = json.loads(resp_del.text)
            self.assertEqual(del_data["moved_to"], "Dest Folder")
            self.assertEqual(studio_db.meta_get(p1)["folder"], "Dest Folder")

            # POST /h3c/projects/import with folder
            resp_imp = await routes.project_import(
                FakeRequest(
                    payload={
                        "format": "h3c-project-json",
                        "title": "Imported From Route",
                        "sequence": "Seq-Imp-Route",
                        "timeline": {"version": 1, "boxes": []},
                        "folder": "Imported Folder",
                    }
                )
            )
            self.assertEqual(resp_imp.status, 200)
            imp_id = json.loads(resp_imp.text)["project"]["id"]
            self.assertEqual(studio_db.meta_get(imp_id)["folder"], "Imported Folder")

        asyncio.run(run_checks())

        # POST /h3c/agent/projects/save forwards optional folder and rejects empty folder
        target = {"kind": "native", "project_id": p1, "timeline_node": "1"}
        read_view = agent_projects.read(target)
        doc = json.loads(read_view["document_json"])
        saved_view = agent_projects.save(
            target, read_view["revision"], doc, folder="Agent Folder"
        )
        self.assertEqual(studio_db.meta_get(p1)["folder"], "Agent Folder")

        with self.assertRaises(APIError) as err_ctx:
            agent_projects.save(target, saved_view["revision"], doc, folder="")
        self.assertEqual(err_ctx.exception.status, 400)

    def test_bulk_metadata_actions_use_single_transaction_and_skip_get_item_and_rendered(self):
        p1 = self._save_project("bt1", "Batch One", "Seq-BT1", rendered_count=1, updated=1001.0)
        p2 = self._save_project("bt2", "Batch Two", "Seq-BT2", rendered_count=1, updated=1002.0)
        p3 = self._save_project("bt3", "Batch Three", "Seq-BT3", rendered_count=1, updated=1003.0)
        ids = [p1, p2, p3]

        real_tx = studio_db.transaction
        for action, kwargs in (
            ("move", {"folder": "Batch Target"}),
            ("archive", {}),
            ("unarchive", {}),
            ("trash", {}),
            ("restore", {}),
        ):
            tx_calls = 0

            def counting_tx(*args, **kw):
                nonlocal tx_calls
                tx_calls += 1
                return real_tx(*args, **kw)

            with mock.patch.object(studio_db, "transaction", side_effect=counting_tx), mock.patch.object(
                library_service,
                "_get_item",
                side_effect=AssertionError(f"bulk_action({action!r}) must not call _get_item"),
            ), mock.patch.object(
                library_service,
                "_rendered",
                side_effect=AssertionError(f"bulk_action({action!r}) must not call _rendered"),
            ):
                res = library_service.bulk_action(ids, action, **kwargs)

            self.assertTrue(res["ok"])
            self.assertEqual(res["succeeded"], ids)
            self.assertEqual(res["failed"], [])
            self.assertEqual(tx_calls, 1, f"Expected 1 transaction for bulk {action}, got {tx_calls}")

        # Verify final persisted state after move -> archive -> unarchive -> trash -> restore
        for pid in ids:
            meta = studio_db.meta_get(pid)
            self.assertEqual(meta["folder"], "Batch Target")
            self.assertFalse(meta["archived"])
            self.assertIsNone(meta["trashed_at"])
        self.assertEqual(set(studio_db.fts_search("Batch Target")), set(ids))

    def test_bulk_action_mixed_valid_invalid_duplicate_missing_and_fts_folder_search(self):
        p1 = self._save_project("bm1", "Mixed One", "Seq-BM1", updated=1001.0)
        p2 = self._save_project("bm2", "Mixed Two", "Seq-BM2", updated=1002.0)
        p3 = self._save_project("bm3", "No Meta Yet", "Seq-BM3", updated=1003.0)
        # Remove p3's metadata and FTS rows to verify newly created metadata rows sync FTS in the same tx.
        with studio_db.transaction() as db:
            db.execute("DELETE FROM library_meta WHERE project_key = ?", (p3,))
            studio_db.fts_delete_in_tx(db, p3)

        mixed_ids = [p2, "bad!", "missing-1", p1, p2, "bad!", p3, "missing-2"]
        real_tx = studio_db.transaction
        tx_calls = 0

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        with mock.patch.object(studio_db, "transaction", side_effect=counting_tx), mock.patch.object(
            library_service,
            "_get_item",
            side_effect=AssertionError("bulk_action must not call _get_item"),
        ):
            res = library_service.bulk_action(mixed_ids, "move", folder="  Client   Deliverables  ")

        self.assertEqual(tx_calls, 1)
        self.assertTrue(res["ok"])
        self.assertEqual(res["succeeded"], [p2, p1, p3])
        self.assertEqual(
            res["failed"],
            [
                {"id": "bad!", "error": "Invalid project_id: 'bad!'"},
                {"id": "missing-1", "error": "Project 'missing-1' not found."},
                {"id": "missing-2", "error": "Project 'missing-2' not found."},
            ],
        )

        # FTS folder search matches both previously indexed and newly synced projects.
        fts_hits = set(studio_db.fts_search("Client Deliverables"))
        self.assertTrue({p1, p2, p3}.issubset(fts_hits))
        self.assertIn(p3, studio_db.fts_search("No Meta Yet"))

        # Overlong folder preserves exact per-item validation error ordering without opening a transaction.
        tx_calls = 0
        with mock.patch.object(studio_db, "transaction", side_effect=counting_tx):
            too_long = library_service.bulk_action([p1, "bad!"], "move", folder="X" * 100)
        self.assertEqual(tx_calls, 0)
        self.assertEqual(too_long["succeeded"], [])
        self.assertEqual(
            too_long["failed"],
            [
                {"id": p1, "error": f"A folder name can have at most {studio_db.MAX_FOLDER_NAME} characters."},
                {"id": "bad!", "error": "Invalid project_id: 'bad!'"},
            ],
        )

    def test_bulk_action_chunks_over_400_ids_in_one_transaction(self):
        pids = [f"chunk-{i:04d}" for i in range(420)]
        now = 2000.0
        with studio_db.transaction() as db:
            for i, pid in enumerate(pids):
                db.execute(
                    """
                    INSERT INTO projects (id, title, sequence, revision, disk_sig, box_count, duration_s,
                                          checkpoint_name, timeline_json, story_settings_json, created, updated)
                    VALUES (?, ?, ?, 1, ?, 0, 0.0, '', '{}', '{}', ?, ?)
                    """,
                    (pid, f"Chunk Project {i}", f"Seq-Chunk-{i}", f"sig-{i}", now + i, now + i),
                )
                db.execute(
                    """
                    INSERT INTO library_meta (project_key, folder, pinned, archived, trashed_at,
                                              custom_title, origin, content_hash, created, updated)
                    VALUES (?, 'General', 0, 0, NULL, '', 'studio', ?, ?, ?)
                    """,
                    (pid, f"hash-{i}", now + i, now + i),
                )
                studio_db.fts_upsert_in_tx(db, pid, title=f"Chunk Project {i}", sequence=f"Seq-Chunk-{i}", folder="General", body="")

        real_tx = studio_db.transaction
        tx_calls = 0

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        with mock.patch.object(studio_db, "transaction", side_effect=counting_tx), mock.patch.object(
            library_service,
            "_get_item",
            side_effect=AssertionError("bulk_action must not call _get_item"),
        ):
            res = library_service.bulk_action(pids, "move", folder="MegaBatch")

        self.assertEqual(tx_calls, 1)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["succeeded"]), 420)
        self.assertEqual(res["failed"], [])
        self.assertEqual(studio_db.meta_get(pids[0])["folder"], "MegaBatch")
        self.assertEqual(studio_db.meta_get(pids[-1])["folder"], "MegaBatch")
        fts_hits = set(studio_db.fts_search("MegaBatch"))
        self.assertIn(pids[0], fts_hits)
        self.assertIn(pids[-1], fts_hits)

    def test_disk_bytes_reporting_size_sorting_caching_and_deduplicated_totals(self):
        p_small = self._save_project("p-small", "Small Project", "Seq-Small", rendered_count=1, updated=1000.0)
        p_large = self._save_project("p-large", "Large Project", "Seq-Large", rendered_count=1, updated=1001.0)
        p_shared = self._save_project("p-shared", "Shared Sequence Copy", "Seq-Large", rendered_count=0, updated=1002.0)
        p_empty = self._save_project("p-nodir", "No Dir Project", "Seq-Missing", rendered_count=0, updated=1003.0)

        # Add extra media and archived take files to Seq-Large so it is clearly larger than Seq-Small.
        large_dir = self.seq_root / "Seq-Large"
        takes_sub = large_dir / "takes" / "seg_0001_old"
        takes_sub.mkdir(parents=True, exist_ok=True)
        (takes_sub / "seg_0001.mp4").write_bytes(b"x" * 4096)
        (large_dir / "extra.bin").write_bytes(b"y" * 2048)

        expected_small = sum(p.stat().st_size for p in (self.seq_root / "Seq-Small").rglob("*") if p.is_file())
        expected_large = sum(p.stat().st_size for p in large_dir.rglob("*") if p.is_file())
        self.assertGreater(expected_large, expected_small)

        # Clear cache before verifying hit/miss behavior.
        library_service.invalidate_disk_bytes_cache()

        # Fast summary (include_projects=False) on cold cache must NOT walk disk or scan child dirs.
        with mock.patch.object(
            library_service,
            "_dir_disk_bytes",
            side_effect=AssertionError("include_projects=False must not walk disk on cold cache"),
        ), mock.patch.object(
            library_service,
            "_disk_bytes_stamp",
            side_effect=AssertionError("include_projects=False must not call _disk_bytes_stamp on cold cache"),
        ):
            cold_summary = library_service.list_projects(view="active", include_projects=False)
        self.assertTrue(cold_summary["ok"])
        self.assertEqual(cold_summary["projects"], [])
        self.assertIsNone(cold_summary["total_disk_bytes"])

        res_desc = library_service.list_projects(view="active", sort="size", direction="desc")
        self.assertTrue(res_desc["ok"])
        by_id = {p["id"]: p for p in res_desc["projects"]}
        self.assertEqual(by_id[p_small]["disk_bytes"], expected_small)
        self.assertEqual(by_id[p_large]["disk_bytes"], expected_large)
        self.assertEqual(by_id[p_shared]["disk_bytes"], expected_large)
        self.assertEqual(by_id[p_empty]["disk_bytes"], 0)

        # _get_item() (used by update_meta/trash/restore/duplicate) also populates disk_bytes.
        self.assertEqual(library_service._get_item(p_large)["disk_bytes"], expected_large)
        self.assertEqual(library_service._get_item(p_empty)["disk_bytes"], 0)

        # Workspace total counts Seq-Large only once despite p_large and p_shared sharing it.
        self.assertEqual(res_desc["total_disk_bytes"], expected_small + expected_large)

        # Desc order: large projects first (tie-broken by updated desc), then small, then empty.
        self.assertEqual([p["id"] for p in res_desc["projects"]], [p_shared, p_large, p_small, p_empty])

        # Asc order: empty first, then small, then large projects.
        res_asc = library_service.list_projects(view="active", sort="size", direction="asc")
        self.assertEqual([p["id"] for p in res_asc["projects"]], [p_empty, p_small, p_large, p_shared])

        # Fast summary (include_projects=False) on warm cache serves deduplicated total without walking disk.
        with mock.patch.object(
            library_service,
            "_dir_disk_bytes",
            side_effect=AssertionError("warm include_projects=False must not walk disk"),
        ):
            summary = library_service.list_projects(view="active", include_projects=False)
        self.assertEqual(summary["projects"], [])
        self.assertEqual(summary["total_disk_bytes"], expected_small + expected_large)

        # Repeated queries hit _DISK_BYTES_CACHE without calling _dir_disk_bytes.
        with mock.patch.object(
            library_service,
            "_dir_disk_bytes",
            side_effect=AssertionError("expected disk_bytes cache hit"),
        ):
            cached_res = library_service.list_projects(view="active", sort="size", direction="desc")
        self.assertEqual(cached_res["total_disk_bytes"], expected_small + expected_large)

        # Writing to a direct child directory (e.g. exports/) invalidates the stamp and updates disk_bytes.
        exports_dir = large_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        (exports_dir / "master.mp4").write_bytes(b"e" * 1024)
        st_exp = exports_dir.stat()
        os.utime(exports_dir, ns=(st_exp.st_atime_ns, st_exp.st_mtime_ns + 1_000_000))
        res_updated = library_service.list_projects(view="active", sort="size", direction="desc")
        self.assertEqual(res_updated["total_disk_bytes"], expected_small + expected_large + 1024)

    def test_disk_bytes_symlink_exclusion_filtered_scans_ttl_bounds_and_invalidation(self):
        p_a = self._save_project("p-fa", "Folder A Proj", "Seq-FA", rendered_count=1, updated=1000.0)
        p_b = self._save_project("p-fb", "Folder B Proj", "Seq-FB", rendered_count=1, updated=1001.0)
        library_service.update_meta(p_a, folder="Alpha")
        library_service.update_meta(p_b, folder="Beta")

        dir_a = self.seq_root / "Seq-FA"
        dir_b = self.seq_root / "Seq-FB"
        (dir_a / "clip.bin").write_bytes(b"a" * 2048)
        (dir_b / "clip.bin").write_bytes(b"b" * 4096)

        # Create external file & directory and symlink them inside Seq-FA; symlinks must be excluded.
        external_dir = self.seq_root.parent / "external_media"
        external_dir.mkdir(parents=True, exist_ok=True)
        external_file = external_dir / "huge.bin"
        external_file.write_bytes(b"z" * 10000)
        try:
            os.symlink(str(external_file), str(dir_a / "linked_file.bin"))
            os.symlink(str(external_dir), str(dir_a / "linked_dir"))
            symlinks_created = True
        except (OSError, NotImplementedError):
            symlinks_created = False

        expected_a = sum(
            p.stat().st_size for p in dir_a.rglob("*") if p.is_file() and not p.is_symlink()
        )
        library_service.invalidate_disk_bytes_cache()

        # Filtered query only walks Seq-FA, NOT Seq-FB.
        walked_dirs = []
        orig_walk = library_service._dir_disk_bytes

        def tracking_walk(root_dir):
            walked_dirs.append(os.path.normcase(os.path.abspath(root_dir)))
            return orig_walk(root_dir)

        with mock.patch.object(library_service, "_dir_disk_bytes", side_effect=tracking_walk):
            res_alpha = library_service.list_projects(view="active", folder="Alpha", include_projects=True)
        self.assertEqual([p["id"] for p in res_alpha["projects"]], [p_a])
        self.assertEqual(res_alpha["projects"][0]["disk_bytes"], expected_a)
        if symlinks_created:
            self.assertLess(res_alpha["projects"][0]["disk_bytes"], expected_a + 10000)
        self.assertEqual(walked_dirs, [os.path.normcase(os.path.abspath(str(dir_a)))])
        # Workspace total_disk_bytes must remain None while Beta is still cold (never misreport Alpha's subset).
        self.assertIsNone(res_alpha["total_disk_bytes"])

        # A 0-match search on partial/cold cache must also keep total_disk_bytes as None (never 0).
        res_nomatch = library_service.list_projects(view="active", q="no-such-project-xyz", include_projects=True)
        self.assertEqual(res_nomatch["projects"], [])
        self.assertIsNone(res_nomatch["total_disk_bytes"])

        # Once Beta is also warmed, a filtered query reports the full deduplicated workspace total.
        expected_b = sum(
            p.stat().st_size for p in dir_b.rglob("*") if p.is_file() and not p.is_symlink()
        )
        res_beta = library_service.list_projects(view="active", folder="Beta", include_projects=True)
        self.assertEqual(res_beta["total_disk_bytes"], expected_a + expected_b)

        # TTL expiration triggers recompute even when directory mtimes don't change (in-place overwrite).
        (dir_a / "clip.bin").write_bytes(b"a" * 3072)
        base_mono = time.monotonic()
        with mock.patch.object(
            library_service.time,
            "monotonic",
            return_value=base_mono + library_service._DISK_BYTES_CACHE_TTL_S + 5.0,
        ):
            self.assertEqual(library_service._get_item(p_a)["disk_bytes"], expected_a + 1024)

        # Explicit invalidate_disk_bytes_cache(seq_dir) evicts the cached entry.
        key_a = os.path.normcase(os.path.abspath(str(dir_a)))
        self.assertIn(key_a, library_service._DISK_BYTES_CACHE)
        library_service.invalidate_disk_bytes_cache(str(dir_a))
        self.assertNotIn(key_a, library_service._DISK_BYTES_CACHE)

        # Cache size is bounded by _DISK_BYTES_CACHE_MAX_ENTRIES.
        library_service.invalidate_disk_bytes_cache()
        with mock.patch.object(library_service, "_DISK_BYTES_CACHE_MAX_ENTRIES", 1):
            library_service._get_item(p_a)
            library_service._get_item(p_b)
            self.assertEqual(len(library_service._DISK_BYTES_CACHE), 1)

        # Opt-in compute_total=True warms cache across all folders/views (including archived) without returning projects.
        library_service.update_meta(p_b, archived=True)
        library_service.invalidate_disk_bytes_cache()
        expected_a_now = sum(
            p.stat().st_size for p in dir_a.rglob("*") if p.is_file() and not p.is_symlink()
        )
        warmed = library_service.list_projects(view="active", include_projects=False, compute_total=True)
        self.assertTrue(warmed["ok"])
        self.assertEqual(warmed["projects"], [])
        self.assertEqual(warmed["total_disk_bytes"], expected_a_now + expected_b)

        # Subsequent fast summary serves the warmed total without walking disk.
        with mock.patch.object(
            library_service,
            "_dir_disk_bytes",
            side_effect=AssertionError("warm summary after compute_total=True must not walk disk"),
        ):
            fast_after = library_service.list_projects(view="active", include_projects=False)
        self.assertEqual(fast_after["total_disk_bytes"], expected_a_now + expected_b)

        # HTTP route routes include_projects=0&compute_total=1 to _SEQUENCE_EXECUTOR and plain include_projects=0 to _FAST_EXECUTOR.
        class _FakeReq:
            def __init__(self, query):
                self.query = query

        used_executors = []
        orig_run = routes._run

        async def _capture_run(executor, fn, *args, **kwargs):
            used_executors.append(executor)
            return await orig_run(executor, fn, *args, **kwargs)

        async def _check_route():
            with mock.patch.object(routes, "_run", side_effect=_capture_run):
                resp_fast = await routes.library_projects_list(_FakeReq({"include_projects": "0"}))
                self.assertEqual(resp_fast.status, 200)
                resp_warm = await routes.library_projects_list(
                    _FakeReq({"include_projects": "0", "compute_total": "1"})
                )
                self.assertEqual(resp_warm.status, 200)
                warm_data = json.loads(resp_warm.text)
                self.assertEqual(warm_data["projects"], [])
                self.assertEqual(warm_data["total_disk_bytes"], expected_a_now + expected_b)

        asyncio.run(_check_route())
        self.assertEqual(used_executors, [routes._FAST_EXECUTOR, routes._SEQUENCE_EXECUTOR])

    def test_bulk_delete_50_projects_without_media_uses_constant_connections_and_one_transaction(self):
        pids = []
        for i in range(50):
            pid = self._save_project(
                f"bd-nomedia-{i:02d}",
                f"Bulk Delete NoMedia {i}",
                f"Seq-BD-NoMedia-{i:02d}",
                rendered_count=1 if i < 5 else 0,
                updated=3000.0 + i,
            )
            pids.append(pid)
        # Add checkpoints and take refs to verify cascade/ref cleanup in the same transaction.
        with studio_db.transaction() as db:
            for pid in pids[:5]:
                cp_id = f"cp-{pid}"
                seq_name = f"Seq-BD-NoMedia-{pid[-2:]}"
                db.execute(
                    """
                    INSERT INTO project_checkpoints (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                    VALUES (?, ?, 'CP1', ?, '{}', '{}', 3000.0)
                    """,
                    (cp_id, pid, seq_name),
                )
                db.execute(
                    "INSERT INTO project_take_refs (sequence, owner_kind, owner_id, take_key, entry_created) VALUES (?, 'project', ?, 't1', '2026-01-01T00:00:00Z')",
                    (seq_name, pid),
                )
                db.execute(
                    "INSERT INTO project_take_refs (sequence, owner_kind, owner_id, take_key, entry_created) VALUES (?, 'checkpoint', ?, 't2', '2026-01-01T00:00:00Z')",
                    (seq_name, cp_id),
                )

        real_open_raw = studio_db._open_raw
        real_tx = studio_db.transaction
        open_raw_calls = 0
        tx_calls = 0

        def counting_open_raw(*args, **kw):
            nonlocal open_raw_calls
            open_raw_calls += 1
            return real_open_raw(*args, **kw)

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        with mock.patch.object(studio_db, "_open_raw", side_effect=counting_open_raw), mock.patch.object(
            studio_db, "transaction", side_effect=counting_tx
        ), mock.patch.object(
            project_store,
            "_native_workflow_sequences",
            side_effect=AssertionError("delete_media=False must not scan native workflows"),
        ):
            res = library_service.bulk_action(pids, "delete", delete_media=False)

        self.assertTrue(res["ok"])
        self.assertEqual(res["succeeded"], pids)
        self.assertEqual(res["failed"], [])
        self.assertEqual(tx_calls, 1, f"Expected 1 write transaction for 50 deletes, got {tx_calls}")
        self.assertLessEqual(open_raw_calls, 4, f"Expected O(1) SQLite connections, got {open_raw_calls}")

        with studio_db.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_checkpoints").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_take_refs").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM library_meta").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM projects_fts_map").fetchone()[0], 0)
        self.assertEqual(studio_db.fts_search("Bulk Delete NoMedia"), [])
        for i in range(5):
            self.assertTrue((self.seq_root / f"Seq-BD-NoMedia-{i:02d}").is_dir())

    def test_bulk_delete_50_projects_with_media_scans_workflows_and_seq_root_once(self):
        import shutil
        import threading

        pids = []
        for i in range(50):
            pid = self._save_project(
                f"bd-media-{i:02d}",
                f"Bulk Delete Media {i}",
                f"Seq-BD-Media-{i:02d}",
                rendered_count=1,
                updated=4000.0 + i,
            )
            pids.append(pid)

        real_scandir = os.scandir
        real_rmtree = shutil.rmtree
        real_tx = studio_db.transaction
        real_cleanup = project_store.cleanup_stale_deleting_media
        seq_root_norm = os.path.normcase(os.path.realpath(str(self.seq_root)))

        native_scan_calls = 0
        seq_root_scandir_calls = 0
        cleanup_calls = 0
        tx_calls = 0
        locks_held_during_rmtree = 0

        def counting_native():
            nonlocal native_scan_calls
            native_scan_calls += 1
            return set(), None

        def counting_scandir(path="."):
            nonlocal seq_root_scandir_calls
            if isinstance(path, (str, bytes, os.PathLike)):
                try:
                    if os.path.normcase(os.path.realpath(os.fspath(path))) == seq_root_norm:
                        seq_root_scandir_calls += 1
                except OSError:
                    pass
            return real_scandir(path)

        def checking_rmtree(path, *args, **kw):
            nonlocal locks_held_during_rmtree
            acquired = False

            def _try_lock():
                nonlocal acquired
                if project_store.LOCK.acquire(blocking=False):
                    acquired = True
                    project_store.LOCK.release()

            t = threading.Thread(target=_try_lock)
            t.start()
            t.join(timeout=2.0)
            if not acquired:
                locks_held_during_rmtree += 1
            return real_rmtree(path, *args, **kw)

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        def counting_cleanup(*args, **kw):
            nonlocal cleanup_calls
            cleanup_calls += 1
            return real_cleanup(*args, **kw)

        with mock.patch.object(
            project_store, "_native_workflow_sequences", side_effect=counting_native
        ), mock.patch.object(os, "scandir", side_effect=counting_scandir), mock.patch.object(
            shutil, "rmtree", side_effect=checking_rmtree
        ), mock.patch.object(
            studio_db, "transaction", side_effect=counting_tx
        ), mock.patch.object(
            project_store, "cleanup_stale_deleting_media", side_effect=counting_cleanup
        ):
            res = library_service.bulk_action(pids, "delete", delete_media=True)

        self.assertTrue(res["ok"])
        self.assertEqual(res["succeeded"], pids)
        self.assertEqual(res["failed"], [])
        self.assertEqual(native_scan_calls, 1, f"Expected 1 _native_workflow_sequences call, got {native_scan_calls}")
        self.assertEqual(seq_root_scandir_calls, 1, f"Expected 1 os.scandir(seq_root) call, got {seq_root_scandir_calls}")
        self.assertEqual(cleanup_calls, 1, f"Expected 1 cleanup_stale_deleting_media call, got {cleanup_calls}")
        # 1 tx for batched DB delete + 1 tx for batched _clear_pending_media_deletes.
        self.assertEqual(tx_calls, 2, f"Expected 2 write transactions, got {tx_calls}")
        self.assertEqual(locks_held_during_rmtree, 0, "project_store.LOCK must not be held during shutil.rmtree")

        for i in range(50):
            self.assertFalse((self.seq_root / f"Seq-BD-Media-{i:02d}").exists())
        with studio_db.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pending_media_deletes").fetchone()[0], 0)

    def test_bulk_delete_mixed_invalid_missing_busy_shared_and_native_sequences(self):
        from h3_continuity import takes

        p_solo = self._save_project("dm-solo", "Solo", "Seq-DM-Solo", rendered_count=1, updated=5001.0)
        p_busy = self._save_project("dm-busy", "Busy", "Seq-DM-Busy", rendered_count=1, updated=5002.0)
        p_sh_both_1 = self._save_project("dm-shb1", "Shared Both 1", "Seq-DM-SharedBoth", rendered_count=1, updated=5003.0)
        p_sh_both_2 = self._save_project("dm-shb2", "Shared Both 2", "Seq-DM-SharedBoth", rendered_count=0, updated=5004.0)
        p_sh_keep_1 = self._save_project("dm-shk1", "Shared Keep 1", "Seq-DM-SharedKeep", rendered_count=1, updated=5005.0)
        p_sh_keep_2 = self._save_project("dm-shk2", "Shared Keep 2", "Seq-DM-SharedKeep", rendered_count=0, updated=5006.0)
        p_native = self._save_project("dm-nat", "Native Ref", "Seq-DM-Native", rendered_count=1, updated=5007.0)

        busy_dir_norm = os.path.normcase(os.path.realpath(str(self.seq_root / "Seq-DM-Busy")))

        def fake_busy(folder):
            return os.path.normcase(os.path.realpath(str(folder))) == busy_dir_norm

        mixed_ids = [
            p_solo,
            "bad!",
            p_busy,
            "missing-proj",
            p_sh_both_1,
            p_solo,  # duplicate ID
            p_sh_both_2,
            p_sh_keep_1,
            p_native,
            "bad!",  # duplicate invalid ID
        ]
        with mock.patch("h3_continuity.takes.busy", side_effect=fake_busy), mock.patch.object(
            project_store,
            "_native_workflow_sequences",
            return_value=({os.path.normcase("Seq-DM-Native")}, None),
        ):
            res = library_service.bulk_action(mixed_ids, "delete", delete_media=True)

        self.assertTrue(res["ok"])
        self.assertEqual(
            res["succeeded"],
            [p_solo, p_sh_both_1, p_sh_both_2, p_sh_keep_1, p_native],
        )
        self.assertEqual(
            res["failed"],
            [
                {"id": "bad!", "error": "Invalid project_id: 'bad!'"},
                {"id": p_busy, "error": takes.BUSY},
                {"id": "missing-proj", "error": "Project 'missing-proj' not found."},
            ],
        )

        # Solo and SharedBoth (all owners deleted) media folders are removed.
        self.assertFalse((self.seq_root / "Seq-DM-Solo").exists())
        self.assertFalse((self.seq_root / "Seq-DM-SharedBoth").exists())
        # Busy, SharedKeep (still referenced by p_sh_keep_2), and Native media folders are preserved.
        self.assertTrue((self.seq_root / "Seq-DM-Busy").is_dir())
        self.assertTrue((self.seq_root / "Seq-DM-SharedKeep").is_dir())
        self.assertTrue((self.seq_root / "Seq-DM-Native").is_dir())

        remaining_ids = {p["id"] for p in library_service.list_projects(view="all")["projects"]}
        self.assertEqual(remaining_ids, {p_busy, p_sh_keep_2})

    def test_bulk_delete_sqlite_commit_failure_restores_all_staged_media_folders(self):
        import sqlite3

        p1 = self._save_project("rb-1", "Rollback One", "Seq-RB-1", rendered_count=1, updated=6001.0)
        p2 = self._save_project("rb-2", "Rollback Two", "Seq-RB-2", rendered_count=1, updated=6002.0)
        p3 = self._save_project("rb-3", "Rollback Three", "Seq-RB-3", rendered_count=1, updated=6003.0)

        with mock.patch.object(
            studio_db,
            "fts_delete_many_in_tx",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaises(studio_db.StudioStorageError):
                library_service.bulk_action([p1, p2, p3], "delete", delete_media=True)

        # All 3 media folders must be restored, zero .deleting_* folders left behind.
        for seq in ("Seq-RB-1", "Seq-RB-2", "Seq-RB-3"):
            self.assertTrue((self.seq_root / seq).is_dir(), f"{seq} must be restored after SQLite failure")
            self.assertTrue((self.seq_root / seq / "seg_0001.mp4").is_file())
        leftover_deleting = [p.name for p in self.seq_root.iterdir() if p.name.startswith(".deleting_")]
        self.assertEqual(leftover_deleting, [])
        self.assertEqual(len(project_store._ACTIVE_STAGED_DELETES), 0)

        # All 3 projects must still exist in SQLite.
        remaining_ids = {p["id"] for p in library_service.list_projects(view="all")["projects"]}
        self.assertEqual(remaining_ids, {p1, p2, p3})

    def test_bulk_delete_chunks_over_400_ids_in_one_transaction(self):
        pids = [f"delchunk-{i:04d}" for i in range(420)]
        now = 7000.0
        with studio_db.transaction() as db:
            for i, pid in enumerate(pids):
                db.execute(
                    """
                    INSERT INTO projects (id, title, sequence, revision, disk_sig, box_count, duration_s,
                                          checkpoint_name, timeline_json, story_settings_json, created, updated)
                    VALUES (?, ?, ?, 1, ?, 0, 0.0, '', '{}', '{}', ?, ?)
                    """,
                    (pid, f"DelChunk Project {i}", f"Seq-DelChunk-{i}", f"sig-{i}", now + i, now + i),
                )
                db.execute(
                    """
                    INSERT INTO library_meta (project_key, folder, pinned, archived, trashed_at,
                                              custom_title, origin, content_hash, created, updated)
                    VALUES (?, 'General', 0, 0, NULL, '', 'studio', ?, ?, ?)
                    """,
                    (pid, f"hash-{i}", now + i, now + i),
                )
                studio_db.fts_upsert_in_tx(
                    db, pid, title=f"DelChunk Project {i}", sequence=f"Seq-DelChunk-{i}", folder="General", body=""
                )

        real_tx = studio_db.transaction
        tx_calls = 0

        def counting_tx(*args, **kw):
            nonlocal tx_calls
            tx_calls += 1
            return real_tx(*args, **kw)

        with mock.patch.object(studio_db, "transaction", side_effect=counting_tx):
            res = library_service.bulk_action(pids, "delete", delete_media=False)

        self.assertEqual(tx_calls, 1)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["succeeded"]), 420)
        self.assertEqual(res["failed"], [])
        with studio_db.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM library_meta").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM projects_fts_map").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
