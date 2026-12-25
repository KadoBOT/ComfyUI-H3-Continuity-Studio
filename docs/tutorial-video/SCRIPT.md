# H3 Continuity Studio 3.0 — Complete Tutorial Script

**Title:** Long Films from Short Clips: H3 Continuity Studio 3.0, Start to Finish  
**Format:** 1920×1080, 24 fps, H.264 + AAC 48 kHz, MP4 chapters (`sec_00`–`sec_07`)  
**Voiceover:** Google Gemini `gemini-3.8-flash-tts` (`Kore` narrator via `docs/tutorial-video/edit/voiceover.py`)  
**Recordings:** Isolated Playwright captures against live ComfyUI (`127.0.0.1:8188`) + built Feature Wizard (`.tmp/site`)

---

## Section 0 — Cold Open & Overview of H3 Continuity Studio 3.0
- **Chapter ID:** `sec_00`
- **Chapter Title:** `0. Overview of H3 Continuity Studio 3.0`
- **Voice Style:** `warm, confident, clear technical tutorial narrator`

### On-Screen Visuals
- Opening showcase of rendered multi-clip films (`One More Bowl` overlap insert + `Paper Moon` skylight bridge and night roof).
- Studio 3.0 title slate introducing the three editing shells: Canvas, Classic Studio, and Expanded Timeline.

### Narration
MiniMax H3 generates rich video and synchronized audio in short clips, usually three to five seconds long. H3 Continuity Studio turns those short generations into continuous, multi-minute films inside ComfyUI.

In version 3.0, you get three synchronized views of the same film: a spatial Canvas board for rapid storyblocking, the Classic Studio inspector for deep prompt and continuity control, and a full-screen Expanded Timeline with multi-track layers, visual memory diagrams, audio waveforms, and surgical patching. Let us build the reference workflow from scratch and walk through every feature end to end.

---

## Section 1 — Install & Building the Reference Workflow from Scratch
- **Chapter ID:** `sec_01`
- **Chapter Title:** `1. Install & Building the Reference Workflow`
- **Voice Style:** `clear, steady, instructive technical narrator`

### On-Screen Visuals
- Terminal install steps (`git clone` into `ComfyUI/custom_nodes/ComfyUI-H3-Continuity-Studio`, `pip install -r requirements.txt`).
- Live ComfyUI canvas loading `examples/h3c_reference_all_nodes_studio.json` and panning smoothly across all 6 labeled node groups covering all 25 `H3C_*` custom nodes, TinyVAE preview, and FaceRefiner.

### Narration
Start by cloning one copy of ComfyUI-H3-Continuity-Studio into your ComfyUI custom_nodes folder, installing requirements.txt into ComfyUI's Python environment, and restarting ComfyUI. Never keep two copies in custom_nodes, or ComfyUI will register duplicate node types.

Now open `examples/h3c_reference_all_nodes_studio.json` to see how all twenty-five H3 Continuity custom nodes wire together cleanly without Set or Get spaghetti.

In Group 1, load your MiniMax H3 UNet, optional LoRA, MiniMax CLIP text encoder, Video VAE, and Audio VAE. Right after the UNet, wire `ModelPreviewOverrideKJ` using `taeh3_full.safetensors` from `FastDeropeTAELoader`. That TinyVAE gives you real-time RGB and audio step previews directly inside Studio while sampling runs.

In Group 2, `TextGenerateV2` connects to `H3C_Timeline` for on-device Story writing and prompt assistance, while `H3C_ChunkMediaSource` lets the language model inspect existing video and audio clips. Legacy `H3C_Story`, `H3C_StoryTurn`, and `H3C_ReleaseLocalAI` sit bypassed in their own group for backward compatibility.

In Group 3, `H3C_MiniMaxH3ImageStill` wires into `H3C_Timeline`'s still_recipe input to generate Cast sheets and frame guides, assisted by `H3C_MiniMaxPromptCaption`. You also have `H3C_PH3ImageStill`, `H3C_PH3StillSize`, `H3C_StillRecipe`, `H3C_StillConditioning`, `H3C_StillImageSource`, `H3C_SceneMap`, and `H3C_TimelineImage` for P-H3 stills, custom reference conditioning, and multi-angle scene blocking.

In Group 4, the core spine flows from `H3C_Timeline` through `H3C_ContinuationModel`, `H3C_ContinuityProtection`, `MiniMaxH3SigmaShift`, `BasicGuider`, `BasicScheduler`, optional `H3C_SigmasTail`, and `SamplerCustomAdvanced` into `H3C_DiskCache`. Always wire `H3C_DiskCache`'s keys from `H3C_Timeline`'s positive, seed, and latent outputs, and route `H3C_DiskCache` into `H3C_SaveSegment`, so second-pass refinements reuse cached first-pass latents instead of re-sampling.

In Group 5, `H3C_ContextAVDecode` and `MiniMaxH3VAEDecodeFast` or `H3FastVAEDecode` decode video and audio, feeding the native FaceRefiner pipeline—`H3FaceAtlas`, `H3FaceAtlasCompact`, `H3FaceAtlasSigmas`, `H3FaceAtlasDecode`, and `H3FaceAtlasStitch`, plus optional chunked rescale stitching or ImpactPack `FaceDetailer`—straight into `H3C_SaveSegment`.

Finally, Group 6 holds `H3C_ContextWindows`, `H3C_JoinChain`, `H3C_ExportContinuousLatent`, and legacy `H3C_Sequence` and `H3C_Continue` nodes for ultra-long continuous latent exports.

---

## Section 2 — Starting a Movie from Scratch: Canvas, Classic & Expanded Timeline
- **Chapter ID:** `sec_02`
- **Chapter Title:** `2. Canvas, Classic & Expanded Timeline`
- **Voice Style:** `warm, energetic, clear walkthrough narrator`

### On-Screen Visuals
- Clicking `Open Studio` on `H3C_Timeline`.
- Toggling between `Canvas` board, `Classic Studio`, and full-screen `Expanded Timeline`.
- Opening the Project Library folder drawer, adding clips, editing `prompt_spec` structured sections, and using the Visual Camera Framing & 2-Axis Movement Picker.

### Narration
Click `Open Studio` on `H3C_Timeline` to launch the full-window workspace. At the top bar, you can switch freely between `Canvas` and `Classic` views—both operate on the exact same film core, so your edits never drift.

In `Canvas`, clips appear as cards arranged along the film strip alongside connected Cast and asset cards, with an inline toolbar and floating composer for fast visual blocking. Switch to `Classic` when you want the multi-tab Viewer, Story, Cast, and Inspector sidebars, or click the Expand button on the timeline footer to open the full-screen `Expanded Timeline`.

Open the Project Library to organize films into folders, duplicate or fork projects, and inspect duration and render status. To build a movie from scratch, add clips along the track, snap their frame lengths to the 17k plus 5 or 17k audio-video grid, and open `prompt_spec` sections to structure composition, camera movement, primary action, soundscape, and music.

Click the Camera chip to open the Visual Camera Framing and two-axis Movement Picker. Choose shot size, angle, and directional camera motion visually, and Studio writes clean MiniMax-compatible phrasing directly into your clip prompt.

---

## Section 3 — Story Writer, AI Cast Director, Stills & Scene Maps
- **Chapter ID:** `sec_03`
- **Chapter Title:** `3. Story Writer, Cast & Reference Sheets`
- **Voice Style:** `clear, informative, steady narrator`

### On-Screen Visuals
- Classic Studio `Story` page (`Brief`, `Outline`, `Continuity`, `Checkpoints` sub-tabs).
- `Cast` page (`Characters`, `Locations`, `Objects`), generating and approving `@imageN` reference sheets.
- `Shots` tab (`First` / `Last` still frame guides) and `H3C_SceneMap` blocking.

### Narration
If you do not want to hand-write every shot, open the `Story` page. Using your local `TextGenerateV2` model or an OpenAI-compatible HTTP endpoint, the Story Writer turns an idea, format preset, pacing target, and dialogue mode into a structured multi-clip outline—while preserving any clips you have already rendered.

Next, move to the `Cast` page and AI Cast Director. Define your characters, locations, and key objects once. With `H3C_MiniMaxH3ImageStill` or `H3C_PH3ImageStill` wired in your workflow, Studio generates multi-panel character sheets, four-angle location plates, and prop turnarounds—and optionally extracts clean face crops automatically.

Nothing enters video conditioning until you click `Use as reference`. Each approved image receives a stable `@imageN` token that Studio schedules automatically whenever a clip mentions that character or place.

For spatial consistency across complex rooms, `H3C_SceneMap` renders top-down camera sightlines and blocking maps. And when a new cut needs an exact pixel starting point, open the `Shots` tab, generate `First` or `Last` frame guide candidates, and click `Use as guide`.

---

## Section 4 — Continuity, Joins, Bridges & Visual Memory
- **Chapter ID:** `sec_04`
- **Chapter Title:** `4. Continuity, Joins, Bridges & Memory`
- **Voice Style:** `analytical, clear, engaging narrator`

### On-Screen Visuals
- Loaded `Paper Moon` rendered film demonstrating `Continue`, `Cut`, and `New scene` joins.
- Expanded Timeline Visual Memory SVG rails & pills (`scene`, `scene_tail`, `cast`, `selected`, `off`).
- Unified Join Bridge inspector (`insert`, `flf2va`, zero-time `edit` Ref2VA replace + AI Draft Bridge) and Continuity Check / CIELAB drift panel.

### Narration
Between every pair of clips, you choose how time and space connect. `Continue` carries the trailing latent frames and synchronized audio from the previous clip so motion flows seamlessly without a cut. `Cut` starts a fresh camera angle inside the same scene, while `New scene` transitions to a new location or time of day.

To keep details like costumes, props, or paint marks consistent across cuts, configure Visual Memory. You can choose `Same scene` to draw context from earlier clips in the scene, `Scene tail` for just the prior shot, `Cast` to prioritize character entrances, `Selected moments` to pin exact frames from any earlier clip, or `Off` for clean isolation. In Expanded Timeline, the unified SVG Memory band draws color-coded rails and pills directly above your clips so every backward dependency is visible at a glance.

When two shots need a bespoke transition or repair, add a Join Bridge. Choose `Insert` for a generated connecting move that adds runtime, `FLF2VA` for a first-to-last-frame bridge, or a zero-time `Edit` bridge using Ref2VA five-frame carry—complete with AI Draft Bridge prompting. Before exporting, run Continuity Check to flag CIELAB brightness drift and seam mismatches across your cuts.

---

## Section 5 — Expanded Timeline, Multi-Video Layers, Audio & Timed Text
- **Chapter ID:** `sec_05`
- **Chapter Title:** `5. Expanded Timeline, Layers, Audio & Text`
- **Voice Style:** `energetic, clear, practical narrator`

### On-Screen Visuals
- Full-screen Expanded Timeline with Floating Composer (`One box` and `Sections` modes).
- Multi-video lanes (`Video 1`, `Video 2`) and `Overlap Switch` (`cuts`, `fade`, `sound`).
- Audio lanes (`in_full_video`, `through_bridges`, beat detection, `pin_target_audio`), `<d>` dialogue cues, Voice Cloning, and Whisper Timed Text lane.

### Narration
Open the full-screen `Expanded Timeline` when your edit grows beyond a single track. Clicking any prompt cell opens the compact Floating Composer—supporting both unified `One box` editing and structured `Sections` mode—while edge-dragging clip handles trims durations directly on the ruler.

Add a second Video lane for cutaways, reaction inserts, or split-perspective angles on a shared clock. Wherever two video lanes overlap, the Overlap Switch lets you choose the exact switch frame, crossfade length, and whether audio follows the primary lane or switches with the picture.

Below video, drop music, narration, or stems onto Audio lanes. Toggle `In full video` to mix tracks into the final render, enable `Through bridges` so music stays phase-locked across inserted bridges, run beat detection to snap cuts to musical transients, and use `Pin target audio` when lip-sync or vocal timing must stay locked to a reference track.

For spoken lines, write `<d>` dialogue tags with language and voice cloning references, and drop Whisper JSON onto a Text lane to align timed captions and lettering directly under your shots.

---

## Section 6 — Surgical Editing, Takes, Cache & Long-Chain Protection
- **Chapter ID:** `sec_06`
- **Chapter Title:** `6. Surgical Editing, Takes, Cache & Long Chains`
- **Voice Style:** `precise, confident, clear technical narrator`

### On-Screen Visuals
- Surgical `[In, Out]` AI chunk patch inspector, audio patch, `Fix frame` still patch, and Trim/Slip/Razor/Branch/Freeze actions.
- `Takes` tab with star ratings, multi-take comparison, and `Flatten`.
- Batch Re-Render with `Keep seeds` (`H3C_DiskCache` 2nd-pass FaceRefiner preservation), `H3C_ContinuityProtection` + `H3C_ContextAVDecode` + `H3C_ExportContinuousLatent`, and Server-Side Batch Runner (`Pause` / `Resume` / `Cancel`).

### Narration
When ninety percent of a clip works and only one gesture or line needs repair, you do not have to re-roll the whole segment. Set an In and Out range to run an AI chunk patch, apply a CPU or Arm D audio patch, or click `Fix frame` to paint and condition a single still repair. You can also trim, slip, razor-split, branch an alternate edit, or freeze-frame directly on the timeline.

Every render stays nondestructive inside the `Takes` tab. Rate takes with stars, A/B compare variations, batch multiple seeds, switch active takes without re-rendering, or `Flatten` unused history once a cut is locked.

When you enable a second-pass `H3FaceAtlas` FaceRefiner or change decode settings, use Batch Re-Render with `Keep seeds` enabled. `H3C_DiskCache` skips first-pass sampling and feeds cached latents straight into your refiner pass.

For long multi-minute chains, `H3C_ContinuityProtection` guards latent statistics against color and contrast burn-in, `H3C_ContextAVDecode` extracts sliding window guides cleanly, `H3C_ExportContinuousLatent` exports continuous decoded chains, and the Server-Side Batch Runner lets you monitor, pause, resume, or cancel multi-clip queues safely from the Studio header.

---

## Section 7 — Connecting AI Agents via MCP (`h3c-mcp`), Feature Wizard & Outro
- **Chapter ID:** `sec_07`
- **Chapter Title:** `7. AI Agent Integration (MCP) & Feature Wizard`
- **Voice Style:** `upbeat, clear, inspiring closing narrator`

### On-Screen Visuals
- Live terminal running `uv run --project mcp_adapter h3c-mcp --check` and `--call h3_list_projects`, plus Codex / Claude Code / Antigravity MCP config snippets, 65 `h3_*` tools, and 8 end-user skills.
- Live tour of the GitHub Pages **Interactive Feature Wizard** (`/ComfyUI-H3-Continuity-Studio/wizard/`) across all 4 tabs (Guided Recipe, 25 Custom Nodes Explorer, Matrix, 65 MCP Tools).
- Closing summary card with guide URL and repo link.

### Narration
H3 Continuity Studio 3.0 is also built for AI agent automation. Start the standalone `h3c-mcp` adapter and run `--check` to verify ComfyUI connectivity, or `--call` to inspect projects directly from the terminal. Wire `h3c-mcp` into Codex, Claude Code, or Antigravity to expose sixty-five typed `h3_*` tools—covering story drafting, cast sheets, timeline edits, surgical patches, batch jobs, and continuous exports—alongside eight built-in Studio skills served from `/h3c/agent/catalog`.

Before you start your own project, visit the interactive Feature Wizard on our GitHub Pages documentation site. Pick your filmmaking goal, inspect every input and output on all twenty-five custom nodes, compare views and memory modes, and copy ready-to-paste MCP client configs in seconds.

Thanks for watching. Load the reference workflow, open Studio, and start building long films from short clips.
