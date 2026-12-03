import asyncio
import json
import os
import sys
import tempfile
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
        self.assertEqual(folder_map, {"Clients": 1, "Empty Folder": 0})

        library_service.manage_folder("rename", "Clients", "Client Work")
        res = library_service.list_projects()
        self.assertEqual({f["name"]: f["count"] for f in res["folders"]}, {"Client Work": 1, "Empty Folder": 0})
        self.assertEqual(res["projects"][0]["folder"], "Client Work")

        library_service.manage_folder("delete", "Client Work")
        res = library_service.list_projects()
        self.assertEqual({f["name"]: f["count"] for f in res["folders"]}, {"Empty Folder": 0})
        self.assertEqual(len(res["projects"]), 1)
        self.assertEqual(res["projects"][0]["id"], p1)
        self.assertEqual(res["projects"][0]["folder"], "")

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


if __name__ == "__main__":
    unittest.main()
