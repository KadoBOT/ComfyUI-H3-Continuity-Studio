# Troubleshooting and limits

## The nodes don't appear

- Restart ComfyUI **and** refresh the browser so the matching frontend loads.
- Check the console for an import error. Confirm `requirements.txt` was installed into the Python that runs ComfyUI.
- Make sure only **one** copy of H3 Continuity is installed; two copies register the same nodes and routes.

## Open Studio does nothing, or the Studio looks old

The page is still running the frontend it loaded before the update. After updating the node pack, restart ComfyUI and refresh the page. A normal refresh is enough: an update gives every changed frontend file a new address, so the browser fetches it again instead of using a cached copy.

## Missing model files block a render (Model preflight)

Before queueing a render from Studio, model preflight checks every workflow loader node (including loaders inside nested subgraphs) against ComfyUI's installed model lists. If a workflow references model filenames that are not on your machine — common when opening a shared or starter workflow — Studio displays a preflight banner instead of letting the job fail in the ComfyUI queue.

- **Per-row `Apply`:** When compatible models are installed in that loader's ComfyUI folder, each missing row shows a dropdown listing installed models (closest ranked suggestions appear first, with the top suggestion pre-selected) next to an **Apply** button. Pick the model you want and click **Apply** to update the ComfyUI loader widget in place and re-check immediately without closing Studio. If the folder has no compatible models installed, the dropdown is omitted — install the model file, then click **Refresh models**, or click **Jump to node** to inspect the loader on the ComfyUI canvas.
- **`Relink All Suggested`:** Appears in the banner header whenever at least one missing loader has a ranked suggestion. Click **Relink All Suggested** to apply the top suggested installed model to every missing loader that has a safe match in a single batch. Any row without a safe suggestion remains in the list so you can choose a model manually or install one.
- **When to use `Refresh models` vs. `Re-check & Render`:**
  - Click **Refresh models** after downloading or moving model files into ComfyUI's `models/` folders while Studio is open; Studio re-fetches `/object_info` metadata and refreshes the missing list and dropdown choices without queueing a render.
  - Click **Re-check & Render** after relinking models (inline or on the ComfyUI canvas) or adding missing files to refresh installed model metadata and immediately queue the blocked render once preflight passes.
- **When to use `Re-check` vs. `Proceed anyway`:** If ComfyUI's `/object_info` metadata is temporarily unreachable, Studio shows a warning banner instead of a missing-file list. Click **Re-check** once ComfyUI responds to run preflight normally, or click **Proceed anyway** to queue the render without preflight validation if you already know your loader widgets point to installed files.
- **`Dismiss`:** Closes the banner without changing any workflow nodes or queueing a render.

## The Timeline opens read-only

"This Timeline needs a newer H3 Continuity (…)" means the Timeline was saved by a newer version that uses a feature this one doesn't have, named in the brackets. To keep what it doesn't understand, the Studio doesn't save any change to that Timeline: an edit is undone at once, and **+ Clip**, Render and Generate are off. You can still select clips and play their takes. Render, Write and the continuity check refuse it on the server too. Nothing in the Timeline is lost. Update the node pack, restart ComfyUI and refresh the page to edit or render it.

## A clip says it needs a render

A clip is current only while its prompt, seed, length, join, pictures, cached references, guides, audio clips, timed text, memory and the node's settings match its saved render, and (for a continuing clip) the clip before it. Point at the clip's marker for the reason. Nothing renders until you ask.

## "Render box N first"

A bridge, a memory moment or a continuing clip needs a rendered neighbour or source. Render the named clip first.

## A single-clip render fails in the Studio

When a direct single-clip render fails, the Studio **Activity** bar classifies the error (`CUDA out of memory`, `Missing model file`, or `Node error`) and shows recovery actions alongside **Retry** and **Dismiss**:

- **Edit clip** (on CUDA out-of-memory errors): selects the failed clip and opens it in the right Inspector so you can shorten the clip or adjust settings before retrying.
- **Check models** (on missing-model errors): re-runs the workflow model preflight check to highlight missing model files or confirm they are now installed.
- **Jump to failing node** (when ComfyUI reports a node ID): closes the Studio overlay and focuses the failing node on the ComfyUI graph.
- **Copy error**: copies a structured summary (category, clip number, node, error message, and hint) to the clipboard.
- **Diagnostics**: downloads a redacted diagnostics bundle for troubleshooting or bug reports.

## A long Render fails with "Unable to allocate" or "Cannot allocate memory"

ComfyUI ran out of memory on the PC: RAM and the Windows page file together, not the GPU. The failing node is usually one that loads or decodes a whole finished video after H3 Timeline, such as a refinement or upscale step. Back-to-back runs raise the peak, and ComfyUI recovers once it idles. Render stops at the first failed run and keeps the rest unqueued, so press **Render** again after the PC has been idle for a minute. If the same clip fails twice, shorten the clip, lower the size that step works at, or make the page file larger.

## A continuing clip refuses to render

After a clip that [drops frames](../build/exact-lengths.md#cuts-after-dropped-frames), the next clip must be a **Cut**, and a continuing clip needs the clip before it to play at least `context_frames` frames.

## The check won't start

It needs an empty ComfyUI queue (and a configured AI backend in the **Story** tab or a wired `text_generator` node for Vision checks; without one it runs drift-only checks). See [the continuity check](../continuity/check.md#the-queue-and-the-gpu).

## Take actions are greyed out

**Use** and the deletes are off while a run of this sequence is running or queued, and briefly after an edit until the Studio reads the new status.

## Write is refused

A missing or unreadable [template](../story/templates.md#a-missing-template), a running continuity check, or an unreachable endpoint. The Story panel names the cause.

## `Flatten clip` is blocked

If any active (non-bypassed) AI chunk, AI audio, or `Fix frame` patch on the clip has not been rendered yet, **Flatten clip** stays disabled and names the draft patch. Render the draft, click its eye icon to bypass it, or delete it before flattening. See [Two-tier Flattening](../build/video-editing.md#two-tier-flattening-flatten-clip).

## An AI patch says it is stale or skips during playback

Every rendered AI patch records the clip's active base take (`base_take`). Switching or re-rendering the base clip automatically bypasses patches rendered against the earlier take so old pixels cannot hide the new take. Open the patch and click **Re-render patch on new take** (CPU `Mute`/`Duck` patches and promoted `Add to Comp` takes are unaffected).

## Arm D audio-only patch volume shifts slightly at the splice

ComfyUI's `VAEDecodeAudio` node applies a global loudness limiter (`std * 5`) across the full decoded clip, which can nudge loudness on a patched span relative to the untouched waveform. Connect your H3 audio VAE directly to `H3C_Timeline.audio_vae` so `H3C_SaveSegment` decodes the patched audio latent raw with clean loudness parity at the 20 ms cosine crossfade.

## `Fix with AI` in `Fix frame` is disabled

**Fix with AI** extracts the guide frame as `<Picture 1>` and runs a connected **pixel** still generator (`H3C_MiniMaxH3ImageStill` on `still_recipe`, or a custom `still_image` workflow). Connect one to `H3C_Timeline` to enable in-Studio AI still repair, or use **Download frame**, retouch the PNG externally, and attach it with **Upload still**. See [Keyframe-first surgical still fix](../build/video-editing.md#keyframe-first-surgical-still-fix).

## Weight or Scene Memory LoRA path fails with `ValueError`

`H3C_SceneMemoryLoRA`, `H3C_LearnedContinuity`, and `H3C_SeamLatentPolish` confine `.safetensors` paths to approved directories, reject `..` traversal and symlinks/NTFS junctions, enforce manifest `kind` matching, and verify SHA-256 digests for manifested weights. Move the file into an allowed directory and check the exact rules in [File paths, security, and limits](security-and-limits.md#scene-memory-lora-paths).

## Still or spatial mask upload fails with HTTP `413`

`POST /h3c/stills/import` (**Upload still**) and `POST /h3c/patches/mask-upload` (**Upload mask**) cap uploads at **32 MiB** (`32 * 1024 * 1024` bytes) and return HTTP `413` on oversized files. Resize or compress the image below 32 MiB and retry; see [Still and spatial mask upload limits](security-and-limits.md#still-and-spatial-mask-upload-limits).

## Boxes appear as *clips*

The Studio says **clip**; older notes, saved JSON and some messages say **box**. They are the same thing.

## Known limits

- **Quality is the model's.** Continuity features give H3 more context; they don't guarantee identity or geometry. Inspect each join.
- **Arbitrary-view geometry from still generators is experimental.** Reference delivery does not establish exact reconstructed geometry.
- **Long clips** (past 362 frames) need ComfyUI's Context Windows node and `max_frames`; the Studio keeps `max_frames` but can't set it, and the Story planner stops at 362. Results were measured on one GPU setup and judged from frame statistics, not by eye. See [Long clips](../build/long-clips.md).
- **Bridges** send no external reference pictures, guides, timed text or memory. Time-inserting bridges (`Continuation Insert` and `First-to-Last Insert`) lengthen only the full video; **In-Place Replace (0s)** (`mode: "edit"`) keeps total duration and locked recordings unchanged.
- **Legacy `mode: "replace"` bridges are unavailable.** Earlier experimental T2VA dual-end replacement candidates jumped at their joins, so legacy `mode: "replace"` remains disabled. Switch any legacy replacement entry to **In-Place Replace (0s)** (`mode: "edit"`) in **Settings → Bridge** to bridge cuts inside locked recordings with zero duration change.
- **Dialogue cues** are typed, imported or taken from the Story; nothing transcribes, aligns or checks lips for you.
- **Voice clips** never play in the full video.
- **One Timeline per sequence.** Two tabs on the same sequence can fight over which take is in use.
- **Models and providers are separate.** H3 Continuity downloads no model weights and provides no credentials; the optional MiniMax prompt guides are not bundled and are subject to MiniMax's terms, including territorial restrictions.
- **Path confinement and 32 MiB upload cap.** LoRA/weight selectors, dataset manifests, and still/mask uploads enforce strict directory containment and a 32 MiB upload cap. See [File paths, security, and limits](security-and-limits.md).
