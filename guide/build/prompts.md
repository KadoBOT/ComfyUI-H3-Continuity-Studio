# Writing prompts

Each clip has its own beat and prompt in the Right Inspector's **Clip** tab.

[![The Clip tab](../assets/screens/clip-prompt.png){ align=right width=280 }](../assets/screens/clip-prompt.png)

## Clip beat, Structured Prompt JSON (`prompt_spec` v1) & compiled prose

At the top of **Clip**, you see the clip's **Story Beat** (a free-text beat with AI actions for **Expand beat**, **Revise clip with AI** with optional Cast creation/updates and Stage bounding-box visual feedback on rendered clips, and **Update downstream**) and the **Sections** / **Raw text** prompt workspace. Both work without opening the **Story** tab.

### Visual feedback boxes in `Revise clip with AI`

When a clip already has rendered video on Stage, expand **Revise clip with AI** to give the Vision AI concrete pixel-level grounding instead of guessing from text alone:

- **Draw boxes on Stage:** Click **Draw boxes on Stage** to draw 1–8 numbered red **Change** (`#1`–`#8`) or green **Keep** boxes directly over the clip's active video, add short notes (for example, `#1 Change: remove duplicate foreground figure`, `#2 Keep: keep distant silhouette`), and optionally scrub/keyframe moving subjects or mark **Hide at fN** occlusions. Boxes live in transient UI state for that clip render (clear with **Clear** anytime) and never add new `requires` flags.
- **Vision input & anti-leak rules:** Choose **Auto**, **Keyframes**, **Video**, or **Video+Audio** next to **Draw boxes on Stage**. When boxes are present, **Apply change** attaches annotated clip media (burned with `#N` boxes for the Vision AI only—never sent to MiniMax H3) and enforces anti-leak rules so `"Box #1"` or coordinate text never appears in your compiled H3 prompt. When visual feedback flags an unwanted foreground duplicate of a distant figure, the AI can also unbind conflicting close-up Cast `@imageN` references automatically. You can even leave the text instruction blank if at least one box has a note.

Structured clips store a typed JSON schema (**`prompt_spec` v1**, flagged by `"structured-prompts-1"` in `timeline.requires`) on `box.prompt_spec` (and `layer.prompt_spec`) that compiles deterministically into clean, natural-language MiniMax-H3 prose with **zero `Key: Value` cue-line leakage** and **zero redundant `shot.description` contradictions**:

- **Shot, Action & Camera formulas (strict camera isolation):** Every `[Shot N]` organizes direction into `composition` (`framing_id`, `shot_size`, `framing`), `subject_state` (`summary`, `posture`, `gaze`, `expression`, `hands`, `breathing`), a 6-step causal **Action chain** (`initial_state` → `trigger` → `primary_action` (+ `additional_actions`) → `displacement` → `contact_or_reaction` → `final_state`), a 6-step **Camera chain** (`position` → `movement` & `direction` (+ optional orthogonal `secondary_movement` & `secondary_direction`, hard 2-axis cap) → `speed` & `amplitude` → `subject_followed` → `focus` → `depth_of_field`), `environment_feedback` (`physical_response`, `effects[]`), `lighting`, `continuity`, `dialogue`, and `scene_sound`. Keep ALL camera framing, shot size, angle, lens, camera movement, focus, bokeh, and depth-of-field wording strictly inside `composition` and `camera_chain`—never inside `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, or `overall_soundscape`—so changing a framing or movement preset never leaves contradicting prose behind.
- **Non-destructive persisted `Advanced` toggle:** Stored directly in `prompt_spec.advanced` across reloads.
  - **`Advanced: OFF`:** Hides the 6 detail tabs and renders a compact 3-field Shot card (**Subject / Scene**, **Main Action**, and the **Camera summary bar + Visual Camera Picker**, plus **Dialogue** and **Scene sound**), compiling concise natural prose without deleting any stored advanced fields.
  - **`Advanced: ON`:** Reveals the 6 causal detail tabs (**Action**, **Camera**, **Effects**, **Lighting**, **Acting**, **Continuity**) and compiles every populated step cleanly into natural prose. Empty optional fields omit themselves cleanly—no manual *Include in prompt* switches needed.
- **Live contradiction & CFG=1 warnings:** Non-blocking amber pills appear above the active tab whenever framing height clashes with camera position (`camera_height_clash`), two camera moves compete on the same physical axis or rig (`camera_axis_clash`), deep focus clashes with rack/shallow focus (`dof_focus_clash`), camera wording leaks into `summary` (`summary_camera_leak`) or any other non-camera field (`non_camera_field_camera_leak`), static movement conflicts with speed/direction/secondary motion (`static_camera_motion_clash`), a `<Subject N>` is unbound (`unbound_subject_ref`), or a CFG=1 analog screen-FX token appears (`unsolicited_screen_fx`). Clicking any warning pill jumps straight to the offending field.
- **Read-only compiled `Raw text` preview, Detach & Convert:**
  - **Brand-new blank clips** stay lightweight raw until your first edit in **Sections**, Visual Camera Picker apply, or Story Writer expansion (typing straight into **Raw text** keeps a blank clip raw without needing Detach).
  - On structured clips, **Raw text** displays the exact compiled MiniMax-H3 prompt read-only (including live continuation `carry_ms` shot timestamps on `cut: false` clips while keeping clip-local `start_ms` on disk), with **Copy**, **Edit in Sections**, and one-click **Detach to raw text** (locking the compiled prose into `box.prompt` and removing `prompt_spec` as one undo step).
  - Non-empty **legacy raw-text clips** stay editable in place and show a one-click **Convert to Structured JSON** banner (deterministic zero-LLM conversion via `/h3c/prompts/convert`, reporting any overlapping legacy prose cleaned up) plus optional **Decompose with AI** for pure-prose clips.

In **Reference retention**, **Relationship** offers the H3 markers: for pictures, subjects and videos, Fully preserved, Partially preserved, Attribute transfer or Weak reference; for audio, Fully copy, Partially copy, Reference or Weak reference. **Custom…** writes your own marker as typed, and an imported prompt keeps its custom marker.

Shot 1 has no timestamp (`start_ms: 0`). Later shots store clip-local milliseconds (`start_ms`) and shift automatically by the live continuation replay offset (`carry_ms`) when `Cut` is off, so toggling **Cut** or changing `context_frames` never leaves stale timestamps on disk. Starts must increase and fit the clip. A changed start applies on leaving the field, pressing Enter or **Apply start**; invalid input stays unsaved until corrected or discarded. A timing change that would move an accepted guide is refused until you remove or reassign that guide.

## Visual camera framing & movement picker

Each shot card on **Shots** includes a compact **Camera** summary bar with a camera picker icon button (and **Advanced → Camera** places matching icon buttons in each shot header and beside **Composition** and **Camera movement**; section tabs scroll horizontally on a single line with left/right arrows and edge fades whenever more tabs lie off-screen):

- **Framing (55 presets):** Browse 55 monochrome storyboard thumbnails across **Shot Size**, **Angle & Roll**, **Lens / Perspective**, **Camera Height**, and **Composition** (plus **Quick Picks** and live search). Picking a framing card fills `Shot size`, `Composition`, and `Camera position` (and `Depth of field` when lens-defining) as clean, editable MiniMax-H3 prompt lines—avoiding unsolicited `35mm`/`16mm` analog screen-FX triggers.
- **Movement & Shots (30 animated archetypes across 5 physical-axis tabs + 2-axis combiner):** Browse looping GIF previews organized by physical motion axis—**Push & Track** (`z_depth` / `x_lateral`, including `Ground Skim`, `Push Past / Through`, `Lateral Reveal`, and `Counter-Motion`), **Rise & Aerial** (`y_vertical` — `Pedestal`, `Crane`, `Vertical Arc`, `Dive / Swoop`, `Drone Aerial`, `FPV Flythrough`), **Arcs & Paths** (`180° Arc`, `360° Orbit` with `Reverse Orbit`, `Bullet Time`, `S-Curve Glide`, `Pendulum Swing`, `Low-Angle Chase`), **Pan, Tilt & Roll** (`Pan`, `Whip-Pan`, `Tilt`, `Dutch / Barrel Roll`), and **Optical & Rigs** (`Zoom` with `Snap Zoom`, `Dolly Zoom`, `Handheld / Shake`, `First-Person / Rider POV`, `Selfie Handheld` with `Wide Selfie Handheld 0.5x`, `Mount Rig / SnorriCam`)—with one-click **Direction / variant**, **Speed** (`Slow` / `Normal` / `Fast`), and **Amplitude** (`Small` / `Normal` / `Large`) chips:
  - **`+ Combine 2nd move` (hard 2-axis cap):** After staging any moving primary card, click **`+ Combine 2nd move`** to pair a second orthogonal movement. Conflicting cards dim automatically (`aria-disabled="true"`) with a plain-English reason (e.g., *Both moves slide or orbit laterally*, *Static lock cannot combine with motion*, *Attached rig cannot fly independently*) while compatible axes stay clickable with independent **Move 1** and **Move 2** variant chips. Both moves compile deterministically into natural compound prose (e.g., `"The camera pulls out while panning left..."` or `"The camera orbits, ..., while craning up, ..., at slow speed with large amplitude"`), with handheld feel moves automatically placed as trailing texture clauses regardless of slot order.
  - **Combos & Weird Recipes (12 presets):** Pick a 1-click recipe from the **Combos & Weird Recipes** strip (also searchable)—classic moves (*Rising Spiral*, *Backward Orbit*, *Inward Spiral*, *Overhead Spin*, *Pull-Pan Reveal*, *Hero Push-Tilt*, *Parallax Tower*) and kinetic/weird combos (*Zero-G Drift*, *Acrobatic FPV*, *Psychedelic Vertigo*, *Gritty Chase*, *Bullet-Time Rise*)—staging Move 1, Move 2, and default speed/amplitude in one click.
- **Single-visit pairing, selection memory & direct `prompt_spec` binding:** Switch between **Framing** and **Movement & Shots** inside the same modal to stage both, inspect the exact cues under **Inspect cues**, and apply in one undo step—writing `composition` (`framing_id`, `shot_size`, `framing`) and `camera_chain` (`movement_id`, `variant_id`, `position`, `movement`, `direction`, optional `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction`, lowercase `speed`/`amplitude`, `depth_of_field`) directly on `prompt_spec` (auto-initializing `prompt_spec` on a blank clip and recompiling clean shot prose with zero contradicting leftovers). Reopening the picker recalls `framing_id`, both moves and both variants losslessly, and framing-only edits leave untouched custom movement/secondary text intact. In **Advanced → Camera**, **Secondary movement**, **Secondary direction**, **Camera speed**, **Camera amplitude**, and **Camera subject** use searchable Studio autocomplete inputs (with free-text editing preserved): when a multi-subject framing such as **Over-the-Shoulder (OTS)**, **Two-Shot**, **Profile Face-Off**, or **Foreground / Background Split** is set, **Camera subject** automatically recommends tailored 2-subject combinations from the clip's **Subjects & references** (with Cast names when linked). When a rig move implies a `Camera position` (such as `Selfie Handheld`, `Drone Aerial`, `FPV Flythrough`, or `Mount Rig`) and framing is already set, **Also update Camera position for rig** stays unchecked by default so your framing isn't overwritten unexpectedly. Choosing **Static Shot** automatically clears any stale `Camera direction` and secondary movement.

## ComboField curated presets

Curated creative fields (**Style**, **Composition**, **Camera movement**, **Lighting**, **Shot size**, **Camera position**, **Camera speed**, **Camera amplitude**, **Effect**, **Atmosphere**, **Soundscape**, **Background music**, **Dialogue delivery**, **Reference role or scope**, **Join cue**, **Story format**, and **Visual style**) use Studio's **ComboField** picker:

- **Plain-English presets:** Every suggestion pairs a clear label with a short 3–6 word hint — no jargon required.
- **Free text always wins:** Type any custom wording (including `@image1` mentions or commas) and it commits verbatim without snapping back to a preset.
- **Keyboard friendly:** Press **↓ / ↑** to move through filtered suggestions, **Enter** to accept, or **Esc** to close the dropdown without closing Studio or triggering playback shortcuts.
- **Multi-pick fields** (such as **Soundscape** and **Style**) append comma-separated tags without duplicating existing ones.
- **Never on narrative fields:** Free-text fields (**Beat**, **Clip prompt**, **Action**, **Scene sound**, **Dialogue words**, **Premise**, **Entity description**) intentionally stay plain text areas.

## Visual style moodboards and prompt presets

Workspace prompt presets act as reusable **visual style moodboards** that bundle a clip's look prompt fields (`style`, `lighting`, `camera_chain`, `composition`), up to **16** workspace-stored style reference images, and up to **16** per-clip LoRA overrides so you can reuse a complete visual look across clips and across projects without touching narrative content.

### Where to open Moodboards

- **Single clip (`Clip` tab):** Directly below the clip prompt header sits the **Moodboards** and **Save Moodboard** bar. Open **Moodboards** to search or filter (**All**, **Workspace**, **Built-in**) across read-only built-in presets and saved workspace moodboards, preview style image thumbnail strips and LoRA pills, and click **Apply** (or **Edit** / **Delete** on workspace moodboards). Click **Save Moodboard** to capture the current clip's look.
- **Multiple clips (`Bulk Inspector`):** Select two or more clips on the Timeline to open the **Bulk Inspector**, scroll to **Moodboards**, and click **Apply Moodboard (N clips)** → **Apply to N** to apply a preset or moodboard across every selected clip in a single undo step.

### Saving a moodboard (`Save Moodboard`)

Click **Save Moodboard** on any clip to open the save form, enter a **Moodboard name**, pick a **Category** (`Look`, `Lighting`, `Camera`, or `Framing`), and optionally add a short description:

- **Prompt look fields:** Choose any combination of **Style**, **Lighting**, **Camera**, and **Framing**. Narrative fields (`subject_state`, `action_chain`, `dialogue`) are never captured.
- **Style reference images (up to 16):** Tick the project pictures to bundle under **Style reference images** (pictures already mentioned with `@imageN` in the clip's prompt or used as the clip's first/last frame are pre-checked). Only allowlisted image formats (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`) are accepted.
- **Clip LoRAs (up to 16):** Tick **Include clip LoRAs** to bundle the clip's per-clip `lora_overrides` (LoRA filename, `strength_model`, optional `strength_clip`, and `enabled` state).

You can save any non-empty combination of look fields, style reference images, and/or clip LoRAs—text-only presets continue to work as before.

### Editing a workspace moodboard (`Edit`)

Click **Edit** on any workspace moodboard row in the **Moodboards** popover to update it in place without leaving the popover:

- **Rename or recategorize without overwriting assets:** Edit the **Moodboard name**, **Category**, or **Description** and click **Update moodboard**. Stored look fields, style reference images, and clip LoRAs are preserved untouched.
- **Recapture from the active clip:** Tick **Update fields, reference images, and LoRAs from current clip** to reveal the field, style image, and clip LoRA selectors for the active clip, adjust what should be captured, and click **Update moodboard**. Click **Cancel** to return to the browse list.

### Applying a moodboard

- **Prompt fields (narrative-safe):** Applying a moodboard writes only the look fields populated in the preset (`style`, `composition`, `camera_chain`, `lighting`) and never overwrites `subject_state`, `action_chain`, or `dialogue`. On structured (`prompt_spec`) or blank clips, fields merge into `prompt_spec` and recompile clean H3 prose; on legacy raw-text clips, matching look cue lines (`Style:`, `Lighting:`, `Camera movement:`, etc.) are updated or appended while leaving narrative prose intact.
- **Style reference images & `@imageN` remapping:** Each bundled style image is imported into the target Timeline's next unused `@image17+` picture slot—never colliding with wired `image1`–`image16` inputs or existing project pictures. Any `@imageN` mention inside the moodboard's look fields that matched the saved image's original slot hint is automatically remapped to the newly assigned `@image17+` slot.
- **Installed LoRA overrides & missing-LoRA warnings:** Studio checks bundled `clip_loras` against your locally installed `ComfyUI/models/loras/` folder. Installed LoRAs appear as standard pills; missing LoRAs show a `(missing)` badge in the browse popover and display a non-blocking warning banner when applied. The rest of the moodboard still applies normally, and the `lora_overrides` entries are written to the target clip(s) so you can install or relink the missing LoRA later.

### Copy and replace behavior

- **Workspace copy on save:** Saving a moodboard copies the selected style images into persistent workspace storage (`prompt_presets/<preset_id>/` alongside the Studio workspace database). Deleting the original source project or its files later does not break the saved moodboard.
- **Project copy on apply:** Applying a moodboard copies its stored style images into ComfyUI's `input/h3c_preset_imports/` directory and appends new `@image17+` entries to the target Timeline's picture list without overwriting or removing existing Timeline pictures. Deleting a workspace moodboard removes its workspace media folder without affecting any project that already applied copies.
- **Replace vs. preserve on target clips:**
  - **Look prompt fields:** Only look fields present in the moodboard replace the corresponding fields on the target clip(s) (overriding framing clears a stale `framing_id` when unset, and overriding camera movement resets stale camera motion sub-keys); omitted look groups and all narrative fields (`subject_state`, `action_chain`, `dialogue`) are preserved.
  - **Clip LoRAs (`lora_overrides`):** When a moodboard includes `clip_loras`, applying it **replaces** each target clip's `lora_overrides` list with the moodboard's LoRAs. When a preset has no `clip_loras` (such as text-only or built-in presets), existing clip LoRAs are left unchanged.
  - **Undo & rollback safety:** Single-clip and bulk moodboard applies each commit as one **Undo** step (`Ctrl+Z` / `Cmd+Z`). If a save, update, or apply request fails validation on the server, staged or copied image files are rolled back cleanly so neither workspace media nor `input/h3c_preset_imports/` retains partial files.

!!! tip "Native H3 prompt structure"
    The demo project's prompts are written in H3's structured style: an `integrated_multimodal_description:` or `detailed_description:` with one or more `[Shot N]` stages, then `overall_soundscape:` and `non_diegetic_music:`. Dialogue goes in `<d>…</d>`. If the optional MiniMax guides are installed, the Timeline's instruction bundle carries them; otherwise follow the official MiniMax H3 documentation.

## Mention references with `@`

[![Clip prompt in Raw text mode showing clickable @image reference chips](../assets/screens/clip-prompt-raw.png){ align=right width=260 }](../assets/screens/clip-prompt-raw.png)

Refer to a connected or uploaded reference in the prompt as `@image1`, `@video1`, `@video_audio1` or `@audio1`; the placeholder in an empty prompt reminds you. Under **References in this prompt**, every reference appears as a chip with its thumbnail and name. Click a chip to insert its mention at the cursor.

Mentions turn into H3's native reference tags when the clip is prepared. A reference that is **disabled** (or not connected) is not sent to H3, and its mentions read as a plain description of the subject or sound instead of a reference. See [References and pictures](references.md).

<div style="clear: both"></div>

## The shared prompt

**Project settings → Shared prompt & visual style** holds the **Visual style** (`ComboField`) and shared text added before every clip's prompt: a place to set the look, the setting, or who `@image1` is once. It applies to every clip, including any bridge.

!!! tip "LoRA trigger words (`H3 Timeline.trigger_words`)"
    Load LoRAs with any loader you prefer and wire any `STRING` output (such as LoRA Manager's **TriggerWord Toggle** `filtered_trigger_words`, **Lora Loader** `trigger_words`, or a `PrimitiveString`) into **H3 Timeline → `trigger_words`**. Studio normalizes `,` / `,,` separators, deduplicates case-insensitively, and injects them non-destructively at compile time onto the style line before `[Shot 1]` (`watercolor_fx, ink_outline, Warm hand-painted animation.`)—or right after `[Shot 1] ` (`[Shot 1] watercolor_fx, ink_outline, ...`) when no separate style line exists—without mutating your saved Timeline JSON.

## Effective prompt

Inside **Structured cues & dialogue**, **Effective H3 prompt** (when available, including [timed text](../sound/timed-text.md)) shows the final prompt with references rewritten and any projected lettering window. For still guides, **H3 conditioning prompt** under a candidate shows exactly what the still generator received. Use these to check what the model will actually see.

## Shots inside a clip

A clip can hold several `[Shot N]` stages, each with its own timing. A single simple action needs only one. **Split before Shot N** (in the **Still shots** tab, or **S** at the playhead) turns a shot boundary into two clips. The **Story** writer prefers **short, independently editable clips**, even for a continuous take; for example a 15 s take might be written as 2 + 3 + 4 + 4 + 2 s clips that each continue the last. This is a default, not a rule. You can draw clips of any length.

## Writing for continuity

- **Clean-frame prompt hygiene (CFG=1 turbo has no negative prompt):** Avoid unsolicited analog/post-FX triggers (`35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `crackle`, `vintage`, `lens flare`, `letterbox`, `overlays`) unless you deliberately want those effects. Specify a clean full-frame image with even edge-to-edge illumination, and keep `"crackling"` audio strictly for fire, electrical, or machinery sounds (never room tone/ambience).
- **Lock lighting and exposure across same-scene clips:** Keep light sources, direction, colour temperature, and brightness wording consistent across adjacent boxes of the same scene unless a motivated change occurs.
- **Preserve motion velocity without brake-and-hold exits:** Name the camera move and its speed when it matters (quiet holds and static framing are valid). On a clip followed by a **Continue** clip, carry ongoing motion and camera pace steadily through the end rather than stopping early; reserve stop-and-hold endings for cuts, final clips, or explicit holds.
- **Match framing and cadence on Continue joins:** Start a **Continue** clip from the pose, framing scale, camera speed, subject pace, and lighting the previous clip actually ended in. Avoid jumping from a wide/pull-out shot to a tight close-up or flipping slow/fast pace without a cut.
- Give each distinct action its own `[Shot N]` with playable natural-speed time (~0.8–1.5 s per step, reach, or turn), avoiding both over-compression and stretching a brief move into slow motion.

!!! warning "Text cannot guarantee pixels"
    For exact prop counts or strict start and end poses, inspect and accept first and last [frame guides](frame-guides.md) before rendering. A matching first frame alone does not establish smooth motion in the frames after it.
