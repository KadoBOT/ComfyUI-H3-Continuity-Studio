# First and last frames

A **guide** is a still image that pins part of a clip: its **First** frame, its **Last** frame, or a timed **Shot**. You can use a picture you already have, upload one, or generate candidates with a still generator and accept the one you like.

## Choose a picture you already have

In a clip's **Settings** tab, **First & last frame** lists every picture. Click one under **First frame** or **Last frame**, or choose **None**. **Upload…** adds a new picture and uses it in one step. See [References and pictures](references.md#pictures-saved-in-the-timeline).

## The Shots tab and the markers

Above the Timeline, every clip has a **First** and a **Last** marker, and a clip with several shots has one per shot. Click a marker (or press **Enter** or **Space** on it) to open its panel in the clip's **Shots** tab.

[![The Shots tab with an accepted First guide](../assets/screens/frame-guide.png){ align=right width=300 }](../assets/screens/frame-guide.png)

The panel offers:

| Control | Does |
| --- | --- |
| **Upload guide…** | Accepts a local image as this marker's guide. |
| **Generate candidates** | Asks the connected still generator for images (see below). Candidates stay candidates until you accept one. |
| **Generator settings** | Selects and centres the connected generator's node group in the graph so you can edit models, steps or sampler. |
| **Frame image prompt** | Enter a separate prompt for this First, Last or Shot target. Leave it blank to use the clip's current video prompt. |
| **Image seed** | Leave it empty to give every candidate a new random seed. Enter a number to repeat one exact seed; each candidate records the seed it used. |
| **Candidates (N)** | Each candidate keeps its prompt, exact seed and source. **Use as guide** assigns it; click a thumbnail for a large preview (**Esc** closes). |
| **Remove guide** | Removes the assignment. The image stays in your candidates. |

After you accept a guide the panel reads **Guide in use**, and the marker above shows its thumbnail. A guide never changes a render until you accept it.

You can also drop an image file onto a First, Last or Shot marker (above the Timeline or in the **Shots** tab), onto the panel's image area, or onto **First frame** or **Last frame** in the **Settings** tab. The dropped image becomes that marker's guide, the same as **Upload guide…**.

### Generating candidates

[![Two Qwen Image 2.1 candidates for Clip 1's First frame](../assets/screens/still-candidates.png){ align=left width=300 }](../assets/screens/still-candidates.png)
[![The same panel after Use as guide: Guide in use, with Remove guide and the scene-anchor controls](../assets/screens/still-guide-in-use.png){ align=right width=300 }](../assets/screens/still-guide-in-use.png)

The screenshots show two candidates the Qwen Image 2.1 example generated for a clip's First frame (about 40 s each on one RTX 5090 Laptop GPU), then the panel after **Use as guide** on one of them. The marker above the panel and the Timeline's **1 · First** marker now show the picture. The other candidate stays in the list until you remove it.

<div style="clear: both"></div>

Still generation needs an image generator connected to the Timeline. The simplest connection is your own image workflow: wrap it in a native subgraph and connect its `IMAGE` output to the Timeline's `still_image` input; see [Stills with your own image workflow](own-image-workflow-stills.md). The example workflows below connect theirs through a **Still Recipe** or a ready-made node on the `still_recipe` input, which keeps working:

| Example workflow | Image generator |
| --- | --- |
| `examples/h3_timeline_fizgig_still.json` and `examples/h3_fizgig_still.json` | H3 with the Fizgig still recipe (stock Ref2VA weights, 3872 × 2176, `er_sde`, 50 steps). |
| `examples/qwen_story_studio.json` | Qwen Image 2.1, the default base generator. |
| `examples/qwen_story_studio_turbo.json` | Qwen Image 2.1 Turbo, the faster alternative. |
| `examples/h3_story_studio_qwen_references.json` | H3 video with Qwen images attached. |
| `examples/ph3_image_story_studio.json` | P-H3-Image, with one ready-made node and no recipe to build. See [Stills with P-H3-Image](p-h3-image-stills.md). |
| `examples/minimax_h3_image_story_studio.json` | Official MiniMax H3 Image, with one ready-made node. See [Stills with MiniMax H3 Image](minimax-h3-image-stills.md). |

Select models you have installed; nothing is downloaded. Other image generators connect through `still_image` with no extra node. The **Still Recipe** node's `bindings` input, which declares where a generator's prompt, seed, size and reference inputs are, remains for workflows that already use it; see the Qwen Story Studio notes in the repository for the schema.

!!! info "Which prompt is used"
    Generate candidates uses the **Frame image prompt** shown in the target panel. If it is blank, generation uses the selected clip's video prompt. Editing the frame field saves to that target and leaves the video prompt intact. **MiniMax H3 Image Still** sends that text as written unless its optional prompt enhancer is turned on, and splits a location sheet into separate views; see [Stills with MiniMax H3 Image](minimax-h3-image-stills.md#location-sheets). References remain image inputs; their labels and descriptions remain in candidate metadata. The subgraph's own prompt and instruction are used when you run it standalone.

### Continuity between stills

- Still requests use relevant Cast pictures and references named in the frame image prompt. With the video prompt fallback, reference selection follows the selected shot. Mention a picture wired directly to the still generator by its `@stillN` alias to include it.
- **Cut & final clip Last frames:** When a clip ends at a **Cut** (or is the final clip) and its **Last** frame prompt is blank, still generation automatically projects the closing shot's elapsed end state (`End state:` / `ending_summary` after the clip's duration) instead of copying the opening state. When approved Cast and Location sheets (or a prior rendered same-scene video frame) are available, the clip's own **First** guide is omitted from pixel references on **Last** so the generator depicts the scene after N seconds rather than a minor edit of the start frame; when sheets are absent, the opening guide stays as a secondary reference paired with N-second temporal-delta guidance.
- **Use as scene anchor** promotes the current accepted image; **Choose an accepted scene anchor** then **Use selected scene anchor** reuses an anchor from another scene when you return to a place.
- A camera cut keeps the anchor; a new scene starts another one. Changing an anchor marks dependent candidates as out of date.
- Without a chosen video take, accept First first, then Shot and Last in order: each new candidate receives the preceding accepted guide.
- Continuity needs no extra models, but it cannot guarantee that the generator obeys it. Inspect every candidate.

### Prepare all still prompts

[![Timeline still-prompt toolbar with Prepare all still prompts and First/Last frame markers above the clips](../assets/screens/timeline-strip-top.png)](../assets/screens/timeline-strip-top.png)

A prepared still prompt fills the frame field when the target has no saved edit. You can edit it for that target or clear it to use the video prompt. Generation never calls the converter. On continuous joins, the shared boundary prompt is attached to the following clip's **First** frame rather than the preceding clip's disabled **Last** frame.

### Batch generate stills

Click **Generate stills (N)** in the Timeline toolbar (beside **Prepare all still prompts**) to generate stills across multiple clips in one sequential run instead of clicking through markers one by one:

- **Scopes & selection:** Choose **Missing** *(default — targets without a guide, endpoint reference, or candidates)*, **Unaccepted**, **Current clip**, or **All**, filter by **First**, **Last**, or **Interior shots**, and toggle individual stills in the checklist.
- **Chronological order & continuous joins:** Stills run in timeline order (**First** → interior **Shot N** → enabled **Last**). Disabled continuous **Last** frames and looped last-clip **Last** frames (**Loop to start**) are skipped automatically because they always resolve to the following clip's or Clip 1's **First** frame. When a predecessor clip already has rendered video, the continuing clip's **First** frame is unchecked by default in **Missing** and **Unaccepted** scopes with a hint (still manually checkable).
- **Auto-accept (optional):** Off by default so generated images stay reviewable candidates. Turn on **Auto-accept generated stills as guides (chain continuity)** to accept each completed still as its frame guide and scene anchor before preparing the next; rendered continuous joins are never converted into cuts.
- **Progress, stop & resume:** Live progress and **Stop after current** appear in both the toolbar and Studio activity bar without clearing unrelated ComfyUI queue items. **Stop after current** lets the active still finish before stopping, while **Cancel** interrupts the active item immediately. If a run stops or fails, earlier candidates stay saved so running **Generate stills** on **Missing** resumes cleanly at the remaining targets.

## How guides meet neighbouring clips

- **Continuous joins disable the preceding Last frame:** When clip B continues clip A (**Continue**), clip A's own **Last** frame is **disabled** (not deleted — any existing Last prompt, candidates, or guide stay preserved if you switch clip B back to a **Cut**). Clip A's effective last frame always resolves to clip B's **First** frame across the Timeline strip, Shots tab (showing clip B's **First** preview with a button to jump directly to it), Settings tab, video renders, and batch still generation.
- If either neighbour has rendered material, accepting a replacement at B's First sets B to **Cut** and leaves A alone.
- When a verified saved predecessor ending exists, the First panel offers **Use saved predecessor ending**, which reuses that exact ending and restores **Continue**.
- Last targets the last *delivered* frame, including [exact-length](exact-lengths.md) trimming. Guides can use individual frames, not just the 17-frame grid.

## Seamless loop (Loop to start)

To create an infinite looping video that transitions smoothly back into the beginning of your sequence, select the **last clip** and turn on **Loop to start** in its **Settings** tab (directly under **First & last frame**).

- **Last clip only:** **Loop to start** is available only on the final clip (in independent video lanes, the highest-priority clip ending at the Timeline's end with no continuing follower). Adding, moving, or deleting clips clears the flag from any clip that ceases to be last; splitting a looped last clip keeps **Loop to start** on the new trailing half. Imported, freeze-frame, and multi-layer stacked clips cannot be looped as the last clip (though all three work normally on Clip 1 as the loop source).
- **How Clip 1's opening frame is resolved:** On multi-clip Timelines, Studio resolves the closing target in order: (1) Clip 1's **rendered visible frame 0**, (2) Clip 1's accepted **First** still guide, or (3) Clip 1's **First frame** image slot. On **1-clip Timelines**, Clip 1 loops back into its own opening frame and requires an authored First frame (slot or accepted First guide) and at least 2 frames.
- **Non-destructive Last frame preservation:** Turning **Loop to start** on disables editing the last clip's own **Last** frame without deleting it—any saved `Last` slot, prompt, candidates, or guide stays preserved and reactivates if you turn **Loop to start** off. Both the **Settings** tab and the **Shots** tab show Clip 1's resolved frame preview, source badge, and a shortcut to jump straight to Clip 1's **First** frame; **Batch generate stills** skips the looped last frame automatically.
- **Staleness & zero-stutter export:** If Clip 1 is re-rendered or its opening frame changes after the last clip renders, Studio marks the last clip **outdated** with a `stale_loop` warning so you can regenerate the loop ending. During full or draft video assembly, Studio automatically trims the final duplicate wrap frame (`1/24` s, preserving 48/72 fps midpoints) and applies a 35 ms raised-cosine cyclic audio crossfade so playback wraps seamlessly into frame 0—and Stage full-video playback loops automatically while **Loop to start** is active.

## Guides inside a shot

A guide steers a frame within the same clip. It does not split the clip or rewrite its prompt. Interior guides remain usable even without a `[Shot N]` boundary, including guides in older saved projects.

### A guide at any frame

A Shot marker sits at the time its `[Shot N]` line gives (`At 0:02.500, …`). To guide a frame without adding a shot, open the clip's **Shots** tab and use the list under the markers:

- **Guide another frame**: enter the **Frame** (0 is the clip's first frame), then press **Upload guide…** or drop an image on the box. The guide is then listed as **Frame guide** with its frame.
- To move a guide, change its **Frame**. Moving a Shot marker's guide takes it off the marker; the marker keeps its candidates.
- A guide from an older project that kept its frame when its shot was removed is listed as a **Frame guide** too.
- A guide whose Shot marker was removed reads **Removed Shot N** with **Unused** under it and does not affect renders. Give it a frame to use it again.

Each frame can hold one guide.

Keep a continuous camera move, such as a tilt from someone's feet to the ceiling, in one clip with its guides. To separate planned shots, use **Split before Shot N** in the **Shots** tab at a timed shot boundary. Each half gets its own shots and the second clip starts as a **Cut**. See [Timeline editing](timeline.md).

Projects saved with earlier guide splits keep their boxes, prompts, guides and joins.

## Optional reusable images for Cast

The **Prepare** sub-tab under **References** (`References → Prepare | Pictures | Cached references`, also reachable via the **Prepare references** button on the [Cast page](../story/cast.md)) creates reviewable candidates for characters, scheduled appearances, locations and props before you generate First, Last or Shot images. The three generation switches start off and are independent.

- **Characters and looks** become a landscape character sheet on a plain ivory background with six columns. The face appears once, as a head-only close-up in the first two columns; the other four columns are neck-down body views (front, profile, back and relaxed) so no second face competes with it.
- **Locations** become one image split into 2 rows and 2 columns, showing the same empty place from four camera positions. If the place has an interior, such as a food stall booth, one of the four is a view from the inside. No people or animals are drawn in.
- **Props** become one image split into 2 rows and 2 columns on a plain ivory background, showing only the object from four angles (front, side, back and three-quarter).
- The Story style goes along, minus sentences that name another character. Location sheets also leave out style sentences about characters or people, so a line such as "orange belongs only to her jacket" no longer paints that character into every picture.

!!! warning "Experimental geometry"
    Reference delivery does not establish exact reconstructed geometry. The Qwen presets only partly followed a requested 45° camera change in testing, so treat arbitrary-view geometry as experimental and accept only candidates you have inspected.
