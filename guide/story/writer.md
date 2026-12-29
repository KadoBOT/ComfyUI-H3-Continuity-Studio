# The H3 Story writer

Open the **Story** tab in Studio's centre workspace (`Brief | Outline | Continuity | Checkpoints`) — or click **AI Story** / **Write full story with AI** from the Studio toolbar or empty-project starter view — while the Timeline dock and transport bar stay accessible below. Author a rich creative brief with a **target duration**, **pacing**, **visual style**, and **audio direction**, then either **Write Full Story** in one click (planning timed clips, creating/updating Cast, and writing every clip prompt) or work stage-by-stage with editable **Outline** beats, single-clip expansion, surgical chunk edits (**AI Assist**), and transition prompts (**AI Draft Bridge**) using either a standalone native ComfyUI **Generate Text** node or an OpenAI-compatible HTTP endpoint.

!!! info "No separate Story node required"
    Story authoring now lives directly inside Studio (`timeline.story`, `timeline.bible`, and per-clip `beat`), persisted in local SQLite (`user/__system/h3c_projects/studio.sqlite3`) with lightweight checkpoints, the Projects Library Manager (`Ctrl/Cmd+K`), and live external update sync. Existing workflows that still contain a legacy `H3C_Story` node load cleanly as a deprecated migration shim, move their settings into Studio automatically once, and can be removed after saving.

## Choose an AI source

Inside **Story → Brief → AI Backend & Settings**, pick **Auto** (prefers a wired ComfyUI node, otherwise falls back to the HTTP endpoint), **ComfyUI Generate Text node**, or **OpenAI-compatible API endpoint**:

| Source | How it works |
| --- | --- |
| **ComfyUI Generate Text node** *(default when wired)* | Connect ComfyUI's native **Generate Text** (`TextGenerateV2`, legacy `TextGenerate`, or any `STRING`-output LLM node) directly to `H3C_Timeline.text_generator` — zero `H3C_Story` node needed. See the ready-to-run workflow `examples/h3c_timeline_generate_text_editing.json`. |
| **OpenAI-compatible API endpoint** | Calls any OpenAI-compatible `/v1` endpoint (such as LM Studio, Ollama, or a cloud provider) with your configured **API URL**, **Model**, **Send pictures**, and **Thinking** effort (**Off**, **Minimal**, **Low**, **Medium**, **High**, **XHigh**, **Max**) options. **API keys** are stored per host on the ComfyUI server, never inside workflows. |

!!! warning "MiniMax H3's CLIP cannot generate text"
    MiniMax H3's CLIP is truncated at layer 50 and has no language-model head, so it cannot generate text. When using **ComfyUI Generate Text node**, load a separate generative CLIP (such as **Qwen 3.5**, **Gemma 4**, or **Qwen3-VL**) into `CLIPLoader` and connect it to **Generate Text**, then wire **Generate Text** to `H3C_Timeline.text_generator`. Because `text_generator` is lazy, video renders never trigger text generation.

### Multimodal chunk routing (`H3C_ChunkMediaSource`)

When you use **AI Assist** on a marked `[In, Out]` chunk, **Revise clip with AI** with Stage visual feedback boxes on a rendered clip, or **AI Draft Bridge** across a cut, Studio inspects the upstream CLIP feeding **Generate Text** and routes clip/chunk media automatically through `H3C_ChunkMediaSource`:

- **Qwen 3.5 / Qwen 3.8:** sends video (`videos.video1`, 2 fps), burning any drawn Stage visual boxes directly onto decoded RGB frames via `H3C_ChunkMediaSource.annotations_json`.
- **Gemma 4** *(non-31B)*: sends video + audio (`videos.video1` and `audios.audio1`, 30 s audio cap), burning any drawn Stage visual boxes onto video frames.
- **Qwen3-VL**, **Gemma 4 31B**, unknown CLIP, API LLM nodes, or **HTTP endpoint**: extracts PNG keyframes (prioritizing user-authored box keyframes plus boundary context and burning `#N` labels) so vision models never silently drop unsupported video/audio sockets. Explicitly choosing **Video** or **Video+Audio** on an HTTP endpoint sends a compact 8 fps silent H.264 MP4 and falls back automatically to annotated PNG keyframes if the server rejects `video_url` payloads.

Set **Chunk AI media mode** (**Auto**, **Video+Audio**, **Video**, or **Keyframes**) in **AI Backend & Settings** (or override per patch in the Patch Inspector's **Vision input** selector, or per clip inside **Revise clip with AI**). See [Standalone `Generate Text` and multimodal AI Assist](../build/video-editing.md#standalone-generate-text-and-multimodal-ai-assist) and [Unblocked Insertion Bridges and AI Draft Bridge](../build/video-editing.md#unblocked-insertion-bridges-and-ai-draft-bridge).

## Write a full story or plan an outline

[![The Story page](../assets/screens/story-page.png)](../assets/screens/story-page.png)

1. Open the **Story** tab in the centre workspace (or click **AI Story** in the Studio toolbar, or **Write full story with AI** in an empty/starter project).
2. Configure **Duration & Pacing**:
   - **Target duration (s)**: `0..600` (`0 = Auto`), with quick presets (**Auto**, **15s**, **30s**, **60s**, **120s**). Clip durations snap automatically to H3's frame grid.
   - **Pacing**: **Auto**, **Fast (2–4s)**, **Balanced (4–6s)**, or **Slow / Cinematic (6–10s)**, plus an optional **Target clips** count (`0 = Auto`..`100`).
   - **Existing clips**: choose **Auto (adapt to target, keep rendered)** (default — automatically adapts unrendered clip structure to match **Target duration** / **Target clips** or replace a blank starter clip, while keeping already-rendered clips untouched and planning remaining clips to continue from them), **Replace all unrendered** (replans all unrendered clips while preserving rendered clips), or **Keep clip structure** (keeps your existing clip count and durations, protects rendered clips, and notes if target duration/clip count was not applied).
   - **Prompt detail**: **Standard** (`prompt_spec.advanced: false`, concise compiled prose) or **Advanced** (`prompt_spec.advanced: true`, full 6-step Action/Camera/Lighting/Acting/Continuity chains persisted in `box.prompt_spec` and compiled into clean natural prose with zero `Key: Value` cue leakage), plus **Auto-create & update Cast** (enabled by default).
3. Fill in the **Creative Brief**: **Title**, **Premise**, **Format / Genre** (curated presets or free text), **Visual Style** (two-way synced with **Cast → Style**), **Dialogue & Audio Direction** (**Dialogue** density, **Language**, **Audio / Music mood**), **Story Rules & Continuity**, optional saved [Template](templates.md), and optional **Idea images**.
4. Choose either the one-click or two-stage workflow:
   - Click **Write Full Story** to plan timed clips, create/update Cast entities & bindings, and sequentially expand every clip prompt in one pass with live progress (`Planning outline & cast…` → `Writing clip k of N…`).
   - Or click **Generate Outline & Cast** first, review/edit beats in **Story → Outline**, and then click **Expand All Clips** (or **Expand** on individual clips).

| Action | Does |
| --- | --- |
| **Write Full Story** | One-shot timed story generation (`/h3c/story/write`): plans grid-snapped clips, creates/updates Cast entries & clip bindings, and writes every target clip prompt with live progress, Cast change summary, and Notes/Suggestions. |
| **Generate Outline & Cast** | Stage 1 only (`/h3c/story/outline`): plans or updates living per-clip beats (`boxes[].beat`), joins, schedules, and Cast entities from your brief, duration/pacing, rules, template, and idea images. |
| **Expand All Clips** | Expands all unexpanded/blank-prompt clips in sequence while keeping already-written prompts intact. |
| **Expand / Revise clip with AI** | Expands one clip's beat or applies a revision instruction (`/h3c/story/expand`) into a persisted **`prompt_spec` v1** JSON object compiled into clean natural H3 prose (`prompt_origin: "ai"`, camera-free `summary`, Cast `<Subject N>` injected pre-compile), updating Cast entities/bindings when allowed (`Allow AI to create/update Cast`, on by default) and recording `ending_summary`. On rendered clips, drawing Stage **Change**/**Keep** bounding boxes attaches annotated clip media (`visual_boxes` + `chunk_media_mode`), enforces anti-leak prompt rules, and lets the AI unbind conflicting close-up Cast references when fixing foreground duplicates. Weak local models that fall back to plain prose stay editable raw text. |
| **Update Downstream** | Non-destructive downstream ripple (`/h3c/story/ripple`): rewrites eligible AI-owned unrendered clips marked **Story changed** (or unexpanded beats), while protecting manually edited and already-rendered clips by default. |
| **AI Cast Director** *(Cast tab)* | Generates, extracts, or syncs Cast entities, visual style, and clip bindings (`/h3c/story/cast`) from your premise, rules, clips, or a custom instruction. See [Cast and the Story bible](cast.md). |
| **AI Assist** *(Patch Inspector)* | Multi-turn surgical chunk prompt drafting (`/h3c/story/chunk-edit`) with chunk video/audio/keyframe context and optional Stage `visual_boxes` annotations; never auto-renders GPU. |
| **AI Draft Bridge** *(Bridge panel)* | Drafts a transition prompt (`/h3c/story/bridge-draft`) from both adjacent clips' edge frames and prompts; never auto-renders GPU. |
| **Check rendered clips** | Runs the [continuity check](../continuity/check.md) across rendered clips. |

Progress, **Cancel**, a **Cast changes** summary, and returned **Notes & Suggestions** (such as duration-fit warnings or missing reference image suggestions) appear right in the Story toolbar and the Studio's Activity strip; cancelling keeps clips already finished.

### Checkpoints and autosave

Studio saves changes automatically via debounced autosave to `user/__system/h3c_projects/<project_id>/current.json` and detects external updates live without requiring a page reload. Use **Saved · Checkpoints ▾** in the top bar (or **Story → Checkpoints**) to save or restore lightweight JSON checkpoints without duplicating media files. See [Checkpoints and autosave](../output/full-video-and-projects.md#checkpoints-and-autosave).

### Idea images

**Add idea image** accepts mood and concept pictures beside your premise (`story.idea_images`). Descriptions accompany the brief in outlining, full-story writing, and expansion; explicit text and Story rules always take priority. Only images a clip prompt actually mentions (`@imageN`) count toward H3's nine-image limit; the rest remain creative context.

### Reference pictures

With **Send pictures** enabled, the writer describes connected or uploaded pictures that have no cached description yet and sees them while planning and expanding. Descriptions are cached against the image file and reused until it changes.

## Editing a written story

Because beats live directly on every clip (`boxes[].beat`), revising a story is direct and non-destructive:

1. Edit any clip's **Beat** in **Story → Outline** (where each clip card shows duration, join, bound Cast chips, prompt status badge, and **Expand / Select / Insert after / Delete** controls) or in the compact **Story Beat** strip on the Clip Inspector's **Prompt** tab.
2. Downstream clips automatically receive an amber **Story changed** badge (`story_outdated: true`) on both the Timeline and Outline — nothing is overwritten behind your back.
3. Click **Expand** (or **Revise clip with AI** with an instruction) on the edited clip, then click **Update Downstream** when you want AI to ripple the change forward.

- Hand-edited prompts (`prompt_origin: "manual"`) and clips that already have saved renders are protected during downstream ripple unless explicitly rewritten.
- Structured replies are validated before publishing; invalid replies never clobber a working prompt, and non-existent `@imageN` references are never bound to Cast entries.
- Every Story edit lands as a normal Studio [Undo / Redo](../getting-started/studio-tour.md#undo-redo-and-history) step.

## Writing guidance built in

The writer's instructions favour **short, independently editable clips**, even for a continuous take. Internal `[Shot N]` stages give distinct actions their own timing; the plan records `cut` and only `true` inserts a camera cut. A continuing clip starts from the pose and motion actually reached (`ending_summary`). Appearance belongs to [Cast](cast.md): change a look in the **Cast** tab first.

!!! note "Quality is the model's"
    These checks establish that the instructions and compiler are wired correctly. Whether the written clips render well still needs you to review the generated video.
