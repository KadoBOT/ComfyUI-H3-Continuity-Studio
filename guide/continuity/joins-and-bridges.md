# Joins and bridges

Every clip after the first says how it meets the clip before it.

## The join types

| Join | How to set it | What H3 gets |
| --- | --- | --- |
| **Continue** | **Cut** and **New scene** both off. | The previous clip's last `context_frames` frames and, with `carry_audio`, its matching audio, frozen as native context. Motion and sound carry on. A continuing clip also uses the previous clip's saved last image as a guide at its first new frame so the pose does not reset. |
| **Cut** | Tick **Cut** in **Settings → Join with previous clip**. | No carried frames: a new camera angle. With [visual memory](visual-memory.md), people, clothes and place can still hold. |
| **New scene** | Tick **New scene**. | A cut to a new place, time or look. Visual memory keeps its history while the new prompt defines the new setting. |
| **Transition** | Available through the [Story bible](../story/cast.md)'s **Join** selector (Continue, Transition, Cut, New scene, with an optional note). | A scene-driven transition generated *inside* H3 that grows out of the scene. It writes the same flags, so rendering is unchanged. |
| **Bridge** | **In-Place Replace (0s)**, **First-to-Last Insert**, or **Continuation Insert** in **Settings → Bridge** on a clip that cuts. | A unified Join Bridge connecting two rendered clips without re-rendering either clip: keep total duration and locked audio unchanged (**In-Place Replace (0s)**), or insert unique transition frames (**First-to-Last Insert** / **Continuation Insert**). See below. |
| **Cut transition / J-L split** | **Settings → Cut transition** on a clip that cuts. | Deterministic CPU-only visual transition (**Cross dissolve**, **Dip to black**, **Dip to white**, or directional **Wipe**, `0–72` frames) and/or independent **J/L audio split edit** (`audio_offset` `-72..72` frames, `audio_crossfade` `0..72` frames). Zero timeline duration change, zero GPU re-renders. See below. |
| **Loop to start** | **Loop to start** switch in **Settings** (available on the **last clip** only). | Locks the last clip's closing frame to Clip 1's opening frame (rendered frame 0, or Clip 1's First guide/slot before Clip 1 renders), suppresses late continuity-protection capstone locking so the ending pose lands smoothly, and trims the duplicate wrap frame with a 35 ms cyclic audio crossfade on full-video export. See [Seamless loop](../build/frame-guides.md#seamless-loop-loop-to-start). |

Story planning chooses between seamless continuation, an in-scene transition and a hard cut according to your story, rhythm and Guide. **Existing Timeline boundaries and Cut flags remain authoritative**: Story never overrides a join you set.

!!! tip "Reversible seam warnings after editing a continuing clip"
    Trimming (`trim_out`), splitting, deleting, or tail-patching a clip whose next clip is set to **Continue** never silently discards the next clip's render or forces it to **Cut**. Studio displays a reversible **seam warning** with explicit actions—**Keep as Cut**, **In-Place Replace (0s)** / **Insert Bridge**, or **Re-render from clip N+1**—and undoing the edit or bypassing the tail patch restores the original seam cleanly. See [Reversible soft seam warnings](../build/video-editing.md#reversible-soft-seam-warnings).

## Join Bridges { #bridges }

A **Join Bridge** turns the hard cut between two *rendered* clips into a generated camera move or transition. **Neither clip renders again**, every clip keeps its own take, and all three bridge modes share unified take history (`takes/`), checkpoints, undo/redo, multi-track overlays, Managed API execution, and MCP authoring.

Choose between three modes in **Settings → Bridge**:

| Mode | Schema `mode` | Timeline delta | Lengths (24 fps) | Engine & anchors | Use it when |
| --- | --- | --- | --- | --- | --- |
| **In-Place Replace (0s)** | `"edit"` | **`0` frames** (unchanged) | `10–120` frames (`17k + 12` presets: **`12, 29, 46, 63, 80, 97, 114`**; default `29f` split `14 / 15`) | Zero-VAE `5f` (`2`-token) prefix/suffix latent carry (`noise_mask = 0.0`, no `AddGuide`) + `<Video 1>`/`<Video 2>` `5f` Ref2VA on `17k + 12` spans with `>= 5f` surviving per side (off-grid/`< 5f` fallback: `2×5f` Ref2VA + outer `AddGuide` trimmed 1f/end) | A [locked recording](../sound/dialogue.md#lock-a-recording) crosses the cut, timing/beats must stay exact, or two mismatched scenes need a seamless transition with zero duration drift. |
| **First-to-Last Insert** | `"flf2va"` | `+frames` (full video only) | `10–120` frames (`17k + 3` presets: **`20, 37, 54, 71, 88`**; default `37f`) | Same shared FLF2VA + 1-frame-per-end trim anchored on `A[V_A - 1]` → `B[0]` | You want deliberate extra transition time between visually different scenes, or between imported, trimmed, patched, or multi-layer clips. |
| **Continuation Insert** | `"insert"` | `+frames` (full video only) | **`12, 29, 46`** frames (default `29f`) | Pure `t2va` latent carry from `A`'s tail + frozen latents from `B`'s head | You want classic latent-carry blending between visually matching scenes and adding time to the full video is fine. |

### Add and configure a bridge

Select a clip after clip 1 that starts with **Cut** or **New scene** (with an abutting clip before it on the same track), and open **Settings → Bridge**.

[![The bridge panel](../assets/screens/bridge.png){ align=right width=300 }](../assets/screens/bridge.png)

In the empty state, pick one of three buttons—**+ In-Place Replace (0s)**, **+ First-to-Last Insert**, or **+ Continuation Insert**—or drag an `[In, Out]` range straddling a cut seam on the Timeline and click **Edit range** to create an **In-Place Replace (0s)** bridge covering that exact span.

Both **In-Place Replace (0s)** and **First-to-Last Insert** work across **native H3 takes**, **imported external videos**, **trimmed** (`trim_in`/`trim_out`), **razor-split** (`source_take`), **exact-length**, **outdated** (`kept`), **patched**, and **multi-layer (`layers`)** clips whenever both sides have rendered footage and enough surviving frames (`>= 1` visible frame per side for **First-to-Last Insert**; `V_A - left >= 1` and `V_B - right >= 1` for **In-Place Replace (0s)**, or `V_B - right >= 2` when the final clip uses **Loop to start**). **Continuation Insert** requires at least **5 visible frames** on each side.

While a recording is [locked to the sequence clock](../sound/dialogue.md#lock-a-recording) across the cut, **In-Place Replace (0s)** stays enabled and keeps total duration and locked audio untouched; time-inserting modes (**First-to-Last Insert** and **Continuation Insert**) warn and advise switching to **In-Place Replace (0s)**, bypassing, or removing the bridge.

The unified Bridge panel provides mode-adaptive controls:

- **Mode selector**: switch freely between **In-Place Replace (0s)**, **First-to-Last Insert**, and **Continuation Insert**. Re-rendering after a mode switch automatically archives the previous mode's take under `takes/` so you can compare or revert via [Takes](takes.md).
- **Length**: `17k + 12` grid-native presets for In-Place Replace (**`12, 29, 46, 63, 80, 97, 114`** — generating `5 + N + 5 = 17k + 5` with zero-VAE `5f` latent carry), `17k + 3` presets for First-to-Last Insert (**`20, 37, 54, 71, 88`** — generating `N + 2 = 17k + 5`), or any custom integer `10–120` frames (`12, 29, 46` for Continuation Insert).
- **Before cut / After cut split** *(In-Place Replace only)*: numeric field and split slider (`1 .. N-1`, clamped so at least 1 surviving frame remains on each side) controlling how many frames come from the tail of clip A vs the head of clip B.
- **Seed**: fixed seed with a shuffle button for fresh takes.
- **Camera move (`Pick move…`)**: opens the **Visual Camera Picker** in **movement-only mode** with all **30 animated camera-movement archetypes** across 5 physical-axis tabs, **`+ Combine 2nd move`** (hard 2-axis cap with live conflict dimming), and **12 Combos & Weird Recipes** (e.g., *Rising Spiral*, *Pull-Pan Reveal*, *Gritty Chase*), plus independent Move 1 / Move 2 direction/variant chips, speed (`slow`, `normal`, `fast`), and amplitude (`small`, `normal`, `large`). Choosing a 1- or 2-axis camera move (or a non-`Auto` seam cue) compiles a complete ready-to-render prompt automatically, even if the bridge prompt box is left blank.
- **Seam cues (`seam_mode`)** *(First-to-Last Insert & In-Place Replace)*:
  - **Auto (H3)** (`auto`): lets MiniMax-H3 resolve the transition naturally from Picture 1 to Picture 2 using your camera move and prompt.
  - **Motion blur** (`motion_blur`): adds a brief kinetic motion-blur cue at the peak of the camera move so differing scenes sweep cleanly out and in.
  - **Rack focus** (`rack_focus`): adds a soft optical defocus through the midpoint before sharpening onto Picture 2.
  - **Foreground pass** (`foreground_pass`): passes briefly behind a natural foreground silhouette or architectural edge at the midpoint.
  All seam cues are CFG=1-safe (zero screen-FX lint tokens).
- **Audio (`audio_mode`)** *(In-Place Replace only)*:
  - **Keep original audio** (`keep_original`, default): pins the real audio covering the edit window via `latents.pin_target_audio` during sampling (strict 3-tier priority: active `pin_target_audio` lane → overlapping locked `in_full_video` audio tracks → spliced clip A/B waveforms) and plays lossless original audio with a 20 ms raised-cosine crossfade on export—zero Audio-VAE generational loss and zero drift.
  - **Regenerate audio** (`regenerate`): generates fresh transition audio alongside the new video, trimmed by 1 frame on each end and crossfaded at the outer boundaries.
  *(First-to-Last Insert and Continuation Insert always generate audio for their newly inserted frames.)*
- **Bypass**: toggles the bridge out of full-video, draft, and multi-track playback **without deleting its rendered take**, letting you instantly A/B-compare the original hard cut against the rendered bridge using **Play join**.
- **Bridge prompt & AI Draft Bridge**: write transition prose directly or click **AI Draft Bridge** (`POST /h3c/story/bridge-draft`) to have your wired ComfyUI `Generate Text` node or configured HTTP AI backend inspect the exact mode-aware boundary keyframes (`A[V_A - 1]` / `B[0]` for insert/FLF2VA, or `A[V_A - left - 1]` / `B[right]` for In-Place Replace) along with your chosen 1- or 2-axis camera move (forwarding both primary and secondary movement fields), seam cue, and audio mode, proposing a CFG=1-safe prompt (never auto-renders).
- **Render bridge**, **Play**, **Play join**, and **Remove**: render only this bridge, audition the bridge take itself (scrubbing continuously across `[start - left, start + right)` for **In-Place Replace**, or holding at the cut for inserting bridges), audition ±1.75 s around the join in context with the full soundtrack, or remove the bridge.

On the Timeline—both the classic single-track strip and multi-track **TrackEditor** (`All video lanes` summary and expanded video rows)—a clickable **diamond** marks every bridge (color-coded by mode and status, dimmed when bypassed or pending), and **In-Place Replace (0s)** bridges also draw a spanning **bracket overlay** across `[cut - left, cut + right)`.

### What H3 renders

#### Shared FLF2VA engine (`First-to-Last Insert` and `In-Place Replace`)

Both **First-to-Last Insert** (`mode: "flf2va"`) and **In-Place Replace (0s)** (`mode: "edit"`) run through one shared endpoint-driven `MiniMaxH3ImageToVideo(first_frame, last_frame)` pass:

1. Studio extracts the two exact boundary frames from the visible/composited footage (stretching mismatched aspect ratios to exact `(width, height)` via `crop="disabled"` so there is zero aspect-ratio jump on export):
   - **First-to-Last Insert**: `Picture 1 = A[V_A - 1]`, `Picture 2 = B[0]`.
   - **In-Place Replace (0s)**: `Picture 1 = A[V_A - left - 1]`, `Picture 2 = B[right]`.
2. H3 generates `G = next_grid(N + 2)` frames (`17k + 5`, natively equal to `N + 2` on all `17k + 3` presets) with the FL2VA timestamp alignment header, your prompt, camera clause, and optional seam cue—and with `pin_target_audio` when **In-Place Replace** uses **Keep original audio**.
3. `H3C_SaveSegment` trims `trim_start_frames = 1` duplicate endpoint frame from the front and back (with sample-exact audio slicing at 24, 48, and 72 fps), delivering the `N` unique interior frames (`br[1..N]`) directly between `Picture 1` and `Picture 2` with zero duplicate boundary frames.

| Preset interior frames (`N`) | Generated run (`G = N + 2`) | Duration at 24 fps |
| --- | --- | --- |
| 20 | 22 | 0.83 s |
| 37 | 39 | 1.54 s |
| 54 | 56 | 2.25 s |
| 71 | 73 | 2.96 s |
| 88 | 90 | 3.67 s |
| 105 *(In-Place Replace)* | 107 | 4.38 s |

#### Continuation Insert (`mode: "insert"`)

An insertion bridge carries the last frames of the clip before from its saved latents (as a continuing clip does) and freezes the first frames of the clip after the same way (encoding via `vae`/`audio_vae` automatically when edges are off-grid, trimmed, patched, or stacked). H3 generates only the frames in between. With 39 context frames and clips of at least 39 frames:

| New frames | Run | Adds to the full video |
| --- | --- | --- |
| 12 | 90 | 0.50 s |
| 29 | 107 | 1.21 s |
| 46 | 124 | 1.92 s |

All Join Bridges send **no** external reference pictures, guides, timed text, or visual memory (raw `@mentions` are stripped and `<Video 1>` is never used); the boundary frames or frozen latents carry the visual look at both ends.

### Only the full video gets longer

Time-inserting bridges (**Continuation Insert** and **First-to-Last Insert**) live on the join, outside the clips. Clip starts, audio lanes, timed text, the seconds the Story writes for, the check, drift, memory and pins never see them. The full video plays each active rendered inserting bridge between its two clips, so after a 29-frame inserting bridge before clip 4, everything from clip 4 on plays 1.21 s later in the full video than on the Timeline. A recording ticked [In the full video](../sound/audio.md#in-the-full-video) moves with the clips: it stops where an inserting bridge plays and goes on after it from where it stopped, so each clip still plays over the part of the recording it has on the Timeline, and the inserting bridge plays its own audio in between — unless the lane is set to [play through bridges](../sound/audio.md#plays-through-bridges), which keeps it running and moves what the later clips hear. For a recording that must play without a break, use **In-Place Replace (0s)** or [lock it](../sound/dialogue.md#lock-a-recording) and keep the cut.

By contrast, **In-Place Replace (0s)** (`mode: "edit"`) adds **`0` frames** (`delta_frames = 0`): every clip keeps its exact start frame and every locked or ticked recording stays sample-locked across the cut. If an on-screen or unknown [dialogue cue](../sound/dialogue.md) overlaps `[cut - left, cut + right)`, the Bridge panel displays a non-blocking amber warning so you can inspect lip-sync (with **Keep original audio**) or switch away from **Regenerate audio** if you want to preserve spoken words.

### When a bridge needs a render

A bridge needs a render when it has no take yet, or when its mode, prompt, camera move, seam cue, audio mode, length/split or seed changed, the node's width, height, context or audio changed, a clip beside it rendered again, an adjacent trim/patch/layer on its watched edge changed (**Edge stale · re-render**), or (for **In-Place Replace** with **Keep original audio**) an overlapping pinned/locked audio track changed. Swapping non-locked background music never invalidates rendered bridges, and toggling **Bypass** or editing a sibling bridge never cascades stale invalidations to adjacent cuts.

Until a bridge renders (or while **Bypass** is on), the full video leaves it out and the join plays as a hard cut. The state line says which:

| Line | Means |
| --- | --- |
| Rendered, 37 frames. | The full video plays it. |
| Bypassed — playing original cut. | A rendered take is saved on disk, but **Bypass** is on so playback uses the untouched cut. |
| Edge stale · re-render. | An adjacent trim, patch, layer, or flattened take modified the bridge's watched edge (`window = 1` for First-to-Last Insert; `left + 1` / `right + 1` for In-Place Replace; `context` window for Continuation Insert). |
| Needs a render: box 3 rendered again. | It has an older take, which the full video leaves out until re-rendered. |
| Plays as a cut until it renders. | No take yet. |
| Render box 3 first. | A clip it joins isn't rendered. |
| Waiting for the Timeline's status. | The Studio hasn't read the status since the last edit. |

A bridge that violates surviving-frame bounds (including cross-bridge non-overlap across a shared middle clip, or leaving `< 2` surviving frames on a final clip with **Loop to start**), or that has no prompt, no camera move, and `seam_mode: "auto"` with an empty shared prompt, turns red and explains what to fix before rendering.

### Previewing bridges (live and rendered)

- **Live denoising preview while rendering (and Studio Live PiP):** Just like clips, all three bridge modes (**In-Place Replace (0s)**, **First-to-Last Insert**, and **Continuation Insert**) stream live denoising previews during sampling before the render finishes. In **Classic / Viewer**, the video stage displays live steps for the rendering bridge alongside **Stop** and a **PiP** pop-out toggle; in **Expanded Timeline**, live preview frames and a **Stop** button appear in the top live banner, on the active bridge card in the nested **`↳ Bridges`** lane (including zero-time **In-Place Replace** bridges), and inside the open Bridge Composer—hover a live preview to enlarge it, or click to pin a persistent, draggable **Studio Live PiP** window that auto-follows active clip and bridge renders across all Studio tabs.
- **Rendered bridge playback (Classic & Viewer):** Click the bridge diamond on the Timeline and press **Play** in **Settings → Bridge**, or use the **Bridge → Clip N** toggle in the **Viewer** bar to watch and scrub the rendered bridge take directly. Use **Play join** to audition the cut in context, or open **Takes** to audition active and archived bridge takes.
- **Rendered bridge playback (Expanded Timeline):** Every bridge (`In-Place Replace (0s)`, `First-to-Last Insert`, `Continuation Insert`, and bypassed bridges) appears as a first-class card in the dedicated nested **`↳ Bridges`** lane directly under the **Video** lane (with shaded time-spacers on the Video lane for time-inserting bridges and automatic collision-free sub-rows when zoomed out). Rendered bridge cards display a thumbnail, status indicator, inline **Play** (or **Space** when focused), and **Watch in Viewer**; opening the **Bridge Composer** shows an inline video player alongside **Viewer** and **Play join**, and the seam **Join** popover provides a quick **Play bridge** action.

### Rendering and removing

| Button | Renders |
| --- | --- |
| **Render bridge** | Only this bridge (even if **Bypass** is currently on), keeping both clips intact. |
| **▶ Render N remaining** | Every clip without a saved take, then every active (non-bypassed) bridge that needs a render and has no problem, in Timeline order. |
| **Render next** | The next clip, or once every clip is rendered, the next active bridge. |
| **Play** / **Play join** | Plays the bridge take alone (scrubbing across `[start - left, start + right)` for In-Place Replace), or plays ±1.75 s around the cut in full-video context. |

Nothing renders a bridge again by itself. **Remove** takes it out so the join plays as a cut (archiving earlier bridge takes into `takes/`). Turning **Cut** and **New scene** off on its clip, deleting the clip or the one before it, or moving it to the front also removes the bridge. **Undo** restores the bridge with the clip. Earlier bridge takes remain recoverable via [Takes](takes.md).

## Replacement bridges

Zero-time in-place transitions around a cut are now powered by **In-Place Replace (0s)** (`mode: "edit"`, described under [Join Bridges](#bridges) above), which uses the shared FLF2VA + 1-frame-per-end trim engine and unified `manifest["bridges"]` storage. An inserted bridge interrupts a recording that plays across the cut unless the lane is set to [play through bridges](../sound/audio.md#plays-through-bridges).

!!! note "Legacy `mode: "replace"` bridges remain disabled"
    Older experimental Timelines that contain a legacy `mode: "replace"` entry still parse safely without corrupting the project, but legacy T2VA dual-end replacement generation stays permanently switched off (`replacement.UNAVAILABLE`). For any legacy `mode: "replace"` entry in an existing Timeline, the Bridge panel shows a read-only migration banner so you can switch it to **In-Place Replace (0s)** (`mode: "edit"`) or remove it.

!!! note "Feature flag & older installs"
    Timelines using **First-to-Last Insert**, **In-Place Replace (0s)**, bridge `camera`, `seam_mode`, `audio_mode`, or `bypass` automatically declare `"join-bridges-1"` in `timeline.requires`. Pure legacy **Continuation Insert** (`mode: "insert"`) Timelines omit `"join-bridges-1"` and stay backward-compatible.

## Cut transitions and J/L split edits { #cut-transitions }

A **Cut transition** blends two rendered clips across a hard cut purely on CPU during full-video and multi-track export—**zero GPU re-renders**, **zero duration change**, and **zero change to clip layout keys**.

Select any clip after clip 1 that starts with **Cut** or **New scene** (with an abutting same-track predecessor) and open **Settings → Cut transition**:

- **Visual transition (`type`, `frames`, `direction`)**:
  - **None** (`"none"`): hard visual cut (use this when you only want a J-cut or L-cut audio split).
  - **Cross dissolve** (`"cross_dissolve"`): linear cross-dissolve in HDR-safe float32 RGB across `frames` (`0–72`, presets `6, 12, 24, 36, 48`).
  - **Dip to black** (`"dip_to_black"`) / **Dip to white** (`"dip_to_white"`): two-half dip through black (`0.0`) or white (`1.0`) across `frames`.
  - **Wipe** (`"wipe"`): smooth anti-aliased directional wipe with `direction`: `"left"`, `"right"`, `"up"`, or `"down"`.
- **J/L audio split edits (`audio_offset`, `audio_crossfade`)**:
  - **Audio split offset (`audio_offset`, `-72..72` frames)**: negative values create a **J-cut** (the incoming clip's audio starts early before the visual cut); positive values create an **L-cut** (the outgoing clip's audio lingers past the visual cut).
  - **Audio crossfade (`audio_crossfade`, `0..72` frames)**: raised-cosine equal-power crossfade centered on the shifted audio boundary (`0`, or cuts without real handle overlap, fall back to Studio's default ±3 ms de-click micro-fade).
- **Handles vs. edge frames & zero-time guarantee**: Visual transitions consume available trim handles (`trim_out` post-roll on clip A, `trim_in` pre-roll on clip B) first and fall back to blending surviving edge frames (never exceeding half of either clip's played duration) when no trim handle exists. J/L audio shifts and audio crossfades bound strictly to real available audio handles (borrowing asymmetrically when only one clip has trim handles, or falling back to a ±3 ms de-click micro-fade when no real handle overlap exists) so lip-sync stays exact without sample duplication. Total video and audio duration and `video_clock` remain exact. When a sequence has no active visual transitions and no continuation seams, full-video assembly preserves its fast lossless packet-copy path.
- **Conflict with AI Join Bridges**: A cut cannot run both an active (non-bypassed) AI **Join Bridge** and an active (non-bypassed) visual **Cut transition** at the same time. Bypass either one (or click **Bypass AI bridge** in the Cut transition panel) to A/B compare them without deleting any takes. Audio-only J/L split edits (`type: "none"`) remain valid on plain cuts.
- **Feature flag**: Timelines with `cut_transitions` automatically declare `"cut-transitions-1"` in `timeline.requires`.

With [Lock audio to boxes](../sound/audio.md#lock-audio-to-boxes), a time-inserting bridge (**Continuation Insert** or **First-to-Last Insert**) is silent in that lane (unless the lane is set to [play through bridges](../sound/audio.md#plays-through-bridges)) and plays its own audio, while following boxes keep their assigned source windows; **In-Place Replace (0s)** adds zero time so every box-locked and sequence-locked recording stays on its exact original clock. Box locking stays off when enabling it would change how a selected soundtrack plays around an inserted bridge, and identifies the bridge to resolve; no bridge is automatically removed or converted.
