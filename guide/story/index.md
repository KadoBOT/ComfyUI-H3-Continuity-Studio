# Story

The Story features are **optional**. The Timeline accepts native H3 prompts directly and renders without any writer model.

| Page | Use it to |
| --- | --- |
| [The H3 Story writer](writer.md) | Write a full timed story with AI or author a creative brief, duration/pacing controls, and editable per-clip beats in Studio's Story tab, expand individual clips, and ripple changes downstream via ComfyUI's Generate Text node or an HTTP API endpoint. |
| [Templates](templates.md) | Make a video resemble a style and sequence you describe in a text file. |
| [Cast and the Story bible](cast.md) | Generate, extract, and edit characters, places, and props with AI Cast Director or manually, with looks over time, voice clips, and pinned moments. |

!!! info "Privacy"
    Using a local **ComfyUI Generate Text** node or local HTTP endpoint keeps all story text and images on your machine. An external language-model endpoint receives your story text and, when **Send pictures** is on, your reference pictures — check the provider's privacy and pricing terms.
