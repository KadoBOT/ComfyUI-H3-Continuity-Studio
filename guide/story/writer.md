# The H3 Story writer

Open the **Story** drawer from Studio's collapsed 56px Left Rail (click the expand icon for a 2-column Brief + Outline layout while keeping the Stage visible). Write a premise and generate **living per-clip beats** — then expand individual clips into structured MiniMax-H3 prompts using either a native ComfyUI **Generate Text** node or an OpenAI-compatible HTTP endpoint.

!!! info "No separate Story node required"
    Story authoring now lives directly inside Studio (`timeline.story` and per-clip `beat`). Existing workflows that still contain a legacy `H3C_Story` node load cleanly as a deprecated migration shim, move their settings into Studio automatically once, and can be removed after saving.

## Choose an AI source

Inside the **Story** drawer under **AI source**, toggle between two backends:

| Source | How it works |
| --- | --- |
| **ComfyUI node** *(default when wired)* | Runs through a ComfyUI **Generate Text** node wired into `H3C_Timeline.text_generator`. Keeps generation local inside ComfyUI without running a separate HTTP server. |
| **API endpoint** | Calls any OpenAI-compatible `/v1` endpoint (such as LM Studio, Ollama, or a cloud provider) with your configured **API URL**, **Model**, **Send pictures**, and **Thinking** options. **API keys** are stored per host on the ComfyUI server, never inside workflows. |

!!! warning "MiniMax H3's CLIP cannot generate text"
    MiniMax H3's CLIP is truncated at layer 50 and cannot generate text. When using **ComfyUI node**, wire a generative CLIP (such as **Qwen3-VL** or **Gemma 3/4**) into ComfyUI's **Generate Text** node and connect its output to `H3C_Timeline.text_generator`.

## Plan an outline and expand clips

[![The Story page](../assets/screens/story-page.png)](../assets/screens/story-page.png)

1. Open the **Story** drawer from the Left Rail.
2. Fill in **Title**, **Premise**, optional **Story rules**, **Story format** (`ComboField` presets or custom wording, or pick a saved [Template](templates.md)), and optional **Idea images**.
3. Set a target duration in seconds (`0` lets the model choose) and click **Generate outline**.
4. Review, reorder (`↑` / `↓`), insert (`+`), delete (`×`), or hand-edit any clip's living **Beat** directly in the Outline or in the Right Inspector's **Write** tab.
5. Click **Expand** on a clip row (or **AI ▾ → Expand beat** in the **Write** tab) to compile that clip's beat into a structured MiniMax-H3 prompt using live preceding clips and Cast entries.

| Action | Does |
| --- | --- |
| **Generate outline** | Plans or updates living per-clip beats (`boxes[].beat`) from your premise, rules, format/template, and idea images. |
| **Expand** (`AI ▾ → Expand beat`) | Expands one clip's beat into a structured H3 prompt (`prompt_origin: "ai"`) and records its `ending_summary` for downstream continuity. |
| **Rewrite clip** (`AI ▾ → Rewrite clip`) | Rewrites the selected clip's prompt from its current beat while keeping neighbouring clips intact. |
| **Update downstream** (`AI ▾ → Update downstream`) | Non-destructive downstream ripple: rewrites eligible AI-owned unrendered clips marked **Story changed** after the selected clip, while protecting manually edited and already-rendered clips by default. |
| **Check rendered clips** | Runs the [continuity check](../continuity/check.md) across rendered clips. |

Progress and **Cancel** appear both in the Story drawer and in the Studio's conditional Activity strip; cancelling keeps clips already finished.

### Checkpoints and autosave

Studio saves changes automatically via debounced autosave to `h3c_projects/<id>/current.json`. Use **Saved · Checkpoints ▾** in the top bar to save or restore lightweight JSON checkpoints without duplicating media files. See [Checkpoints and autosave](../output/full-video-and-projects.md#checkpoints-and-autosave).

### Idea images

**Add idea image** accepts mood and concept pictures beside your premise. Descriptions accompany the brief in outlining and expansion; explicit text and Story rules always take priority. Only images a clip prompt actually mentions (`@imageN`) count toward H3's nine-image limit; the rest remain creative context.

### Reference pictures

With **Send pictures** enabled, the writer describes connected or uploaded pictures that have no cached description yet and sees them while planning. Descriptions are cached against the image file and reused until it changes.

## Editing a written story

Because beats live directly on every clip (`boxes[].beat`), revising a story is direct and non-destructive:

1. Edit any clip's **Beat** in the **Story** drawer or in the Right Inspector's **Write** tab.
2. Downstream clips automatically receive an amber **Story changed** badge (`story_outdated: true`) on both the Timeline and Outline — nothing is overwritten behind your back.
3. Click **Expand** on the edited clip, then click **Update downstream** (in the **Story** drawer or **AI ▾** menu) when you want AI to ripple the change forward.

- Hand-edited prompts (`prompt_origin: "manual"`) and clips that already have saved renders are protected during downstream ripple unless explicitly rewritten.
- Structured replies are validated before publishing; invalid replies never clobber a working prompt.
- Every Story edit lands as a normal Studio [Undo / Redo](../getting-started/studio-tour.md#undo-redo-and-history) step.

## Writing guidance built in

The writer's instructions favour **short, independently editable clips**, even for a continuous take. Internal `[Shot N]` stages give distinct actions their own timing; the plan records `cut` and only `true` inserts a camera cut. A continuing clip starts from the pose and motion actually reached (`ending_summary`). Appearance belongs to [Cast](cast.md): change a look in the Cast drawer first.

!!! note "Quality is the model's"
    These checks establish that the instructions and compiler are wired correctly. Whether the written clips render well still needs you to review the generated video.
