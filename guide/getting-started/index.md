# Getting started

1. **[Install](install.md)** the node pack next to a working MiniMax H3 setup in ComfyUI.
2. **[Render your first sequence](first-sequence.md)**: wire the nodes, write two clips, generate them and inspect the join.
3. **[Meet Canvas](canvas.md)**, the board a new film opens in: clips in a line, one button for the next step.
4. **[Tour the Classic Studio](studio-tour.md)**, the full editor, to see where everything else lives.

Canvas and the Classic Studio are two views of the same film. The **Canvas | Classic** switch in the top bar of both moves between them at any moment.

Then pick what you need from [Build](../build/index.md), [Continuity](../continuity/index.md) and [Story](../story/index.md).

## Vocabulary

| Term | Meaning |
| --- | --- |
| **Timeline** | The H3 Timeline node. It holds the list of clips as JSON and exposes the conditioning, latent and seed that the sampler needs. |
| **Clip** (also called a **box**) | One H3 generation. The Studio says *clip*; older notes and the saved JSON say *box*. |
| **Join** | How a clip meets the one before it: **Continue** (Canvas calls it **Extend**), **Cut**, **New scene** or a **bridge**. |
| **Take** | One render of a clip. A new render moves the previous take aside instead of deleting it. |
| **Studio** | The full-screen editor opened from the Timeline or Story node. It has two views: **Canvas**, a board, and **Classic**, the full editor. |
| **Generate** | Canvas's word for rendering a clip. Classic and the node say *Render*. |
| **Story** | The optional H3 Story node: a writer model that plans clips and writes prompts. |
| **Guide** | A first, last or timed-shot still image that anchors a clip. Not to be confused with the Story node's *Guide* text input. |
