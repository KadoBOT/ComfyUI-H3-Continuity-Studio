# The H3 Story writer

Open the **Story** tab in Studio's centre workspace (`Brief | Outline | Continuity | Checkpoints`) while the Timeline dock and transport bar stay accessible below. Write a premise and generate **living per-clip beats** — then expand individual clips into structured MiniMax-H3 prompts, draft surgical chunk edits (**AI Assist**), or write transition prompts (**AI Draft Bridge**) using either a standalone native ComfyUI **Generate Text** node or an OpenAI-compatible HTTP endpoint.

!!! info "No separate Story node required"
    Story authoring now lives directly inside Studio (`timeline.story` and per-clip `beat`), persisted in local SQLite (`user/__system/h3c_projects/studio.sqlite3`) with lightweight checkpoints, the Projects Library Manager (`Ctrl/Cmd+K`), and live external update sync. Existing workflows that still contain a legacy `H3C_Story` node load cleanly as a deprecated migration shim, move their settings into Studio automatically once, and can be removed after saving.

## Choose an AI source

Inside **Story → Brief → AI Backend & Settings**, pick **Auto** (prefers a wired ComfyUI node, otherwise falls back to the HTTP endpoint), **ComfyUI Generate Text node**, or **OpenAI-compatible API endpoint**:

| Source | How it works |
| --- | --- |
| **ComfyUI Generate Text node** *(default when wired)* | Connect ComfyUI's native **Generate Text** (`TextGenerateV2`, legacy `TextGenerate`, or any `STRING`-output LLM node) directly to `H3C_Timeline.text_generator` — zero `H3C_Story` node needed. See the ready-to-run workflow `examples/h3c_timeline_generate_text_editing.json`. |
| **OpenAI-compatible API endpoint** | Calls any OpenAI-compatible `/v1` endpoint (such as LM Studio, Ollama, or a cloud provider) with your configured **API URL**, **Model**, **Send pictures**, and **Thinking** options. **API keys** are stored per host on the ComfyUI server, never inside workflows. |

!!! warning "MiniMax H3's CLIP cannot generate text"
    MiniMax H3's CLIP is truncated at layer 50 and has no language-model head, so it cannot generate text. When using **ComfyUI Generate Text node**, load a separate generative CLIP (such as **Qwen 3.5**, **Gemma 4**, or **Qwen3-VL**) into `CLIPLoader` and connect it to **Generate Text**, then wire **Generate Text** to `H3C_Timeline.text_generator`. Because `text_generator` is lazy, video renders never trigger text generation.

### Multimodal chunk routing (`H3C_ChunkMediaSource`)

When you use **AI Assist** on a marked `[In, Out]` chunk or **AI Draft Bridge** across a cut, Studio inspects the upstream CLIP feeding **Generate Text** and routes chunk media automatically through `H3C_ChunkMediaSource`:

- **Qwen 3.5 / Qwen 3.8:** sends chunk video (`videos.video1`, 2 fps).
- **Gemma 4** *(non-31B)*: sends chunk video + audio (`videos.video1` and `audios.audio1`, 30 s audio cap).
- **Qwen3-VL**, **Gemma 4 31B**, unknown CLIP, API LLM nodes, or **HTTP endpoint**: extracts evenly sampled PNG keyframes so vision models never silently drop unsupported video/audio sockets.

Set **Chunk AI media mode** (**Auto**, **Video+Audio**, **Video**, or **Keyframes**) in **AI Backend & Settings** (or override per patch in the Patch Inspector's **Vision input** selector). See [Standalone `Generate Text` and multimodal AI Assist](../build/video-editing.md#standalone-generate-text-and-multimodal-ai-assist) and [Unblocked Insertion Bridges and AI Draft Bridge](../build/video-editing.md#unblocked-insertion-bridges-and-ai-draft-bridge).

## Plan an outline and expand clips

[![The Story page](../assets/screens/story-page.png)](../assets/screens/story-page.png)

1. Open the **Story** tab in the centre workspace.
2. Fill in **Title**, **Premise**, optional **Story rules**, optional saved [Template](templates.md), and optional **Idea images**.
3. Click **Generate outline** to populate living per-clip beats (`boxes[].beat`).
4. Review or edit beats in **Story → Outline** or directly on each clip, then click **Expand** to compile a beat into a structured MiniMax-H3 prompt using live preceding clips and Cast entries.

| Action | Does |
| --- | --- |
| **Generate outline** | Plans or updates living per-clip beats (`boxes[].beat`) from your premise, rules, template, and idea images. |
| **Expand** | Expands one clip's beat into a structured H3 prompt (`prompt_origin: "ai"`) and records its `ending_summary` for downstream continuity. |
| **Update downstream** | Non-destructive downstream ripple: rewrites eligible AI-owned unrendered clips marked **Story changed** after the selected clip, while protecting manually edited and already-rendered clips by default. |
| **AI Assist** *(Patch Inspector)* | Multi-turn surgical chunk prompt drafting (`/h3c/story/chunk-edit`) with chunk video/audio/keyframe context; never auto-renders GPU. |
| **AI Draft Bridge** *(Bridge panel)* | Drafts a transition prompt (`/h3c/story/bridge-draft`) from both adjacent clips' edge frames and prompts; never auto-renders GPU. |
| **Check rendered clips** | Runs the [continuity check](../continuity/check.md) across rendered clips. |

Progress and **Cancel** appear both in the Story toolbar and in the Studio's conditional Activity strip; cancelling keeps clips already finished.

### Checkpoints and autosave

Studio saves changes automatically via debounced autosave to `user/__system/h3c_projects/<project_id>/current.json` and detects external updates live without requiring a page reload. Use **Saved · Checkpoints ▾** in the top bar (or **Story → Checkpoints**) to save or restore lightweight JSON checkpoints without duplicating media files. See [Checkpoints and autosave](../output/full-video-and-projects.md#checkpoints-and-autosave).

### Idea images

**Add idea image** accepts mood and concept pictures beside your premise. Descriptions accompany the brief in outlining and expansion; explicit text and Story rules always take priority. Only images a clip prompt actually mentions (`@imageN`) count toward H3's nine-image limit; the rest remain creative context.

### Reference pictures

With **Send pictures** enabled, the writer describes connected or uploaded pictures that have no cached description yet and sees them while planning. Descriptions are cached against the image file and reused until it changes.

## Editing a written story

Because beats live directly on every clip (`boxes[].beat`), revising a story is direct and non-destructive:

1. Edit any clip's **Beat** in **Story → Outline** or directly on the clip.
2. Downstream clips automatically receive an amber **Story changed** badge (`story_outdated: true`) on both the Timeline and Outline — nothing is overwritten behind your back.
3. Click **Expand** on the edited clip, then click **Update downstream** when you want AI to ripple the change forward.

- Hand-edited prompts (`prompt_origin: "manual"`) and clips that already have saved renders are protected during downstream ripple unless explicitly rewritten.
- Structured replies are validated before publishing; invalid replies never clobber a working prompt.
- Every Story edit lands as a normal Studio [Undo / Redo](../getting-started/studio-tour.md#undo-redo-and-history) step.

## Writing guidance built in

The writer's instructions favour **short, independently editable clips**, even for a continuous take. Internal `[Shot N]` stages give distinct actions their own timing; the plan records `cut` and only `true` inserts a camera cut. A continuing clip starts from the pose and motion actually reached (`ending_summary`). Appearance belongs to [Cast](cast.md): change a look in the **Cast** tab first.

!!! note "Quality is the model's"
    These checks establish that the instructions and compiler are wired correctly. Whether the written clips render well still needs you to review the generated video.
