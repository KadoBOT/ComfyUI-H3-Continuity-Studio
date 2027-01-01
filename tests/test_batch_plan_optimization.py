"""Parity and performance regression tests for batch_plan pre-indexed worklist closure."""

from __future__ import annotations

import ast
import heapq
import random
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_batch_plan_symbols():
    """Load batch_plan functions directly, falling back to AST exec when torch/safetensors are absent."""
    try:
        from h3_continuity import batch_plan

        return {
            "resolve_steps": batch_plan.resolve_steps,
            "_build_memory_loop_dependents_map": batch_plan._build_memory_loop_dependents_map,
            "_memory_loop_dependents": batch_plan._memory_loop_dependents,
            "_safe_chain": batch_plan._safe_chain,
            "module": batch_plan,
        }
    except ImportError:
        src = (ROOT / "h3_continuity" / "batch_plan.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        wanted = {
            "_safe_chain",
            "_build_memory_loop_dependents_map",
            "_memory_loop_dependents",
            "resolve_steps",
        }
        ns = {
            "heapq": heapq,
            "_AUTO_LAYER_STATUSES": frozenset(("pending", "waiting", "next")),
        }
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in wanted:
                exec(compile(ast.Module(body=[node], type_ignores=[]), "batch_plan.py", "exec"), ns)
        ns["module"] = None
        return ns


_BP = _load_batch_plan_symbols()


def _reference_resolve_steps(
    order: list[str],
    box_meta: dict[str, dict],
    layers_meta: list[dict],
    bridges_meta: list[dict],
    selected_outdated,
    *,
    selectable_done: bool = False,
    include_rendered_bridges: bool = False,
) -> dict:
    """Reference fixed-point closure implementation matching original resolve_steps() semantics."""
    selected = set(selected_outdated or ())

    def expand(seed_boxes: set[str], *, include_soft: bool = True):
        included = set(seed_boxes)
        hard_reasons: dict[str, dict] = {}
        auto_deps: dict[str, dict] = {}
        changed = True
        while changed:
            changed = False
            for box_id in order:
                if box_id not in included:
                    continue
                meta = box_meta.get(box_id)
                if not meta:
                    continue
                if meta.get("incompatible_rebuild"):
                    for dep_id in meta.get("required_continuations", ()):
                        if dep_id not in box_meta:
                            continue
                        hard_reasons.setdefault(dep_id, {
                            "direction": "downstream",
                            "caused_by_id": box_id,
                            "caused_by_number": meta["number"],
                            "reason": meta.get("incompatible_reason", ""),
                        })
                        if dep_id not in included:
                            included.add(dep_id)
                            changed = True
                for pre in meta.get("upstream_prerequisites", ()):
                    pre_id = pre["id"]
                    if pre_id not in box_meta:
                        continue
                    hard_reasons.setdefault(pre_id, {
                        "direction": "upstream",
                        "caused_by_id": box_id,
                        "caused_by_number": meta["number"],
                        "reason": pre.get("reason", ""),
                    })
                    if pre_id not in included:
                        included.add(pre_id)
                        changed = True
                if include_soft and not selectable_done:
                    for dep in meta.get("memory_loop_dependents", ()):
                        dep_id = dep["id"]
                        dep_meta = box_meta.get(dep_id)
                        if not dep_meta or dep_meta.get("status") != "done":
                            continue
                        auto_deps.setdefault(dep_id, {
                            "caused_by_id": box_id,
                            "caused_by_number": meta["number"],
                            "kind": dep.get("kind", ""),
                            "reason": dep.get("reason", ""),
                        })
                        if dep_id not in included:
                            included.add(dep_id)
                            changed = True
        return included, hard_reasons, auto_deps

    unrendered_seeds = {box_id for box_id, meta in box_meta.items() if meta.get("status") == "pending"}
    user_selected_boxes = {
        box_id for box_id, meta in box_meta.items()
        if meta.get("status") in ("outdated", "done") and f"box:{box_id}" in selected
    }
    included_boxes, full_hard, full_auto = expand(unrendered_seeds | user_selected_boxes)
    unrendered_inc, _, _ = expand(unrendered_seeds, include_soft=True)
    reach: dict[str, set[str]] = {}

    def mutual_group_for(box_id: str) -> list[str]:
        if box_id not in user_selected_boxes:
            return []
        if not reach:
            for sid in user_selected_boxes:
                reach[sid], _, _ = expand({sid}, include_soft=True)
        group = [
            other_id for other_id in order
            if other_id in user_selected_boxes
            and box_id in reach[other_id]
            and other_id in reach[box_id]
        ]
        return group if len(group) >= 2 else []

    locked_required: dict[str, dict] = {}
    for box_id in order:
        meta = box_meta.get(box_id)
        if not meta:
            continue
        reason_info = None
        is_selectable = meta.get("status") == "outdated" or (selectable_done and meta.get("status") == "done")
        if is_selectable:
            without_inc, without_hard, _ = expand(unrendered_seeds | (user_selected_boxes - {box_id}))
            if box_id in without_inc and box_id in without_hard:
                reason_info = without_hard[box_id]
        elif meta.get("status") == "done" and box_id in full_hard:
            reason_info = full_hard[box_id]
        if reason_info is not None:
            by_unrendered = box_id in unrendered_inc
            group = [] if by_unrendered else mutual_group_for(box_id)
            if group:
                group_set = set(group)
                outside_inc, outside_hard, _ = expand(
                    unrendered_seeds | (user_selected_boxes - group_set),
                    include_soft=True,
                )
                if box_id in outside_inc:
                    group = []
                    outside_reason = outside_hard.get(box_id)
                    if outside_reason is not None:
                        seen_cause = {box_id}
                        while (
                            outside_reason.get("caused_by_id") in group_set
                            and outside_reason["caused_by_id"] not in seen_cause
                        ):
                            nxt = outside_hard.get(outside_reason["caused_by_id"])
                            if nxt is None:
                                break
                            seen_cause.add(outside_reason["caused_by_id"])
                            outside_reason = nxt
                        reason_info = outside_reason
            locked_required[box_id] = {
                **reason_info,
                "by_unrendered": by_unrendered,
                "mutual_group": group,
            }

    auto_dependents = {
        box_id: info
        for box_id, info in full_auto.items()
        if box_id in included_boxes and box_id not in locked_required and box_meta[box_id].get("status") == "done"
    }

    skip_inc, skip_hard, _ = expand(unrendered_seeds, include_soft=False)
    blockers = []
    for box_id in order:
        if box_id in skip_inc and box_id not in unrendered_seeds and box_meta[box_id].get("status") == "outdated":
            info = skip_hard.get(box_id) or {}
            caused_n = info.get("caused_by_number")
            reason = info.get("reason") or box_meta[box_id].get("reason") or ""
            message = (
                f"Clip {caused_n} requires Clip {box_meta[box_id]['number']} to re-render first ({reason})"
                if caused_n is not None and reason
                else f"Clip {box_meta[box_id]['number']} must re-render first"
            )
            blockers.append({
                "id": box_id,
                "number": box_meta[box_id]["number"],
                "caused_by_id": info.get("caused_by_id"),
                "caused_by_number": caused_n,
                "reason": reason,
                "message": message,
            })

    layers_by_box: dict[str, list[dict]] = {}
    for layer in layers_meta:
        layers_by_box.setdefault(layer["box_id"], []).append(layer)

    steps = []
    for box_id in order:
        meta = box_meta[box_id]
        if box_id in included_boxes:
            unfreeze = bool(meta.get("following_id") and meta["following_id"] in included_boxes)
            status = meta["status"]
            if status == "pending":
                role = "unrendered"
                reason = ""
            elif status == "outdated":
                if box_id in locked_required:
                    role = "forced_outdated"
                    reason = locked_required[box_id].get("reason") or meta.get("reason", "")
                else:
                    role = "outdated"
                    reason = meta.get("reason", "")
            else:
                if box_id in user_selected_boxes and box_id not in locked_required:
                    role = "rerender"
                    reason = ""
                else:
                    role = "forced"
                    reason = (locked_required.get(box_id) or auto_dependents.get(box_id) or {}).get("reason", "")
            step_dict = {
                "kind": "box",
                "id": box_id,
                "number": meta["number"],
                "role": role,
                "reason": reason,
                "unfreeze_ending": unfreeze,
            }
            if meta.get("generative_extend"):
                step_dict["generative_extend"] = meta["generative_extend"]
            steps.append(step_dict)

    last = len(steps) - 1
    for i, step in enumerate(steps):
        step["defer_full_video"] = i < last

    return {
        "steps": steps,
        "locked_required": locked_required,
        "auto_dependents": auto_dependents,
        "skip_outdated_blocked": {"blocked": bool(blockers), "blockers": blockers},
        "affected_replacements": [],
    }


def _meta(
    box_id: str,
    number: int,
    status: str = "outdated",
    *,
    reason: str = "",
    following_id: str | None = None,
    incompatible_rebuild: bool = False,
    incompatible_reason: str = "",
    required_continuations: list[str] | None = None,
    upstream_prerequisites: list[dict] | None = None,
    memory_loop_dependents: list[dict] | None = None,
) -> dict:
    return {
        "id": box_id,
        "number": number,
        "status": status,
        "reason": reason,
        "following_id": following_id,
        "incompatible_rebuild": incompatible_rebuild,
        "incompatible_reason": incompatible_reason,
        "required_continuations": list(required_continuations or ()),
        "upstream_prerequisites": list(upstream_prerequisites or ()),
        "memory_loop_dependents": list(memory_loop_dependents or ()),
    }


def _make_outdated_chain(count: int) -> tuple[list[str], dict[str, dict], list[str]]:
    order = [f"b{i}" for i in range(count)]
    box_meta = {}
    for i, bid in enumerate(order):
        box_meta[bid] = _meta(
            bid,
            i + 1,
            status="outdated",
            reason="Resolution changed",
            following_id=order[i + 1] if i + 1 < count else None,
            upstream_prerequisites=(
                [{"id": order[i - 1], "number": i, "reason": "Resolution changed"}] if i > 0 else []
            ),
        )
    selected = [f"box:{bid}" for bid in order]
    return order, box_meta, selected


class _FakeBox:
    def __init__(self, box_id: str):
        self.id = box_id


class _FakeParsed:
    def __init__(self, count: int):
        self.boxes = [_FakeBox(f"b{i}") for i in range(count)]


class _FakeRules:
    def __init__(self, first_idx: int | None, loop_indices: set[int], mem_map: dict[int, list[tuple[int, int, str]]]):
        self._first_idx = first_idx
        self._loop_indices = loop_indices
        self._mem_map = mem_map

    def first_clip_index(self, _parsed):
        return self._first_idx

    def is_loop_closing(self, _parsed, idx: int) -> bool:
        return idx in self._loop_indices

    def memory_sources(self, _parsed, idx: int):
        return self._mem_map.get(idx, [])


def _reference_memory_loop_dependents(rules_obj, parsed, idx: int, entries: dict, saved_eligible: set[int]) -> list[dict]:
    box_id = parsed.boxes[idx].id
    dependents: list[dict] = []
    seen: set[str] = set()

    def add(other_idx: int, kind: str, reason: str) -> None:
        other_id = parsed.boxes[other_idx].id
        if other_id in seen:
            return
        seen.add(other_id)
        dependents.append({
            "id": other_id,
            "number": other_idx + 1,
            "kind": kind,
            "reason": reason,
        })

    if rules_obj.first_clip_index(parsed) == idx:
        for other_idx in sorted(saved_eligible):
            if other_idx != idx and rules_obj.is_loop_closing(parsed, other_idx):
                add(other_idx, "loop", f"Loops to Clip {idx + 1}")

    for other_idx in sorted(saved_eligible):
        if other_idx == idx:
            continue
        src_ids = {src_idx for src_idx, _, _ in rules_obj.memory_sources(parsed, other_idx)}
        saved_memories = ((entries.get(other_idx + 1) or {}).get("timeline") or {}).get("memories") or []
        saved_refs = {item.get("box") for item in saved_memories if isinstance(item, dict)}
        if idx in src_ids or box_id in saved_refs:
            add(other_idx, "memory", f"Uses visual memory from Clip {idx + 1}")
    return dependents


class BatchPlanOptimizationParityTest(unittest.TestCase):
    def _assert_parity(self, order, box_meta, selected, *, selectable_done: bool = False):
        expected = _reference_resolve_steps(
            order, box_meta, [], [], selected, selectable_done=selectable_done,
        )
        actual = _BP["resolve_steps"](
            order, box_meta, [], [], selected, selectable_done=selectable_done,
        )
        self.assertEqual(actual, expected)

    def test_resolve_steps_parity_chains_diamonds_cycles_and_soft_deps(self):
        # 1. Backward + forward chains
        with self.subTest("chains"):
            order, box_meta, selected = _make_outdated_chain(15)
            self._assert_parity(order, box_meta, selected)
            self._assert_parity(order, box_meta, selected[::2])

        # 2. Diamond with backward-vs-forward wave tie-breaking (verifies exact caused_by_id)
        with self.subTest("diamond_wave_order_tie_breaking"):
            order = ["a", "b", "c", "d"]
            box_meta = {
                "a": _meta("a", 1, "done", incompatible_rebuild=True, incompatible_reason="from a",
                           required_continuations=["c"]),
                "b": _meta("b", 2, "outdated", upstream_prerequisites=[{"id": "a", "number": 1, "reason": "b->a"}]),
                "c": _meta("c", 3, "done"),
                "d": _meta("d", 4, "outdated", upstream_prerequisites=[{"id": "c", "number": 3, "reason": "d->c"}]),
            }
            self._assert_parity(order, box_meta, ["box:b", "box:d"])
            self._assert_parity(order, box_meta, ["box:b", "box:d"], selectable_done=True)

        # 3. Mutual hard cycle + externally required cycle
        with self.subTest("mutual_hard_and_external_cycles"):
            order = ["b1", "b2", "b3", "b4", "b5"]
            box_meta = {
                "b1": _meta("b1", 1, "outdated", incompatible_rebuild=True, incompatible_reason="short",
                            required_continuations=["b2"]),
                "b2": _meta("b2", 2, "outdated", upstream_prerequisites=[{"id": "b1", "number": 1, "reason": "res"}]),
                "b3": _meta("b3", 3, "outdated", upstream_prerequisites=[{"id": "b1", "number": 1, "reason": "mem"}]),
                "b4": _meta("b4", 4, "outdated", incompatible_rebuild=True, incompatible_reason="short2",
                            required_continuations=["b5"]),
                "b5": _meta("b5", 5, "outdated", upstream_prerequisites=[{"id": "b4", "number": 4, "reason": "res2"}]),
            }
            self._assert_parity(order, box_meta, ["box:b1", "box:b2", "box:b3", "box:b4", "box:b5"])
            self._assert_parity(order, box_meta, ["box:b1", "box:b2", "box:b4", "box:b5"])

        # 4. Soft cycle (a -> done -> b -> a) and memory_loop_dependents with selectable_done=False/True
        with self.subTest("soft_cycle_and_selectable_done"):
            order = ["a", "d", "b", "m"]
            box_meta = {
                "a": _meta("a", 1, "outdated", memory_loop_dependents=[
                    {"id": "d", "number": 2, "kind": "memory", "reason": "Uses visual memory from Clip 1"},
                    {"id": "m", "number": 4, "kind": "loop", "reason": "Loops to Clip 1"},
                ]),
                "d": _meta("d", 2, "done", upstream_prerequisites=[{"id": "b", "number": 3, "reason": "res"}]),
                "b": _meta("b", 3, "outdated", upstream_prerequisites=[{"id": "a", "number": 1, "reason": "res"}]),
                "m": _meta("m", 4, "done"),
            }
            self._assert_parity(order, box_meta, ["box:a", "box:b"], selectable_done=False)
            self._assert_parity(order, box_meta, ["box:a", "box:b", "box:d", "box:m"], selectable_done=True)

    def test_resolve_steps_parity_randomized_graphs(self):
        rng = random.Random(20261230)
        statuses = ("pending", "outdated", "done")
        for trial in range(40):
            n = rng.randint(4, 14)
            order = [f"c{i}" for i in range(n)]
            box_meta: dict[str, dict] = {}
            for i, bid in enumerate(order):
                st = rng.choice(statuses)
                req_cont = [order[j] for j in range(n) if rng.random() < 0.14]
                up_pre = [
                    {"id": order[j], "number": j + 1, "reason": f"up:{bid}->{order[j]}"}
                    for j in range(n)
                    if rng.random() < 0.14
                ]
                mem_deps = [
                    {"id": order[j], "number": j + 1, "kind": "memory", "reason": f"mem:{bid}->{order[j]}"}
                    for j in range(n)
                    if rng.random() < 0.14
                ]
                box_meta[bid] = _meta(
                    bid,
                    i + 1,
                    status=st,
                    reason="edited" if st == "outdated" else "",
                    following_id=order[i + 1] if i + 1 < n else None,
                    incompatible_rebuild=bool(req_cont),
                    incompatible_reason=f"incompat:{bid}" if req_cont else "",
                    required_continuations=req_cont,
                    upstream_prerequisites=up_pre,
                    memory_loop_dependents=mem_deps,
                )
            selected = [f"box:{bid}" for bid in order if rng.random() < 0.65]
            for selectable_done in (False, True):
                with self.subTest(trial=trial, selectable_done=selectable_done):
                    self._assert_parity(order, box_meta, selected, selectable_done=selectable_done)

    def test_build_memory_loop_dependents_map_parity_and_order(self):
        parsed = _FakeParsed(8)
        # Clip 0 is first clip. Clips 5 and 7 close the loop; Clip 5 ALSO uses visual memory from Clip 0.
        # Clip 2 uses memory from Clip 0; Clip 4 uses saved manifest memory from Clip 0 and live memory from Clip 2.
        fake_rules = _FakeRules(
            first_idx=0,
            loop_indices={5, 7},
            mem_map={
                2: [(0, 0, "anchor")],
                4: [(2, 0, "mid")],
                5: [(0, 0, "both"), (3, 0, "mid")],
                6: [(6, 0, "self-ignored")],
            },
        )
        entries = {
            5: {"timeline": {"memories": [{"box": "b0"}, {"box": "missing_id"}]}},
            7: {"timeline": {"memories": [{"box": "b1"}]}},
        }
        saved_eligible = {7, 2, 5, 4, 6, 0}

        build_fn = _BP["_build_memory_loop_dependents_map"]
        single_fn = _BP["_memory_loop_dependents"]
        orig_rules = build_fn.__globals__.get("rules")
        build_fn.__globals__["rules"] = fake_rules
        try:
            dep_map = build_fn(parsed, entries, saved_eligible)
            for idx in range(len(parsed.boxes)):
                expected = _reference_memory_loop_dependents(fake_rules, parsed, idx, entries, saved_eligible)
                self.assertEqual(dep_map.get(idx, []), expected, f"Mismatch for clip index {idx}")
                self.assertEqual(single_fn(parsed, idx, entries, saved_eligible), expected)
            # Loop dependents for Clip 0 must precede memory dependents, and b5 must not be duplicated.
            self.assertEqual(
                [(d["id"], d["kind"]) for d in dep_map[0]],
                [("b5", "loop"), ("b7", "loop"), ("b2", "memory"), ("b4", "memory")],
            )
        finally:
            if orig_rules is not None:
                build_fn.__globals__["rules"] = orig_rules

    def test_200_clip_performance_regression_budgets(self):
        # 1. resolve_steps() on a 200-clip outdated chain must stay far below baseline 1,301.21 ms (target < 25 ms).
        order, box_meta, selected = _make_outdated_chain(200)
        t0 = time.perf_counter()
        res = _BP["resolve_steps"](order, box_meta, [], [], selected)
        resolve_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(len(res["steps"]), 200)
        self.assertEqual(len(res["locked_required"]), 199)
        self.assertLess(resolve_ms, 50.0, f"resolve_steps(B=200) regressed: {resolve_ms:.2f} ms")

        # 2. _build_memory_loop_dependents_map() on 200 saved clips must stay far below baseline 56.18 ms (target < 2 ms).
        parsed = _FakeParsed(200)
        mem_map = {i: [(i - 5, 0, "ref"), (0, 0, "anchor")] for i in range(5, 200, 5)}
        fake_rules = _FakeRules(first_idx=0, loop_indices={199}, mem_map=mem_map)
        entries = {
            i + 1: {"timeline": {"memories": [{"box": f"b{i - 1}"}] if i > 0 and i % 3 == 0 else []}}
            for i in range(200)
        }
        saved_eligible = set(range(200))
        build_fn = _BP["_build_memory_loop_dependents_map"]
        orig_rules = build_fn.__globals__.get("rules")
        build_fn.__globals__["rules"] = fake_rules
        try:
            t0 = time.perf_counter()
            dep_map = build_fn(parsed, entries, saved_eligible)
            mem_ms = (time.perf_counter() - t0) * 1000.0
        finally:
            if orig_rules is not None:
                build_fn.__globals__["rules"] = orig_rules
        self.assertGreater(len(dep_map.get(0, [])), 30)
        self.assertEqual(dep_map[0][0]["kind"], "loop")
        self.assertLess(mem_ms, 10.0, f"_build_memory_loop_dependents_map(B=200) regressed: {mem_ms:.2f} ms")


if __name__ == "__main__":
    unittest.main()
