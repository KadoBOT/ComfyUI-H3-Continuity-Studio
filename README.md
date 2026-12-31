# H3 Continuity

H3 Continuity is a ComfyUI custom node pack for authoring, editing and rendering sequences with MiniMax H3. Its Timeline organizes clips and carries context across continuing clips; the Studio adds non-destructive video editing, story, reference and timeline tools. It also includes nodes for saved segments, stills, scene maps, chunk media routing and H3 context windows.

Inside Studio you can mark any `[In, Out]` range on a rendered clip to run surgical visual AI patches, instant CPU `Mute`/`Duck` or Arm D AI audio patches, and keyframe-first `Fix frame` still fixes — alongside instant non-destructive trim, slip/slide, razor split, branch-from-frame, freeze frame, DAW-style take comping, multi-take batching and two-tier Flatten (instant CPU lossless stitch or GPU latent encode). See [Editing clips, patches, and audio](guide/build/video-editing.md).

Visual memory can bring selected moments from earlier clips into a later shot, including after an exterior scene or a camera-angle change. A per-clip scene map places the camera and characters on a top-down plan of the place. Studio's built-in Story writer, Prompt Field AI Assist, chunk AI Assist and AI Draft Bridge run either through a standalone native ComfyUI **Generate Text** node (`TextGenerateV2` wired directly to `H3C_Timeline.text_generator`, zero `H3C_Story` node required — see `examples/h3c_timeline_generate_text_editing.json`) or through any OpenAI-compatible HTTP endpoint, local or cloud. Projects persist in local SQLite (`user/__system/h3c_projects/studio.sqlite3`) with the Projects Library Manager (`Ctrl/Cmd+K`), lightweight checkpoints, on-demand draft/master video joining, and live external update sync.

For long continuing chains and visual-memory cuts within a scene, the optional [H3 Continuity Protection](guide/continuity/long-chains.md#h3-continuity-protection) node stabilizes predicted latents (`x0`) and carried video-memory references during sampling against the clean scene root (`mean`, upper-clamped channel `std`, and 3x3 high-frequency overshoot damping, separately on H3's 1-frame and 4-frame latent phases). It works with both Veda Sparse Attention and native dense attention, requires no extra node pack or model, caches through `H3C_DiskCache` with receipt validation, and coordinates with Context Windows via `on_context_windows="auto"` (stripping unused handlers on single-window clips and running windowed full-tensor `x0` + reference stabilization on multi-window clips). In a verified 5-clip Veda production chain and an 11-hop scene-memory cut (`generation_64933481474b4b2abef0f94d0afaff08`, see [degradation-fix report](docs/research/2026-11-25-overtime-degradation-fix.md)), protection cut CIELAB color/brightness drift from `ΔE76 = 4.73–10.98` (Clips 2–5) down to `0.28–1.47`, rescued Clip 11 from `ΔE76 = 8.31` to `1.35` (`s065_ref1`), left fresh-scene flashbacks unchanged, and kept carried overlap error at `0.0`. For shots that pan directly from dark foregrounds into bright light sources, optional `mode="contrast_only"` prevented wall darkening on the [DP2 wall-onset fixture](docs/research/2026-11-17-wall-darkening-onset.md) (`wall_luma 75.71` vs `73.82` baseline).

[**Watch the v3 full tutorial (9 min, 8 chapters)**](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/download/v3/H3-Continuity-Studio-v3-Tutorial.mp4) · [**Interactive Feature Wizard**](https://kadobot.github.io/ComfyUI-H3-Continuity-Studio/wizard/) · [**All-29-node reference workflow**](examples/h3c_reference_all_nodes_studio.json) · [**Continuity Weights on Hugging Face**](https://huggingface.co/rambrogi/ComfyUI-H3-Continuity-Studio) · [v3 release](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v3)

[Earlier contest demo (under two minutes)](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/download/v0.1.0/H3-Continuity-demo-contest.mp4) · [v0.1.0 full demo](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/download/v0.1.0/H3-Continuity-demo-full.mp4) · [Reproduce the memory example](docs/MEMORY-DEMO.md)

![The same room from another camera angle](docs/media/memory-comparison.png)

## Video tutorial, Feature Wizard, and reference workflow

- **[v3 End-to-End Video Tutorial (`H3-Continuity-Studio-v3-Tutorial.mp4`)](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/download/v3/H3-Continuity-Studio-v3-Tutorial.mp4)** — a 9-minute, 8-chapter voiced walkthrough starting on a blank ComfyUI canvas and building a multi-shot film from scratch inside a brand-new Studio project. Covers project setup, Story Writer, AI Cast & reference sheets, Joins & Bridges, Visual Memory, the full-screen **Expanded Timeline** (multi-video lanes, Overlap Switch, Audio & Timed Text), surgical `[In, Out]` patches, Takes, `Keep current seeds` batch re-rendering, and driving Studio from AI agents via MCP (`h3c-mcp`). Full chapter script: [`docs/tutorial-video/SCRIPT.md`](docs/tutorial-video/SCRIPT.md).
- **[Interactive Feature Wizard](https://kadobot.github.io/ComfyUI-H3-Continuity-Studio/wizard/)** — explore the full Studio feature set on GitHub Pages: pick a filmmaking goal for a step-by-step recipe, inspect every input and output across all **29 `H3C_*` custom nodes**, compare Studio views and visual-memory modes, and copy ready-to-paste client configs for all **82 `h3_*` MCP tools**.
- **[All-Nodes Reference Workflow (`examples/h3c_reference_all_nodes_studio.json`)](examples/h3c_reference_all_nodes_studio.json)** — a clean, shareable ComfyUI graph (updated copy attached to **[v3.1.0-rc.1](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v3.1.0-rc.1)**; earlier version on **[v3](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v3)**) showing how all 29 `H3C_*` custom nodes wire together alongside Kijai TinyVAE real-time step previews (`ModelPreviewOverrideKJ` + `FastDeropeTAELoader`), `H3FaceAtlas*` FaceRefiner, and `H3C_DiskCache`.

## Installation

Install a current ComfyUI with working MiniMax H3 support and its model files. Clone this repository into `ComfyUI/custom_nodes/ComfyUI-H3-Continuity-Studio`, or extract the source archive there. Run `python -m pip install -r requirements.txt` from this folder using the same Python environment as ComfyUI. On Windows portable installations, use the portable installation's `python_embeded/python.exe` instead of a system Python.

Restart ComfyUI, load `examples/h3c_first_sequence_starter.json` (minimal two-clip starter with core MiniMax H3 nodes plus `H3C_Timeline`, `H3C_ContinuityProtection`, `H3C_ContextAVDecode`, and `H3C_SaveSegment`), `examples/h3c_timeline_generate_text_editing.json` (advanced editing and Generate Text example), or `examples/h3c_reference_all_nodes_studio.json` (all 29 Studio nodes + TinyVAE preview + FaceRefiner + DiskCache), and select the H3 diffusion model, text encoder, video VAE, audio VAE and optional LoRA installed on your system. Example workflows record model names from their original environment; they are not downloaded automatically. Advanced examples may also include an optional still-image subgraph and may require additional models. The source package was checked in an isolated CPU-only ComfyUI startup; a GPU and suitable model files are required for generation.

AI writing features (Story writer, Prompt Field AI Assist, chunk AI Assist, and AI Draft Bridge) require either a native ComfyUI **Generate Text** node wired to `H3C_Timeline.text_generator` or an OpenAI-compatible HTTP endpoint configured in **Studio → Story → Brief**. Models, provider services and their terms are separate from this node pack. Context Windows requires a ComfyUI version containing the core MiniMax H3 Context Windows node.

## First sequence

1. Start ComfyUI and open `examples/h3c_first_sequence_starter.json` through its workflow loader. It wires core ComfyUI MiniMax H3 nodes with `H3C_Timeline`, `H3C_ContinuityProtection`, `H3C_ContextAVDecode`, and `H3C_SaveSegment`, with two short continuing clips pre-filled so you can verify a clean clip-to-clip audio and visual join on your first run.
2. In the four model loader nodes, select compatible H3 diffusion, text encoder, video VAE, and audio VAE files available on your installation.
3. Press **▶ Render** on the `H3C_Timeline` node (or queue two runs with ComfyUI's **Run** button) to render Clip 1 and its continuing Clip 2, then press **Open Studio** to inspect the join or edit the prompts. Start with short clips and enough GPU memory for your chosen model.
4. When you are ready for optional features — reference media, stills, or AI writing — expand **Advanced** inputs or **Show optional sockets** on `H3C_Timeline`, or try the advanced editing and text-generation example `examples/h3c_timeline_generate_text_editing.json` (which wires ComfyUI's native **Generate Text** node to `H3C_Timeline.text_generator` alongside a still-image recipe). You can also configure an OpenAI-compatible API endpoint and model in **Studio → Story → Brief**; check the provider's privacy and pricing terms.

Model names and paths in examples are illustrative; select files available in your own installation. ComfyUI and the chosen model determine the required hardware and software versions. H3 Continuity does not download base MiniMax H3 model weights or provider credentials.

### Learned continuity weights (bundled + Hugging Face mirror)

The three compact Colab-trained MiniMax H3 continuity `.safetensors` weights (`2.63 MB` combined) ship **bundled directly inside `h3_continuity/weights/`** — no separate download is needed when using `H3C_LearnedContinuity`, `H3C_SeamLatentPolish`, or `H3C_Timeline`:

- `h3_vae_roundtrip_calibrator_v1.safetensors` (`75 KB`) — 24-ch Video VAE round-trip calibrator & per-phase photometric projector
- `h3_seam_continuity_lora_v1.safetensors` (`2.53 MB`) — Rank-4 MiniMax H3 DiT seam-continuity LoRA
- `h3_seam_transition_adapter_v1.safetensors` (`24 KB`) — phase-aware latent seam transition adapter (`carryErr = 0.0`)

All three weights and their verified `manifest.json` are also mirrored on Hugging Face at **[`rambrogi/ComfyUI-H3-Continuity-Studio`](https://huggingface.co/rambrogi/ComfyUI-H3-Continuity-Studio)** so standalone ComfyUI users can download them directly (for example, placing `h3_seam_continuity_lora_v1.safetensors` in `ComfyUI/models/loras/` for stock `LoraLoaderModelOnly`). See [H3 Learned Continuity and Seam Latent Polish](guide/continuity/long-chains.md#h3-learned-continuity-and-seam-latent-polish) and [`tools/training/README.md`](tools/training/README.md) for usage and reproducible training recipes.

Avoid installing a second copy beside an existing H3 Continuity installation: both copies register the same nodes and routes. Back up projects before replacing an existing installation. Keep ComfyUI behind your usual authenticated access boundary if you expose it remotely.

## MCP for AI agents

Codex and Claude Code can launch the standalone stdio adapter against a local or remote Studio. Update the node on the serving ComfyUI host first, then install the adapter with Python 3.11+ in its own environment, separate from ComfyUI:

```sh
uv run --project "/absolute/path/ComfyUI-H3-Continuity-Studio/mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --check
```

The adapter exposes saved-project editing, render/Story/still tools and the eight skills through the MCP Skills extension and ordinary resources. Browser synchronization is not required. Client skill activation depends on extension support; ordinary guidance reads and the filesystem installer remain available.

See [installation and Codex/Claude Code setup](guide/automation/mcp.md) for uv/venv launchers, Windows paths, remote URLs, bearer environment variables and diagnostics. The [MCP reference](docs/MCP.md) covers tools, snapshots, revisions and retained submission receipts.

## Documentation

The full user guide, with screenshots of every feature and the **[Interactive Feature Wizard](https://kadobot.github.io/ComfyUI-H3-Continuity-Studio/wizard/)**, is at **https://kadobot.github.io/ComfyUI-H3-Continuity-Studio/**. Its source is in [`guide/`](guide/).

Deeper reference notes: [Story Studio](docs/QWEN-STORY-STUDIO.md), [external Timeline](docs/EXTERNAL-TIMELINE.md), and [continuity checks](docs/CONTINUITY-CHECK.md). Generation quality and continuity vary with the model, inputs and settings; inspect the resulting joins.

## Credits

**H3 Continuity Protection** builds on the public keystone/capstone anchor and late-locking ideas in **[roycho87's Geiru Context Suite](https://github.com/roycho87/geiru_context_suite)**. Sampler-synchronized context noise is credited to **ethanfel / Lumifel**, whose [H3 Context Loop work](https://github.com/ethanfel/ComfyUI-MiniMaxH3-Context-Loop) Geiru also credits. Our native implementation is independent; it does not vendor Geiru's GPL-3.0 source or require its node pack.

The optional **attention balance** follows Geiru's **Keystone Attention**, which is based on an idea by **ckinpdx**: biasing H3's attention by part of its sequence, published as **[ckinpdx's Carry Attention](https://github.com/ckinpdx/ComfyUI-MMH3Tools)** in ComfyUI-MMH3Tools. The default blocks are Geiru's published lighting blocks. Ours is again an independent native implementation; see the [upstream review](docs/research/2026-11-16-geiru-upstream-review.md). Geiru's Hybrid Windows changes are not included. See [third-party notices](THIRD_PARTY_NOTICES.md) for this project's other sources and attributions.

## License and third-party material

Original project code is offered under the [MIT License](LICENSE). The public release does not include the optional MiniMax H3 prompt guides. If you have obtained them under terms that permit your use, place `base-en.txt` and `ref-en.txt` in `h3_continuity/h3_guide/` and restart ComfyUI. Without them, the node pack runs and its instruction bundle explicitly reports the missing guides. The guides and H3 model are subject to MiniMax terms, including territorial restrictions; see the [upstream project](https://github.com/MiniMax-AI/MiniMax-H3) and the included [notice](h3_continuity/h3_guide/NOTICE). Model weights and external dependencies have separate licenses. Review those terms before use or redistribution. See [third-party notices](THIRD_PARTY_NOTICES.md) for adapted guidance and attribution.
