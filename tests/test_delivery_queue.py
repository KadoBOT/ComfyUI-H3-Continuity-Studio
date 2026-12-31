"""Unit tests for persistent server-side delivery render queue (h3_continuity/delivery_queue.py)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading
import time
import types
import unittest


def _install_folder_paths_stub(tmp_dir: str) -> None:
    if "folder_paths" not in sys.modules:
        mod = types.ModuleType("folder_paths")
        mod.get_system_user_directory = lambda name="": os.path.join(tmp_dir, name)  # type: ignore[attr-defined]
        mod.get_output_directory = lambda: os.path.join(tmp_dir, "output")  # type: ignore[attr-defined]
        sys.modules["folder_paths"] = mod


class DeliveryQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        _install_folder_paths_stub(self._tmpdir.name)
        self.db_path = os.path.join(self._tmpdir.name, "studio.sqlite3")
        from h3_continuity import delivery_queue, studio_db

        self.dq = delivery_queue
        self.studio_db = studio_db
        real_path = self.studio_db._canonical_path(self.db_path)
        self.studio_db._ensure_schema(self.db_path, real_path)
        self.studio_db._MIGRATED_PATHS.add(real_path)

    def _base_payload(self, **overrides):
        base = {
            "name": "seq_alpha",
            "timeline": '{"boxes":[{"id":"b1","frames":24}]}',
            "settings": {"width": 832, "height": 480},
            "quality": "master",
        }
        base.update(overrides)
        return base

    def test_enqueue_validates_delivery_spec_and_rejects_invalid_without_persisting(self) -> None:
        # Invalid profile
        with self.assertRaises(self.dq.DeliveryQueueError) as ctx_prof:
            self.dq.enqueue_jobs(
                self._base_payload(profile="invalid_codec_999"),
                check_available=False,
                db_path=self.db_path,
            )
        self.assertEqual(ctx_prof.exception.status, 400)

        # Invalid loudness preset
        with self.assertRaises(self.dq.DeliveryQueueError) as ctx_loud:
            self.dq.enqueue_jobs(
                self._base_payload(loudness_preset="not_a_lufs_preset"),
                check_available=False,
                db_path=self.db_path,
            )
        self.assertEqual(ctx_loud.exception.status, 400)

        # Invalid frame range (out_frame <= in_frame)
        with self.assertRaises(self.dq.DeliveryQueueError) as ctx_range:
            self.dq.enqueue_jobs(
                self._base_payload(in_frame=48, out_frame=24),
                check_available=False,
                db_path=self.db_path,
            )
        self.assertEqual(ctx_range.exception.status, 400)

        # Batch with one valid and one invalid job must persist neither
        with self.assertRaises(self.dq.DeliveryQueueError) as ctx_batch:
            self.dq.enqueue_jobs(
                {
                    **self._base_payload(),
                    "jobs": [
                        {"profile": "h264_mp4"},
                        {"profile": "prores_422_hq_mov", "in_frame": 10},  # missing out_frame
                    ],
                },
                check_available=False,
                db_path=self.db_path,
            )
        self.assertEqual(ctx_batch.exception.status, 400)

        # Confirm zero broken jobs persisted in SQLite
        self.assertEqual(self.dq.list_jobs(db_path=self.db_path), [])

    def test_enqueue_multi_format_and_sequential_single_flight_execution(self) -> None:
        active_lock = threading.Lock()
        active_now = 0
        max_concurrent = 0
        execution_order: list[str] = []

        def fake_build(body, *, cancelled=None):
            nonlocal active_now, max_concurrent
            prof = body.get("profile") or "h264_mp4"
            with active_lock:
                active_now += 1
                max_concurrent = max(max_concurrent, active_now)
                execution_order.append(prof)
            try:
                time.sleep(0.03)
                if prof == "h264_mp4" and body.get("loudness_preset", "off") == "off" and body.get("in_frame") is None:
                    return {
                        "ok": True,
                        "full_video": {
                            "filename": "seq_alpha_full.mp4",
                            "subfolder": "h3_sequences/seq_alpha",
                            "type": "output",
                        },
                    }
                return {
                    "ok": True,
                    "delivery_video": {
                        "building": False,
                        "file": {
                            "filename": f"seq_alpha_{prof}.mov",
                            "subfolder": "h3_sequences/seq_alpha",
                            "type": "output",
                        },
                        "stems": [],
                        "subtitles": [],
                        "loudness": {"applied": True, "output_lufs": -14.0},
                    },
                }
            finally:
                with active_lock:
                    active_now -= 1

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            created = await runner.enqueue_jobs(
                {
                    **self._base_payload(),
                    "jobs": [
                        {"profile": "prores_422_hq_mov", "loudness_preset": "streaming_14"},
                        {"profile": "h264_mp4"},
                    ],
                }
            )
            self.assertEqual(len(created), 2)
            self.assertEqual([j["state"] for j in created], ["queued", "queued"])

            started, _ = await runner.start_queue()
            self.assertTrue(started)
            await runner.wait_idle(timeout=5.0)
            self.assertFalse(runner.is_running())

            # Simulate browser reload / new runner reading persisted SQLite rows
            final_jobs = self.dq.list_jobs(sequence="seq_alpha", db_path=self.db_path)
            self.assertEqual(len(final_jobs), 2)
            self.assertTrue(all(j["state"] == "succeeded" for j in final_jobs))
            filenames = {j["output"]["file"]["filename"] for j in final_jobs}
            self.assertEqual(filenames, {"seq_alpha_prores_422_hq_mov.mov", "seq_alpha_full.mp4"})

        asyncio.run(_run())
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(execution_order, ["prores_422_hq_mov", "h264_mp4"])

    def test_cancel_queued_job_and_retry_failed_or_cancelled_job(self) -> None:
        fail_once = {"should_fail": True}

        def fake_build(body, *, cancelled=None):
            if fail_once["should_fail"]:
                fail_once["should_fail"] = False
                return {"ok": False, "error": "Simulated encoder failure"}
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {
                        "filename": "seq_alpha_retry.mov",
                        "subfolder": "h3_sequences/seq_alpha",
                        "type": "output",
                    },
                },
            }

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            jobs = await runner.enqueue_jobs(
                {
                    **self._base_payload(),
                    "jobs": [
                        {"profile": "prores_422_hq_mov"},
                        {"profile": "h264_mp4", "in_frame": 0, "out_frame": 24},
                    ],
                }
            )
            j1, j2 = jobs[0]["id"], jobs[1]["id"]

            # Cancel second queued job before start; it must never start
            cancelled = await runner.cancel_job(j2)
            self.assertEqual(cancelled["state"], "cancelled")

            await runner.start_queue()
            await runner.wait_idle(timeout=5.0)

            j1_after = self.dq.get_job(j1, db_path=self.db_path)
            j2_after = self.dq.get_job(j2, db_path=self.db_path)
            self.assertEqual(j1_after["state"], "failed")
            self.assertIn("Simulated encoder failure", j1_after["error"])
            self.assertEqual(j2_after["state"], "cancelled")

            # Retry failed job and cancelled job
            retried_j1 = await runner.retry_job(j1, auto_start=False)
            retried_j2 = await runner.retry_job(j2, auto_start=True)
            self.assertEqual(retried_j1["state"], "queued")
            self.assertEqual(retried_j2["state"], "queued")

            await runner.wait_idle(timeout=5.0)
            j1_final = self.dq.get_job(j1, db_path=self.db_path)
            j2_final = self.dq.get_job(j2, db_path=self.db_path)
            self.assertEqual(j1_final["state"], "succeeded")
            self.assertEqual(j2_final["state"], "succeeded")
            self.assertEqual(j1_final["output"]["file"]["filename"], "seq_alpha_retry.mov")

        asyncio.run(_run())

    def test_startup_recovery_marks_interrupted_running_jobs_failed(self) -> None:
        jobs = self.dq.enqueue_jobs(
            self._base_payload(profile="prores_422_hq_mov"),
            check_available=False,
            db_path=self.db_path,
        )
        job_id = jobs[0]["id"]
        claimed = self.dq.claim_next_queued_job(db_path=self.db_path)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["state"], "running")

        # Simulate server restart recovery
        recovered = self.dq.recover_interrupted_jobs(db_path=self.db_path)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["id"], job_id)
        self.assertEqual(recovered[0]["state"], "failed")
        self.assertIn("restart", recovered[0]["error"].lower())

        # Recovered job is retryable
        retried = self.dq.retry_job_record(job_id, db_path=self.db_path)
        self.assertEqual(retried["state"], "queued")
        self.assertEqual(retried["error"], "")

    def test_cancel_active_running_job_signals_cancel_event(self) -> None:
        started_ev = threading.Event()

        def slow_build(body, *, cancelled=None):
            started_ev.set()
            for _ in range(50):
                if cancelled is not None and cancelled.is_set():
                    return {"ok": False, "error": "cancelled"}
                time.sleep(0.01)
            return {"ok": True, "full_video": {"filename": "late.mp4"}}

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=slow_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            jobs = await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov"))
            job_id = jobs[0]["id"]
            await runner.start_queue()
            while not started_ev.is_set():
                await asyncio.sleep(0.01)
            self.assertTrue(runner.is_running())
            res = await runner.cancel_job(job_id)
            self.assertTrue(res["cancel_requested"])
            await runner.wait_idle(timeout=5.0)
            final = self.dq.get_job(job_id, db_path=self.db_path)
            self.assertEqual(final["state"], "cancelled")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
