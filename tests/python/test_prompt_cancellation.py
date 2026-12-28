"""Unit tests for the shared prompt cancellation helper and all three subsystem callers."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

if os.environ.get("COMFY_ROOT"):
    from tests.continuity_support import enable_comfy_cpu

    enable_comfy_cpu()

from h3_continuity import interrupt, story_inputs

REPO_ROOT = Path(__file__).resolve().parents[2]


class _TrackingLock:
    def __init__(self):
        self._lock = threading.RLock()
        self.held = False
        self.enter_count = 0
        self.exit_count = 0

    def __enter__(self):
        self._lock.acquire()
        self.held = True
        self.enter_count += 1
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.held = False
        self.exit_count += 1
        self._lock.release()
        return False


class _LegacyPromptQueue:
    """Mock ComfyUI PromptQueue from an older build lacking `interrupt_if_running`."""

    def __init__(self, *, running=None, pending=None, with_mutex=True):
        if with_mutex:
            self.mutex = _TrackingLock()
        self.running = list(running or [])
        self.pending = list(pending or [])
        self.deleted_ids = []
        self.read_while_locked = []

    def delete_queue_item(self, predicate):
        kept = []
        removed = False
        for row in self.pending:
            if not removed and predicate(row):
                self.deleted_ids.append(row[1])
                removed = True
            else:
                kept.append(row)
        self.pending = kept
        return removed

    def get_current_queue_volatile(self):
        if hasattr(self, "mutex") and isinstance(self.mutex, _TrackingLock):
            self.read_while_locked.append(self.mutex.held)
        return list(self.running), list(self.pending)


class _ModernPromptQueue(_LegacyPromptQueue):
    """Mock ComfyUI PromptQueue exposing `interrupt_if_running`."""

    def __init__(self, *, running=None, pending=None, with_mutex=True):
        super().__init__(running=running, pending=pending, with_mutex=with_mutex)
        self.interrupt_calls = []

    def interrupt_if_running(self, prompt_id):
        self.interrupt_calls.append(prompt_id)
        for row in self.running:
            if isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id:
                return True
        return False


def _load_module_isolated(module_name: str, rel_path: str, stub_modules: dict[str, types.ModuleType]):
    """Load a module directly from disk with temporary sys.modules stubs when ComfyUI/deps are absent."""
    try:
        __import__(module_name)
        return sys.modules[module_name]
    except ImportError:
        pass

    package_name = module_name.rsplit(".", 1)[0]
    injected = dict(stub_modules)
    if package_name not in sys.modules and package_name not in injected:
        pkg = types.ModuleType(package_name)
        pkg.__path__ = [str(REPO_ROOT / package_name.replace(".", "/"))]
        injected[package_name] = pkg

    # Ensure parent package exists if nested (e.g., h3_continuity.timeline_api)
    parts = package_name.split(".")
    for idx in range(1, len(parts)):
        parent = ".".join(parts[:idx])
        if parent not in sys.modules and parent not in injected:
            p = types.ModuleType(parent)
            p.__path__ = [str(REPO_ROOT / "/".join(parts[:idx]))]
            injected[parent] = p

    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(module_name, path)
    mod = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, injected):
        sys.modules[module_name] = mod
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.modules.pop(module_name, None)
    return mod


def _load_story_vram():
    stubs = {}
    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")

        class _ClientError(Exception):
            pass

        aiohttp_mod.ClientError = _ClientError
        stubs["aiohttp"] = aiohttp_mod
    if "folder_paths" not in sys.modules:
        fp_mod = types.ModuleType("folder_paths")
        fp_mod.get_user_directory = lambda: "/tmp"
        fp_mod.get_output_directory = lambda: "/tmp"
        stubs["folder_paths"] = fp_mod
    return _load_module_isolated("h3_continuity.story_vram", "h3_continuity/story_vram.py", stubs)


def _load_timeline_api_modules():
    story_vram_mod = _load_story_vram()
    contracts_stub = types.ModuleType("h3_continuity.timeline_api.contracts")

    class _APIError(Exception):
        def __init__(self, code, message, status=400):
            super().__init__(message)
            self.code = code
            self.status = status

    contracts_stub.APIError = _APIError
    contracts_stub.digest = lambda obj: str(obj)
    contracts_stub.validate = lambda _name, body: body

    service_stub = types.ModuleType("h3_continuity.timeline_api.service")
    service_stub.authorize_sequence = lambda *_a, **_kw: None
    service_stub.sequence_identity = lambda name: name
    service_stub._records_provider = None

    timeline_node_stub = types.ModuleType("h3_continuity.timeline_node")

    stubs = {
        "h3_continuity.story_vram": story_vram_mod,
        "h3_continuity.timeline_node": timeline_node_stub,
        "h3_continuity.timeline_api.contracts": contracts_stub,
        "h3_continuity.timeline_api.service": service_stub,
    }
    native_queue_mod = _load_module_isolated(
        "h3_continuity.timeline_api.native_queue",
        "h3_continuity/timeline_api/native_queue.py",
        stubs,
    )
    jobs_mod = _load_module_isolated(
        "h3_continuity.timeline_api.jobs",
        "h3_continuity/timeline_api/jobs.py",
        stubs,
    )
    return native_queue_mod, jobs_mod


def _load_studio_batches():
    story_vram_mod = _load_story_vram()
    stubs = {
        "h3_continuity.story_vram": story_vram_mod,
        "h3_continuity.batch_plan": types.ModuleType("h3_continuity.batch_plan"),
        "h3_continuity.nodes": types.ModuleType("h3_continuity.nodes"),
        "h3_continuity.project_store": types.ModuleType("h3_continuity.project_store"),
        "h3_continuity.store": types.ModuleType("h3_continuity.store"),
        "h3_continuity.studio_db": types.ModuleType("h3_continuity.studio_db"),
        "h3_continuity.timeline": types.ModuleType("h3_continuity.timeline"),
        "h3_continuity.tracks": types.ModuleType("h3_continuity.tracks"),
    }
    return _load_module_isolated("h3_continuity.studio_batches", "h3_continuity/studio_batches.py", stubs)


class CancelPromptHelperTest(unittest.TestCase):
    def test_pending_prompt_removed_and_skips_interrupt(self):
        queue = _ModernPromptQueue(
            pending=[
                None,
                (),
                ("only-one-item",),
                (1, "p-other", {}, {}, []),
                (2, "p-pending", {}, {}, []),
            ]
        )
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            result = interrupt.cancel_prompt(queue, "p-pending")

        self.assertEqual(result, (True, False))
        self.assertTrue(result.removed)
        self.assertFalse(result.interrupted)
        self.assertEqual(queue.deleted_ids, ["p-pending"])
        self.assertEqual(queue.interrupt_calls, [])
        nodes_mod.interrupt_processing.assert_not_called()

    def test_running_prompt_interrupted_via_interrupt_if_running(self):
        queue = _ModernPromptQueue(running=[(1, "p-run", {}, {}, [])])
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            result = interrupt.cancel_prompt(queue, "p-run")
            miss = interrupt.cancel_prompt(queue, "p-missing")

        self.assertEqual(result, (False, True))
        self.assertEqual(miss, (False, False))
        self.assertEqual(queue.interrupt_calls, ["p-run", "p-missing"])
        nodes_mod.interrupt_processing.assert_not_called()

    def test_running_prompt_interrupted_via_mutex_guarded_fallback(self):
        queue = _LegacyPromptQueue(running=[(1, "p-run", {}, {}, [])], with_mutex=True)
        nodes_mod = types.ModuleType("nodes")
        called_while_locked = []

        def _interrupt_processing():
            called_while_locked.append(queue.mutex.held)

        nodes_mod.interrupt_processing = mock.Mock(side_effect=_interrupt_processing)

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            result = interrupt.cancel_prompt(queue, "p-run")

        self.assertEqual(result, (False, True))
        self.assertEqual(queue.mutex.enter_count, 1)
        self.assertEqual(queue.mutex.exit_count, 1)
        self.assertEqual(queue.read_while_locked, [True])
        self.assertEqual(called_while_locked, [True])
        nodes_mod.interrupt_processing.assert_called_once()

    def test_fallback_works_without_mutex_and_when_interrupt_if_running_not_callable(self):
        queue = _LegacyPromptQueue(running=[(1, "p-run", {}, {}, [])], with_mutex=False)
        queue.interrupt_if_running = None
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            result = interrupt.cancel_prompt(queue, "p-run")

        self.assertEqual(result, (False, True))
        nodes_mod.interrupt_processing.assert_called_once()

    def test_non_sole_or_non_matching_running_prompt_left_untouched(self):
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        cases = [
            # Multiple running prompts: must not call global interrupt_processing()
            [(1, "p-run", {}, {}, []), (2, "p-other", {}, {}, [])],
            # Sole running prompt belongs to another ID
            [(1, "p-other", {}, {}, [])],
            # No running prompts
            [],
            # Malformed running row
            [("too-short",)],
        ]

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            for running in cases:
                queue = _LegacyPromptQueue(running=running, with_mutex=True)
                result = interrupt.cancel_prompt(queue, "p-run")
                self.assertEqual(result, (False, False), f"expected untouched for running={running!r}")

        nodes_mod.interrupt_processing.assert_not_called()

    def test_invalid_inputs_and_missing_nodes_module(self):
        queue = _LegacyPromptQueue(running=[(1, "p-run", {}, {}, [])])
        self.assertEqual(interrupt.cancel_prompt(None, "p-run"), (False, False))
        self.assertEqual(interrupt.cancel_prompt(queue, ""), (False, False))
        self.assertEqual(interrupt.cancel_prompt(queue, None), (False, False))

        orig_import = __import__

        def _block_nodes(name, *args, **kwargs):
            if name == "nodes":
                raise ImportError("no ComfyUI nodes module")
            return orig_import(name, *args, **kwargs)

        with mock.patch.dict(sys.modules, {"nodes": None}), mock.patch(
            "builtins.__import__", side_effect=_block_nodes
        ):
            self.assertEqual(interrupt.cancel_prompt(queue, "p-run"), (False, False))


class NativeQueueAndJobsCancelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.native_queue, cls.jobs = _load_timeline_api_modules()

    def test_native_queue_cancel_triggers_fallback_and_returns_false_for_running(self):
        legacy_queue = _LegacyPromptQueue(running=[(1, "p-run", {}, {}, [])])
        instance = types.SimpleNamespace(prompt_queue=legacy_queue)
        nq = self.native_queue.NativeQueue.__new__(self.native_queue.NativeQueue)
        nq.instance = instance

        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            removed = nq.cancel("p-run")

        self.assertFalse(removed)
        nodes_mod.interrupt_processing.assert_called_once()

    def test_native_queue_cancel_returns_true_when_pending_removed(self):
        legacy_queue = _LegacyPromptQueue(pending=[(1, "p-pending", {}, {}, [])])
        instance = types.SimpleNamespace(prompt_queue=legacy_queue)
        nq = self.native_queue.NativeQueue.__new__(self.native_queue.NativeQueue)
        nq.instance = instance

        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            removed = nq.cancel("p-pending")

        self.assertTrue(removed)
        self.assertEqual(legacy_queue.deleted_ids, ["p-pending"])
        nodes_mod.interrupt_processing.assert_not_called()

    def test_jobs_cancel_tick_waits_for_terminal_evidence_after_fallback_interrupt(self):
        legacy_queue = _LegacyPromptQueue(running=[(1, "p-run", {}, {}, [])])
        instance = types.SimpleNamespace(prompt_queue=legacy_queue)
        nq = self.native_queue.NativeQueue.__new__(self.native_queue.NativeQueue)
        nq.instance = instance

        evidence_state = {"state": "running", "prompt_id": "p-run"}
        nq.evidence = lambda _prompt_id, _attempt: dict(evidence_state)

        saved_attempts = []
        state_transitions = []

        class _FakeRecords:
            def save_attempt(self, job_id, unit_id, payload):
                saved_attempts.append((job_id, unit_id, payload))

            def set_job_state(self, job_id, state, error=None):
                state_transitions.append((job_id, state, error))

        jobs_mgr = self.jobs.Jobs(_FakeRecords(), planner=None, native=nq, artifacts=None)
        job = {
            "id": "job-1",
            "state": "running",
            "attempts": [{"id": "att-1", "unit_id": "u-1", "state": "acknowledged", "prompt_id": "p-run"}],
        }

        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        async def _run():
            with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
                # Tick 1: running prompt is interrupted asynchronously; job must remain open
                closed_first = await jobs_mgr._cancel_tick(job)
                self.assertFalse(closed_first)
                nodes_mod.interrupt_processing.assert_called_once()
                self.assertEqual(state_transitions, [])
                self.assertEqual(saved_attempts, [])

                # Tick 2: ComfyUI records terminal interrupted history -> now job closes as cancelled
                evidence_state["state"] = "failed"
                closed_second = await jobs_mgr._cancel_tick(job)
                self.assertTrue(closed_second)
                self.assertEqual(len(saved_attempts), 1)
                self.assertEqual(saved_attempts[0][2]["state"], "failed")
                self.assertEqual(len(state_transitions), 1)
                self.assertEqual(state_transitions[0][1], "failed")
                self.assertEqual(state_transitions[0][2]["code"], "cancelled")

        asyncio.run(_run())


class StoryWriteCancelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.story_vram = _load_story_vram()

    def tearDown(self):
        self.story_vram.TURNS.clear()

    def test_comfy_cancel_succeeds_without_interrupt_if_running(self):
        legacy_queue = _LegacyPromptQueue(running=[(1, "p-story", {}, {}, [])])
        comfy = self.story_vram.Comfy()
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.object(comfy, "_queue", return_value=legacy_queue), mock.patch.dict(
            sys.modules, {"nodes": nodes_mod}
        ):
            comfy.cancel("p-story")

        nodes_mod.interrupt_processing.assert_called_once()

    def test_end_turn_succeeds_without_interrupt_if_running(self):
        legacy_queue = _LegacyPromptQueue(running=[(1, "p-turn", {}, {}, [])])
        comfy = self.story_vram.Comfy()
        turn = self.story_vram.Turn()
        turn.prompt_id = "p-turn"
        self.story_vram.TURNS["write-1"] = turn

        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.object(comfy, "_queue", return_value=legacy_queue), mock.patch.dict(
            sys.modules, {"nodes": nodes_mod}
        ):
            self.story_vram.end_turn(comfy, "write-1")

        self.assertTrue(turn.over.is_set())
        self.assertNotIn("write-1", self.story_vram.TURNS)
        nodes_mod.interrupt_processing.assert_called_once()

    def test_story_inputs_resolve_cancels_without_attribute_error(self):
        legacy_queue = _LegacyPromptQueue(running=[(1, "p-upstream", {}, {}, [])])
        comfy = self.story_vram.Comfy()
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        snapshot = {"1": {"class_type": "PrimitiveString", "inputs": {"value": "hello"}}}
        linked = {"idea": ["1", 0]}

        async def _fake_queue(_prompt, _outputs, front=True):
            return "p-upstream"

        async def _run():
            with mock.patch.object(comfy, "_queue", return_value=legacy_queue), mock.patch.object(
                comfy, "queue", side_effect=_fake_queue
            ), mock.patch.object(story_inputs, "POLL_SECONDS", 0.01), mock.patch.dict(
                sys.modules, {"nodes": nodes_mod}
            ):
                task = asyncio.create_task(story_inputs.resolve(comfy, snapshot, linked))
                await asyncio.sleep(0.03)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

        asyncio.run(_run())
        nodes_mod.interrupt_processing.assert_called_once()


class StudioBatchesCancelPromptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.studio_batches = _load_studio_batches()

    def test_cancel_prompt_delegates_and_returns_removed_or_interrupted(self):
        nodes_mod = types.ModuleType("nodes")
        nodes_mod.interrupt_processing = mock.Mock()

        with mock.patch.dict(sys.modules, {"nodes": nodes_mod}):
            # 1. Pending prompt removed -> True
            pending_q = _LegacyPromptQueue(pending=[(1, "p-pend", {}, {}, [])])
            self.assertTrue(self.studio_batches.cancel_prompt(types.SimpleNamespace(prompt_queue=pending_q), "p-pend"))
            nodes_mod.interrupt_processing.assert_not_called()

            # 2. Running prompt on modern queue -> True
            modern_q = _ModernPromptQueue(running=[(1, "p-mod", {}, {}, [])])
            self.assertTrue(self.studio_batches.cancel_prompt(types.SimpleNamespace(prompt_queue=modern_q), "p-mod"))
            self.assertEqual(modern_q.interrupt_calls, ["p-mod"])

            # 3. Running prompt on legacy queue (sole owner) -> True
            legacy_q = _LegacyPromptQueue(running=[(1, "p-leg", {}, {}, [])])
            self.assertTrue(self.studio_batches.cancel_prompt(types.SimpleNamespace(prompt_queue=legacy_q), "p-leg"))
            nodes_mod.interrupt_processing.assert_called_once()

            # 4. Non-sole running prompt on legacy queue -> False
            shared_q = _LegacyPromptQueue(running=[(1, "p-leg", {}, {}, []), (2, "p-other", {}, {}, [])])
            self.assertFalse(self.studio_batches.cancel_prompt(types.SimpleNamespace(prompt_queue=shared_q), "p-leg"))
            self.assertEqual(nodes_mod.interrupt_processing.call_count, 1)

            # 5. Guarded invalid inputs -> False
            self.assertFalse(self.studio_batches.cancel_prompt(None, "p-leg"))
            self.assertFalse(self.studio_batches.cancel_prompt(types.SimpleNamespace(), "p-leg"))
            self.assertFalse(self.studio_batches.cancel_prompt(types.SimpleNamespace(prompt_queue=legacy_q), ""))


if __name__ == "__main__":
    unittest.main()
