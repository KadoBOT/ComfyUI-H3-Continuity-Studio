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

    def test_default_build_fn_forwards_build_cancel_event(self) -> None:
        from unittest import mock

        captured: dict[str, object] = {}

        def fake_request_video_build(body, *, managed_owner=None, cancelled=None, build_cancel=None):
            captured["body"] = body
            captured["cancelled"] = cancelled
            captured["build_cancel"] = build_cancel
            return {"ok": True}

        fake_timeline_node = types.SimpleNamespace(request_video_build=fake_request_video_build)
        ev = threading.Event()
        with mock.patch.dict(sys.modules, {"h3_continuity.timeline_node": fake_timeline_node}):
            res = self.dq._default_build_fn({"name": "seq_alpha"}, cancelled=ev)

        self.assertEqual(res, {"ok": True})
        self.assertIs(captured["cancelled"], ev)
        self.assertIs(captured["build_cancel"], ev)


if __name__ == "__main__":
    unittest.main()
