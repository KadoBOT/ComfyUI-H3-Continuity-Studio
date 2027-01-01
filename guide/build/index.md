# Build

Everything about arranging, prompting, guiding, editing, and rendering clips in Studio.

## Timeline and editing

| Page | Covers |
| --- | --- |
| [Timeline and clips](timeline.md) | Adding, resizing, splitting, and ordering clips; independent tracks; joins, seeds, and batch rendering. |
| [Expanded timeline and Composer](expanded-timeline.md) | Full-screen multi-lane workspace with visual Memory wires, nested Bridges, inline playback, and the Floating Composer. |
| [Editing clips, patches, and audio](video-editing.md) | Non-destructive trim/split/branch/freeze, `[In, Out]` Visual AI, CPU/AI audio, and `Fix frame` patches, take comping, and two-tier Flatten. |
| [Importing external videos](import-videos.md) | Importing external AI clips or real camera footage onto Timeline lanes and editing them inline with lazy VAE encoding. |

## Prompts, references, and scenes

| Page | Covers |
| --- | --- |
| [Writing prompts](prompts.md) | Structured Sections or raw text, Visual Camera Picker, `@image1` mentions, and the shared prompt. |
| [References and pictures](references.md) | Connected references, pictures saved in the Timeline, enabling, replacing, and Cached references. |
| [First and last frames](frame-guides.md) | Pinning a clip's opening, closing, or interior frame; batch still generation; seamless `Loop to start`. |
| [Scene maps](scene-maps.md) | A top-down plan per clip: where the camera stands and where characters start and end. |

## Still image workflows

| Page | Covers |
| --- | --- |
| [Stills with your own image workflow](own-image-workflow-stills.md) | Connecting any ComfyUI image subgraph directly to `H3C_Timeline.still_image` with no custom recipe. |
| [Stills with P-H3-Image](p-h3-image-stills.md) | Generating consistent First, Last, Shot, and Cast stills with the single-node P-H3-Image backend. |
| [Stills with MiniMax H3 Image](minimax-h3-image-stills.md) | Using official MiniMax H3 Image Still with location-sheet splitting and native reference grounding. |

## Advanced clip layouts

| Page | Covers |
| --- | --- |
| [Videos in one clip](video-layers.md) | Up to four videos sharing a clip's time, swapped or crossfaded on screen. |
| [Exact lengths and long edits](exact-lengths.md) | Frame-exact cuts that step off H3's 17-frame latent grid. |
| [Long clips with context windows](long-clips.md) | Clips longer than one sampling window, and refining a rendered chain. |
