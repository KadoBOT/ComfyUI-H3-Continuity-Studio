# Prompt Field Assist Writing Styles — Short Design

**Date:** 2026-12-04
**Branch:** `feat/field-assist-writing-styles` (branched off `origin/main`)
**Status:** Approved

## Intent & Why

Prompt Field AI Assist currently injects the full ~400-word `prompt_guidance.H3_WRITING_RULES` checklist into every single-field call with no length budget, causing LLMs—especially smaller local models—to output walls of text when the user wants a concise value. Adding a writing-style dropdown (`Short`, `Detailed`, `Elaborate`; default `Short`) paired with per-field scale boundaries eliminates unsolicited walls of text while making faithful detail and creative expansion + contradiction repair explicit opt-ins.

## Goals, Non-Goals & Anti-Goals

- **Goals:**
  - Add a writing-style selector (`Short` default, `Detailed`, `Elaborate`) between the steering input and **Generate / Enhance** in Compose, and mirror it beside the follow-up input in Preview so users can switch styles before **Try again** or **Refine**.
  - Remember the last picked style across fields during the open Studio session (starting on `Short`).
  - Define proportional length boundaries across all 44 fields using three field-scale tiers (`token`, `cue`, `narrative`), plus a playable-duration guard on `dialogue_words`.
  - Use a compact self-contained H3 core rule block for `Short` instead of the full 400-word `H3_WRITING_RULES`, and keep full `H3_WRITING_RULES` for `Detailed` and `Elaborate`.
  - Keep `POST /h3c/prompt/field-assist` backwards-compatible (`style` optional, defaulting to `"short"`; invalid values return `400`) and keep `min_max_length=1024` so local thinking models (`<think>`) are not truncated.
- **Non-Goals:** Story Writer, Raw clip prompts, Still prompts, or user-customizable length presets/sliders.
- **Anti-Goals:** Letting `Elaborate` edit sibling fields or turn single-line `token` cues into multi-line prose; truncating `<think>` tokens on local models.

## Approaches Considered

| Approach | Summary | Trade-offs | Verdict |
|---|---|---|---|
| **1. Style-tailored H3 rules + 3-tier per-field boundaries + Compose & Preview dropdown** | Swap the ~400-word `H3_WRITING_RULES` for a compact core rule block in `Short`; enforce 3-tier per-field length bounds (`token` / `cue` / `narrative`); place `<select class="h3ct-select">` in Compose and Preview with session persistence. | Maintains one compact core H3 rule block alongside `H3_WRITING_RULES`, in exchange for reliable brevity on small local models and frictionless style toggling after previewing. | **Selected** |
| **2. Verbatim `H3_WRITING_RULES` + compose-only dropdown** | Keep `H3_WRITING_RULES` verbatim for all styles and append a style note; dropdown only in Compose, resetting to `Short` each open. | Smallest diff and keeps every H3 rule verbatim in `Short`, but small local models still over-write against the long checklist and switching styles after previewing requires cancelling and reopening. | Rejected |

## Decided Details

### UI Placement & Behavior

```text
Compose:
[ Optional direction…             ] [ Short ▾ ] [ Generate / Enhance ] [ Cancel ]

Preview:
[ Editable proposal textarea                                                    ]
[ Optional refinement…            ] [ Short ▾ ]
[ Accept ] [ Refine ] [ Try again ] [ Discard ]
```

- Dropdown uses existing `h3ct-select` class; starts on `Short` and persists across fields for the current Studio session.
- **Try again** re-runs from the original field value using the currently selected style.
- **Refine** refines the current proposal with follow-up feedback using the currently selected style.

### API Contract

- `POST /h3c/prompt/field-assist` accepts optional `style`: `"short" | "detailed" | "elaborate"`.
- Omitted or `null` defaults to `"short"`. Any other type or value raises `ValueError` (HTTP `400`).

### 3-Tier Per-Field Scale Boundaries (all 44 fields)

| Tier | Fields (44) | Short *(default)* | Detailed *(faithful)* | Elaborate *(expand + fix contradictions)* |
|---|---|---|---|---|
| **Token** (9) | `style`, `composition`, `camera_movement`, `camera_speed`, `camera_amplitude`, `shot_size`, `effect`, `lighting`, `dialogue_delivery` | Canonical term or 1–3 words (single line) | Tight phrase, ~6–12 words (single line) | Evocative canonical + qualifier phrase, ~12–18 words, fixing shot mismatches (single line) |
| **Cue** (32) | `action`, `scene_sound`, `overall_soundscape`, `non_diegetic_music`, `retention_details`, `dialogue_words`\*, plus all remaining Action, Camera, Effects, Lighting, Acting, and Continuity cues | 1 concise phrase or short sentence (~8–20 words) | 1–2 concrete sentences (~20–45 words) | 2–3 focused sentences (~35–70 words); resolves physical/continuity contradictions within this cue |
| **Narrative** (3) | `shot_description`, `subject_description`, `summary` | 1–2 concise sentences (~20–45 words) | 2–4 crisp sentences (~45–90 words) | 3–5 focused sentences (~70–130 words); expands into a stronger playable beat & resolves contradictions |

*\*`dialogue_words` additionally stays bounded by the shot's playable duration across all three styles.*

## Left to Builder

- Exact CSS flex/width styling for `.h3fa-style` so rows wrap cleanly in narrow inspector panes.
- Exact wording of the compact core H3 rules for `Short` and style/scale prompt directives.
- Python and JS unit tests covering catalog scales, prompt assembly, validation, dropdown placement, session persistence, and Preview `Try again` / `Refine` style switching.
