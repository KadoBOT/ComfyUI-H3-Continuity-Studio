# MiniMax H3 Image Still

User scope: one ready-made node connected to Timeline `still_recipe`, for
Comfy-Org/MiniMax-H3-Image; download weights only after confirming native support.

Design: add `H3C_MiniMaxH3ImageStill` with IMAGE and H3C_STILL_RECIPE outputs,
model/encoder/VAE selectors, prompt, instruction, seed, dimensions and eight
reference slots. Expand to the official native conditioning and six-step Euler,
simple-schedule KSampler at CFG 1. Use explicit 2048-square default dimensions;
Studio uses the node's dimensions, without P-H3's implicit 8 MP scaling.
Use existing scene-reference ordering with native `<Picture N>` labels.
Keep the old P-H3 node and weights separate. No optional prompt enhancer needed.

- [x] Write failing node, browser recipe and scene-reference integration tests.
- [x] Register the native wrapper and integrate capture, references, Story model
  identification and API coverage; add a wired example and installation guide.
- [x] Download INT8 ConvRot diffusion and image VAE; reuse installed Qwen3-VL encoder.
  W4A8 was downloaded first; user then requested INT8 ConvRot. Both retained.
- [x] Run product tests and strict docs; verify weight sizes/checksums.

Evidence: 240 JS and 406 Python pass, including real CPU scheduler expansion and
lazy video evaluation with model stand-ins. Strict MkDocs and module tags pass;
independent review found no actionable issues. All three downloaded files match
the repository SHA256 and sizes. INT8 receipt: `.tmp/minimax-int8-download.json`.
No GPU generation, installation into live custom_nodes, or core update/restart.

Runtime constraint: installed ComfyUI lacks MiniMaxH3ImageConditioning, has ten
tracked local modifications, and is rendering (one running, two queued). Do not
reset/stash its changes or interrupt its queue. New node must give an actionable
update error. Runtime update/deployment remains separate until safe.
