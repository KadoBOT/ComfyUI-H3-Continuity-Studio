# Visual memory

When a film cuts to a new angle, H3 normally sees only the new prompt, so a room, a coat or a house can change. **Visual memory** shows H3 earlier moments of the film so a later clip keeps what they established.

[![The same room from another angle](../assets/memory-comparison.png)](../assets/memory-comparison.png)

*Left: the first clip's room. Right: a later clip from another camera angle, rendered with selected moments from the first clip.*

## How it works

Each remembered moment is a **five-frame** window handed to H3 as a native video reference (`<Video N>` in the prompt). For unedited clips, Studio reads the window directly from the saved clip's original video latent with zero pixel round trip—reusing cached raw keyframes (`_mem.zip`) or un-post-processed segment video on disk for H3's text encoder when available so the video VAE does not have to re-decode. For patched clips, a **single unfaded, unmasked patch** covering the full remembered window still uses this zero-VAE fast path and slices latents directly from the patch (reading its `_mem.zip` or MP4 for text-encoder presentation). When a remembered clip has **multiple patches, edge fades, an active spatial mask, or speed/reverse retiming**, Studio falls back to the composited clip video (`stack@<clip_id>.mp4`) and VAE-encodes only the selected window, which requires `H3C_Timeline.vae` to be connected. There is no extra model or dependency. Memory is video only; `carry_audio` still owns seamless audio overlap.

At a **same-scene cut** without speech, **Same scene** (`scene`), **Selected moments** (`selected`) and **Cast** (`cast`) also supply a **capped trailing replay** (up to **22 frames / ~0.92 s**, phase-aligned to H3's 17-frame grid and taken strictly from the preceding clip's own played frames—never its prior carried overlap), so layout, object appearance and ongoing movement carry over without bloating Qwen3-VL or sparse attention. **Scene tail (latest)** (`scene_tail`) and **FramePack pyramid** (`framepack`) stay at a compact five-frame closing view (never triggering the 22-frame replay), and a **New scene** cut never replays the previous scene.

When someone speaks on either side of a same-scene cut, the trailing replay is left out: H3 copies its lip movement onto the new shot, so the new clip's lines go out of sync. The clip remembers the five frames before the cut in its place. Speech here means a [dialogue cue](../sound/dialogue.md) that isn't all voiceover, or typed `<d>` lines. Because **FramePack pyramid** already uses a compact five-frame Tier 2 working horizon instead of a 22-frame trailing replay, it avoids trailing-replay lip-sync interference on speaking cuts automatically.

## The six modes

Choose one in a clip's **Continuity → Visual memory** (or set `memory` via MCP / project JSON for `framepack`, see below).

[![The Visual memory section with two selected moments](../assets/screens/visual-memory.png){ align=right width=300 }](../assets/screens/visual-memory.png)

| Mode | Value | What the clip is shown |
| --- | --- | --- |
| **Same scene** | `scene` | The scene's establishing view and a midpoint from the preceding clip. On a same-scene cut it carries no overlap frames, remembering a trailing replay (up to 22 frames) when silent or the last five frames when speaking. This is the default for drawn and Story-planned clips without a bible. |
| **Scene tail (latest)** | `scene_tail` | Only the latest five-frame moment of the preceding clip in the current scene (skips scene-start frame 0 and never triggers the 22-frame replay), avoiding outdated posture or blocking after earlier continuations. |
| **Selected moments** | `selected` | Up to three views **you** choose, from any earlier clip, including across scenes, each with a description of the details to keep. |
| **Cast** | `cast` | On a Timeline with a [Story bible](../story/cast.md): each scheduled character as they look *now*, and the place. |
| **FramePack pyramid** | `framepack` | An O(1) three-tier hierarchical visual memory pyramid for long multi-clip scenes: an immutable Tier 0 scene root, up to 6 submodular Tier 1 landmarks at `H/2 × W/2`, and a full-resolution Tier 2 working horizon. |
| **Off** | `off` | No memory. The clip behaves as before. |

A cut marked **New scene** starts a fresh scene without replaying the previous scene's video: **Same scene** and **Scene tail** start empty, **Cast** recalls only the scheduled characters' compact views (and the new place if seen earlier), **Selected moments** keeps only the moments you picked, and **FramePack pyramid** recalls the returned place's Tier 0 root and earlier location views (if returning to a previously seen `schedule.place` in its active look) plus recurring scheduled characters and explicit pins without replaying the previous scene. An appearance change also starts a new scene. When Story plans clips it marks new scenes for you.

### FramePack pyramid (`framepack`)

**FramePack pyramid** packs long-scene visual history into a constant-size token budget across three tiers:

- **Tier 0 — Scene root:** A clean Phase-0 (`t % 5 == 0`, 1-frame) establishing latent from the start of the scene (or the first clip at a returned location) at full `1x` (`H × W`, stepping down to `H/2 × W/2` only under a tight token budget). Locking Tier 0 preserves baseline lighting, color palette, and room geometry across long 10–50+ clip scenes.
- **Tier 1 — Submodular mid-history landmarks (`H/2 × W/2`):** Up to **6** diverse earlier clips (`DEFAULT_MAX_TIER1_LANDMARKS = 6`) chosen by greedy submodular **Novelty + Entity Coverage + Exponential Recency** scoring (with explicit user pins prioritized). Each landmark is extracted as a clean Phase-0 1-frame latent, phase-stabilized to Tier 0's per-channel mean/std to strip mid-chain drift, and spatially area-pooled to **`H/2 × W/2`** (snapped to even multiples of 2 for `patch_size=(1, 2, 2)`, using 4× fewer spatial DiT tokens per frame).
- **Tier 2 — Working horizon:** The immediate preceding **5-frame** (`2`-token) cut tail on a same-scene cut—or a 5-frame pre-carry horizon window on continuations when the preceding clip has at least 17 frames ahead of the 39-frame carried seam—kept at full `1x` (`H × W`) resolution for local detail continuity.
- **New scenes & speech:** On a **New scene** cut, `framepack` never replays the previous scene; if the clip returns to an earlier `schedule.place` in its active look, it anchors Tier 0 to that location's establishing clip and gathers earlier views at that location into Tier 1 (alongside recurring scheduled Cast appearances and explicit `memories` pins). Because Tier 2 is always a compact 5-frame window rather than the 22-frame trailing replay, speaking cuts do not inherit lip movement from the previous shot.

!!! note "How to enable `framepack`"
    The Studio Clip Inspector dropdown (**Continuity → Visual memory**) currently lists **Off** and the four active modes (**Same scene**, **Scene tail (latest)**, **Selected moments**, and **Cast**). To use `framepack` on a clip, configure `memory="framepack"` through the MCP tools **`h3_timeline_edit`** or inspect anchor recommendations with **`h3_continuity_identity_matrix`** (see [MCP for AI agents](../automation/mcp.md)), or set `"memory": "framepack"` on the clip in the project JSON.

## Selected moments, step by step

1. Select the **later** clip and open **Continuity → Visual memory**; choose **Selected moments**.
2. Pick the **Earlier clip**. Its rendered video plays in the panel, and **At** follows the playhead; you can also type a time to jump there.
3. Stop where the clip shows what matters, describe it next to **Remember**, for example `red brick house, blue door, three upstairs windows`, and press **Remember** (or Enter). The moment is kept at that exact time. Up to three can be remembered.
4. **Render the source clip first**. Until it is rendered you can still type the time, but there is nothing to watch. A **Cut** can reuse an older saved take on disk as long as its box identity, latents/media, and resolution match; continuing clips still require current memory sources, and missing, outdated (on a continuation), or incompatible sources stop with a clear error.

Remembered moments are listed under **Remembered**, for example *Clip 1 · 0.70 s · the living room, wide view*. Edit the description in place, **Show** plays the earlier clip from that moment, and **Remove** forgets it. Moments the clip remembers on its own at a same-scene cut are listed below, for example *Also remembered at the cut: Clip 3 · Trailing replay · the previous shot before this cut*. H3 snaps each moment to a 17-frame boundary and reads 5 frames (or up to 22 frames for a trailing replay), so the window can begin slightly before the time you picked. For a continuing source clip, the time refers to the delivered footage, and a window never starts inside the replayed overlap.

## What re-rendering does

Regenerating a clip that another clip remembers marks the dependent clip as **needing a render**, in both the status and the clip's tooltip, which says why.

## The bundled example

The repository's memory demo has six clips and one bridge: a detailed living room, a cut outside the house, a bridge to another porch view, a cut back inside using selected moments from the first clip, a corner view of the room, and a continuing reading shot whose own memory is **Off** because continuation already carries the clip before. [Reproduce it](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/MEMORY-DEMO.md) with `examples/projects/memory_demo.json`; no uploaded references or credentials are needed. It was rendered at 1024 × 576, 24 fps, with 39 carried frames. Exact output depends on the weights, sampler and LoRAs, and fixed seeds do not guarantee identical output across setups.

!!! info "Validation boundary"
    Regression checks cover latent reuse, delivered-time offsets, cross-cut recall, source invalidation and the editor. The full renderer has not been visually benchmarked with every memory mode. A fair test renders the same seeds with memory off, automatic scene memory and a hand-picked view, then compares details, motion at the joins, runtime and VRAM.
