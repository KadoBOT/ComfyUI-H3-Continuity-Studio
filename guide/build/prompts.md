# Writing prompts

Each clip has its own beat and prompt in the Right Inspector's **Write** tab.

[![The Write tab](../assets/screens/clip-prompt.png){ align=right width=280 }](../assets/screens/clip-prompt.png)

## Clip beat, prompt & 2-tier structured cues

At the top of **Prompt**, you see the clip's **Story Beat** (a free-text beat with AI actions for **Expand beat**, **Revise clip with AI** with optional Cast creation/updates, and **Update downstream**) and the **Clip prompt** textarea. Both accept native MiniMax-H3 wording directly — the **Story** tab is completely optional.

On **Shots**, each shot has its description, optional **Style**, and dialogue controls; **Soundscape** holds clip-wide soundscape together with per-shot **Scene sound**. Turn on the **Advanced** switch for more detailed prompts: it adds the tabs **Action**, **Camera**, **Effects**, **Lighting**, **Acting** and **Continuity** after **Shots**. Each tab lists every shot with all of that category's fields—for example **Camera** has composition, shot size, camera position, movement, direction, speed, amplitude, subject, focus and depth of field, and **Action** has initial state, trigger, repeatable actions (**Add Shot N action**), contact, reaction and physical response. Fill in only the fields you need; an empty field adds nothing to the prompt. **Add Shot N effect** adds another numbered effect to a shot. Suggestions accept your own wording. These fields produce readable cue lines inside each shot, not another prompt format. The switch is on whenever the clip has advanced details. Turning it off asks first, then removes them from the prompt; turning it on again brings them back into their shots. On a read-only Timeline the switch only shows or hides those fields and counts the hidden ones, for example **3 hidden**, so you can still read every field there.

In **Reference retention**, **Relationship** offers the H3 markers: for pictures, subjects and videos, Fully preserved, Partially preserved, Attribute transfer or Weak reference; for audio, Fully copy, Partially copy, Reference or Weak reference. **Custom…** writes your own marker as typed, and an imported prompt keeps its custom marker.

Shot 1 has no timestamp. Later shots accept playback seconds and format the native timestamp automatically. Starts must increase and fit the clip. Continuing clips also show their replay offset. A changed start applies on leaving the field, pressing Enter or **Apply start**; invalid input stays unsaved until corrected or discarded. A timing change that would move an accepted guide is refused until you remove or reassign that guide.

## Visual camera framing & movement picker

Each shot card on **Shots** includes a compact **Camera** summary bar with a camera picker icon button (and **Advanced → Camera** places matching icon buttons in each shot header and beside **Composition** and **Camera movement**; section tabs scroll horizontally on a single line with left/right arrows and edge fades whenever more tabs lie off-screen):

- **Framing (55 presets):** Browse 55 monochrome storyboard thumbnails across **Shot Size**, **Angle & Roll**, **Lens / Perspective**, **Camera Height**, and **Composition** (plus **Quick Picks** and live search). Picking a framing card fills `Shot size`, `Composition`, and `Camera position` (and `Depth of field` when lens-defining) as clean, editable MiniMax-H3 prompt lines—avoiding unsolicited `35mm`/`16mm` analog screen-FX triggers.
- **Movement & Shots (24 animated archetypes):** Browse looping GIF previews across **Core**, **Tracking & Aerial**, **Arcs & Kinetic**, and **Rigs & Optical**—covering both classic moves and expressive shot rigs (`Vertical Arc`, `180° Arc`, `360° Orbit`, `Pendulum Swing`, `Crane`, `Drone Aerial`, `FPV Flythrough`, `Low-Angle Chase`, `Side Tracking`, `Backward Tracking`, `Selfie Handheld`, `First-Person / Rider POV`, `Mount Rig / SnorriCam`, and `Dolly Zoom`), with one-click **Direction / variant**, **Speed** (`Slow` / `Normal` / `Fast`), and **Amplitude** (`Small` / `Normal` / `Large`) chips.
- **Single-visit pairing, selection memory & camera-aware autocomplete:** Switch between **Framing** and **Movement & Shots** inside the same modal to stage both, inspect the exact cues under **Inspect cues**, and apply in one undo step (automatically turning **Advanced** on). Reopening the picker on a shot remembers its previously applied framing, movement variant, speed, amplitude, and rig-position override directly from the shot's cues. In **Advanced → Camera**, **Camera speed**, **Camera amplitude**, and **Camera subject** use searchable Studio autocomplete inputs (with free-text editing preserved): when a multi-subject framing such as **Over-the-Shoulder (OTS)**, **Two-Shot**, **Profile Face-Off**, or **Foreground / Background Split** is set, **Camera subject** automatically recommends tailored 2-subject combinations from the clip's **Subjects & references** (with Cast names when linked). When a rig move implies a `Camera position` (such as `Selfie Handheld`, `Drone Aerial`, `FPV Flythrough`, or `Mount Rig`) and framing is already set, **Also update Camera position for rig** stays unchecked by default so your framing isn't overwritten unexpectedly. Choosing **Static Shot** automatically clears any stale `Camera direction`.

## ComboField curated presets

Curated creative fields (**Style**, **Composition**, **Camera movement**, **Lighting**, **Shot size**, **Camera position**, **Camera speed**, **Camera amplitude**, **Effect**, **Atmosphere**, **Soundscape**, **Background music**, **Dialogue delivery**, **Reference role or scope**, **Join cue**, **Story format**, and **Visual style**) use Studio's **ComboField** picker:

- **Plain-English presets:** Every suggestion pairs a clear label with a short 3–6 word hint — no jargon required.
- **Free text always wins:** Type any custom wording (including `@image1` mentions or commas) and it commits verbatim without snapping back to a preset.
- **Keyboard friendly:** Press **↓ / ↑** to move through filtered suggestions, **Enter** to accept, or **Esc** to close the dropdown without closing Studio or triggering playback shortcuts.
- **Multi-pick fields** (such as **Soundscape** and **Style**) append comma-separated tags without duplicating existing ones.
- **Never on narrative fields:** Free-text fields (**Beat**, **Clip prompt**, **Action**, **Scene sound**, **Dialogue words**, **Premise**, **Entity description**) intentionally stay plain text areas.

!!! tip "Native H3 prompt structure"
    The demo project's prompts are written in H3's structured style: an `integrated_multimodal_description:` or `detailed_description:` with one or more `[Shot N]` stages, then `overall_soundscape:` and `non_diegetic_music:`. Dialogue goes in `<d>…</d>`. If the optional MiniMax guides are installed, the Timeline's instruction bundle carries them; otherwise follow the official MiniMax H3 documentation.

## Mention references with `@`

Refer to a connected or uploaded reference in the prompt as `@image1`, `@video1`, `@video_audio1` or `@audio1`; the placeholder in an empty prompt reminds you. Under **References in this prompt**, every reference appears as a chip with its thumbnail and name. Click a chip to insert its mention at the cursor.

Mentions turn into H3's native reference tags when the clip is prepared. A reference that is **disabled** (or not connected) is not sent to H3, and its mentions read as a plain description of the subject or sound instead of a reference. See [References and pictures](references.md).

## The shared prompt

**Project settings → Shared prompt & visual style** holds the **Visual style** (`ComboField`) and shared text added before every clip's prompt: a place to set the look, the setting, or who `@image1` is once. It applies to every clip, including any bridge.

## Effective prompt

Inside **Structured cues & dialogue**, **Effective H3 prompt** (when available, including [timed text](../sound/timed-text.md)) shows the final prompt with references rewritten and any projected lettering window. For still guides, **H3 conditioning prompt** under a candidate shows exactly what the still generator received. Use these to check what the model will actually see.

## Shots inside a clip

A clip can hold several `[Shot N]` stages, each with its own timing. A single simple action needs only one. **Split before Shot N** (in the **Shots** tab, or **S** at the playhead) turns a shot boundary into two clips. The **Story** writer prefers **short, independently editable clips**, even for a continuous take; for example a 15 s take might be written as 2 + 3 + 4 + 4 + 2 s clips that each continue the last. This is a default, not a rule. You can draw clips of any length.

## Writing for continuity

- **Clean-frame prompt hygiene (CFG=1 turbo has no negative prompt):** Avoid unsolicited analog/post-FX triggers (`35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `crackle`, `vintage`, `lens flare`, `letterbox`, `overlays`) unless you deliberately want those effects. Specify a clean full-frame image with even edge-to-edge illumination, and keep `"crackling"` audio strictly for fire, electrical, or machinery sounds (never room tone/ambience).
- **Lock lighting and exposure across same-scene clips:** Keep light sources, direction, colour temperature, and brightness wording consistent across adjacent boxes of the same scene unless a motivated change occurs.
- **Preserve motion velocity without brake-and-hold exits:** Name the camera move and its speed when it matters (quiet holds and static framing are valid). On a clip followed by a **Continue** clip, carry ongoing motion and camera pace steadily through the end rather than stopping early; reserve stop-and-hold endings for cuts, final clips, or explicit holds.
- **Match framing and cadence on Continue joins:** Start a **Continue** clip from the pose, framing scale, camera speed, subject pace, and lighting the previous clip actually ended in. Avoid jumping from a wide/pull-out shot to a tight close-up or flipping slow/fast pace without a cut.
- Give each distinct action its own `[Shot N]` with playable natural-speed time (~0.8–1.5 s per step, reach, or turn), avoiding both over-compression and stretching a brief move into slow motion.

!!! warning "Text cannot guarantee pixels"
    For exact prop counts or strict start and end poses, inspect and accept first and last [frame guides](frame-guides.md) before rendering. A matching first frame alone does not establish smooth motion in the frames after it.
