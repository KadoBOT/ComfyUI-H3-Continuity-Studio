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

    def test_cross_sequence_retry_auto_start_runs_sequentially_after_active_sequence(self) -> None:
        a_started = threading.Event()
        release_a = threading.Event()
        state_lock = threading.Lock()
        active_now = 0
        max_concurrent = 0
        events: list[tuple[str, str]] = []
        encode_counts: dict[str, int] = {}

        def fake_build(body, *, cancelled=None):
            nonlocal active_now, max_concurrent
            seq = str(body.get("name") or "")
            with state_lock:
                active_now += 1
                max_concurrent = max(max_concurrent, active_now)
                encode_counts[seq] = encode_counts.get(seq, 0) + 1
                events.append(("start", seq))
            try:
                if seq == "seq_a":
                    a_started.set()
                    release_a.wait(timeout=5.0)
                else:
                    time.sleep(0.02)
                return {
                    "ok": True,
                    "delivery_video": {
                        "building": False,
                        "file": {
                            "filename": f"{seq}_out.mov",
                            "subfolder": f"h3_sequences/{seq}",
                            "type": "output",
                        },
                    },
                }
            finally:
                with state_lock:
                    events.append(("end", seq))
                    active_now -= 1

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            # Enqueue job A in seq_a, job B in seq_b (mark B cancelled so we can retry it),
            # and an unstarted job C in seq_c that should remain queued.
            job_a = (await runner.enqueue_jobs(self._base_payload(name="seq_a", profile="prores_422_mov")))[0]
            job_b = (await runner.enqueue_jobs(self._base_payload(name="seq_b", profile="prores_422_hq_mov")))[0]
            job_c = (await runner.enqueue_jobs(self._base_payload(name="seq_c", profile="prores_422_mov")))[0]
            await runner.cancel_job(job_b["id"])

            # Start worker scoped to seq_a only.
            started, _ = await runner.start_queue(sequence="seq_a")
            self.assertTrue(started)
            while not a_started.is_set():
                await asyncio.sleep(0.01)
            self.assertTrue(runner.is_running())

            # While A is actively encoding, retry B with auto_start=True (UI Retry action).
            retried_b = await runner.retry_job(job_b["id"], auto_start=True)
            self.assertEqual(retried_b["state"], "queued")

            # B must not start while A is still encoding.
            await asyncio.sleep(0.03)
            with state_lock:
                self.assertEqual(encode_counts.get("seq_b", 0), 0)

            # Let A finish; B must encode once automatically without another Start call.
            release_a.set()
            await runner.wait_idle(timeout=5.0)
            self.assertFalse(runner.is_running())

            final_a = self.dq.get_job(job_a["id"], db_path=self.db_path)
            final_b = self.dq.get_job(job_b["id"], db_path=self.db_path)
            final_c = self.dq.get_job(job_c["id"], db_path=self.db_path)
            self.assertEqual(final_a["state"], "succeeded")
            self.assertEqual(final_b["state"], "succeeded")
            self.assertEqual(final_b["output"]["file"]["filename"], "seq_b_out.mov")
            self.assertEqual(final_c["state"], "queued")

        asyncio.run(_run())
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(encode_counts, {"seq_a": 1, "seq_b": 1})
        self.assertEqual(events, [("start", "seq_a"), ("end", "seq_a"), ("start", "seq_b"), ("end", "seq_b")])

    def test_cross_sequence_auto_start_enqueue_runs_sequentially_after_active_sequence(self) -> None:
        a_started = threading.Event()
        release_a = threading.Event()
        state_lock = threading.Lock()
        active_now = 0
        max_concurrent = 0
        events: list[tuple[str, str]] = []
        encode_counts: dict[str, int] = {}

        def fake_build(body, *, cancelled=None):
            nonlocal active_now, max_concurrent
            seq = str(body.get("name") or "")
            with state_lock:
                active_now += 1
                max_concurrent = max(max_concurrent, active_now)
                encode_counts[seq] = encode_counts.get(seq, 0) + 1
                events.append(("start", seq))
            try:
                if seq == "seq_a":
                    a_started.set()
                    release_a.wait(timeout=5.0)
                else:
                    time.sleep(0.02)
                return {
                    "ok": True,
                    "delivery_video": {
                        "building": False,
                        "file": {
                            "filename": f"{seq}_auto.mov",
                            "subfolder": f"h3_sequences/{seq}",
                            "type": "output",
                        },
                    },
                }
            finally:
                with state_lock:
                    events.append(("end", seq))
                    active_now -= 1

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            job_a = (await runner.enqueue_jobs(self._base_payload(name="seq_a", profile="prores_422_mov")))[0]

            # Start worker scoped to seq_a only.
            started, _ = await runner.start_queue(sequence="seq_a")
            self.assertTrue(started)
            while not a_started.is_set():
                await asyncio.sleep(0.01)

            # While A is encoding, enqueue B in seq_b with auto_start=True.
            job_b = (
                await runner.enqueue_jobs(
                    self._base_payload(name="seq_b", profile="prores_422_hq_mov", auto_start=True)
                )
            )[0]
            self.assertEqual(job_b["state"], "queued")

            # B must wait until A finishes.
            await asyncio.sleep(0.03)
            with state_lock:
                self.assertEqual(encode_counts.get("seq_b", 0), 0)

            release_a.set()
            await runner.wait_idle(timeout=5.0)
            self.assertFalse(runner.is_running())

            final_a = self.dq.get_job(job_a["id"], db_path=self.db_path)
            final_b = self.dq.get_job(job_b["id"], db_path=self.db_path)
            self.assertEqual(final_a["state"], "succeeded")
            self.assertEqual(final_b["state"], "succeeded")
            self.assertEqual(final_b["output"]["file"]["filename"], "seq_b_auto.mov")

        asyncio.run(_run())
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(encode_counts, {"seq_a": 1, "seq_b": 1})
        self.assertEqual(events, [("start", "seq_a"), ("end", "seq_a"), ("start", "seq_b"), ("end", "seq_b")])

    def test_cancel_running_background_encode_unblocks_next_job_and_removes_tmp(self) -> None:
        folder = os.path.join(self._tmpdir.name, "output", "h3_sequences", "seq_alpha")
        os.makedirs(folder, exist_ok=True)
        tmp_path = os.path.join(folder, "seq_alpha_prores.tmp.mov")
        bg_started = threading.Event()
        bg_exited = threading.Event()
        state_lock = threading.Lock()
        active_threads: dict[str, threading.Thread] = {}
        second_started = threading.Event()

        class RequestCancelled(Exception):
            pass

        def is_building(f: str) -> bool:
            with state_lock:
                t = active_threads.get(f)
                return bool(t is not None and t.is_alive())

        def wait_folder(f: str, timeout: float = 0.1) -> None:
            with state_lock:
                t = active_threads.get(f)
            if t is not None and t.is_alive():
                t.join(timeout)

        def fake_build(body, *, cancelled=None):
            prof = body.get("profile") or "h264_mp4"
            if prof == "prores_422_mov":
                def _encode():
                    try:
                        with open(tmp_path, "wb") as fp:
                            fp.write(b"partial-frame-data")
                        bg_started.set()
                        for _ in range(500):
                            if cancelled is not None and cancelled.is_set():
                                raise RequestCancelled()
                            time.sleep(0.01)
                    except RequestCancelled:
                        pass
                    finally:
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                        bg_exited.set()

                t = threading.Thread(target=_encode, daemon=True)
                with state_lock:
                    active_threads[folder] = t
                t.start()
                return {"ok": True, "delivery_video": {"building": True}}

            second_started.set()
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {
                        "filename": "seq_alpha_second.mov",
                        "subfolder": "h3_sequences/seq_alpha",
                        "type": "output",
                    },
                },
            }

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: folder,
                is_building_folder_fn=is_building,
                wait_fn=wait_folder,
                check_available=False,
            )
            jobs = await runner.enqueue_jobs(
                {
                    **self._base_payload(),
                    "jobs": [
                        {"profile": "prores_422_mov"},
                        {"profile": "prores_422_hq_mov"},
                    ],
                }
            )
            j1, j2 = jobs[0]["id"], jobs[1]["id"]
            await runner.start_queue()
            while not bg_started.is_set():
                await asyncio.sleep(0.01)

            t0 = time.monotonic()
            res = await runner.cancel_job(j1)
            self.assertTrue(res["cancel_requested"])
            await runner.wait_idle(timeout=5.0)
            elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 1.5)
            self.assertTrue(bg_exited.is_set())
            self.assertFalse(os.path.exists(tmp_path))
            self.assertTrue(second_started.is_set())
            self.assertEqual(self.dq.get_job(j1, db_path=self.db_path)["state"], "cancelled")
            self.assertEqual(self.dq.get_job(j2, db_path=self.db_path)["state"], "succeeded")

        asyncio.run(_run())

    def test_claim_to_cancel_race_window_does_not_drop_cancel(self) -> None:
        from unittest import mock

        claimed_ev = threading.Event()
        release_claim_ev = threading.Event()
        real_claim = self.dq.claim_next_queued_job
        build_calls: list[str] = []
        claimed_once = {"done": False}

        def intercepted_claim(*args, **kwargs):
            job = real_claim(*args, **kwargs)
            if job is not None and not claimed_once["done"]:
                claimed_once["done"] = True
                # Pause AFTER SQLite commits state='running' and BEFORE _worker_loop publishes _active_job_id.
                claimed_ev.set()
                release_claim_ev.wait(timeout=5.0)
            return job

        def fake_build(body, *, cancelled=None):
            build_calls.append(str(body.get("profile") or ""))
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {"filename": "retry_ok.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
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
            job = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov")))[0]
            job_id = job["id"]

            with mock.patch.object(self.dq, "claim_next_queued_job", side_effect=intercepted_claim):
                await runner.start_queue()
                while not claimed_ev.is_set():
                    await asyncio.sleep(0.01)

                # _active_job_id is NOT published yet, while SQLite already has state='running'.
                self.assertIsNone(runner.active_job_id())
                cancel_res = await runner.cancel_job(job_id)
                self.assertEqual(cancel_res["state"], "running")
                self.assertTrue(cancel_res["cancel_requested"])

                release_claim_ev.set()
                await runner.wait_idle(timeout=5.0)

            self.assertEqual(build_calls, [])
            final = self.dq.get_job(job_id, db_path=self.db_path)
            self.assertEqual(final["state"], "cancelled")

            # Retrying the same job ID afterwards must NOT inherit stale pending cancellation.
            await runner.retry_job(job_id, auto_start=True)
            await runner.wait_idle(timeout=5.0)
            self.assertEqual(build_calls, ["prores_422_mov"])
            self.assertEqual(self.dq.get_job(job_id, db_path=self.db_path)["state"], "succeeded")

        asyncio.run(_run())

    def test_start_queue_runs_zero_sqlite_reads_on_event_loop_thread(self) -> None:
        from unittest import mock

        recorded_tids: list[int] = []
        real_list_jobs = self.dq.list_jobs

        def spy_list_jobs(*args, **kwargs):
            recorded_tids.append(threading.get_ident())
            return real_list_jobs(*args, **kwargs)

        def fake_build(body, *, cancelled=None):
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {"filename": "ok.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
                },
            }

        async def _run():
            loop_tid = threading.get_ident()
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov"))
            recorded_tids.clear()
            with mock.patch.object(self.dq, "list_jobs", side_effect=spy_list_jobs):
                started, jobs = await runner.start_queue(sequence="seq_alpha")
            self.assertTrue(started)
            self.assertEqual(len(jobs), 1)
            self.assertTrue(recorded_tids, "Expected start_queue to query list_jobs via executor")
            self.assertNotIn(loop_tid, recorded_tids, "start_queue executed synchronous SQLite read on event loop thread")
            await runner.wait_idle(timeout=5.0)

        asyncio.run(_run())

    def test_has_queued_jobs_filters_by_state_and_sequence(self) -> None:
        self.assertFalse(self.dq.has_queued_jobs(db_path=self.db_path))
        self.assertFalse(self.dq.has_queued_jobs(sequence="seq_alpha", db_path=self.db_path))

        alpha = self.dq.enqueue_jobs(
            self._base_payload(name="seq_alpha", profile="prores_422_mov"),
            check_available=False,
            db_path=self.db_path,
        )[0]
        self.assertTrue(self.dq.has_queued_jobs(db_path=self.db_path))
        self.assertTrue(self.dq.has_queued_jobs(sequence="seq_alpha", db_path=self.db_path))
        self.assertTrue(self.dq.has_queued_jobs(sequence="  seq_alpha  ", db_path=self.db_path))
        self.assertTrue(self.dq.has_queued_jobs(sequence="   ", db_path=self.db_path))
        self.assertFalse(self.dq.has_queued_jobs(sequence="seq_beta", db_path=self.db_path))

        # Claiming moves the row to 'running'; no queued jobs remain.
        claimed = self.dq.claim_next_queued_job(db_path=self.db_path)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["id"], alpha["id"])
        self.assertFalse(self.dq.has_queued_jobs(db_path=self.db_path))
        self.assertFalse(self.dq.has_queued_jobs(sequence="seq_alpha", db_path=self.db_path))

    def test_start_queue_single_list_jobs_and_non_blocking_during_sqlite_io(self) -> None:
        from unittest import mock

        query_entered = threading.Event()
        release_query = threading.Event()
        list_calls: list[dict] = []
        real_list_jobs = self.dq.list_jobs

        def blocking_list_jobs(*args, **kwargs):
            list_calls.append({"args": args, "kwargs": kwargs, "tid": threading.get_ident()})
            query_entered.set()
            release_query.wait(timeout=5.0)
            return real_list_jobs(*args, **kwargs)

        def fake_build(body, *, cancelled=None):
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {"filename": "ok.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
                },
            }

        async def _run():
            loop_tid = threading.get_ident()
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov"))

            ticks = 0

            async def ticker():
                nonlocal ticks
                while not release_query.is_set():
                    ticks += 1
                    await asyncio.sleep(0.005)

            with mock.patch.object(self.dq, "list_jobs", side_effect=blocking_list_jobs):
                start_task = asyncio.create_task(runner.start_queue(sequence="seq_alpha", include_jobs=True))
                tick_task = asyncio.create_task(ticker())

                # Wait until the offloaded SQLite query is actively blocked in the executor.
                deadline = time.monotonic() + 2.0
                while not query_entered.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.005)
                self.assertTrue(query_entered.is_set())

                # While SQLite I/O is blocked, is_running() must not block on _state_lock
                # and concurrent asyncio tasks must continue making progress.
                t0 = time.monotonic()
                running_during_io = runner.is_running()
                is_running_elapsed = time.monotonic() - t0
                self.assertFalse(running_during_io)
                self.assertLess(is_running_elapsed, 0.1)

                ticks_before = ticks
                await asyncio.sleep(0.03)
                self.assertGreater(ticks, ticks_before, "Event loop stalled while start_queue SQLite I/O ran")

                release_query.set()
                started, jobs = await start_task
                await tick_task

            self.assertTrue(started)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(len(list_calls), 1, "start_queue(include_jobs=True) must execute list_jobs only once")
            self.assertNotEqual(list_calls[0]["tid"], loop_tid)
            await runner.wait_idle(timeout=5.0)

        asyncio.run(_run())

    def test_start_queue_include_jobs_false_and_auto_start_callers_use_has_queued_jobs(self) -> None:
        from unittest import mock

        def fake_build(body, *, cancelled=None):
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {"filename": "ok.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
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

            # 1. Direct start_queue(include_jobs=False) uses has_queued_jobs and skips list_jobs.
            job1 = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov")))[0]
            with (
                mock.patch.object(self.dq, "list_jobs", side_effect=AssertionError("list_jobs should not be called")),
                mock.patch.object(self.dq, "has_queued_jobs", wraps=self.dq.has_queued_jobs) as spy_has,
            ):
                started, jobs = await runner.start_queue(sequence="seq_alpha", include_jobs=False)
                self.assertTrue(started)
                self.assertEqual(jobs, [])
                self.assertEqual(spy_has.call_count, 1)
            await runner.wait_idle(timeout=5.0)
            self.assertEqual(self.dq.get_job(job1["id"], db_path=self.db_path)["state"], "succeeded")

            # 2. enqueue_jobs(..., auto_start=True) uses has_queued_jobs and skips list_jobs.
            with (
                mock.patch.object(self.dq, "list_jobs", side_effect=AssertionError("list_jobs should not be called")),
                mock.patch.object(self.dq, "has_queued_jobs", wraps=self.dq.has_queued_jobs) as spy_has,
            ):
                job2 = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_hq_mov", auto_start=True)))[0]
                self.assertEqual(spy_has.call_count, 1)
            await runner.wait_idle(timeout=5.0)
            self.assertEqual(self.dq.get_job(job2["id"], db_path=self.db_path)["state"], "succeeded")

            # 3. retry_job(..., auto_start=True) uses has_queued_jobs and skips list_jobs.
            job3 = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov")))[0]
            await runner.cancel_job(job3["id"])
            with (
                mock.patch.object(self.dq, "list_jobs", side_effect=AssertionError("list_jobs should not be called")),
                mock.patch.object(self.dq, "has_queued_jobs", wraps=self.dq.has_queued_jobs) as spy_has,
            ):
                retried = await runner.retry_job(job3["id"], auto_start=True)
                self.assertEqual(retried["state"], "queued")
                self.assertEqual(spy_has.call_count, 1)
            await runner.wait_idle(timeout=5.0)
            self.assertEqual(self.dq.get_job(job3["id"], db_path=self.db_path)["state"], "succeeded")

        asyncio.run(_run())

    def test_start_queue_does_not_spawn_worker_if_closed_during_offloaded_query(self) -> None:
        from unittest import mock

        query_entered = threading.Event()
        release_query = threading.Event()
        real_has_queued = self.dq.has_queued_jobs
        build_calls: list[str] = []

        def paused_has_queued(*args, **kwargs):
            query_entered.set()
            release_query.wait(timeout=5.0)
            return real_has_queued(*args, **kwargs)

        def fake_build(body, *, cancelled=None):
            build_calls.append(str(body.get("profile") or ""))
            return {"ok": True, "full_video": {"filename": "should_not_run.mp4"}}

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov"))

            with mock.patch.object(self.dq, "has_queued_jobs", side_effect=paused_has_queued):
                start_task = asyncio.create_task(runner.start_queue(sequence="seq_alpha", include_jobs=False))
                deadline = time.monotonic() + 2.0
                while not query_entered.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.005)
                self.assertTrue(query_entered.is_set())

                await runner.close()
                release_query.set()
                started, jobs = await start_task

            self.assertFalse(started)
            self.assertEqual(jobs, [])
            self.assertFalse(runner.is_running())
            self.assertEqual(build_calls, [])

        asyncio.run(_run())

    def test_close_interrupts_active_background_encode_promptly_and_cleans_tmp(self) -> None:
        folder = os.path.join(self._tmpdir.name, "output", "h3_sequences", "seq_alpha")
        os.makedirs(folder, exist_ok=True)
        tmp_path = os.path.join(folder, "seq_alpha_shutdown.tmp.mov")
        bg_started = threading.Event()
        encode_holder: dict[str, threading.Thread | None] = {"thread": None}

        def is_building(f: str) -> bool:
            t = encode_holder["thread"]
            return bool(t is not None and t.is_alive())

        def wait_folder(f: str, timeout: float = 0.1) -> None:
            t = encode_holder["thread"]
            if t is not None and t.is_alive():
                t.join(timeout)

        def fake_build(body, *, cancelled=None):
            def _encode():
                try:
                    with open(tmp_path, "wb") as fp:
                        fp.write(b"in-progress")
                    bg_started.set()
                    for _ in range(500):
                        if cancelled is not None and cancelled.is_set():
                            return
                        time.sleep(0.01)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)

            t = threading.Thread(target=_encode, daemon=True)
            encode_holder["thread"] = t
            t.start()
            return {"ok": True, "delivery_video": {"building": True}}

        async def _run():
            runner = self.dq.DeliveryQueueRunner(
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: folder,
                is_building_folder_fn=is_building,
                wait_fn=wait_folder,
                check_available=False,
            )
            job = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov")))[0]
            await runner.start_queue()
            while not bg_started.is_set():
                await asyncio.sleep(0.01)

            t0 = time.monotonic()
            await runner.close()
            elapsed = time.monotonic() - t0

            self.assertLess(elapsed, 1.5, f"close() took too long: {elapsed:.2f}s")
            t = encode_holder["thread"]
            self.assertIsNotNone(t)
            self.assertFalse(t.is_alive())
            self.assertFalse(os.path.exists(tmp_path))

            # Server shutdown leaves non-user-cancelled interrupted jobs in 'running' so the
            # next startup's recover_interrupted_jobs() marks them failed consistently.
            self.assertEqual(self.dq.get_job(job["id"], db_path=self.db_path)["state"], "running")
            restarted = self.dq.DeliveryQueueRunner(db_path=self.db_path, check_available=False)
            recovered = await restarted.start()
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]["id"], job["id"])
            self.assertEqual(recovered[0]["state"], "failed")
            self.assertEqual(recovered[0]["error"], self.dq.INTERRUPTED_ON_RESTART_MESSAGE)

        asyncio.run(_run())

    def test_worker_loop_handles_cancel_check_sqlite_error_without_sticking_running(self) -> None:
        from unittest import mock

        calls = {"count": 0}
        real_check = self.dq._is_job_cancel_requested

        def flaky_check(job_id, *, db_path=None):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient sqlite lock")
            return real_check(job_id, db_path=db_path)

        def fake_build(body, *, cancelled=None):
            return {
                "ok": True,
                "delivery_video": {
                    "building": False,
                    "file": {"filename": "ok.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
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
                    "jobs": [{"profile": "prores_422_mov"}, {"profile": "prores_422_hq_mov"}],
                }
            )
            with mock.patch.object(self.dq, "_is_job_cancel_requested", side_effect=flaky_check):
                await runner.start_queue()
                await runner.wait_idle(timeout=5.0)
            j1 = self.dq.get_job(jobs[0]["id"], db_path=self.db_path)
            j2 = self.dq.get_job(jobs[1]["id"], db_path=self.db_path)
            self.assertEqual(j1["state"], "failed")
            self.assertIn("transient sqlite lock", j1["error"])
            self.assertEqual(j2["state"], "succeeded")

        asyncio.run(_run())

    def test_has_active_job_tracks_running_and_scheduled_drain_states(self) -> None:
        import folder_paths

        output_root = os.path.join(folder_paths.get_output_directory(), "h3_sequences")
        seq_folder = os.path.join(output_root, "seq_alpha")
        other_folder = os.path.join(output_root, "seq_beta")

        self.assertFalse(self.dq.has_active_job("seq_alpha", db_path=self.db_path))
        self.assertFalse(self.dq.has_active_job(seq_folder, db_path=self.db_path))

        # Idle queued job (no active runner draining it) -> NOT active
        job = self.dq.enqueue_jobs(
            self._base_payload(profile="prores_422_mov"),
            check_available=False,
            db_path=self.db_path,
        )[0]
        self.assertFalse(self.dq.has_active_job("seq_alpha", db_path=self.db_path))
        self.assertFalse(self.dq.has_active_job(seq_folder, db_path=self.db_path))

        # Queued job when active runner is draining another sequence -> NOT active
        runner = self.dq.DeliveryQueueRunner(db_path=self.db_path, check_available=False)
        with runner._state_lock:
            runner._active_job_id = "other_job"
            runner._requested_sequences.add("seq_beta")
        self.assertFalse(self.dq.has_active_job("seq_alpha", db_path=self.db_path, runner=runner))
        self.assertFalse(self.dq.has_active_job(seq_folder, db_path=self.db_path, runner=runner))

        # Queued job when active runner is scheduled to drain this sequence -> active
        with runner._state_lock:
            runner._requested_sequences.add("seq_alpha")
        self.assertTrue(self.dq.has_active_job("seq_alpha", db_path=self.db_path, runner=runner))
        self.assertTrue(self.dq.has_active_job(seq_folder, db_path=self.db_path, runner=runner))
        self.assertFalse(self.dq.has_active_job("seq_beta", db_path=self.db_path, runner=runner))
        self.assertFalse(self.dq.has_active_job(other_folder, db_path=self.db_path, runner=runner))

        # Queued job when active runner has run_all_sequences=True -> active
        with runner._state_lock:
            runner._requested_sequences.clear()
            runner._run_all_sequences = True
        self.assertTrue(self.dq.has_active_job("seq_alpha", db_path=self.db_path, runner=runner))
        self.assertTrue(self.dq.has_active_job(seq_folder, db_path=self.db_path, runner=runner))

        # Clear runner state -> back to inactive while still idle queued
        with runner._state_lock:
            runner._active_job_id = None
            runner._run_all_sequences = False
        self.assertFalse(self.dq.has_active_job("seq_alpha", db_path=self.db_path, runner=runner))

        # Running -> active even without runner reference
        claimed = self.dq.claim_next_queued_job(db_path=self.db_path)
        self.assertIsNotNone(claimed)
        self.assertTrue(self.dq.has_active_job("seq_alpha", db_path=self.db_path))
        self.assertTrue(self.dq.has_active_job(seq_folder, db_path=self.db_path))

        # Terminal -> inactive
        self.dq.complete_job(job["id"], state="cancelled", db_path=self.db_path)
        self.assertFalse(self.dq.has_active_job("seq_alpha", db_path=self.db_path))
        self.assertFalse(self.dq.has_active_job(seq_folder, db_path=self.db_path))

        # In-memory active runner sequence -> active even without DB rows
        with runner._state_lock:
            runner._active_job_sequence = "seq_alpha"
        self.assertTrue(self.dq.has_active_job("seq_alpha", db_path=self.db_path, runner=runner))
        self.assertTrue(self.dq.has_active_job(seq_folder, db_path=self.db_path, runner=runner))
        self.assertFalse(self.dq.has_active_job("seq_beta", db_path=self.db_path, runner=runner))

    def test_cancel_queued_for_sequence_in_tx_and_emit_job_updates(self) -> None:
        sent: list[tuple[str, dict]] = []

        class _FakeServer:
            def send_sync(self, event, payload):
                sent.append((event, payload))

        self.dq._reset_runner_for_tests()
        self.addCleanup(self.dq._reset_runner_for_tests)
        self.dq.get_runner(_FakeServer())

        j_alpha = self.dq.enqueue_jobs(
            {
                **self._base_payload(name="seq_alpha"),
                "jobs": [{"profile": "prores_422_mov"}, {"profile": "h264_mp4"}],
            },
            check_available=False,
            db_path=self.db_path,
        )
        j_beta = self.dq.enqueue_jobs(
            self._base_payload(name="seq_beta", profile="prores_422_mov"),
            check_available=False,
            db_path=self.db_path,
        )[0]

        with self.studio_db.transaction(self.db_path) as db:
            ids, summaries = self.dq.cancel_queued_for_sequence_in_tx(db, "seq_alpha")

        self.assertEqual(set(ids), {j["id"] for j in j_alpha})
        self.assertEqual(len(summaries), 2)
        self.assertTrue(all(s["state"] == "cancelled" for s in summaries))
        self.assertTrue(all("project was deleted" in s["error"].lower() for s in summaries))
        self.assertEqual(self.dq.get_job(j_beta["id"], db_path=self.db_path)["state"], "queued")

        self.dq.emit_job_updates(summaries)
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(ev == "h3c-delivery-queue-updated" for ev, _ in sent))
        self.assertEqual({p["job"]["id"] for _, p in sent}, set(ids))

    def _load_isolated_module(self, mod_name: str, rel_path: str, extra_stubs: dict | None = None):
        import importlib.util
        from pathlib import Path
        from unittest import mock

        repo_root = Path(__file__).resolve().parent.parent
        stubs: dict[str, object] = {}
        for name in (
            "torch",
            "torch.nn",
            "torch.nn.functional",
            "numpy",
            "comfy",
            "comfy.nested_tensor",
            "comfy.model_management",
            "comfy.utils",
            "comfy_api",
            "comfy_api.latest",
            "comfy_execution",
            "comfy_execution.graph_utils",
            "safetensors",
            "safetensors.torch",
        ):
            if name not in sys.modules:
                stubs[name] = types.ModuleType(name)
        if "comfy" in stubs and "comfy.nested_tensor" in stubs:
            stubs["comfy"].nested_tensor = stubs["comfy.nested_tensor"]  # type: ignore[attr-defined]
        if "comfy" in stubs and "comfy.model_management" in stubs:
            stubs["comfy"].model_management = stubs["comfy.model_management"]  # type: ignore[attr-defined]
            stubs["comfy.model_management"].throw_exception_if_processing_interrupted = lambda: None  # type: ignore[attr-defined]
        if "comfy" in stubs and "comfy.utils" in stubs:
            stubs["comfy"].utils = stubs["comfy.utils"]  # type: ignore[attr-defined]
        if "torch" in stubs:
            stubs["torch"].__path__ = []  # type: ignore[attr-defined]
            stubs["torch"].Tensor = object  # type: ignore[attr-defined]
            stubs["torch"].no_grad = lambda: (lambda fn: fn)  # type: ignore[attr-defined]
            if "torch.nn" in stubs:
                stubs["torch"].nn = stubs["torch.nn"]  # type: ignore[attr-defined]
                stubs["torch.nn"].__path__ = []  # type: ignore[attr-defined]
                if "torch.nn.functional" in stubs:
                    stubs["torch.nn"].functional = stubs["torch.nn.functional"]  # type: ignore[attr-defined]
        if "numpy" in stubs:
            stubs["numpy"].array = lambda *a, **kw: a[0] if a else []  # type: ignore[attr-defined]
            stubs["numpy"].float32 = float  # type: ignore[attr-defined]
        if "comfy_api.latest" in stubs:
            stubs["comfy_api.latest"].io = types.SimpleNamespace(  # type: ignore[attr-defined]
                Custom=lambda x: x,
                ComfyNode=object,
                NodeOutput=lambda *a, **kw: (a, kw),
                Schema=lambda **kw: kw,
            )
            stubs["comfy_api.latest"].ui = types.SimpleNamespace()  # type: ignore[attr-defined]
        if "safetensors" in stubs:
            stubs["safetensors"].SafetensorError = Exception  # type: ignore[attr-defined]
            stubs["safetensors"].safe_open = lambda *a, **kw: None  # type: ignore[attr-defined]
        if "safetensors.torch" in stubs:
            stubs["safetensors.torch"].save_file = lambda *a, **kw: None  # type: ignore[attr-defined]
        if "comfy_execution.graph_utils" in stubs:
            stubs["comfy_execution.graph_utils"].ExecutionBlocker = lambda x=None: x  # type: ignore[attr-defined]
            stubs["comfy_execution.graph_utils"].is_link = lambda x=None: False  # type: ignore[attr-defined]
        if extra_stubs:
            stubs.update(extra_stubs)

        fq_name = mod_name if "." in mod_name else f"h3_continuity.{mod_name}"
        saved_attrs = {}
        missing = object()
        with mock.patch.dict(sys.modules, stubs, clear=False):
            for sname, smod in stubs.items():
                if "." in sname:
                    parent_name, attr = sname.rsplit(".", 1)
                    parent = sys.modules.get(parent_name)
                    if parent is not None:
                        if (parent_name, attr) not in saved_attrs:
                            saved_attrs[(parent_name, attr)] = getattr(parent, attr, missing)
                        setattr(parent, attr, smod)
            spec = importlib.util.spec_from_file_location(fq_name, repo_root / rel_path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            mod.__package__ = "h3_continuity"
            sys.modules[fq_name] = mod
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.modules.pop(fq_name, None)
                for (parent_name, attr), prev in saved_attrs.items():
                    parent = sys.modules.get(parent_name)
                    if parent is not None:
                        if prev is missing:
                            if hasattr(parent, attr):
                                delattr(parent, attr)
                        else:
                            setattr(parent, attr, prev)
        return mod

    def test_pinned_output_files_extracts_succeeded_outputs_and_falls_back_safely(self) -> None:
        # Missing DB path must return empty set without creating a DB file.
        missing_db = os.path.join(self._tmpdir.name, "does_not_exist.sqlite3")
        self.assertEqual(self.dq.pinned_output_files("seq_alpha", db_path=missing_db), set())
        self.assertFalse(os.path.exists(missing_db))

        jobs = self.dq.enqueue_jobs(
            {
                **self._base_payload(name="seq_alpha"),
                "jobs": [
                    {"profile": "prores_422_hq_mov"},
                    {"profile": "h264_mp4"},
                    {"profile": "prores_422_mov"},
                ],
            },
            check_available=False,
            db_path=self.db_path,
        )
        other = self.dq.enqueue_jobs(
            self._base_payload(name="seq_beta", profile="h264_mp4"),
            check_available=False,
            db_path=self.db_path,
        )[0]

        self.dq.complete_job(
            jobs[0]["id"],
            state="succeeded",
            output={
                "kind": "delivery",
                "file": {"filename": "tracks@prores11.mov", "subfolder": "h3_sequences/seq_alpha", "type": "output"},
                "stems": [{"file": "seq_alpha_tracks_prores11_stem_mix.wav"}],
                "subtitles": [{"view": {"filename": "seq_alpha_tracks_prores11.srt"}}],
            },
            db_path=self.db_path,
        )
        self.dq.complete_job(
            jobs[1]["id"],
            state="succeeded",
            output={
                "kind": "full",
                "file": {"filename": "seq_alpha_full_11223344.mp4", "subfolder": "h3_sequences/seq_alpha"},
                "stems": [],
                "subtitles": [],
            },
            db_path=self.db_path,
        )
        self.dq.complete_job(
            jobs[2]["id"],
            state="failed",
            output={"kind": "delivery", "file": {"filename": "should_not_pin.mov"}},
            error="boom",
            db_path=self.db_path,
        )
        self.dq.complete_job(
            other["id"],
            state="succeeded",
            output={"kind": "full", "file": {"filename": "seq_beta_full_aabbccdd.mp4"}},
            db_path=self.db_path,
        )

        pinned = self.dq.pinned_output_files("seq_alpha", db_path=self.db_path)
        self.assertEqual(
            pinned,
            {
                "tracks@prores11.mov",
                "seq_alpha_tracks_prores11_stem_mix.wav",
                "seq_alpha_tracks_prores11.srt",
                "seq_alpha_full_11223344.mp4",
            },
        )

    def test_track_output_discard_superseded_retains_queue_pinned_batch_outputs(self) -> None:
        from unittest import mock

        extra = {}
        for sub in ("media", "store", "stacks", "audio_tracks", "bridges", "color", "sequence_mastering"):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)
        to_mod = self._load_isolated_module("_test_to_pin", "h3_continuity/track_output.py", extra)

        jobs = self.dq.enqueue_jobs(
            {
                **self._base_payload(name="seq_mt"),
                "jobs": [
                    {"profile": "prores_422_hq_mov"},
                    {"profile": "h264_mp4"},
                ],
            },
            check_available=False,
            db_path=self.db_path,
        )
        self.dq.complete_job(
            jobs[0]["id"],
            state="succeeded",
            output={
                "kind": "delivery",
                "file": {"filename": "tracks@prores11.mov"},
                "stems": [{"file": "seq_mt_tracks_11111111_stem_mix.wav"}],
                "subtitles": [{"file": "seq_mt_tracks_11111111.srt"}],
            },
            db_path=self.db_path,
        )

        seq_folder = os.path.join(self._tmpdir.name, "seq_mt")
        os.makedirs(seq_folder, exist_ok=True)
        files = [
            "tracks@prores11.mov",
            "seq_mt_tracks_11111111_stem_mix.wav",
            "seq_mt_tracks_11111111.srt",
            "tracks@h2642222.mp4",
            "seq_mt_tracks_22222222_stem_mix.wav",
            "seq_mt_tracks_22222222.vtt",
            "tracks@stale999.mp4",
            "seq_mt_tracks_99999999_stem_mix.wav",
            "seq_mt_tracks_99999999.srt",
        ]
        for fname in files:
            with open(os.path.join(seq_folder, fname), "wb") as fh:
                fh.write(b"x")

        # Manifest now only references job 2 (job 1 was overwritten in track_delivery slot).
        manifest = {
            "track_delivery": {
                "file": "tracks@h2642222.mp4",
                "stems": [{"file": "seq_mt_tracks_22222222_stem_mix.wav"}],
                "subtitles": [{"file": "seq_mt_tracks_22222222.vtt"}],
            },
            "segments": [],
        }

        with mock.patch.object(self.studio_db, "db_path", return_value=self.db_path):
            to_mod.discard_superseded(seq_folder, manifest)

        remaining = sorted(os.listdir(seq_folder))
        self.assertEqual(
            remaining,
            sorted(
                [
                    "tracks@prores11.mov",
                    "seq_mt_tracks_11111111_stem_mix.wav",
                    "seq_mt_tracks_11111111.srt",
                    "tracks@h2642222.mp4",
                    "seq_mt_tracks_22222222_stem_mix.wav",
                    "seq_mt_tracks_22222222.vtt",
                ]
            ),
        )

    def test_nodes_finish_full_video_unique_queued_mp4_and_pinned_sidecars(self) -> None:
        from contextlib import contextmanager
        from unittest import mock

        extra = {}
        for sub in (
            "media",
            "store",
            "stacks",
            "audio_tracks",
            "bridges",
            "color",
            "sequence_mastering",
            "subtitles",
            "export_seams",
            "timeline",
            "takes",
            "run_record",
            "context_noise",
            "continuous_decode",
            "chunked_encode",
            "imported_videos",
            "audio_halo",
            "timeline_api",
            "timeline_api.service",
        ):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: (  # type: ignore[attr-defined]
            spec
            if isinstance(spec, dict)
            else {"is_default_mp4": True, "extension": ".mp4", "crf": default_crf}
        )
        media_stub.delivery_fingerprint_key = lambda spec: "default" if spec.get("is_default_mp4", True) else spec.get("profile", "custom")  # type: ignore[attr-defined]

        def fake_build_full_video(dest, windows, audio, crf, stage_only=False, **kwargs):
            tmp = kwargs["temporary"]
            with open(tmp, "wb") as fh:
                fh.write(b"video-bytes")
            return tmp, ""

        @contextmanager
        def fake_staged_replace(staged, dest_path):
            os.replace(staged, dest_path)
            yield dest_path, ""

        def fake_export_stems(folder, prefix, **kwargs):
            fname = f"{prefix}_stem_mix.wav"
            fpath = os.path.join(folder, fname)
            with open(fpath, "wb") as fh:
                fh.write(b"stem")
            return [{"file": fname, "path": fpath, "role": "mix"}]

        media_stub.build_full_video = fake_build_full_video  # type: ignore[attr-defined]
        media_stub.staged_replace = fake_staged_replace  # type: ignore[attr-defined]
        media_stub.export_audio_stems = fake_export_stems  # type: ignore[attr-defined]

        sub_stub = extra["h3_continuity.subtitles"]
        sub_stub.make_burn_in_renderer = lambda *a, **kw: None  # type: ignore[attr-defined]

        def fake_export_subtitles(folder, prefix, timeline, spec, **kwargs):
            fname = f"{prefix}.srt"
            fpath = os.path.join(folder, fname)
            with open(fpath, "wb") as fh:
                fh.write(b"1\n00:00:00,000 --> 00:00:01,000\nhi\n")
            return [{"file": fname, "path": fpath, "format": "srt"}]

        sub_stub.export_delivery_subtitles = fake_export_subtitles  # type: ignore[attr-defined]

        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.is_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_video_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_audio_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.options_match = lambda a, b: True  # type: ignore[attr-defined]

        seq_folder = os.path.join(self._tmpdir.name, "seq_st")
        os.makedirs(seq_folder, exist_ok=True)
        manifest_state = {"segments": [{"index": 1}]}

        store_stub = extra["h3_continuity.store"]
        store_stub.load_manifest = lambda folder: dict(manifest_state)  # type: ignore[attr-defined]
        store_stub.write_manifest = lambda folder, data: manifest_state.update(data)  # type: ignore[attr-defined]
        store_stub.full_video_fingerprint = lambda folder, view, bridges, sources, **kw: (  # type: ignore[attr-defined]
            "aaaaaaaa11111111" if kw.get("delivery_key") == "default" else "bbbbbbbb22222222"
        )

        nodes_mod = self._load_isolated_module("_test_nodes_pin", "h3_continuity/nodes.py", extra)

        def make_plan(kind, fp, *, unique_filename=False, delivery=None):
            return {
                "folder": seq_folder,
                "name": "seq_st",
                "manifest": manifest_state,
                "segments": [{"index": 1}],
                "bridges": [],
                "sources": (),
                "fingerprint": fp,
                "master_fingerprint": fp,
                "build_fingerprint": fp,
                "kind": kind,
                "unique_filename": unique_filename,
                "delivery": delivery or {"is_default_mp4": True, "extension": ".mp4", "crf": 18},
                "windows": [],
                "audio": None,
                "crf": 18,
                "heard": "",
                "timeline": object(),
            }

        import h3_continuity.subtitles as real_subtitles

        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.sequence_mastering": sm_stub,
                "h3_continuity.subtitles": sub_stub,
            },
            clear=False,
        ), mock.patch.object(
            real_subtitles, "export_delivery_subtitles", side_effect=fake_export_subtitles
        ), mock.patch.object(
            real_subtitles, "make_burn_in_renderer", return_value=None
        ), mock.patch.object(self.studio_db, "db_path", return_value=self.db_path):
            # 1. Interactive default MP4 writes seq_st_full.mp4
            note_interactive = nodes_mod._finish_full_video(make_plan("full", "aaaaaaaa11111111", unique_filename=False))
            self.assertIn("seq_st_full.mp4", note_interactive)
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, "seq_st_full.mp4")))

            # 2. Queued default MP4 writes unique content-hashed seq_st_full_aaaaaaaa.mp4
            note_queued = nodes_mod._finish_full_video(make_plan("full", "aaaaaaaa11111111", unique_filename=True))
            self.assertIn("seq_st_full_aaaaaaaa.mp4", note_queued)
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, "seq_st_full_aaaaaaaa.mp4")))

            # Pin queued default MP4 in SQLite as succeeded
            j_mp4 = self.dq.enqueue_jobs(self._base_payload(name="seq_st"), check_available=False, db_path=self.db_path)[0]
            self.dq.complete_job(
                j_mp4["id"],
                state="succeeded",
                output={"kind": "full", "file": {"filename": "seq_st_full_aaaaaaaa.mp4"}},
                db_path=self.db_path,
            )

            # 3. Queued custom delivery with stems + subtitles
            deliv_spec = {
                "is_default_mp4": False,
                "profile": "prores_422_hq_mov",
                "extension": ".mov",
                "crf": None,
                "export_stems": True,
                "stem_format": "wav",
                "export_subtitles": True,
            }
            note_deliv = nodes_mod._finish_full_video(
                make_plan("delivery", "bbbbbbbb22222222", unique_filename=True, delivery=deliv_spec)
            )
            self.assertIn("seq_st_prores_422_hq_mov_bbbbbbbb.mov", note_deliv)
            j_deliv = self.dq.enqueue_jobs(
                self._base_payload(name="seq_st", profile="prores_422_hq_mov"),
                check_available=False,
                db_path=self.db_path,
            )[0]
            self.dq.complete_job(
                j_deliv["id"],
                state="succeeded",
                output={
                    "kind": "delivery",
                    "file": {"filename": "seq_st_prores_422_hq_mov_bbbbbbbb.mov"},
                    "stems": [{"file": "seq_st_bbbbbbbb_stem_mix.wav"}],
                    "subtitles": [{"file": "seq_st_bbbbbbbb.srt"}],
                },
                db_path=self.db_path,
            )

            # Add an unpinned stale stem and subtitle to confirm pruning still runs for unpinned files
            with open(os.path.join(seq_folder, "seq_st_deadbeef_stem_mix.wav"), "wb") as fh:
                fh.write(b"stale")
            with open(os.path.join(seq_folder, "seq_st_deadbeef.srt"), "wb") as fh:
                fh.write(b"stale")

            # 4. Run another interactive master build -> writes seq_st_full.mp4 and prunes unpinned files,
            #    while retaining BOTH queued jobs' videos, stems, and subtitles!
            nodes_mod._finish_full_video(make_plan("full", "aaaaaaaa11111111", unique_filename=False))

        files_on_disk = set(os.listdir(seq_folder))
        self.assertIn("seq_st_full.mp4", files_on_disk)
        self.assertIn("seq_st_full_aaaaaaaa.mp4", files_on_disk)
        self.assertIn("seq_st_prores_422_hq_mov_bbbbbbbb.mov", files_on_disk)
        self.assertIn("seq_st_bbbbbbbb_stem_mix.wav", files_on_disk)
        self.assertIn("seq_st_bbbbbbbb.srt", files_on_disk)
        self.assertNotIn("seq_st_deadbeef_stem_mix.wav", files_on_disk)
        self.assertNotIn("seq_st_deadbeef.srt", files_on_disk)

    def test_retry_job_clears_nodes_and_track_output_error_caches(self) -> None:
        extra = {}
        for sub in (
            "media",
            "store",
            "stacks",
            "audio_tracks",
            "bridges",
            "color",
            "sequence_mastering",
            "timeline",
            "takes",
            "run_record",
            "context_noise",
            "continuous_decode",
            "chunked_encode",
            "imported_videos",
            "audio_halo",
            "timeline_api",
            "timeline_api.service",
        ):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)
        nodes_mod = self._load_isolated_module("_test_nodes_retry", "h3_continuity/nodes.py", extra)
        to_mod = self._load_isolated_module("_test_to_retry", "h3_continuity/track_output.py", extra)

        folder_a = os.path.join(self._tmpdir.name, "seq_alpha")
        folder_b = os.path.join(self._tmpdir.name, "seq_beta")
        os.makedirs(folder_a, exist_ok=True)
        os.makedirs(folder_b, exist_ok=True)

        # Seed failed non-running entries + one active thread + one unrelated folder
        keep_ev = threading.Event()
        alive_thread = threading.Thread(target=keep_ev.wait, daemon=True)
        alive_thread.start()
        try:
            nodes_mod._BUILDS[(os.path.normcase(folder_a), "delivery")] = {
                "fingerprint": "fp1",
                "thread": None,
                "error": "Cached ffmpeg failure",
            }
            nodes_mod._BUILDS[(os.path.normcase(folder_a), "full")] = {
                "fingerprint": "fp2",
                "thread": alive_thread,
                "error": "Should not clear alive",
            }
            nodes_mod._BUILDS[(os.path.normcase(folder_b), "delivery")] = {
                "fingerprint": "fp3",
                "thread": None,
                "error": "Other folder failure",
            }
            to_mod._JOBS[(os.path.normcase(folder_a), "full", "delivery:abc")] = {
                "key": "k1",
                "error": "Cached track failure",
            }
            to_mod._JOBS[(os.path.normcase(folder_a), "full", "master")] = {
                "key": "k2",
                "thread": alive_thread,
                "error": "Should not clear alive",
            }
            to_mod._JOBS[(os.path.normcase(folder_b), "full", "delivery:xyz")] = {
                "key": "k3",
                "error": "Other folder track failure",
            }

            cleared_folders: list[str] = []

            def clear_fn(folder: str) -> None:
                cleared_folders.append(folder)
                nodes_mod.clear_video_build_errors(folder)
                to_mod.clear_errors(folder)

            # Simulate a build_fn that replays cached error from _BUILDS if present, else succeeds
            def build_with_cache(body, *, cancelled=None):
                cached = nodes_mod._BUILDS.get((os.path.normcase(folder_a), "delivery"))
                if cached and cached.get("error"):
                    return {"ok": False, "error": cached["error"]}
                return {
                    "ok": True,
                    "delivery_video": {
                        "building": False,
                        "file": {"filename": "seq_alpha_fixed.mov"},
                    },
                }

            async def _run():
                runner = self.dq.DeliveryQueueRunner(
                    db_path=self.db_path,
                    build_fn=build_with_cache,
                    folder_fn=lambda seq: folder_a if seq == "seq_alpha" else folder_b,
                    is_building_folder_fn=lambda folder: False,
                    clear_errors_fn=clear_fn,
                    check_available=False,
                )
                job = (await runner.enqueue_jobs(self._base_payload(name="seq_alpha", profile="prores_422_hq_mov")))[0]
                await runner.start_queue()
                await runner.wait_idle(timeout=5.0)
                failed = self.dq.get_job(job["id"], db_path=self.db_path)
                self.assertEqual(failed["state"], "failed")
                self.assertIn("Cached ffmpeg failure", failed["error"])

                # Retry clears caches for seq_alpha and succeeds on the next pass
                await runner.retry_job(job["id"], auto_start=True)
                await runner.wait_idle(timeout=5.0)
                succeeded = self.dq.get_job(job["id"], db_path=self.db_path)
                self.assertEqual(succeeded["state"], "succeeded")
                self.assertEqual(succeeded["output"]["file"]["filename"], "seq_alpha_fixed.mov")

            asyncio.run(_run())
            self.assertEqual(cleared_folders, [folder_a])
            self.assertNotIn((os.path.normcase(folder_a), "delivery"), nodes_mod._BUILDS)
            self.assertIn((os.path.normcase(folder_a), "full"), nodes_mod._BUILDS)
            self.assertIn((os.path.normcase(folder_b), "delivery"), nodes_mod._BUILDS)
            self.assertNotIn((os.path.normcase(folder_a), "full", "delivery:abc"), to_mod._JOBS)
            self.assertIn((os.path.normcase(folder_a), "full", "master"), to_mod._JOBS)
            self.assertIn((os.path.normcase(folder_b), "full", "delivery:xyz"), to_mod._JOBS)
        finally:
            keep_ev.set()
            alive_thread.join(timeout=2.0)

    def test_mid_encode_cancel_pops_build_cache_and_cleans_temp_file(self) -> None:
        from unittest import mock

        class RequestCancelled(Exception):
            pass

        extra = {}
        for sub in (
            "media",
            "store",
            "stacks",
            "audio_tracks",
            "bridges",
            "color",
            "sequence_mastering",
            "subtitles",
            "timeline",
            "takes",
            "run_record",
            "context_noise",
            "continuous_decode",
            "chunked_encode",
            "imported_videos",
            "audio_halo",
            "timeline_api",
            "timeline_api.service",
        ):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        extra["h3_continuity.takes"].RequestCancelled = RequestCancelled  # type: ignore[attr-defined]
        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.is_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_video_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_audio_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.cache_tag = lambda key, opts: key  # type: ignore[attr-defined]

        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: {  # type: ignore[attr-defined]
            "is_default_mp4": True,
            "extension": ".mp4",
            "crf": default_crf,
        }
        media_stub.delivery_fingerprint_key = lambda spec: "default"  # type: ignore[attr-defined]

        seq_folder = os.path.join(self._tmpdir.name, "seq_cancel")
        os.makedirs(seq_folder, exist_ok=True)
        cancel_ev = threading.Event()
        entered_encode = threading.Event()
        tmp_path_seen = {}

        def fake_build_full_video(dest, windows, audio, crf, stage_only=False, **kwargs):
            tmp = kwargs["temporary"]
            tmp_path_seen["path"] = tmp
            with open(tmp, "wb") as fh:
                fh.write(b"partial-tmp")
            entered_encode.set()
            check_cancel = kwargs.get("check_cancel")
            try:
                for _ in range(100):
                    if check_cancel is not None:
                        check_cancel()
                    time.sleep(0.005)
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise
            return tmp, ""

        media_stub.build_full_video = fake_build_full_video  # type: ignore[attr-defined]

        nodes_mod = self._load_isolated_module("_test_nodes_cancel", "h3_continuity/nodes.py", extra)
        to_mod = self._load_isolated_module("_test_to_cancel", "h3_continuity/track_output.py", extra)

        def check_cancel():
            if cancel_ev.is_set():
                raise RequestCancelled()

        plan = {
            "folder": seq_folder,
            "name": "seq_cancel",
            "manifest": {"segments": [{"index": 1}]},
            "segments": [{"index": 1}],
            "bridges": [],
            "sources": (),
            "fingerprint": "cccccccc11111111",
            "build_fingerprint": "cccccccc11111111",
            "kind": "full",
            "unique_filename": True,
            "delivery": {"is_default_mp4": True, "extension": ".mp4", "crf": 18},
            "windows": [],
            "audio": None,
            "crf": 18,
            "check_cancel": check_cancel,
        }

        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.sequence_mastering": sm_stub,
                "h3_continuity.subtitles": extra["h3_continuity.subtitles"],
                "h3_continuity.takes": extra["h3_continuity.takes"],
            },
            clear=False,
        ):
            note = nodes_mod._start_full_video(plan)
            self.assertEqual(note, nodes_mod.BUILDING)
            self.assertTrue(entered_encode.wait(timeout=3.0))
            cancel_ev.set()
            # Wait for background thread to exit
            for _ in range(200):
                if not nodes_mod.full_video_state(seq_folder, "full")["building"]:
                    break
                time.sleep(0.01)
            state = nodes_mod.full_video_state(seq_folder, "full")
            self.assertFalse(state["building"])
            self.assertIsNone(state["error"])
            self.assertNotIn((os.path.normcase(seq_folder), "full"), nodes_mod._BUILDS)
            self.assertIn("path", tmp_path_seen)
            self.assertFalse(os.path.exists(tmp_path_seen["path"]))

            # Also verify track_output.ensure forwards check_cancel into track_output.build and pops _JOBS on cancel
            to_entered = threading.Event()
            to_cancel_ev = threading.Event()
            received_check_cancel = {}

            def fake_to_build(*args, **kwargs):
                received_check_cancel["cb"] = kwargs.get("check_cancel")
                to_entered.set()
                for _ in range(100):
                    if received_check_cancel["cb"] is not None:
                        received_check_cancel["cb"]()
                    time.sleep(0.005)
                return None, ""

            def to_check_cancel():
                if to_cancel_ev.is_set():
                    raise RequestCancelled()

            with mock.patch.object(to_mod, "fingerprint", return_value="deadbeef12345678"), mock.patch.object(
                to_mod, "build", side_effect=fake_to_build
            ), mock.patch.dict(sys.modules, {"h3_continuity.nodes": nodes_mod}, clear=False):
                rec, bld, _ = to_mod.ensure(
                    seq_folder,
                    "seq_cancel",
                    object(),
                    {"segments": []},
                    18,
                    mode="full",
                    make=True,
                    quality="master",
                    delivery={"is_default_mp4": False, "extension": ".mov", "crf": None},
                    check_cancel=to_check_cancel,
                )
                self.assertIsNone(rec)
                self.assertTrue(bld)
                self.assertTrue(to_entered.wait(timeout=3.0))
                self.assertIs(received_check_cancel.get("cb"), to_check_cancel)
                to_cancel_ev.set()
                for _ in range(200):
                    if not to_mod.delivery_state(seq_folder)["building"]:
                        break
                    time.sleep(0.01)
                self.assertFalse(to_mod.delivery_state(seq_folder)["building"])
                self.assertIsNone(to_mod.delivery_state(seq_folder)["error"])
                self.assertEqual(to_mod._JOBS, {})

    def test_claim_to_cancel_race_cancels_before_build_starts(self) -> None:
        from unittest import mock

        build_calls = {"count": 0}

        def fake_build(body, *, cancelled=None):
            build_calls["count"] += 1
            return {"ok": True, "full_video": {"filename": "should_never_run.mp4"}}

        real_claim = self.dq.claim_next_queued_job
        raced_once = {"done": False}

        def racing_claim(*args, **kwargs):
            job = real_claim(*args, **kwargs)
            if job is not None and not raced_once["done"]:
                raced_once["done"] = True
                # Simulate cancel_job hitting SQLite AFTER claim_next_queued_job committed 'running'
                # and BEFORE _worker_loop assigns self._active_job_id / self._active_cancel_event.
                self.dq.mark_job_cancelled(job["id"], db_path=self.db_path)
            return job

        async def _run():
            emitted_states: list[str] = []

            class DummyServer:
                def send_sync(self, event, payload):
                    if event == "h3c-delivery-queue-updated" and isinstance(payload, dict):
                        j = payload.get("job")
                        if isinstance(j, dict) and j.get("state"):
                            emitted_states.append(j["state"])

            runner = self.dq.DeliveryQueueRunner(
                server=DummyServer(),
                db_path=self.db_path,
                build_fn=fake_build,
                folder_fn=lambda seq: None,
                is_building_folder_fn=lambda folder: False,
                check_available=False,
            )
            job = (await runner.enqueue_jobs(self._base_payload(profile="prores_422_mov")))[0]
            with mock.patch.object(self.dq, "claim_next_queued_job", side_effect=racing_claim):
                await runner.start_queue()
                await runner.wait_idle(timeout=5.0)
            final = self.dq.get_job(job["id"], db_path=self.db_path)
            self.assertEqual(final["state"], "cancelled")
            self.assertNotIn("running", emitted_states)

        asyncio.run(_run())
        self.assertEqual(build_calls["count"], 0)

    def test_default_build_fn_forwards_build_cancel_event_and_unique_filename(self) -> None:
        from unittest import mock

        captured: dict[str, object] = {}

        def fake_request_video_build(body, *, managed_owner=None, cancelled=None, build_cancel=None, unique_filename=False):
            captured["body"] = body
            captured["cancelled"] = cancelled
            captured["build_cancel"] = build_cancel
            captured["unique_filename"] = unique_filename
            return {"ok": True}

        fake_timeline_node = types.SimpleNamespace(request_video_build=fake_request_video_build)
        ev = threading.Event()
        with mock.patch.dict(sys.modules, {"h3_continuity.timeline_node": fake_timeline_node}):
            res = self.dq._default_build_fn({"name": "seq_alpha"}, cancelled=ev)

        self.assertEqual(res, {"ok": True})
        self.assertIs(captured["cancelled"], ev)
        self.assertIs(captured["build_cancel"], ev)
        self.assertTrue(captured["unique_filename"])

    def test_queued_draft_default_mp4_returns_unique_filename_not_mutable_full(self) -> None:
        import contextlib
        from unittest import mock

        extra = {}
        for sub in (
            "media",
            "store",
            "stacks",
            "audio_tracks",
            "bridges",
            "color",
            "sequence_mastering",
            "subtitles",
            "timeline",
            "takes",
            "run_record",
            "context_noise",
            "continuous_decode",
            "chunked_encode",
            "imported_videos",
            "audio_halo",
            "timeline_api",
            "timeline_api.service",
        ):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: {  # type: ignore[attr-defined]
            "is_default_mp4": True,
            "extension": ".mp4",
            "crf": default_crf,
        }
        media_stub.delivery_fingerprint_key = lambda spec: "default"  # type: ignore[attr-defined]

        def fake_build_full_video(dest, windows, audio, crf, stage_only=False, **kwargs):
            tmp = kwargs["temporary"]
            with open(tmp, "wb") as fh:
                fh.write(b"draft-bytes")
            return tmp, ""

        @contextlib.contextmanager
        def fake_staged_replace(staged, dest_path):
            os.replace(staged, dest_path)
            yield dest_path, ""

        media_stub.build_full_video = fake_build_full_video  # type: ignore[attr-defined]
        media_stub.staged_replace = fake_staged_replace  # type: ignore[attr-defined]

        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.is_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_video_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_audio_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.options_match = lambda a, b: True  # type: ignore[attr-defined]

        seq_folder = os.path.join(self._tmpdir.name, "seq_draft_q")
        os.makedirs(seq_folder, exist_ok=True)
        mutable_full = os.path.join(seq_folder, "seq_draft_q_full.mp4")
        with open(mutable_full, "wb") as fh:
            fh.write(b"mutable-full")

        manifest_state = {
            "segments": [{"index": 1}],
            "full_video": {"file": "seq_draft_q_full.mp4", "sources": "aaaaaaaa11111111"},
        }
        store_stub = extra["h3_continuity.store"]
        store_stub.load_manifest = lambda folder: dict(manifest_state)  # type: ignore[attr-defined]
        store_stub.write_manifest = lambda folder, data: manifest_state.update(data)  # type: ignore[attr-defined]
        store_stub.full_video_fingerprint = lambda *a, **kw: "aaaaaaaa11111111"  # type: ignore[attr-defined]
        store_stub.current_full_video = lambda *a, **kw: manifest_state.get("full_video")  # type: ignore[attr-defined]

        nodes_mod = self._load_isolated_module("_test_nodes_draft_unique", "h3_continuity/nodes.py", extra)

        def make_draft_plan(*, unique_filename: bool):
            return {
                "folder": seq_folder,
                "name": "seq_draft_q",
                "manifest": manifest_state,
                "segments": [{"index": 1}],
                "bridges": [],
                "sources": (),
                "fingerprint": "aaaaaaaa11111111",
                "master_fingerprint": "aaaaaaaa11111111",
                "build_fingerprint": "aaaaaaaa11111111",
                "kind": "draft",
                "unique_filename": unique_filename,
                "delivery": {"is_default_mp4": True, "extension": ".mp4", "crf": 18},
                "windows": [],
                "audio": None,
                "crf": 18,
                "heard": "",
                "timeline": object(),
            }

        with mock.patch.dict(
            sys.modules,
            {"h3_continuity.sequence_mastering": sm_stub, "h3_continuity.subtitles": extra["h3_continuity.subtitles"]},
            clear=False,
        ), mock.patch.object(self.studio_db, "db_path", return_value=self.db_path):
            # Queued draft (unique_filename=True) must NOT return mutable seq_draft_q_full.mp4
            note_queued = nodes_mod._finish_full_video(make_draft_plan(unique_filename=True))
            self.assertIn("seq_draft_q_draft_aaaaaaaa.mp4", note_queued)
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, "seq_draft_q_draft_aaaaaaaa.mp4")))

            # Interactive draft (unique_filename=False) still reuses current full_video
            note_interactive = nodes_mod._finish_full_video(make_draft_plan(unique_filename=False))
            self.assertIn("seq_draft_q_full.mp4", note_interactive)

    def test_track_output_ensure_preserves_pinned_video_on_stale_discard_and_trailing_slash(self) -> None:
        from unittest import mock

        extra = {}
        for sub in ("media", "store", "stacks", "audio_tracks", "bridges", "color", "sequence_mastering", "timeline", "takes"):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.options_match = lambda a, b: True  # type: ignore[attr-defined]
        sm_stub.cache_tag = lambda key, opts: key  # type: ignore[attr-defined]

        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: {  # type: ignore[attr-defined]
            "is_default_mp4": False,
            "extension": ".mov",
            "crf": None,
        }

        seq_folder = os.path.join(self._tmpdir.name, "seq_stale_pin")
        os.makedirs(seq_folder, exist_ok=True)
        pinned_video = "tracks@pinned11111111.mov"
        unpinned_video = "tracks@unpinned222222.mov"
        with open(os.path.join(seq_folder, pinned_video), "wb") as fh:
            fh.write(b"pinned-video")
        with open(os.path.join(seq_folder, unpinned_video), "wb") as fh:
            fh.write(b"unpinned-video")

        # Pin pinned_video in SQLite as succeeded
        j1 = self.dq.enqueue_jobs(self._base_payload(name="seq_stale_pin", profile="prores_422_mov"), check_available=False, db_path=self.db_path)[0]
        self.dq.complete_job(
            j1["id"],
            state="succeeded",
            output={"kind": "delivery", "file": {"filename": pinned_video}},
            db_path=self.db_path,
        )

        store_stub = extra["h3_continuity.store"]
        store_stub.load_manifest = lambda folder: {"segments": []}  # type: ignore[attr-defined]
        store_stub.write_manifest = lambda folder, data: None  # type: ignore[attr-defined]

        nodes_stub = types.ModuleType("h3_continuity.nodes")
        import contextlib

        @contextlib.contextmanager
        def noop_lock(_folder):
            yield

        nodes_stub.sequence_lock = noop_lock  # type: ignore[attr-defined]
        nodes_stub._notify = lambda _name: None  # type: ignore[attr-defined]

        to_mod = self._load_isolated_module("_test_to_stale_pin", "h3_continuity/track_output.py", extra)

        # Verify discard_superseded with trailing slash still keeps pinned_video
        with mock.patch.object(self.studio_db, "db_path", return_value=self.db_path):
            to_mod.discard_superseded(seq_folder + os.sep, {})
        self.assertTrue(os.path.isfile(os.path.join(seq_folder, pinned_video)))
        self.assertFalse(os.path.exists(os.path.join(seq_folder, unpinned_video)))

        # Verify ensure() stale discard does NOT delete pinned_video, while deleting an unpinned stale video
        with open(os.path.join(seq_folder, unpinned_video), "wb") as fh:
            fh.write(b"unpinned-video-2")

        fp_calls = {"n": 0}

        def changing_fp(*args, **kwargs):
            fp_calls["n"] += 1
            return "fp_initial" if fp_calls["n"] % 2 == 1 else "fp_changed"

        with mock.patch.dict(sys.modules, {"h3_continuity.nodes": nodes_stub}, clear=False), mock.patch.object(
            self.studio_db, "db_path", return_value=self.db_path
        ), mock.patch.object(to_mod, "fingerprint", side_effect=changing_fp):
            # Case A: stale discard matches a pinned video -> must NOT delete it
            with mock.patch.object(to_mod, "build", return_value=({"file": pinned_video, "sources": "fp_initial"}, "")):
                to_mod.ensure(
                    seq_folder,
                    "seq_stale_pin",
                    object(),
                    {"segments": []},
                    18,
                    mode="full",
                    make=True,
                    quality="master",
                    delivery={"is_default_mp4": False, "extension": ".mov", "crf": None},
                )
                for _ in range(200):
                    if not to_mod.delivery_state(seq_folder)["building"]:
                        break
                    time.sleep(0.01)
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, pinned_video)))

            # Case B: stale discard is unpinned -> deleted
            to_mod._JOBS.clear()
            with mock.patch.object(to_mod, "build", return_value=({"file": unpinned_video, "sources": "fp_initial"}, "")):
                to_mod.ensure(
                    seq_folder,
                    "seq_stale_pin",
                    object(),
                    {"segments": []},
                    18,
                    mode="full",
                    make=True,
                    quality="master",
                    delivery={"is_default_mp4": False, "extension": ".mov", "crf": None},
                )
                for _ in range(200):
                    if not to_mod.delivery_state(seq_folder)["building"]:
                        break
                    time.sleep(0.01)
            self.assertFalse(os.path.exists(os.path.join(seq_folder, unpinned_video)))

    def test_mid_encode_cancel_cleans_unrecorded_stems_subtitles_and_video_respecting_pinned(self) -> None:
        import contextlib
        from unittest import mock

        class RequestCancelled(Exception):
            pass

        extra = {}
        for sub in (
            "media",
            "store",
            "stacks",
            "audio_tracks",
            "bridges",
            "color",
            "sequence_mastering",
            "subtitles",
            "timeline",
            "takes",
            "run_record",
            "context_noise",
            "continuous_decode",
            "chunked_encode",
            "imported_videos",
            "audio_halo",
            "timeline_api",
            "timeline_api.service",
        ):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        extra["h3_continuity.takes"].RequestCancelled = RequestCancelled  # type: ignore[attr-defined]
        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.is_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_video_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.is_audio_active = lambda opts: False  # type: ignore[attr-defined]
        sm_stub.options_match = lambda a, b: True  # type: ignore[attr-defined]
        sm_stub.cache_tag = lambda key, opts: key  # type: ignore[attr-defined]

        seq_folder = os.path.join(self._tmpdir.name, "seq_cancel_sidecars")
        os.makedirs(seq_folder, exist_ok=True)

        # Pin one stem and one track video to ensure cancel cleanup respects pinned outputs
        pinned_stem = "seq_cancel_sidecars_dddddddd_stem_pinned.wav"
        unpinned_stem = "seq_cancel_sidecars_dddddddd_stem_mix.wav"
        unpinned_srt = "seq_cancel_sidecars_dddddddd.srt"
        j_pin = self.dq.enqueue_jobs(self._base_payload(name="seq_cancel_sidecars"), check_available=False, db_path=self.db_path)[0]
        self.dq.complete_job(
            j_pin["id"],
            state="succeeded",
            output={
                "kind": "delivery",
                "file": {"filename": "tracks@pinned_keep.mov"},
                "stems": [{"file": pinned_stem}],
            },
            db_path=self.db_path,
        )

        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: spec or {  # type: ignore[attr-defined]
            "is_default_mp4": False,
            "extension": ".mov",
            "crf": None,
        }
        media_stub.delivery_fingerprint_key = lambda spec: "custom"  # type: ignore[attr-defined]

        def fake_export_stems(folder, prefix, **kwargs):
            out = []
            for fname in (pinned_stem, unpinned_stem):
                fpath = os.path.join(folder, fname)
                with open(fpath, "wb") as fh:
                    fh.write(b"stem")
                out.append({"file": fname, "path": fpath, "role": "mix"})
            return out

        def fake_build_full_video(dest, windows, audio, crf, stage_only=False, **kwargs):
            tmp = kwargs["temporary"]
            with open(tmp, "wb") as fh:
                fh.write(b"staged")
            return tmp, ""

        media_stub.export_audio_stems = fake_export_stems  # type: ignore[attr-defined]
        media_stub.build_full_video = fake_build_full_video  # type: ignore[attr-defined]

        cancel_after_subs = {"trigger": False}

        def fake_export_subtitles(folder, prefix, timeline, spec, **kwargs):
            fpath = os.path.join(folder, unpinned_srt)
            with open(fpath, "wb") as fh:
                fh.write(b"1\n00:00:00,000 --> 00:00:01,000\nhi\n")
            cancel_after_subs["trigger"] = True
            return [{"file": unpinned_srt, "path": fpath, "format": "srt"}]

        sub_stub = extra["h3_continuity.subtitles"]
        sub_stub.make_burn_in_renderer = lambda *a, **kw: None  # type: ignore[attr-defined]
        sub_stub.export_delivery_subtitles = fake_export_subtitles  # type: ignore[attr-defined]

        store_stub = extra["h3_continuity.store"]
        store_stub.load_manifest = lambda folder: {"segments": []}  # type: ignore[attr-defined]

        nodes_mod = self._load_isolated_module("_test_nodes_cancel_sc", "h3_continuity/nodes.py", extra)
        to_mod = self._load_isolated_module("_test_to_cancel_sc", "h3_continuity/track_output.py", extra)

        def check_cancel_nodes():
            if cancel_after_subs["trigger"]:
                raise RequestCancelled()

        plan = {
            "folder": seq_folder,
            "name": "seq_cancel_sidecars",
            "manifest": {"segments": [{"index": 1}]},
            "segments": [{"index": 1}],
            "bridges": [],
            "sources": (),
            "fingerprint": "dddddddd11111111",
            "build_fingerprint": "dddddddd11111111",
            "kind": "delivery",
            "unique_filename": True,
            "delivery": {
                "is_default_mp4": False,
                "profile": "prores_422_mov",
                "extension": ".mov",
                "crf": None,
                "export_stems": True,
                "export_subtitles": True,
            },
            "windows": [],
            "audio": None,
            "crf": 18,
            "heard": "",
            "timeline": object(),
            "check_cancel": check_cancel_nodes,
        }

        import h3_continuity.subtitles as real_subtitles

        with mock.patch.dict(
            sys.modules,
            {
                "h3_continuity.sequence_mastering": sm_stub,
                "h3_continuity.subtitles": sub_stub,
                "h3_continuity.takes": extra["h3_continuity.takes"],
                "h3_continuity.nodes": nodes_mod,
            },
            clear=False,
        ), mock.patch.object(
            real_subtitles, "export_delivery_subtitles", side_effect=fake_export_subtitles
        ), mock.patch.object(
            real_subtitles, "make_burn_in_renderer", return_value=None
        ), mock.patch.object(self.studio_db, "db_path", return_value=self.db_path):
            with self.assertRaises(RequestCancelled):
                nodes_mod._finish_full_video(plan)

            # Unpinned stem, subtitle, and temp staged file must be removed; pinned stem preserved!
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, pinned_stem)))
            self.assertFalse(os.path.exists(os.path.join(seq_folder, unpinned_stem)))
            self.assertFalse(os.path.exists(os.path.join(seq_folder, unpinned_srt)))
            self.assertFalse(any(f.endswith(".tmp.mov") for f in os.listdir(seq_folder)))

            # Now verify track_output.ensure cleans up unrecorded video/stems/subtitles if cancelled right after build()
            to_vid = "tracks@cancel_after_build.mov"
            to_stem = "seq_cancel_sidecars_tracks_12345678_stem_mix.wav"
            to_srt = "seq_cancel_sidecars_tracks_12345678.srt"
            to_cancel_flag = {"set": False}

            def fake_to_build(*args, **kwargs):
                for fname in (to_vid, to_stem, to_srt):
                    with open(os.path.join(seq_folder, fname), "wb") as fh:
                        fh.write(b"data")
                to_cancel_flag["set"] = True
                return {
                    "file": to_vid,
                    "sources": "12345678abcdef00",
                    "stems": [{"file": to_stem}, {"file": pinned_stem}],
                    "subtitles": [{"file": to_srt}],
                }, ""

            def to_check_cancel():
                if to_cancel_flag["set"]:
                    raise RequestCancelled()

            with mock.patch.object(to_mod, "fingerprint", return_value="12345678abcdef00"), mock.patch.object(
                to_mod, "build", side_effect=fake_to_build
            ):
                to_mod.ensure(
                    seq_folder,
                    "seq_cancel_sidecars",
                    object(),
                    {"segments": []},
                    18,
                    mode="full",
                    make=True,
                    quality="master",
                    delivery={"is_default_mp4": False, "extension": ".mov", "crf": None},
                    check_cancel=to_check_cancel,
                )
                for _ in range(200):
                    if not to_mod.delivery_state(seq_folder)["building"]:
                        break
                    time.sleep(0.01)

            self.assertFalse(os.path.exists(os.path.join(seq_folder, to_vid)))
            self.assertFalse(os.path.exists(os.path.join(seq_folder, to_stem)))
            self.assertFalse(os.path.exists(os.path.join(seq_folder, to_srt)))
            self.assertTrue(os.path.isfile(os.path.join(seq_folder, pinned_stem)))

    def test_track_output_cancel_pops_jobs_by_thread_identity_not_build_key(self) -> None:
        from unittest import mock

        class RequestCancelled(Exception):
            pass

        extra = {}
        for sub in ("media", "store", "stacks", "audio_tracks", "bridges", "color", "sequence_mastering", "timeline", "takes"):
            fq = f"h3_continuity.{sub}"
            extra[fq] = types.ModuleType(fq)

        extra["h3_continuity.takes"].RequestCancelled = RequestCancelled  # type: ignore[attr-defined]
        sm_stub = extra["h3_continuity.sequence_mastering"]
        sm_stub.normalize_options = lambda opts=None, **kw: {}  # type: ignore[attr-defined]
        sm_stub.cache_tag = lambda key, opts: key  # type: ignore[attr-defined]
        media_stub = extra["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda spec, default_crf=18, check_available=False: {  # type: ignore[attr-defined]
            "is_default_mp4": False,
            "extension": ".mov",
            "crf": None,
        }
        nodes_stub = types.ModuleType("h3_continuity.nodes")
        nodes_stub._notify = lambda _name: None  # type: ignore[attr-defined]

        to_mod = self._load_isolated_module("_test_to_tid", "h3_continuity/track_output.py", extra)
        seq_folder = os.path.join(self._tmpdir.name, "seq_tid")
        os.makedirs(seq_folder, exist_ok=True)

        entered = threading.Event()
        release_cancel = threading.Event()

        def fake_build(*args, **kwargs):
            entered.set()
            release_cancel.wait(timeout=3.0)
            raise RequestCancelled()

        retry_ev = threading.Event()
        retry_thread = threading.Thread(target=retry_ev.wait, daemon=True)
        retry_thread.start()
        try:
            with mock.patch.dict(
                sys.modules,
                {"h3_continuity.takes": extra["h3_continuity.takes"], "h3_continuity.nodes": nodes_stub},
                clear=False,
            ), mock.patch.object(to_mod, "fingerprint", return_value="samekey123456789"), mock.patch.object(
                to_mod, "build", side_effect=fake_build
            ):
                to_mod.ensure(
                    seq_folder,
                    "seq_tid",
                    object(),
                    {"segments": []},
                    18,
                    mode="full",
                    make=True,
                    quality="master",
                    delivery={"is_default_mp4": False, "extension": ".mov", "crf": None},
                )
                self.assertTrue(entered.wait(timeout=3.0))
                job_key = (os.path.normcase(seq_folder), "full", "delivery:samekey12345")
                # Simulate a newly started retry thread taking over _JOBS[job_key] with the SAME build_key
                with to_mod._LOCK:
                    old_thread = to_mod._JOBS[job_key]["thread"]
                    to_mod._JOBS[job_key] = {"key": "samekey123456789", "thread": retry_thread}
                release_cancel.set()
                old_thread.join(timeout=3.0)
                # The cancelled old thread must NOT have evicted retry_thread's live entry!
                with to_mod._LOCK:
                    self.assertIs(to_mod._JOBS.get(job_key, {}).get("thread"), retry_thread)
        finally:
            retry_ev.set()
            retry_thread.join(timeout=2.0)

    def test_execute_one_job_sync_wait_loop_exits_promptly_on_cancel(self) -> None:
        wait_calls = {"count": 0}
        cancel_ev = threading.Event()

        def fake_wait(_folder, _timeout):
            wait_calls["count"] += 1
            cancel_ev.set()

        runner = self.dq.DeliveryQueueRunner(
            db_path=self.db_path,
            build_fn=lambda body, cancelled=None: {"ok": True, "delivery_video": {"building": True}},
            folder_fn=lambda seq: "/tmp/fake_seq_wait",
            is_building_folder_fn=lambda folder: True,
            wait_fn=fake_wait,
            check_available=False,
            cancel_exit_timeout=0.2,
        )
        # First pre-build check is skipped by having is_building_folder_fn return False once,
        # then True while building, and False once cancel_ev is observed by the background encode.
        calls = {"n": 0}

        def building_after_start(_folder):
            calls["n"] += 1
            if calls["n"] == 1:
                return False
            return not (cancel_ev.is_set() and calls["n"] > 3)

        runner._is_building_folder_fn = building_after_start
        job = {"id": "j-wait", "sequence": "seq_wait", "request": {"name": "seq_wait"}, "delivery_spec": {"is_default_mp4": False}}
        state, output, err = runner._execute_one_job_sync(job, cancel_ev)
        self.assertEqual(state, "cancelled")
        self.assertIsNone(output)
        self.assertEqual(err, "")
        self.assertEqual(wait_calls["count"], 1)

    def test_list_jobs_uses_covering_index_and_omits_request_json(self) -> None:
        self.dq.enqueue_jobs(
            self._base_payload(name="seq_alpha", profile="prores_422_hq_mov"),
            check_available=False,
            db_path=self.db_path,
        )
        self.dq.enqueue_jobs(
            self._base_payload(name="seq_beta", profile="h264_mp4"),
            check_available=False,
            db_path=self.db_path,
        )

        with self.studio_db.connect(self.db_path) as db:
            for kwargs in ({}, {"sequence": "seq_alpha"}):
                sql, params = self.dq._build_list_jobs_query(**kwargs)
                plan_rows = db.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
                plan_details = " | ".join(str(row["detail"]) for row in plan_rows)
                self.assertIn(
                    "USING COVERING INDEX idx_delivery_queue_summary",
                    plan_details,
                    f"Expected covering index for list_jobs({kwargs}), got: {plan_details}",
                )

        all_jobs = self.dq.list_jobs(db_path=self.db_path)
        self.assertEqual(len(all_jobs), 2)
        expected_keys = {
            "id",
            "sequence",
            "state",
            "quality",
            "delivery_spec",
            "output",
            "error",
            "cancel_requested",
            "created",
            "updated",
            "started",
            "finished",
        }
        for job in all_jobs:
            self.assertEqual(set(job.keys()), expected_keys)
            self.assertNotIn("request", job)

        job_id = all_jobs[0]["id"]
        summary_only = self.dq.get_job(job_id, include_request=False, db_path=self.db_path)
        self.assertEqual(summary_only, all_jobs[0])
        self.assertNotIn("request", summary_only)

        with_request = self.dq.get_job(job_id, include_request=True, db_path=self.db_path)
        self.assertIsNotNone(with_request)
        self.assertEqual(with_request["request"]["name"], all_jobs[0]["sequence"])
        self.assertIn("timeline", with_request["request"])

        claimed = self.dq.claim_next_queued_job(sequence="seq_alpha", db_path=self.db_path)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["state"], "running")
        self.assertEqual(claimed["request"]["name"], "seq_alpha")
        self.assertEqual(claimed["request"]["profile"], "prores_422_hq_mov")

    def test_ensure_schema_creates_delivery_queue_summary_index_idempotently(self) -> None:
        real_path = self.studio_db._canonical_path(self.db_path)
        with self.studio_db.transaction(self.db_path) as db:
            db.execute("DROP INDEX IF EXISTS idx_delivery_queue_summary")
            indexes_before = {
                row["name"]
                for row in db.execute("PRAGMA index_list(delivery_queue_jobs)").fetchall()
            }
            self.assertNotIn("idx_delivery_queue_summary", indexes_before)

        # Simulate reopening a pre-existing database without the covering index, then re-running idempotently.
        self.studio_db._SCHEMA_READY.discard(real_path)
        self.studio_db._ensure_schema(self.db_path, real_path)
        self.studio_db._SCHEMA_READY.discard(real_path)
        self.studio_db._ensure_schema(self.db_path, real_path)

        with self.studio_db.connect(self.db_path) as db:
            idx_cols = [
                row["name"]
                for row in db.execute("PRAGMA index_info(idx_delivery_queue_summary)").fetchall()
            ]
        self.assertEqual(
            idx_cols,
            [
                "sequence",
                "state",
                "created",
                "updated",
                "finished",
                "id",
                "quality",
                "delivery_spec_json",
                "output_json",
                "error",
                "cancel_requested",
                "started",
            ],
        )


if __name__ == "__main__":
    unittest.main()
