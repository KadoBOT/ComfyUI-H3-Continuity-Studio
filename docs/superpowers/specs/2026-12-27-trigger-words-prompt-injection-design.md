# H3 Timeline Trigger Words Prompt Injection — Design

**Date:** 2026-12-27
**Scope:** Small change (loader-agnostic `trigger_words` input + prompt injection on `H3C_Timeline`)

## Intent & Why

Users load LoRAs with any loader they choose (`Lora Loader (LoraManager)`, `Lora Stacker`, `TriggerWord Toggle`, rgthree, core `LoraLoader`, etc.). Rather than coupling `H3C_Timeline` to a specific LoRA loader or routing `MODEL` through it, the Studio accepts optional trigger words as plain text and injects them in the right place in the compiled H3 prompt so LoRA trigger words work reliably across clips, layers, bridges, and visual patches without polluting saved Timeline JSON.

## Goals, Non-Goals, and Anti-Goals

- **Goals:**
  - Add an optional `trigger_words` (`STRING`) input to `H3C_Timeline` that accepts wired outputs from any node (e.g. `Lora Loader (LoraManager).trigger_words`, `TriggerWord Toggle (LoraManager).filtered_trigger_words`, `Lora Stacker.trigger_words`, `LoRA Trigger Words (LoraManager)`, or `PrimitiveString`).
  - Normalize comma- and double-comma-separated trigger words, deduplicate case-insensitively (both within the input and against words already present on the target line), and inject them non-destructively at render/compile time.
  - Place trigger words on the style line before `[Shot 1]` when one exists (`watercolor_fx, ink_outline, Warm hand-painted animation.`), right after `[Shot 1] ` when no separate style line exists (`[Shot 1] watercolor_fx, ink_outline, ...`), and at the start of plain prompts without `[Shot 1]`.
  - Keep clip/layer/bridge staleness checks and legacy saved takes backwards-compatible.
- **Non-Goals:**
  - No LoRA loading, `MODEL` passthrough, or `LORA_STACK` handling on `H3C_Timeline`.
  - No LoRA Manager metadata/collector integration or `.mp4` metadata changes.
  - No mutation of saved Timeline JSON prompts.
- **Anti-Goals:**
  - Never break or shift `widgets_values` in existing workflows or bundled `examples/*.json`.
  - Never falsely mark legacy takes (saved without `trigger_words`) as outdated when `trigger_words` is empty/unconnected.
  - Never inject visual trigger words into audio-only patches or mistake `visual_memory` notes or alignment headers for a style line.

## Constraints

- Pure-Python prompt injection helper (zero `torch`/ComfyUI runtime imports in `h3_continuity/timeline.py` or helper module).
- Preserve full backwards compatibility for existing workflows, manifests, and tests (`test_workflow_schema_guardrail.py`, `test_node_lifecycle_contract.py`, `test_mcp_coverage_guardrail.py`).
- Sync docs/guides/skills per `AGENTS.md` if user-facing `H3C_Timeline` inputs are documented.

## Approaches Considered

1. **Full LoRA Manager loader + metadata integration** — Rejected: couples `H3C_Timeline` to one custom node pack, requires routing `MODEL` through `H3C_Timeline`, and expands scope into metadata collectors.
2. **Loader-agnostic `trigger_words` input + prompt injection only (Chosen)** — Keeps `H3C_Timeline` focused on conditioning/prompts, works with any LoRA loader or text source, and stays minimal and self-contained.

## Decided Behavior & Builder Calls

- **Decided by user:**
  - Trigger-word injection only (no LoRA loader/manager application, no metadata changes).
  - Format: plain comma-separated prefix (`watercolor_fx, ink_outline, Warm hand-painted animation`).
  - Placement: prepend on the style line before `[Shot 1]` when present; otherwise insert right after `[Shot 1] ` (`[Shot 1] watercolor_fx, ink_outline, ...`).
- **Our calls (confirm or adjust):**
  - **Socket shape:** `io.String.Input("trigger_words", default="", optional=True, force_input=True)` on `H3C_Timeline` (appended after `pin_target_audio`). Using `force_input=True` matches `H3C_Timeline.text_generator` and `Prompt (LoraManager).trigger_words1`: the optional socket is always visible for one-drag wiring without adding widget clutter or shifting `widgets_values` in saved workflows.
  - **Render-path coverage:** Inject on regular boxes, video layers, bridges (`insert`/`flf2va`/`edit`), replacements, and visual chunk/keyframe patches. Skip `audio_patch` (audio-only) and `flatten` (re-encodes existing stack).
  - **Injection ordering:** Inject before `visual_memory.with_note()` runs so memory notes inserted ahead of `[Shot 1]` are never mistaken for a style line; for `edit`/`flf2va` bridges without `[Shot 1]`, insert after the fixed alignment/`subject_definitions:` header block so H3's structural header stays intact.
  - **Parsing & deduplication:** Split on top-level commas (handling both `,` and LoRA Manager's `,,` group separator while keeping weighted tags like `(word:1.2)` intact), trim whitespace, deduplicate case-insensitively, and skip any trigger already present as a phrase on the target line.
  - **Staleness & caching:** Store normalized `trigger_words` in `box_settings` only when non-empty; `settings_match` treats omitted key as `""` and skips comparison when `None` (unknown/linked during status poll), so legacy takes never go stale and changing `trigger_words` invalidates affected takes cleanly.

## Left to the Builder

- Exact placement of the pure-Python `normalize_trigger_words` / `inject_trigger_words` helpers (in `h3_continuity/timeline.py` or a small dedicated helper module).
- Unit tests covering all prompt shapes (full-ref with style line, base with shared style, base without style line, alignment line + `[Shot 1]`, visual memory, plain prose, bridges, layers, visual vs audio patches, deduplication, `,,` groups, staleness matching) plus docs/parity verification.
