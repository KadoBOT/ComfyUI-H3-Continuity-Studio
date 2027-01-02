"""Unit tests for shared backend track-lock validation, project_store.save_current, and POST /h3c/projects/{id}/save."""

import asyncio
import copy
import gc
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

import h3_continuity
from h3_continuity import tracks


def _base_timeline():
    return {
        "version": 1,
        "requires": ["video-tracks-1"],
        "tracks": [
            {"id": "v1", "type": "video", "name": "Final Video", "locked": True},
            {"id": "v2", "type": "video", "name": "Draft Video"},
            {"id": "a1", "type": "audio", "name": "Locked Audio", "locked": True},
            {"id": "t1", "type": "text", "name": "Locked Text", "locked": True},
        ],
        "boxes": [
            {"id": "b1", "track": "v1", "start": 0, "frames": 48, "prompt": "locked shot"},
            {"id": "b2", "track": "v2", "start": 0, "frames": 48, "prompt": "draft shot"},
        ],
        "audio_clips": [
            {"track": "a1", "slot": "audio1", "file": "voice.wav", "start": 0, "duration": 2.0, "muted": False, "solo": False},
        ],
        "text_lanes": [
            {"track": "t1", "attachment": {"cues": [{"start": 0, "end": 1, "text": "hi"}]}},
        ],
    }


class SharedTrackLockValidationTests(unittest.TestCase):
    def test_video_locked_track_mutation_returns_violation(self):
        cur = _base_timeline()
        inc = copy.deepcopy(cur)
        inc["boxes"][0]["prompt"] = "edited locked shot"

        v = tracks.find_locked_track_violation(cur, inc)
        self.assertIsNotNone(v)
        self.assertEqual(v["code"], "track_locked")
        self.assertEqual(v["path"], "/timeline/boxes")
        self.assertEqual(v["track_id"], "v1")
        self.assertEqual(v["track_name"], "Final Video")

    def test_unlocked_track_mutation_allowed_while_other_track_locked(self):
        cur = _base_timeline()
        inc = copy.deepcopy(cur)
        inc["boxes"][1]["prompt"] = "edited draft shot"

        self.assertIsNone(tracks.find_locked_track_violation(cur, inc))

    def test_unlock_in_same_payload_by_omitting_or_false_allows_edits(self):
        cur = _base_timeline()

        inc_omit = copy.deepcopy(cur)
        inc_omit["tracks"][0].pop("locked", None)
        inc_omit["boxes"][0]["prompt"] = "edited after unlock omit"
        self.assertIsNone(tracks.find_locked_track_violation(cur, inc_omit))

        inc_false = copy.deepcopy(cur)
        inc_false["tracks"][0]["locked"] = False
        inc_false["boxes"][0]["prompt"] = "edited after unlock false"
        self.assertIsNone(tracks.find_locked_track_violation(cur, inc_false))

        tracks.normalize_track_locks(inc_false)
        self.assertNotIn("locked", inc_false["tracks"][0])

    def test_audio_locked_track_blocks_edits_but_allows_mute_and_solo(self):
        cur = _base_timeline()

        inc_audition = copy.deepcopy(cur)
        inc_audition["audio_clips"][0]["muted"] = True
        inc_audition["audio_clips"][0]["solo"] = True
        self.assertIsNone(tracks.find_locked_track_violation(cur, inc_audition))

        inc_edit = copy.deepcopy(cur)
        inc_edit["audio_clips"][0]["start"] = 24
        v = tracks.find_locked_track_violation(cur, inc_edit)
        self.assertIsNotNone(v)
        self.assertEqual(v["code"], "track_locked")
        self.assertEqual(v["path"], "/timeline/audio_clips")
        self.assertEqual(v["track_id"], "a1")

    def test_text_locked_track_and_locked_track_deletion_rejected(self):
        cur = _base_timeline()

        inc_text = copy.deepcopy(cur)
        inc_text["text_lanes"][0]["attachment"]["cues"][0]["text"] = "changed"
        v_text = tracks.find_locked_track_violation(cur, inc_text)
        self.assertIsNotNone(v_text)
        self.assertEqual(v_text["path"], "/timeline/text_lanes")
        self.assertEqual(v_text["track_id"], "t1")

        inc_del = copy.deepcopy(cur)
        inc_del["tracks"] = [t for t in inc_del["tracks"] if t["id"] != "v1"]
        v_del = tracks.find_locked_track_violation(cur, inc_del)
        self.assertIsNotNone(v_del)
        self.assertEqual(v_del["path"], "/timeline/tracks")
        self.assertEqual(v_del["track_id"], "v1")

    def test_locked_video_track_blocks_bridge_cut_transition_and_overlap_switch_mutations(self):
        cur = _base_timeline()
        cur["boxes"].append({"id": "b1b", "track": "v1", "start": 48, "frames": 48, "cut": True, "prompt": "locked shot 2"})
        cur["boxes"].append({"id": "b2b", "track": "v2", "start": 48, "frames": 48, "cut": True, "prompt": "draft shot 2"})
        cur["bridges"] = [
            {"before": "b1b", "mode": "replace", "frames": 17, "prompt": "locked replace bridge"},
            {"before": "b2b", "mode": "edit", "frames": 17, "prompt": "unlocked bridge"},
        ]
        cur["cut_transitions"] = [
            {"before": "b1b", "type": "crossfade", "frames": 12},
            {"before": "b2b", "type": "crossfade", "frames": 12},
        ]
        cur["overlap_switches"] = [
            {"id": "sw1", "from": "b1", "to": "b2", "at": 24, "fade": 4, "sound": "screen"},
        ]

        # 1. Modifying or adding/removing a bridge on locked video track v1 (including mode: "replace") fails
        inc_bridge = copy.deepcopy(cur)
        inc_bridge["bridges"][0]["bypass"] = True
        v_bridge = tracks.find_locked_track_violation(cur, inc_bridge)
        self.assertIsNotNone(v_bridge)
        self.assertEqual(v_bridge["code"], "track_locked")
        self.assertEqual(v_bridge["path"], "/timeline/bridges")
        self.assertEqual(v_bridge["track_id"], "v1")

        # 2. Modifying a cut_transition on locked video track v1 fails
        inc_tr = copy.deepcopy(cur)
        inc_tr["cut_transitions"][0]["frames"] = 18
        v_tr = tracks.find_locked_track_violation(cur, inc_tr)
        self.assertIsNotNone(v_tr)
        self.assertEqual(v_tr["code"], "track_locked")
        self.assertEqual(v_tr["path"], "/timeline/cut_transitions")
        self.assertEqual(v_tr["track_id"], "v1")

        # 3. Modifying an overlap_switch referencing a clip on locked video track v1 fails
        inc_sw = copy.deepcopy(cur)
        inc_sw["overlap_switches"][0]["at"] = 30
        v_sw = tracks.find_locked_track_violation(cur, inc_sw)
        self.assertIsNotNone(v_sw)
        self.assertEqual(v_sw["code"], "track_locked")
        self.assertEqual(v_sw["path"], "/timeline/overlap_switches")
        self.assertEqual(v_sw["track_id"], "v1")

        # 4. Modifying bridges/cut_transitions on unlocked track v2 is allowed
        inc_unlocked = copy.deepcopy(cur)
        inc_unlocked["bridges"][1]["prompt"] = "updated unlocked bridge"
        inc_unlocked["cut_transitions"][1]["frames"] = 8
        self.assertIsNone(tracks.find_locked_track_violation(cur, inc_unlocked))

    def test_locked_audio_track_blocks_reference_replacements_mutation(self):
        cur = _base_timeline()
        cur["tracks"].append({"id": "a2", "type": "audio", "name": "Draft Audio"})
        cur["audio_clips"].append(
            {"track": "a2", "slot": "audio2", "file": "music.wav", "start": 0, "duration": 2.0}
        )
        cur["reference_replacements"] = {
            "audio1": {"file": "alt_voice.wav"},
            "audio2": {"file": "alt_music.wav"},
        }

        # Mutating reference_replacements for locked audio track slot fails
        inc_locked = copy.deepcopy(cur)
        inc_locked["reference_replacements"]["audio1"] = {"file": "new_voice.wav"}
        v = tracks.find_locked_track_violation(cur, inc_locked)
        self.assertIsNotNone(v)
        self.assertEqual(v["code"], "track_locked")
        self.assertEqual(v["path"], "/timeline/reference_replacements")
        self.assertEqual(v["track_id"], "a1")

        # Mutating reference_replacements for unlocked audio track slot succeeds
        inc_unlocked = copy.deepcopy(cur)
        inc_unlocked["reference_replacements"]["audio2"] = {"file": "new_music.wav"}
        self.assertIsNone(tracks.find_locked_track_violation(cur, inc_unlocked))


_MISSING = object()


def _snapshot_pkg_attrs(pkg, names):
    return {name: getattr(pkg, name, _MISSING) for name in names}


def _restore_pkg_attrs(pkg, saved):
    for name, orig in saved.items():
        if orig is _MISSING:
            if hasattr(pkg, name):
                delattr(pkg, name)
        else:
            setattr(pkg, name, orig)


def _load_project_store_with_temp_db(tmp_dir):
    """Import h3_continuity.project_store backed by a temporary SQLite studio_db."""
    fp = types.ModuleType("folder_paths")
    fp.get_system_user_directory = lambda name: os.path.join(tmp_dir, name)
    fp.get_output_directory = lambda: os.path.join(tmp_dir, "output")
    fp.get_input_directory = lambda: os.path.join(tmp_dir, "input")
    fp.get_temp_directory = lambda: os.path.join(tmp_dir, "temp")

    stub_modules = {"folder_paths": fp}
    submod_names = ["studio_db", "project_store"]
    for name in (
        "h3_continuity.nodes",
        "h3_continuity.store",
        "h3_continuity.takes",
        "h3_continuity.project_archive",
    ):
        if name not in sys.modules:
            mod = types.ModuleType(name)
            if name == "h3_continuity.store":
                mod.validate_name = lambda s: s
            stub_modules[name] = mod
            submod_names.append(name.split(".", 1)[1])

    saved_attrs = _snapshot_pkg_attrs(h3_continuity, submod_names)
    patcher = mock.patch.dict(sys.modules, stub_modules)
    patcher.start()
    try:
        for mod_name in ("h3_continuity.studio_db", "h3_continuity.project_store"):
            sys.modules.pop(mod_name, None)
        studio_db = importlib.import_module("h3_continuity.studio_db")
        project_store = importlib.import_module("h3_continuity.project_store")
    except Exception:
        patcher.stop()
        _restore_pkg_attrs(h3_continuity, saved_attrs)
        raise

    def cleanup():
        try:
            close_fn = getattr(studio_db, "close_all", None) or getattr(studio_db, "close_connections", None)
            if callable(close_fn):
                close_fn()
            for cache_name in ("_SCHEMA_READY", "_MIGRATED_PATHS", "_WAL_PATHS", "_DB_LOCKS"):
                cache = getattr(studio_db, cache_name, None)
                if hasattr(cache, "clear"):
                    cache.clear()
        finally:
            patcher.stop()
            _restore_pkg_attrs(h3_continuity, saved_attrs)
            gc.collect()

    return project_store, studio_db, cleanup


def _import_routes_with_stubs():
    """Import h3_continuity.routes even in offline sandboxes without aiohttp/av/ComfyUI."""
    try:
        from h3_continuity import routes
        return routes, (lambda: None)
    except ImportError:
        pass

    class _FakeResponse:
        def __init__(self, payload, status=200):
            self.status = status
            self.text = json.dumps(payload)
            self.payload = payload

    fake_web = types.ModuleType("aiohttp.web")
    fake_web.Response = _FakeResponse
    fake_web.json_response = lambda payload, status=200, **kw: _FakeResponse(payload, status=status)
    fake_aiohttp = types.ModuleType("aiohttp")
    fake_aiohttp.web = fake_web

    stub_modules = {
        "aiohttp": fake_aiohttp,
        "aiohttp.web": fake_web,
        "av": types.ModuleType("av"),
    }
    submod_names = ["routes"]
    for name in (
        "h3_continuity.audio_tracks",
        "h3_continuity.cast_library",
        "h3_continuity.dataset_export",
        "h3_continuity.delivery_queue",
        "h3_continuity.diagnostics",
        "h3_continuity.field_assist",
        "h3_continuity.imported_videos",
        "h3_continuity.library_service",
        "h3_continuity.llm",
        "h3_continuity.nodes",
        "h3_continuity.project_archive",
        "h3_continuity.project_store",
        "h3_continuity.prompt_fields",
        "h3_continuity.prompt_presets",
        "h3_continuity.prompt_spec",
        "h3_continuity.reference_assets",
        "h3_continuity.refmods",
        "h3_continuity.still_prompt_preparation",
        "h3_continuity.stills",
        "h3_continuity.store",
        "h3_continuity.story_backend",
        "h3_continuity.story_bible",
        "h3_continuity.story_keys",
        "h3_continuity.story_templates",
        "h3_continuity.story_vram",
        "h3_continuity.story_writer",
        "h3_continuity.studio_batches",
        "h3_continuity.studio_db",
        "h3_continuity.takes",
        "h3_continuity.timeline_prepare",
        "h3_continuity.visual_boxes",
        "h3_continuity.weights_manifest",
        "h3_continuity.timeline_api",
        "h3_continuity.timeline_api.contracts",
    ):
        if name not in sys.modules:
            mod = types.ModuleType(name)
            if name == "h3_continuity.studio_db":
                mod.StudioStorageError = type("StudioStorageError", (Exception,), {})
            if name == "h3_continuity.timeline_api.contracts":
                mod.APIError = type("APIError", (Exception,), {})
            stub_modules[name] = mod
            parts = name.split(".")
            if len(parts) == 2 and parts[0] == "h3_continuity":
                submod_names.append(parts[1])

    saved_attrs = _snapshot_pkg_attrs(h3_continuity, submod_names)
    patcher = mock.patch.dict(sys.modules, stub_modules)
    patcher.start()
    try:
        sys.modules.pop("h3_continuity.routes", None)
        routes = importlib.import_module("h3_continuity.routes")
    except Exception:
        patcher.stop()
        _restore_pkg_attrs(h3_continuity, saved_attrs)
        raise

    def cleanup():
        patcher.stop()
        _restore_pkg_attrs(h3_continuity, saved_attrs)

    return routes, cleanup


class ProjectStoreSaveTrackLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="h3c_track_lock_test_")
        self.project_store, self.studio_db, self._cleanup_store = _load_project_store_with_temp_db(self.tmp_dir)

    def tearDown(self):
        try:
            self._cleanup_store()
        finally:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_first_time_save_normalizes_locked_false(self):
        first_tl = _base_timeline()
        first_tl["tracks"][1]["locked"] = False

        res = self.project_store.save_current(
            "proj-first",
            title="First",
            sequence="seq-first",
            timeline=first_tl,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertFalse(res.get("conflict"))
        self.assertEqual(res["revision"], 1)

        loaded = self.project_store.load_current("proj-first")
        self.assertIsNotNone(loaded)
        self.assertNotIn("locked", loaded["timeline"]["tracks"][1])
        self.assertTrue(loaded["timeline"]["tracks"][0]["locked"])

    def test_save_current_enforces_track_locks_atomically_and_allows_audition_and_unlock(self):
        base_tl = _base_timeline()
        first = self.project_store.save_current(
            "proj-atomic",
            title="Demo",
            sequence="seq-atomic",
            timeline=base_tl,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertEqual(first["revision"], 1)

        # 1. Locked video mutation -> conflict track_locked, DB unchanged
        bad_video = copy.deepcopy(base_tl)
        bad_video["boxes"][0]["prompt"] = "illegal edit"
        res_v = self.project_store.save_current(
            "proj-atomic",
            title="Demo",
            sequence="seq-atomic",
            timeline=bad_video,
            expected_revision=1,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertTrue(res_v.get("conflict"))
        self.assertEqual(res_v.get("error_code"), "track_locked")
        self.assertEqual(res_v.get("code"), "track_locked")
        self.assertEqual(res_v.get("track_id"), "v1")
        self.assertEqual(res_v.get("track_name"), "Final Video")
        self.assertEqual(self.project_store.load_current("proj-atomic")["revision"], 1)

        # 2. Locked audio mutation -> conflict track_locked, DB unchanged
        bad_audio = copy.deepcopy(base_tl)
        bad_audio["audio_clips"][0]["duration"] = 5.0
        res_a = self.project_store.save_current(
            "proj-atomic",
            title="Demo",
            sequence="seq-atomic",
            timeline=bad_audio,
            expected_revision=1,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertTrue(res_a.get("conflict"))
        self.assertEqual(res_a.get("error_code"), "track_locked")
        self.assertEqual(res_a.get("track_id"), "a1")
        self.assertEqual(self.project_store.load_current("proj-atomic")["revision"], 1)

        # 3. Audio mute/solo audition-only change -> succeeds
        audition_tl = copy.deepcopy(base_tl)
        audition_tl["audio_clips"][0]["muted"] = True
        res_mute = self.project_store.save_current(
            "proj-atomic",
            title="Demo",
            sequence="seq-atomic",
            timeline=audition_tl,
            expected_revision=1,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertFalse(res_mute.get("conflict"))
        self.assertEqual(res_mute["revision"], 2)

        # 4. Unlocking video track (locked: false) + editing its clip in same save -> succeeds and normalized
        unlock_tl = copy.deepcopy(audition_tl)
        unlock_tl["tracks"][0]["locked"] = False
        unlock_tl["boxes"][0]["prompt"] = "now unlocked"
        res_ok = self.project_store.save_current(
            "proj-atomic",
            title="Demo",
            sequence="seq-atomic",
            timeline=unlock_tl,
            expected_revision=2,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertFalse(res_ok.get("conflict"))
        self.assertEqual(res_ok["revision"], 3)
        loaded = self.project_store.load_current("proj-atomic")
        self.assertNotIn("locked", loaded["timeline"]["tracks"][0])
        self.assertEqual(loaded["timeline"]["boxes"][0]["prompt"], "now unlocked")

    def test_stale_expected_revision_takes_precedence_over_track_locked(self):
        # Rev 1: initial project with locked v1
        rev1_tl = _base_timeline()
        r1 = self.project_store.save_current(
            "proj-rev",
            title="Rev Test",
            sequence="seq-rev",
            timeline=rev1_tl,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertEqual(r1["revision"], 1)

        # Rev 2: another tab updates locked v1 by unlocking+editing+relocking (or updating server state)
        rev2_tl = copy.deepcopy(rev1_tl)
        rev2_tl["tracks"][0]["locked"] = False
        rev2_tl["boxes"][0]["prompt"] = "updated on server"
        r2a = self.project_store.save_current(
            "proj-rev",
            title="Rev Test",
            sequence="seq-rev",
            timeline=rev2_tl,
            expected_revision=1,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertEqual(r2a["revision"], 2)
        rev2_locked = copy.deepcopy(rev2_tl)
        rev2_locked["tracks"][0]["locked"] = True
        r2b = self.project_store.save_current(
            "proj-rev",
            title="Rev Test",
            sequence="seq-rev",
            timeline=rev2_locked,
            expected_revision=2,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertEqual(r2b["revision"], 3)

        # Stale tab (at revision 1) edits ONLY unlocked track v2, still carrying old v1 prompt.
        # Must get revision conflict with `project` for recovery, NOT misclassified as track_locked!
        stale_tl = copy.deepcopy(rev1_tl)
        stale_tl["boxes"][1]["prompt"] = "stale tab unlocked edit"
        res_stale = self.project_store.save_current(
            "proj-rev",
            title="Rev Test",
            sequence="seq-rev",
            timeline=stale_tl,
            expected_revision=1,
            enforce_track_locks=True,
            _notify=False,
        )
        self.assertTrue(res_stale.get("conflict"))
        self.assertNotEqual(res_stale.get("error_code"), "track_locked")
        self.assertEqual(res_stale.get("revision"), 3)
        self.assertIsInstance(res_stale.get("project"), dict)
        self.assertEqual(res_stale["project"]["revision"], 3)


class ProjectSaveRouteTrackLockTests(unittest.TestCase):
    def _make_request(self, pid, payload):
        class FakeRequest:
            def __init__(self, match_info, body):
                self.match_info = match_info
                self._body = body

            async def json(self):
                return self._body

        return FakeRequest({"id": pid}, payload)

    def test_project_save_route_delegates_enforce_track_locks_and_maps_409(self):
        routes, cleanup_routes = _import_routes_with_stubs()
        self.addCleanup(cleanup_routes)
        captured_kwargs = []

        def fake_save_current(pid, **kwargs):
            captured_kwargs.append((pid, copy.deepcopy(kwargs)))
            if kwargs.get("timeline", {}).get("trigger_lock"):
                return {
                    "id": pid,
                    "revision": 3,
                    "conflict": True,
                    "error": "Final Video is locked.",
                    "error_code": "track_locked",
                    "code": "track_locked",
                    "track_id": "v1",
                    "track_name": "Final Video",
                }
            return {"id": pid, "revision": 4, "updated": 100}

        async def run_checks():
            resp_locked = await routes.project_save(
                self._make_request(
                    "proj-1",
                    {"title": "Demo", "sequence": "seq-1", "timeline": {"trigger_lock": True}, "expected_revision": 3},
                )
            )
            self.assertEqual(resp_locked.status, 409)
            body = json.loads(resp_locked.text)
            self.assertEqual(body["error_code"], "track_locked")
            self.assertEqual(captured_kwargs[-1][1]["enforce_track_locks"], True)
            self.assertEqual(captured_kwargs[-1][1]["expected_revision"], 3)

            resp_ok = await routes.project_save(
                self._make_request(
                    "proj-1",
                    {"title": "Demo", "sequence": "seq-1", "timeline": {"version": 1}, "expected_revision": 3},
                )
            )
            self.assertEqual(resp_ok.status, 200)
            self.assertEqual(captured_kwargs[-1][1]["enforce_track_locks"], True)

        with mock.patch.object(routes.project_store, "save_current", side_effect=fake_save_current, create=True):
            asyncio.run(run_checks())

    def test_checkpoint_cherry_pick_passes_enforce_track_locks(self):
        routes, cleanup_routes = _import_routes_with_stubs()
        self.addCleanup(cleanup_routes)
        captured_kwargs = []

        def fake_load_current(pid):
            return {"id": pid, "title": "Demo", "sequence": "seq-1", "timeline": _base_timeline()}

        def fake_get_checkpoint(pid, cid):
            return {"id": cid, "timeline": _base_timeline()}

        def fake_save_current(pid, **kwargs):
            captured_kwargs.append((pid, copy.deepcopy(kwargs)))
            return {
                "id": pid,
                "revision": 2,
                "conflict": True,
                "error": "Track 'Final Video' (v1) is locked.",
                "error_code": "track_locked",
                "code": "track_locked",
            }

        fake_cp_diff = types.ModuleType("h3_continuity.checkpoint_diff")
        fake_cp_diff.DEFAULT_CONTEXT_FRAMES = 22
        fake_cp_diff.apply_selective_restore = lambda cur, snap, sel, context_frames=22: cur

        class FakeReq:
            match_info = {"id": "proj-1", "cid": "cp-1"}
            async def json(self):
                return {"selection": {"boxes": ["b1"]}, "save": True, "expected_revision": 2}

        async def run_check():
            resp = await routes.project_checkpoint_cherry_pick(FakeReq())
            self.assertEqual(resp.status, 409)
            body = json.loads(resp.text)
            self.assertEqual(body["error_code"], "track_locked")
            self.assertEqual(captured_kwargs[-1][1]["enforce_track_locks"], True)

        with (
            mock.patch.dict(sys.modules, {"h3_continuity.checkpoint_diff": fake_cp_diff}),
            mock.patch.object(h3_continuity, "checkpoint_diff", fake_cp_diff, create=True),
            mock.patch.object(routes.project_store, "load_current", side_effect=fake_load_current, create=True),
            mock.patch.object(routes.project_store, "get_checkpoint", side_effect=fake_get_checkpoint, create=True),
            mock.patch.object(routes.project_store, "save_current", side_effect=fake_save_current, create=True),
        ):
            asyncio.run(run_check())

    def test_overlap_switches_unlocked_reconcile_and_track_rename_reorder_guards(self):
        from h3_continuity import tracks

        cur = _base_timeline()
        cur["boxes"][1]["start"] = 12
        cur["overlap_switches"] = [{"id": "sw1", "from": "b1", "to": "b2", "at": 24, "fade": 0, "sound": "screen"}]

        # Direct edit of overlap_switch while unlocked partner b2 is unchanged -> violation
        direct_sw = copy.deepcopy(cur)
        direct_sw["overlap_switches"][0]["at"] = 30
        v_direct = tracks.find_locked_track_violation(cur, direct_sw)
        self.assertIsNotNone(v_direct)
        self.assertEqual(v_direct["path"], "/timeline/overlap_switches")

        # Adding a brand-new overlap_switch referencing locked clip -> violation
        added_sw = copy.deepcopy(cur)
        added_sw["overlap_switches"].append({"id": "sw2", "from": "b2", "to": "b1", "at": 36, "fade": 0, "sound": "screen"})
        v_added = tracks.find_locked_track_violation(cur, added_sw)
        self.assertIsNotNone(v_added)
        self.assertEqual(v_added["path"], "/timeline/overlap_switches")

        # Moving unlocked clip b2 and reconciling sw1.at (or dropping sw1) -> allowed
        moved_b2 = copy.deepcopy(cur)
        moved_b2["boxes"][1]["start"] = 30
        moved_b2["overlap_switches"][0]["at"] = 36
        self.assertIsNone(tracks.find_locked_track_violation(cur, moved_b2))

        deleted_b2 = copy.deepcopy(cur)
        deleted_b2["boxes"] = [b for b in deleted_b2["boxes"] if b["id"] != "b2"]
        deleted_b2["overlap_switches"] = []
        self.assertIsNone(tracks.find_locked_track_violation(cur, deleted_b2))

        # Splitting unlocked clip b2 and retargeting sw1.to to b2_r -> allowed
        split_b2 = copy.deepcopy(cur)
        split_b2["boxes"][1]["frames"] = 20
        split_b2["boxes"].append({"id": "b2_r", "track": "v2", "start": 32, "frames": 28, "cut": True, "prompt": "r"})
        split_b2["overlap_switches"][0]["to"] = "b2_r"
        split_b2["overlap_switches"][0]["at"] = 36
        self.assertIsNone(tracks.find_locked_track_violation(cur, split_b2))

        # Renaming locked track v1 while locked stays true -> violation
        renamed = copy.deepcopy(cur)
        renamed["tracks"][0]["name"] = "Renamed Video"
        v_rename = tracks.find_locked_track_violation(cur, renamed)
        self.assertIsNotNone(v_rename)
        self.assertEqual(v_rename["path"], "/timeline/tracks")

        # Reordering locked track v1 past v2 -> violation
        reordered = copy.deepcopy(cur)
        reordered["tracks"][0], reordered["tracks"][1] = reordered["tracks"][1], reordered["tracks"][0]
        v_reorder = tracks.find_locked_track_violation(cur, reordered)
        self.assertIsNotNone(v_reorder)
        self.assertEqual(v_reorder["path"], "/timeline/tracks")

        # Adding a new unlocked video track v3 -> allowed
        added_track = copy.deepcopy(cur)
        added_track["tracks"].append({"id": "v3", "type": "video", "name": "B-Roll"})
        self.assertIsNone(tracks.find_locked_track_violation(cur, added_track))

        # Deleting unlocked video track v2 (with its box b2 and switch sw1) -> allowed
        deleted_track = copy.deepcopy(cur)
        deleted_track["tracks"] = [t for t in deleted_track["tracks"] if t["id"] != "v2"]
        deleted_track["boxes"] = [b for b in deleted_track["boxes"] if b["track"] != "v2"]
        deleted_track["overlap_switches"] = []
        self.assertIsNone(tracks.find_locked_track_violation(cur, deleted_track))

    def test_stub_helpers_do_not_poison_h3_continuity_package_attributes(self):
        before = {
            name: getattr(h3_continuity, name, _MISSING)
            for name in ("studio_db", "project_store", "routes", "nodes", "store")
        }
        tmp_dir = tempfile.mkdtemp(prefix="h3c_iso_test_")
        try:
            _ps, _db, cleanup_store = _load_project_store_with_temp_db(tmp_dir)
            cleanup_store()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        _routes, cleanup_routes = _import_routes_with_stubs()
        cleanup_routes()

        for name, orig in before.items():
            current = getattr(h3_continuity, name, _MISSING)
            self.assertIs(current, orig, f"h3_continuity.{name} was not restored cleanly")


if __name__ == "__main__":
    unittest.main()
