# H3 Continuity Studio 3.0 — Complete Tutorial Script

**Title:** Long Films from Short Clips: H3 Continuity Studio 3.0, Start to Finish  
**Format:** 1920×1080, 24 fps, H.264 + AAC 48 kHz, MP4 chapters (`sec_00`–`sec_07`)  
**Voiceover:** Google Gemini `gemini-3.8-flash-tts` (`Kore` narrator via `docs/tutorial-video/edit/voiceover.py`)  
**Recordings:** Isolated Playwright captures against live ComfyUI (`127.0.0.1:8188`) + built Feature Wizard (`.tmp/site`)

---

## Section 0 — Cold Open & Live Demo Showcase
- **Chapter ID:** `sec_00`
- **Chapter Title:** `0. Overview of H3 Continuity Studio 3.0`
- **Voice Style:** `warm, confident, clear technical tutorial narrator`

### On-Screen Visuals
- Compact Studio 3.0 title slate (`Classic Studio · Expanded Timeline · 25 Custom Nodes · MCP`).
- Playback of the newly live-rendered 3-shot `Lantern Pier` demo film built from scratch inside Studio during this tutorial.

### Narration
MiniMax H3 generates video and audio in short clips. H3 Continuity Studio turns them into continuous films inside ComfyUI—with Classic Studio, Expanded Timeline, twenty-five custom nodes, and MCP automation. Let us build one from scratch.

---

## Section 1 — Blank Node Graph to 25-Node Reference Workflow
- **Chapter ID:** `sec_01`
- **Chapter Title:** `1. Blank ComfyUI Graph & 25 Custom Nodes`
- **Voice Style:** `clear, steady, instructive technical narrator`

### On-Screen Visuals
- Starts on a completely blank ComfyUI node graph (`app.graph.clear()`).
- Adds and wires the core pipeline live (`UNETLoader`, `CLIPLoader`, `VAELoader`, `ModelPreviewOverrideKJ` TinyVAE, `H3C_Timeline`, `H3C_ContinuationModel`, `H3C_ContinuityProtection`, `SamplerCustomAdvanced`, `H3C_DiskCache`, `H3C_ContextAVDecode`, `H3C_SaveSegment`).
- Loads `examples/h3c_reference_all_nodes_studio.json` and pans across all 6 labeled node groups covering all 25 `H3C_*` nodes and `H3FaceAtlas*` FaceRefiner.

### Narration
Start on a blank ComfyUI node graph. Add your MiniMax H3 UNet, MiniMax CLIP, Video VAE, Audio VAE, and `ModelPreviewOverrideKJ` with `taeh3_full.safetensors` for live previews inside Studio, then wire `H3C_Timeline` through `H3C_ContinuationModel`, `H3C_ContinuityProtection`, `SamplerCustomAdvanced`, `H3C_DiskCache`, `H3C_ContextAVDecode`, and `H3C_SaveSegment`.

Load `examples/h3c_reference_all_nodes_studio.json` to inspect all six groups and twenty-five custom nodes: loaders and TinyVAE in Group 1; `TextGenerateV2` and `H3C_ChunkMediaSource` in Group 2; `H3C_MiniMaxH3ImageStill`, P-H3 stills, and `H3C_SceneMap` in Group 3; core sampling and cache in Group 4; `H3FaceAtlas` FaceRefiner in Group 5; and `H3C_ExportContinuousLatent` in Group 6.

---

## Section 2 — Open Studio, New Empty Project, Story & Cast
- **Chapter ID:** `sec_02`
- **Chapter Title:** `2. New Empty Project, Settings, Story & Cast`
- **Voice Style:** `warm, energetic, clear walkthrough narrator`

### On-Screen Visuals
- Clicking `Open Studio` on `H3C_Timeline` into Classic Studio.
- Opening `New project` dialog, naming the empty project `Lantern Pier`, and creating it from scratch.
- Configuring `Project settings` (Shared prompt, `Long continuing chains` protection, autosave, checkpoints) and graph dimensions (`768x448`, `24 fps`, `context_frames`, `carry_audio`).
- Opening `Story` (`Brief`, `Outline` with `TextGenerateV2`, `Continuity`, `Checkpoints`) and `Cast` (`+ Add entity` for Character `Mira` and Location `Lantern Pier`).
- Generating a live reference still via `H3C_MiniMaxH3ImageStill`, approving `@image1` with `Use as reference`, and inspecting `Shots` frame guides and `H3C_SceneMap`.

### Narration
Click `Open Studio` on `H3C_Timeline` and open `New project` to start from a completely empty timeline with zero clips. Give your film a title like `Lantern Pier`, choose a Library folder, and click `Create project`.

First, open `Project settings` to write a shared prompt that applies to every shot, enable `Context noise` and frame guidance under `Long continuing chains` for burn-in protection, and confirm Autosave is active. You can also click `Save checkpoint` at any milestone to lock a lightweight JSON snapshot before making big edits, while resolution, context frames, and carry audio remain synced on `H3C_Timeline`.

Next, open the `Story` workspace. In `Brief`, enter your premise, choose a format preset like `Short film`, and set target duration and pacing. Because `TextGenerateV2` is wired to `H3C_Timeline`, you can draft a timed multi-clip `Outline`, review `Continuity` notes, and organize `Checkpoints` before rendering a single frame.

Now switch to `Cast` and add your characters, places, and props. Here we define `Mira` and `Lantern Pier`, set the shared visual style, schedule `Mira` onto Clip 1, and enable `Prepare characters` so `H3C_MiniMaxH3ImageStill` generates live reference stills right inside Studio. Click `Use as reference` to lock `@image17`, or open `Shots` and `H3C_SceneMap` for exact `First` frame guides and top-down camera blocking.

---

## Section 3 — Building Clips, Camera Picker & Live GPU Movie Render
- **Chapter ID:** `sec_03`
- **Chapter Title:** `3. Building Clips, Camera Picker & Live GPU Render`
- **Voice Style:** `warm, focused, clear walkthrough narrator`

### On-Screen Visuals
- Adding 3 clips from zero on the empty timeline (`Clip 1` 56f `17k+5`, `Clip 2` 51f `17k`, `Clip 3` 56f `17k+5`).
- Opening `prompt_spec` structured sections (`Summary`, `Shots`, `Soundscape`) and `@image1` mention autocomplete.
- Opening Visual Camera Framing & 2-Axis Movement Picker (`Medium Shot`, `Slow Push In`).
- Clicking `Render remaining` inside Studio, pinning `Pin PiP` to watch real-time `ModelPreviewOverrideKJ` TinyVAE step previews and live progress, then playing the freshly rendered 3-shot `Full video` in the Viewer.

### Narration
Return to the Viewer and build your movie shot by shot with `+ Add clip`. Enable `Exact length` or snap every clip length to the `17k plus 5` or `17k` frame grid so MiniMax H3 video and forty-hertz audio align cleanly without dropped frames.

For Clip 1, set fifty-six frames, open `prompt_spec` `Sections`, and separate the summary, shot subject, main action, and scene sound while referencing `@image17` for our approved `Mira` character sheet. Click the Camera icon to open the Visual Camera Framing and two-axis Movement Picker. Picking a framing preset and directional camera motion writes clean, H3-tested camera cues straight into your shot, and you can inspect the compiled prompt anytime in `Raw text`.

Add Clip 2 at fifty-one frames as a seamless continuation and Clip 3 at fifty-six frames as a reverse-angle cut to complete our three-shot sequence. Now click `Render 3 remaining` right inside Studio. As ComfyUI samples each shot on the GPU, click `Pin PiP` in the header to monitor real-time `ModelPreviewOverrideKJ` TinyVAE step previews and remaining step timing across every screen. Once all three clips finish, switch the Viewer to `Full video` and press Play to watch our freshly generated three-shot film end to end.

---

## Section 4 — Continuity, Visual Memory & Unified Join Bridges
- **Chapter ID:** `sec_04`
- **Chapter Title:** `4. Continuity, Visual Memory & Join Bridges`
- **Voice Style:** `analytical, clear, engaging narrator`

### On-Screen Visuals
- Inspecting `Continue` (Clip 1 -> Clip 2), `Cut` (Clip 2 -> Clip 3), and `New scene` joins on the live `Lantern Pier` project.
- Switching Visual Memory modes (`Same scene`, `Scene tail`, `Cast`, `Selected moments`, `Off`) and viewing source moments.
- Opening `Expanded Timeline` to display live SVG Visual Memory rails and pills across clips.
- Adding a Unified Join Bridge before Clip 3 (`Edit` zero-time Ref2VA replace, `FLF2VA`, `Insert` + `AI Draft Bridge`) and opening `Continuity check` for CIELAB drift diagnostics.

### Narration
Every seam between clips defines how time and visual context flow across your movie. Clip 2 uses `Continue` to carry trailing latent frames and synchronized audio seamlessly from Clip 1 without breaking motion. Clip 3 switches to `Cut` for a fresh reverse angle inside the same harbor scene, while `New scene` transitions cleanly to a brand-new location or time of day.

To keep wardrobe, lantern glow, and props locked across cuts, choose a Visual Memory mode in Clip Settings. `Same scene` draws context from earlier shots in the scene; `Scene tail` keeps only the prior clip; `Cast` prioritizes character entrances; `Selected moments` pins exact frames from any earlier shot; and `Off` isolates a clip cleanly. Toggle `Expanded Timeline` and the top SVG memory band draws color-coded dependency rails and pills directly above your clips so every backward link is visible at a glance.

When a cut needs a tailored transition or repair, enable `Bridge` before the clip. Choose `Insert` to add connecting runtime, `FLF2VA` for a first-to-last-frame bridge, or zero-time `Edit` for Ref2VA five-frame carry, and click `AI Draft Bridge` to compose the transition prompt from both edges. Finish with `Continuity check` to flag CIELAB brightness drift and seam mismatches before export.

---

## Section 5 — Expanded Timeline, Multi-Video Layers, Audio & Timed Text
- **Chapter ID:** `sec_05`
- **Chapter Title:** `5. Expanded Timeline, Layers, Audio & Text`
- **Voice Style:** `energetic, clear, practical narrator`

### On-Screen Visuals
- Entering full-screen `Expanded Timeline` on our newly created project.
- Opening the Floating Composer (`One box` -> `Sections` -> `<d>` dialogue cues) and dragging a clip edge handle on the ruler to trim length.
- Adding `Video 2` cutaway layer (`+` track / layer cutaway) and configuring the `Overlap Switch` (`cuts`, `fade`, `sound`).
- Adding an Audio lane (`In full video`, `Through bridges`, Beat Detection, `Pin target audio`), setting `<d>` dialogue cues with a Cast voice clip, and inspecting the Whisper Timed Text lane.

### Narration
Click `Expand timeline` to switch into the full-screen NLE workspace. Clicking any prompt cell opens the compact Floating Composer directly over the track—switch smoothly between unified `One box` writing, structured `Sections`, and extra clip metadata, or drag clip edges on the frame ruler to trim durations on grid without losing your place.

Click `+ Video lane` whenever you want cutaways, reaction inserts, or secondary angles on the same master clock. Wherever two video lanes overlap, click the `Overlap Switch` pill to choose the exact cut frame, crossfade length, and whether audio follows the primary lane or switches with the cutaway.

Below picture, click `+ Audio lane` for music stems, ambience, or voiceover. Toggle `In full video` to mix a track into export, enable `Through bridges` so music stays phase-locked across inserted bridges, run beat detection to snap cuts to musical transients, and enable `Pin target audio` when lip-sync must stay locked to your reference track.

Write `<d>` dialogue cues with language and Cast voice cloning clips for speech, and click `+ Text lane` to load Whisper JSON so timed captions stay aligned under your shots.

---

## Section 6 — Surgical Editing, Takes, First-Pass Cache & Batch Runner
- **Chapter ID:** `sec_06`
- **Chapter Title:** `6. Surgical Editing, Takes, Cache & Batch Runner`
- **Voice Style:** `precise, confident, clear technical narrator`

### On-Screen Visuals
- Selecting a rendered clip in `Lantern Pier`, setting `[In, Out]` markers (`Mark In`, `Mark Out`), opening `Edit range` AI chunk patch, `Audio` patch, and `Fix frame` still repair.
- Inspecting `Split clip` (razor), `Branch clip`, and `Freeze frame` tools.
- Opening `Takes` tab (star ratings, multi-take comparison, `Flatten`).
- Opening Batch Render modal with `Keep seeds` (`H3C_DiskCache` + `H3FaceAtlas` FaceRefiner), demonstrating Server-Side Batch Runner controls (`Pause`, `Resume`, `Cancel`), and inspecting `H3C_ExportContinuousLatent`.

### Narration
When most of a rendered clip works and only a short window needs refinement, use surgical editing instead of re-rolling the whole segment. Click `Mark In` and `Mark Out` on the timeline toolbar to bracket the range, then launch `Edit range` for an AI chunk patch, `Audio` for a CPU or AI audio patch, or `Fix frame` to paint and condition a single still repair. You can also click `Split clip` to razor-cut, `Branch clip` to fork an alternate ending, or `Freeze frame` directly on the track.

Every render version stays preserved nondestructively inside `Takes`. Rate variations with stars, compare takes back-to-back, batch up to six seeds at once, or click `Flatten` once your final cut is locked.

When turning on a second-pass `H3FaceAtlas` FaceRefiner or changing decode settings, click `Re-render all` with `Keep current seeds` checked. `H3C_DiskCache` skips first-pass sampling and feeds your cached latents directly into Pass 2. For long multi-minute queues, Studio's Server-Side Batch Runner lets you pause, resume, or cancel jobs safely from the header, and `H3C_ExportContinuousLatent` exports seamless decoded chains in one continuous VAE pass.

---

## Section 7 — Live MCP (`h3c-mcp`) & Interactive Feature Wizard
- **Chapter ID:** `sec_07`
- **Chapter Title:** `7. Live MCP Automation & Feature Wizard`
- **Voice Style:** `upbeat, clear, inspiring closing narrator`

### On-Screen Visuals
- Split-screen / quick alternation showing `h3c-mcp --check`, `--call h3_get_project`, and a live `h3_timeline_edit` marker/note update interacting directly with the live Studio `Lantern Pier` project.
- Brief tour of all 4 tabs of the GitHub Pages **Interactive Feature Wizard** (`/ComfyUI-H3-Continuity-Studio/wizard/`): Guided Recipe, 25 Custom Nodes Explorer, Comparison Matrix, and 65 MCP Tools & Client Configs.

### Narration
H3 Continuity Studio 3.0 also exposes full project control through the standalone `h3c-mcp` adapter. Run `--check` to verify connectivity, read our live `Lantern Pier` project with `h3_get_project`, or push non-destructive edits via `h3_timeline_edit` while Studio updates in real time—exposing sixty-five typed `h3_*` tools and eight Studio skills to Codex, Claude Code, and Antigravity.

Visit the interactive Feature Wizard on GitHub Pages to pick your recipe, inspect all twenty-five nodes, compare views, and copy MCP configs. Open Studio and start building long films from short clips.
