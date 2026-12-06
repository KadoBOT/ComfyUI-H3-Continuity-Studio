import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from h3_continuity import story_vram, timeline as rules
from h3_continuity.timeline_api import assets as api_assets, contracts, native_queue, records, service
from .helpers import box, document, parse


class Phase1HygieneTest(unittest.TestCase):
    def test_workspace_mode_validation_and_contracts(self):
        default_tl = parse([box("a", 73)])
        self.assertEqual(default_tl.workspace_mode, "standard")

        mv_tl = parse([box("a", 73)], workspace_mode="music_video")
        self.assertEqual(mv_tl.workspace_mode, "music_video")
        contracts.validate("timeline", document([box("a", 73)], workspace_mode="music_video"))

        with self.assertRaisesRegex(ValueError, "workspace_mode"):
            parse([box("a", 73)], workspace_mode="podcast")

    def test_story_vram_prompt_hook_is_noop_for_non_story_or_disabled(self):
        payload = {"prompt": {"1": {"class_type": "KSampler", "inputs": {}}}}
        # When no local Story LLM is resident/active, payload is returned untouched without minting prompt_id.
        with mock.patch.object(story_vram, "get_resident", return_value=None), \
             mock.patch.object(story_vram, "has_active_local_ai", return_value=False):
            out = story_vram.on_prompt_handler(payload)
        self.assertIs(out, payload)
        self.assertNotIn("prompt_id", out)

        # Explicit opt-out env disables interception even if a resident exists.
        with mock.patch.dict(os.environ, {"H3C_DISABLE_LOCAL_VRAM_HOOK": "1"}), \
             mock.patch.object(story_vram, "get_resident", return_value=object()):
            out2 = story_vram.on_prompt_handler(payload)
        self.assertIs(out2, payload)

    def test_native_queue_admission_skips_non_h3_prompts_and_honors_opt_out(self):
        non_h3 = {"prompt": {"1": {"class_type": "KSampler", "inputs": {}}}}
        provider_spy = mock.Mock(side_effect=AssertionError("must not query records for non-H3 prompts"))
        with mock.patch.object(service, "_records_provider", provider_spy):
            self.assertIs(native_queue.admission(non_h3), non_h3)
        self.assertEqual(provider_spy.call_count, 0)

        h3_body = {"prompt": {"1": {"class_type": "H3C_Timeline", "inputs": {"name": "seq"}}}}
        with mock.patch.dict(os.environ, {"H3C_TIMELINE_API_ENABLED": "0"}), \
             mock.patch.object(service, "_records_provider", provider_spy):
            self.assertIs(native_queue.admission(h3_body), h3_body)
        self.assertEqual(provider_spy.call_count, 0)

    def test_whisper_assets_install_into_namespaced_user_h3c_whisper_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            roots = {k: root / k for k in ("input", "output", "user")}
            for folder in roots.values():
                folder.mkdir(parents=True, exist_ok=True)
            rec = records.Records(root / "api")
            store = api_assets.Assets(rec, roots)
            whisper_bytes = json.dumps({"segments": [{"start": 0.0, "end": 1.0, "text": "Sing"}]}).encode("utf-8")
            result = store.ingest(io.BytesIO(whisper_bytes), "whisper")
            info = result["files"]["whisper"]
            self.assertEqual(info["type"], "user")
            self.assertEqual(info["subfolder"], "h3c_whisper")
            self.assertTrue((roots["user"] / "h3c_whisper" / info["filename"]).is_file())


if __name__ == "__main__":
    unittest.main()
