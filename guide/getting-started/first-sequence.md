# Your first sequence

This walkthrough renders two clips and checks the join between them. Keep the clips short and the resolution modest the first time.

## 1. Load the starter workflow

Load `examples/h3c_first_sequence_starter.json` from the node pack through ComfyUI's workflow loader. It wires core ComfyUI MiniMax H3 nodes with **H3 Timeline**, **H3 Continuity Protection**, **H3 Context AV Decode**, and **H3 Save Segment**, with two short continuing clips pre-filled. Then, in the four loader nodes, select the H3 **diffusion model**, **text encoder**, **video VAE**, and **audio VAE** that exist on *your* installation. The model names in the example come from its original environment, and nothing is downloaded for you.

!!! note "The red outlines"
    Until you pick models that you have installed, ComfyUI outlines the loader nodes in red. That is expected.

For an advanced example that adds ComfyUI's native **Generate Text** node and a still-image subgraph (used to generate [first and last frame guides](../build/frame-guides.md)), see `examples/h3c_timeline_generate_text_editing.json`.

## 2. Understand the wiring

At its core the starter graph connects four H3 Continuity nodes around ComfyUI's loaders and sampler (with optional **H3 Story** when writing prompts with a model):

```mermaid
flowchart LR
    subgraph loaders [Loaders]
        CLIP[Load CLIP]
        VAE[Load video VAE]
        AVAE[Load audio VAE]
        MODEL[Load model and LoRA] --> SIGMA[MiniMax H3 sigma shift]
    end
    STORY[H3 Story]:::opt -- story --> TL[H3 Timeline]
    CLIP --> TL
    VAE --> TL
    AVAE --> TL
    SIGMA --> PROT[H3 Continuity Protection]
    TL -- latent --> PROT
    TL -- segment --> PROT
    PROT -- model --> GUIDER[BasicGuider]
    TL -- positive --> GUIDER
    TL -- seed --> NOISE[RandomNoise]
    SIGMA --> SCHED[BasicScheduler]
    GUIDER --> SAMPLER[SamplerCustomAdvanced]
    NOISE --> SAMPLER
    SCHED --> SAMPLER
    PROT -- latent --> SAMPLER
    SAMPLER -- output --> DEC[H3 Context AV Decode]
    VAE --> DEC
    AVAE --> DEC
    TL -- segment --> DEC
    DEC -- images & audio --> SAVE[H3 Save Segment]
    SAMPLER -- latent --> SAVE
    PROT -- segment --> SAVE
    classDef opt stroke-dasharray: 4 3;
```

- **H3 Timeline** takes the CLIP and the two VAEs, and outputs the prompt conditioning, the empty latent to sample, the seed and a `segment` describing what this run is. Each run renders **the next clip that needs it**.
- **H3 Continuity Protection** sits between `MiniMaxH3SigmaShift` / **H3 Timeline** and the sampler, stabilizing predicted latents against color drift, darkening, and contrast burn across continuing clips while passing the protected `model`, `latent`, and `segment` forward. Expert tuning controls stay collapsed under **Advanced** by default.
- The **sampler section** is ordinary ComfyUI: guider, scheduler, noise, sampler. The Timeline's `seed` output feeds the noise.
- **H3 Context AV Decode** replaces stock `VAEDecode` and `VAEDecodeAudio`, decoding video and audio with native raw gain and a 40-tick audio overlap-discard halo so continuing clips join without loudness jumps or seam pops.
- **H3 Save Segment** stores the clip's video and its latents under `output/h3_sequences/<name>/` so that the next clip can continue from them. When every clip is done it also writes the full video.
- **H3 Story** is optional and only needed to [write prompts with a model](../story/writer.md). Renders never wait for it.

## 3. Set the Timeline node

The node's own widgets control the whole sequence:

[![The H3 Timeline node](../assets/screens/timeline-node.png)](../assets/screens/timeline-node.png){ align=right width=300 }

| Setting | What it does |
| --- | --- |
| `name` | The sequence folder under `output/h3_sequences`. Use a different name per project. |
| `width`, `height` | Output size, in multiples of 32. 1024 × 576 is a reasonable start. |
| `context_frames` | Frames each clip carries from the one before it: **22** (0.9 s), **39** (1.6 s), **90** (3.75 s) or **141** (5.9 s). |
| `carry_audio` | Also carry and freeze the matching audio. |
| `ref_image_size` *(Advanced)* | How connected reference images are sized for H3 (`match` fits the clip resolution; `max` preserves higher source detail). |
| `audio_context_frames` *(Advanced)* | How many 24 fps frames of audio to carry from the previous clip; `0` matches `context_frames`. |
| `pin_target_audio` *(Advanced)* | Locks the active audio track directly as each clip's soundtrack so H3 preserves your source audio and syncs motion to it. |

Unconnected optional sockets (`images`, `audios`, `videos`, `video_audios`, `still_recipe`, `still_image`, `story`, `text_generator`) stay collapsed by default until you toggle **Show optional sockets** from the node's **Advanced** controls or right-click menu. Any optional socket already wired in a saved workflow stays visible.

The status line (for example *6 clips · 30.8 s · 1 bridge, +1.9 s · All 6 boxes are rendered.*) and the **Open Studio**, **Render next**, **Render N remaining** and **Generate clip N** buttons sit underneath.

## 4. Draw the first two clips

1. Press **Open Studio** on the Timeline node.
2. Press **+ Clip** in the Timeline toolbar at the bottom (or drag after the last clip to draw one). Write a prompt in the **Prompt** tab on the right.
3. Add a second clip. In its **Settings** tab, leave the join on **Continue** so it carries the first clip's last frames, or tick **Cut** for a new camera angle. See [Joins and bridges](../continuity/joins-and-bridges.md).

Everything you do in the Studio is saved in the Timeline node, so it saves with the workflow.

## 5. Render

- **Render next** renders the next clip that needs it.
- **Render N remaining** (or **Re-render N outdated** when every clip already has a take) renders unrendered clips in order. When any clip or video layer is outdated on a native timeline, a review dialog opens so you can selectively include or skip outdated items, inspect locked prerequisites, and confirm the exact render order.
- **Generate clip N** (in the clip panel) renders just that clip. The number beside it sets how many [takes](../continuity/takes.md) to make.

You can also queue the workflow with ComfyUI's own **Run** button; every queued run renders the next clip that needs it.

## 6. Inspect the join

Open the **Viewer** and play **Clip 2 · active take**, then **Full video** once both clips are done. If the join is not what you wanted, change the prompt, the seed or the [join type](../continuity/joins-and-bridges.md), and render that clip again. The earlier render is kept as a [take](../continuity/takes.md), so you lose nothing.

!!! tip "Start small"
    Short clips and enough GPU memory for your chosen model make the first loop fast. Generation quality and continuity vary with the model, inputs and settings, so inspect each join.
