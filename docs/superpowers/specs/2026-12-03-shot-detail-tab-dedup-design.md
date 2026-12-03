# Shot Detail Tab Deduplication Design

**Date:** 2026-12-03
**Size:** Small change
**Status:** Approved

## Intent & Why

In the prompt form (`web/h3c_prompt_form.mjs`), each shot card currently renders a `Shot N add detail` dropdown listing the 7 non-dialogue "basic" shot cues (`style`, `composition`, `action`, `camera_movement`, `camera_speed`, `camera_amplitude`, `scene_sound`). Six of those 7 cues belong to tabs that already exist (**Camera**, **Action**, **Soundscape**), splitting related controls across two places (for example, camera movement/speed/amplitude/composition on **Shots** vs. shot size/position/direction/subject/focus/depth of field on **Camera**).

Removing the overlap gives every shot cue a single, predictable home tab and eliminates the `Shot -> add detail` dropdown altogether.

## Goals, Non-Goals, Anti-Goals

- **Goals:**
  - Every shot cue lives in exactly one tab; no overlapping controls between **Shots** and category/section tabs.
  - Keep Basic mode minimal (Shots description, Style, dialogue, Soundscape, and top-level sections).
  - Preserve 100% prompt-text compatibility (identical cue prefixes, rank ordering, and lossless round-trip).
- **Non-goals:**
  - Changing prompt serialization syntax, cue prefixes, or adding/removing cues from the 37 `SHOT_FIELDS`.
  - Redesigning the Studio shell or replacing the tab bar.
- **Anti-goals:**
  - Writing empty fields into the prompt text.
  - Silently hiding or dropping cues on existing clips (clips that already contain Camera or Action cues must still auto-enable **Advanced** so their fields remain visible).
  - Letting JS (`web/h3c_prompt_fields.mjs`) and Python (`h3_continuity/prompt_fields.py`) disagree on `SHOT_FIELDS` metadata.

## Constraints

- `web/h3c_prompt_fields.mjs` and `h3_continuity/prompt_fields.py` must keep identical `SHOT_FIELDS` (`key`, `prefix`, `advanced`, `repeatable`) and match `tests/fixtures/prompt_field_cases.json`.
- Read-only timelines must still allow browsing tabs and toggling **Advanced** visibility without mutating prompt text.
- Any modified web module requires refreshing version stamps (`node tools/module_versions.mjs --write`).

## Approaches

1. **Always show Action & Camera tabs with basic fields:** Expose **Action** and **Camera** in Basic mode (showing only basic fields until **Advanced** is turned on). Tradeoff: keeps basic camera/action cues one click away without Advanced, at the cost of 2 extra tabs in Basic mode and split visibility logic inside tabs.
2. **Keep Action & Camera behind the Advanced switch (Selected):** Move Camera and Action cues fully into their existing Advanced tabs (`advanced: true`), move `Scene sound` to the always-visible **Soundscape** tab (`advanced: false`), and expose `Style` directly on each shot card (`advanced: false`). Tradeoff: Basic mode stays minimal and clean, and users turn on **Advanced** whenever they want Camera or Action detail controls (which also enables turning Advanced off to strip them).

User selected **Approach 2**.

## Decided Mapping & Behavior

- **Remove `Shot N add detail` dropdown** (and pending `newDetails` state) from **Shots**.
- **Shots tab (`integrated_multimodal_description` / `detailed_description`):**
  - Retains shot timing, cut/continue, description, existing text, and dialogue controls.
  - Shows **Style** (`style`, `advanced: false`) directly as an optional field on each shot (with existing suggestions; empty emits nothing; duplicate `Style:` lines keep the existing-text hint).
- **Soundscape tab (`overall_soundscape`):**
  - Retains clip-level `overall_soundscape` inside its `Include in prompt` switch.
  - Below it (independent of the `Include in prompt` switch), shows one optional **Scene sound** (`scene_sound`, `advanced: false`) field per shot when shots exist. Empty fields emit nothing.
  - Tab `.empty` indicator is cleared when either `overall_soundscape` or any shot's `Scene sound` is non-empty.
- **Camera tab (`detail_camera`, behind Advanced):**
  - Moves `composition`, `camera_movement`, `camera_speed`, and `camera_amplitude` to `advanced: true` and includes them in `detail_camera` alongside `shot_size`, `camera_position`, `camera_direction`, `camera_subject`, `focus`, and `depth_of_field` (ordered by canonical rank: Composition, Shot size, Camera position, Camera movement, Camera direction, Camera speed, Camera amplitude, Camera subject, Focus, Depth of field).
- **Action tab (`detail_action`, behind Advanced):**
  - Moves `action` (`repeatable: true`) to `advanced: true` and includes it in `detail_action` between `trigger` and `contact`: Initial state, Trigger, Action (repeatable with `Add Shot N action`), Contact, Reaction, Physical response.
- **Advanced switch behavior:**
  - Unchanged mechanism: auto-on if any `advanced: true` cue is populated in the clip (so existing prompts with Camera/Action cues open with Advanced on); turning off confirms and removes `advanced: true` cues and restores them if turned back on.
- **Docs & parity:**
  - Sync `h3_continuity/prompt_fields.py` `SHOT_FIELDS` (`advanced` flags) and regenerate `tests/fixtures/prompt_field_cases.json`.
  - Update `guide/build/prompts.md` and affected JS, Python, and Playwright browser tests.

## Left to the Builder

- Exact slot-tracking helper for repeatable `Action` rows inside `detailTab()` (supporting singleton `Action:` transitioning to `Action 1:` / `Action 2:` via existing `writePromptField` rules).
- Clean visual separation between clip-level `Soundscape` and per-shot `Scene sound` rows on the **Soundscape** tab.
