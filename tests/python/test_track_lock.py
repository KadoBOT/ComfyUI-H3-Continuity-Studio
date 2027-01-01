import copy
import unittest

from h3_continuity import tracks
from h3_continuity.timeline_api.contracts import APIError, schemas
from h3_continuity.timeline_api.service import TimelineAPI


def _sample_timeline():
    return {
        "version": 1,
        "requires": ["timeline-tracks-1"],
        "tracks": [
            {"id": "v1", "type": "video", "name": "Video 1", "locked": True},
            {"id": "v2", "type": "video", "name": "Video 2"},
            {"id": "a1", "type": "audio", "name": "Audio 1", "locked": True},
            {"id": "t1", "type": "text", "name": "Text 1", "locked": True},
        ],
        "boxes": [
            {"id": "b1", "track": "v1", "start": 0, "frames": 48, "cut": True, "prompt": "shot 1", "seed": 1},
            {"id": "b2", "track": "v2", "start": 0, "frames": 48, "cut": True, "prompt": "shot 2", "seed": 2},
        ],
        "audio_clips": [
            {"track": "a1", "slot": "audio4", "file": "voice.wav", "start": 0, "source_start": 0, "duration": 4, "locked": True},
        ],
        "text_lanes": [
            {"track": "t1", "attachment": {"cues": [{"start": 0, "end": 1, "text": "hi"}]}},
        ],
    }


class TrackLockBackendTests(unittest.TestCase):
    def test_tracks_validate_data_accepts_optional_bool_and_rejects_non_bool(self):
        tl = _sample_timeline()
        tracks.validate_data(tl)
        self.assertTrue(tracks.is_track_locked(tl, "v1"))
        self.assertFalse(tracks.is_track_locked(tl, "v2"))
        self.assertEqual(tracks.locked_track_ids(tl), {"v1", "a1", "t1"})

        for bad in ("true", 1, 0, None, []):
            bad_tl = copy.deepcopy(tl)
            bad_tl["tracks"][0]["locked"] = bad
            with self.assertRaises(ValueError):
                tracks.validate_data(bad_tl)

    def test_contracts_track_schema_allows_optional_locked_bool(self):
        line_schema = schemas()["timeline"]
        track_item_props = line_schema["properties"]["tracks"]["items"]["properties"]
        self.assertIn("locked", track_item_props)
        self.assertEqual(track_item_props["locked"], {"type": "boolean"})
        self.assertNotIn("locked", line_schema["properties"]["tracks"]["items"]["required"])

    def test_service_blocks_locked_track_mutations_and_allows_unlock_or_auditioning(self):
        svc = TimelineAPI.__new__(TimelineAPI)
        current = _sample_timeline()

        # 1. Mutating a clip on locked video track v1 raises 409 track_locked
        mutated_v1 = copy.deepcopy(current)
        mutated_v1["boxes"][0]["start"] = 12
        with self.assertRaises(APIError) as ctx:
            svc._check_locked_track_mutations(current, mutated_v1)
        self.assertEqual(ctx.exception.code, "track_locked")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.details["track_id"], "v1")

        # 2. Deleting a locked track raises 409 track_locked
        deleted_v1 = copy.deepcopy(current)
        deleted_v1["tracks"] = [t for t in deleted_v1["tracks"] if t["id"] != "v1"]
        with self.assertRaises(APIError) as ctx:
            svc._check_locked_track_mutations(current, deleted_v1)
        self.assertEqual(ctx.exception.code, "track_locked")
        self.assertEqual(ctx.exception.status, 409)

        # 3. Mutating an unlocked track v2 succeeds while v1 remains locked
        mutated_v2 = copy.deepcopy(current)
        mutated_v2["boxes"][1]["start"] = 24
        svc._check_locked_track_mutations(current, mutated_v2)

        # 4. Audio auditioning (muted/solo) is allowed on locked audio track a1, while timing edit is blocked
        audition_a1 = copy.deepcopy(current)
        audition_a1["audio_clips"][0]["muted"] = True
        audition_a1["audio_clips"][0]["solo"] = False
        svc._check_locked_track_mutations(current, audition_a1)

        mutated_a1 = copy.deepcopy(current)
        mutated_a1["audio_clips"][0]["start"] = 2.0
        with self.assertRaises(APIError) as ctx:
            svc._check_locked_track_mutations(current, mutated_a1)
        self.assertEqual(ctx.exception.code, "track_locked")
        self.assertEqual(ctx.exception.status, 409)

        # 5. Mutating text lane on locked text track t1 raises 409 track_locked
        mutated_t1 = copy.deepcopy(current)
        mutated_t1["text_lanes"][0]["attachment"]["cues"][0]["text"] = "changed"
        with self.assertRaises(APIError) as ctx:
            svc._check_locked_track_mutations(current, mutated_t1)
        self.assertEqual(ctx.exception.code, "track_locked")
        self.assertEqual(ctx.exception.status, 409)

        # 6. Unlocking track with explicit locked=False in the same update allows mutating its clips
        unlocked_v1 = copy.deepcopy(current)
        unlocked_v1["tracks"][0]["locked"] = False
        unlocked_v1["boxes"][0]["start"] = 12
        svc._check_locked_track_mutations(current, unlocked_v1)

        # 7. _normalize_track_locks omits locked when False
        svc._normalize_track_locks(unlocked_v1)
        self.assertNotIn("locked", unlocked_v1["tracks"][0])
        self.assertTrue(unlocked_v1["tracks"][2]["locked"])

        # 8. Unlocking track by omitting `locked` (canonical full-document save representation
        #    used by Studio UI and MCP set_track_lock(locked=False)) also allows mutating its clips
        omitted_v1 = copy.deepcopy(current)
        omitted_v1["tracks"][0].pop("locked", None)
        omitted_v1["boxes"][0]["start"] = 24
        svc._check_locked_track_mutations(current, omitted_v1)

        # 9. Legacy timelines with no `locked` fields pass untouched
        legacy = copy.deepcopy(current)
        for track in legacy["tracks"]:
            track.pop("locked", None)
        legacy_mutated = copy.deepcopy(legacy)
        legacy_mutated["boxes"][0]["start"] = 36
        svc._check_locked_track_mutations(legacy, legacy_mutated)


if __name__ == "__main__":
    unittest.main()
