# File paths, security, and limits

This page is the central reference for file path confinement, continuity weight validation, multipart image upload limits, and training dataset bundle rules enforced by H3 Continuity Studio.

## Scene Memory LoRA paths

When you pass an explicit `lora_path` to **H3 Scene Memory LoRA** (`H3C_SceneMemoryLoRA`), `confine_explicit_lora_path` restricts the resolved file to a canonical `.safetensors` file inside one of two allowed roots:

- **ComfyUI `loras` directories** (`folder_paths.get_folder_paths("loras")`)
- **Sequence `scene_anchors/` directories** (`<seq_folder>/scene_anchors/` under `h3_sequences`)

Relative `lora_path` values are resolved first through ComfyUI's `loras` directories (`folder_paths.get_full_path("loras", ...)` and configured `loras` folders), and then fall back to `h3_sequences` directories when the canonical target (`os.path.realpath`) stays inside `<seq_folder>/scene_anchors/`. Absolute paths are allowed only when their canonical target (`os.path.realpath`) stays inside an allowed `loras` directory or a sequence `<seq_folder>/scene_anchors/` directory.

### Rejected inputs (`ValueError`)

On `H3C_SceneMemoryLoRA`, leaving `lora_path` empty (`""`, the default) or whitespace-only means **no override** (`resolve_explicit_lora_path` returns `("", None)` for normal online TTT / passthrough). Calling `confine_explicit_lora_path` directly rejects empty or whitespace-only strings with `ValueError`, and both reject non-string inputs and any path violating these rules:

| Condition | Result |
| --- | --- |
| Non-string path | Rejected with `ValueError` by both `H3C_SceneMemoryLoRA` (`resolve_explicit_lora_path`) and `confine_explicit_lora_path`. |
| Empty or whitespace-only string | Treated as no override on `H3C_SceneMemoryLoRA` (`resolve_explicit_lora_path` returns `("", None)`); rejected with `ValueError` when calling `confine_explicit_lora_path` directly. |
| Missing `.safetensors` extension (raw input or resolved target) | Rejected with `ValueError`. |
| Null bytes (`\x00`) | Rejected with `ValueError`. |
| Windows device path prefixes (such as `\\?\` or `\\.\`) | Rejected with `ValueError`. |
| Parent directory traversal (`..`) | Rejected with `ValueError`. |
| Unauthorized UNC network shares (shares not matching a configured allowed root) | Rejected with `ValueError`. |
| Arbitrary external paths outside `loras` and `scene_anchors/` | Rejected with `ValueError`. |
| Symlinks resolving outside an allowed root (or to a non-`.safetensors` file) | Rejected with `ValueError`. |

## Learned continuity weight paths

**H3 Learned Continuity** (`H3C_LearnedContinuity`) and **H3 Seam Latent Polish** (`H3C_SeamLatentPolish`) validate weight selections (`calibrator_weights`, `lora_weights`, `adapter_weights`) through `_allowed_weight_roots`, `list_bundled_safetensors`, `_resolve_weight_file`, and `_should_verify_weight_hash`.

### Allowed root directories

Weight files must resolve inside one of these canonical directories:

- `h3_continuity/weights/` (bundled pack weights)
- ComfyUI model folders: `loras`, `vae`, `checkpoints`, `diffusion_models`, `unet`, `vae_approx`
- `folder_paths.models_dir` (ComfyUI's top-level models directory)

### Path, symlink, and extension rules

| Rule | Behavior |
| --- | --- |
| **Extension** | File must end with `.safetensors` (both selected and resolved paths); otherwise `ValueError`. |
| **No `..` traversal** | Any `..` path segment raises `ValueError`. |
| **No relative subpaths** | Relative selections must be a plain filename inside `h3_continuity/weights/` (no `/`, `\`, or drive prefixes); otherwise `ValueError`. To load from another allowed root, pass an absolute path inside one of the allowed roots above. |
| **No symlinks or NTFS junctions** | Both the target `.safetensors` file and every intermediate path component below the matched root are checked. Symlinks and NTFS junctions are excluded from `list_bundled_safetensors` and raise `ValueError` in `_resolve_weight_file`. |
| **Allowed-root containment** | Paths resolving outside `_allowed_weight_roots` raise `ValueError`. Missing files inside an allowed root raise `FileNotFoundError`. |

### Manifest `kind` filtering and SHA-256 verification

- **Manifest `kind` filtering:** Each node slot expects its declared artifact kind (`vae_calibrator`, `dit_lora`, or `seam_adapter`). `list_bundled_safetensors` filters bundled dropdowns by `kind`, and `_resolve_weight_file` raises `ValueError` if a manifested file's `kind` in `h3_continuity/weights/manifest.json` does not match the slot's expected kind. Unmanifested custom `.safetensors` files in allowed directories remain selectable.
- **SHA-256 verification:** `_should_verify_weight_hash` verifies the file's SHA-256 digest against `h3_continuity/weights/manifest.json` whenever a non-empty `sha256` is recorded for:
  - bundled weights located in `h3_continuity/weights/`, and
  - manifested weights with `storage: "external"` (even when loaded from an external allowed model directory such as `ComfyUI/models/loras/`).

## Still and spatial mask upload limits

Multipart image and spatial mask uploads are streamed in 64 KiB chunks with a hard **`32 MiB`** (`32 * 1024 * 1024` bytes) cap (`_IMAGE_UPLOAD_MAX_BYTES` in `h3_continuity/routes.py`) enforced by `_read_multipart_field_bounded`. Reading aborts as soon as the streamed payload exceeds 32 MiB and returns HTTP `413` with a JSON error payload (`{"ok": false, "error": "..."}`):

| Route | Multipart field | Max size | HTTP `413` error message |
| --- | --- | --- | --- |
| `POST /h3c/patches/mask-upload` | `mask` or `image` | `32 MiB` (`32 * 1024 * 1024` bytes) | `H3 Timeline: spatial mask upload exceeds maximum size of 32 MB.` |
| `POST /h3c/stills/import` | `image` | `32 MiB` (`32 * 1024 * 1024` bytes) | `H3 Timeline: imported image exceeds maximum size of 32 MB.` |

These limits also apply when uploading stills or grayscale masks via the Studio UI (**Upload still** / **Upload mask**) or the MCP `h3_upload_media` tool (`scope="native"`, `kind="still"` or `kind="mask"`).

## Dataset bundle manifest containment

Training and evaluation dataset loaders (`_resolve_bundle_manifest_path`, `is_h3c_dataset_bundle`, and `_load_h3c_bundles` in `tools/training/dataset.py`) enforce bundle-root containment for `h3c-dataset-v1` bundles:

- `manifest_file` in `dataset.json` (defaulting to `manifest.jsonl` when omitted) **must be a relative path** that resolves to an existing regular file strictly inside the `h3c-dataset-v1` bundle root directory.
- **Rejected values:**
  - Empty or non-string `manifest_file`
  - Absolute paths (POSIX or Windows)
  - Drive or anchor prefixes (e.g., `C:\...`, `\...`, `/...`)
  - Parent directory traversal (`..`) escaping the bundle root
  - Symlinks resolving outside the bundle root
- Bundles with an invalid or escaping `manifest_file` are rejected by `is_h3c_dataset_bundle` (returning `False`) and fail bundle loading with `ValueError("Invalid or out-of-bundle manifest_file ... in dataset bundle ...")`.
