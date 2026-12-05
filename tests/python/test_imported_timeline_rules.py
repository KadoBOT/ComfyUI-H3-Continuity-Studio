import json
import unittest

from h3_continuity import timeline as rules
from h3_continuity.timeline_api import planning
from h3_continuity.timeline_api.contracts import APIError


class ImportedTimelineRulesTests(unittest.TestCase):
    def test_imported_box_lifts_max_frames_cap_and_drops_zero(self):
        self.assertEqual(rules.IMPORTED_VIDEOS_FEATURE, "imported-videos-1")
        self.assertIn(rules.IMPORTED_VIDEOS_FEATURE, rules.REQUIRES)
        self.assertEqual(rules.IMPORTED_MAX_FRAMES, 144000)

        raw = json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 600,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "clip.mov",
                    "prompt": "",
                },
                {"id": "cont2", "frames": 96, "cut": False, "prompt": "Continue cleanly."},
            ],
        })
        parsed = rules.parse(raw)
        self.assertTrue(rules.is_imported(parsed, 0))
        self.assertFalse(rules.is_imported(parsed, 1))
        self.assertFalse(rules.is_imported(parsed, 99))
        self.assertEqual(parsed.import_name[0], "clip.mov")
        self.assertEqual(parsed.import_name[1], "")
        self.assertFalse(hasattr(parsed.boxes[0], "imported"))
        self.assertFalse(hasattr(parsed.boxes[0], "import_name"))
        self.assertEqual(rules.played_frames(parsed, 0), 600)
        self.assertEqual(rules.dropped_frames(parsed, 0), 0)
        self.assertEqual(rules.box_length(parsed, 0, 39), (600, 0))
        # Continuing clip after imported 600f clip must not trigger _drop_conflict
        self.assertEqual(rules.box_length(parsed, 1, 39), (102, 39))

    def test_imported_box_rejects_excessive_length_and_invalid_fields(self):
        # Exact ceiling is allowed
        at_limit = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": rules.IMPORTED_MAX_FRAMES, "exact": True, "cut": True, "imported": True}],
        }))
        self.assertEqual(rules.box_length(at_limit, 0, 39), (rules.IMPORTED_MAX_FRAMES, 0))

        # Past ceiling raises ValueError
        over_limit = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": rules.IMPORTED_MAX_FRAMES + 1, "exact": True, "cut": True, "imported": True}],
        }))
        with self.assertRaises(ValueError):
            rules.box_length(over_limit, 0, 39)

        # Native boxes still enforce max_frames
        native_long = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "nat1", "frames": 600, "exact": True, "cut": True}],
        }))
        with self.assertRaises(ValueError):
            rules.box_length(native_long, 0, 39)

        # Invalid imported / import_name types or <1 frame
        for bad_box in (
            {"id": "imp1", "frames": 120, "cut": True, "imported": "yes"},
            {"id": "imp1", "frames": 120, "cut": True, "imported": True, "import_name": 42},
            {"id": "imp1", "frames": 0, "cut": True, "imported": True},
        ):
            with self.assertRaises(ValueError):
                rules.parse(json.dumps({"version": 1, "boxes": [bad_box]}))

    def test_status_payload_reports_missing_imported_boxes(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        payload = rules.status_payload(
            "seq", parsed, [], None, lambda e: None, None, 0.0, done_indices=set(), missing_indices={0}
        )
        self.assertEqual(payload["boxes"][0]["status"], "missing")
        self.assertEqual(payload["missing"], 1)
        self.assertIn("missing", payload["message"].lower())

        mixed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [
                {"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True},
                {"id": "gen2", "frames": 56, "cut": True, "prompt": "Next."},
            ],
        }))
        mixed_payload = rules.status_payload(
            "seq", mixed, [], 1, lambda e: None, None, 0.0, done_indices=set(), missing_indices={0}
        )
        self.assertEqual([b["status"] for b in mixed_payload["boxes"]], ["missing", "next"])
        self.assertEqual(mixed_payload["next"], 2)
        self.assertEqual(mixed_payload["missing"], 1)

    def test_timeline_api_rejects_imported_videos_feature(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        with self.assertRaises(APIError) as ctx:
            planning.validate_managed_timeline(parsed)
        self.assertEqual(ctx.exception.code, "unsupported_timeline")
        self.assertEqual(ctx.exception.status, 422)
        self.assertIn("imported videos", str(ctx.exception))

        native = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Native."}],
        }))
        planning.validate_managed_timeline(native)


if __name__ == "__main__":
    unittest.main()
