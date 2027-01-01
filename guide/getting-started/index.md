# Getting started

1. **[Install](install.md)** the node pack next to a working MiniMax H3 setup in ComfyUI.
2. **[Render your first sequence](first-sequence.md)**: load the starter workflow, inspect or edit its two pre-filled clips, render them and inspect the join.
3. **[Tour the Studio](studio-tour.md)** to see where everything lives.

Then pick what you need from [Build](../build/index.md), [Continuity](../continuity/index.md) and [Story](../story/index.md).

## Vocabulary

| Term | Meaning |
| --- | --- |
| **Timeline** | The H3 Timeline node. It holds the list of clips as JSON and exposes the conditioning, latent and seed that the sampler needs. |
| **Clip** (also called a **box**) | One H3 generation. The Studio says *clip*; older notes and the saved JSON say *box*. |
| **Join** | How a clip meets the one before it: **Continue**, **Cut**, **New scene** or a **bridge**. |
| **Take** | One render of a clip. A new render moves the previous take aside instead of deleting it. |
| **Studio** | The full-screen editor opened from the **H3 Timeline** node. |
| **Story** | Studio's built-in Story workspace for planning clips, Cast, and prompts using either ComfyUI's native **Generate Text** node wired to `H3C_Timeline.text_generator` or an OpenAI-compatible HTTP endpoint. |
| **Guide** | A first, last or timed-shot still image that anchors a clip. |
