# Cast and the Story bible

The **Story bible** is the Timeline's **Entity Registry** of **characters, places and props**. Each entity has a name, a kind, its pictures, a description, a voice, optional voice clip, pinned moments and its **looks** over time; each clip schedules which entities appear in it. It lives in the Timeline, so saving the project, Export and Import carry it. **Rendering never reads it**: the clip prompts are still what render. Studio's Story writer reads Cast when outlining, expanding or updating beats, and the Vision model can [check](../continuity/check.md) rendered clips against it.

## The Cast workspace & AI Cast Director

Open the **Cast** tab in Studio's centre workspace (beside **Viewer**, **Story**, and **References**).

At the top of the **Cast** workspace, the **AI Cast Director** lets AI create, extract, or update your Cast entities and bind them to clips directly:

- Enter an optional instruction (for example *"Add a weathered biomech guardian and flooded containment hall"* or leave blank to extract from your story brief and clip prompts).
- Choose a mode: **Sync with story & clips** (updates Cast and binds clips), **Generate from premise**, or **Extract from clips**.
- Click **Generate / Update Cast** (`/h3c/story/cast`) to create or update characters, places, props, and visual style, bind `box.cast` and `box.schedule`, and promote clip visual memory to **Cast** (never inventing non-existent `@imageN` picture links). Progress, **Cancel**, and a summary of created/updated/removed entries appear inline.
- Individual Cast fields — **Visual Style**, entity **Description**, **Voice**, and **Look** wording — also include AI field-assist buttons (`cast_style`, `cast_description`, `cast_voice`, `cast_look`).

**Reference images** sits alongside the Cast registry. Filter Characters, Locations or Objects, or search by name; filtering does not change which categories are generated. Select a reference in the thumbnail list to edit one description and inspect its candidates (click any thumbnail for a full-size preview). On a phone, **Back to references** returns to the list.

Each category tab has its own **Prepare** switch for **Generate missing**; **Include in batch** controls one asset. Generator settings and stop-after-current remain beside the batch action. **Add object** opens a short object form. Seed and dimensions live under Advanced.

An uploaded reference is ready immediately. **Auto-approve** (on by default) automatically approves newly generated or uploaded candidates for references that do not have an approved image yet, while keeping already-approved references unchanged when you regenerate to compare candidates. Whenever unapproved candidates are ready, approve individually right from the list row (**Approve**) or approve the entire visible category in one undoable step with **Approve ready (N)**; an out-of-date candidate can never silently replace an approved image. Prompt edits survive catalog refreshes, and generation or upload errors leave the editor available for recovery.

[![The Cast page with three entities](../assets/screens/cast-built.png)](../assets/screens/cast-built.png)

One row per entity shows its first picture, name and kind, the clips it appears in and its number of looks. Click a row to open the entity.

[![One entity open](../assets/screens/cast-entity.png)](../assets/screens/cast-entity.png)

| Field | Does |
| --- | --- |
| **Name**, **Kind** | Character, place or prop. |
| **Pictures** | **Replace…** swaps a picture for another connected image or visual RefMod in the entity entry; **+ Picture…** adds another; **Upload…** imports a new one. |
| **Clips** | One cell per clip, coloured by the look in force there; empty when the entity isn't scheduled in that clip. Click a cell to select that clip. |
| **Description** | Stored in the entity registry and read by Studio Story actions and Vision continuity checks. Editing it never silently rewrites existing clip prompts. |
| **Voice** | How the entity sounds, used by Studio's Story writer. |
| **Voice clip** | See below. |
| **Looks** | A look applies from its clip until the next one. Each has its starting clip, its wording, **Delete**, and a **Picture…**. **+ Look from clip N** starts a look at the selected clip. |
| **Pinned moments** | See [Remembering the cast](#remember-the-cast). |
| **Merge into…**, **Delete entity** | Merge transfers schedules and looks to another entity; delete removes the entity from the registry and changes no prompt. |

The **Style** row above the list holds the shared visual look (`timeline.bible.style.look`) for the Story writer and stays two-way synced with **Story → Brief → Visual Style**.

### A look's picture

A look can have its own picture. When a character changes outfit, choose the picture showing the new outfit with the look's **Picture…**; **None** removes it. Studio's Story writer and Vision continuity check use that look's picture for clips where the look is in force. A later look without a picture, such as *soaked*, keeps the picture in force and describes the change in words.

### Chips on the Clip panel

[![The Clip panel's chips: Mara, Front porch and Add](../assets/screens/box-chips.png){ align=right width=240 }](../assets/screens/box-chips.png)

Above the Clip panel's tabs, chips show the selected clip's **schedule**: who is in it and where (*Mara · from clip 3* names the entity and the look in force), with × to remove from the schedule, **Add…** and **Place**. Click a chip to open its entity in the **Cast** tab.

## Writing with Cast

Studio's [Story](writer.md) tab reads and updates the Cast entity registry across **Write Full Story**, **Generate Outline & Cast**, **Expand / Revise clip with AI**, and **Update Downstream** whenever **Auto-create & update Cast** (or **Allow AI to create/update Cast** in clip revision) is enabled:

- **Full Cast creation & editing**: AI can create, update, or remove characters, places, and props (including text-only entries before reference plates exist), update `bible.style.look`, attach clip `schedule` and `<Subject N>` `cast` bindings, and promote `memory` from `scene` to `cast` automatically.
- **Joins**: click any seam pill between clips on the Timeline (or the clip header's Join chip) to set **Continue**, **Transition**, **Cut**, or **New scene** with an optional join cue.
- **Transparent clip prompts**: expanding a beat writes structured `prompt_spec` v1 JSON using the entity descriptions, voices, looks, and pictures active at that clip and compiles clean MiniMax-H3 prose directly into `box.prompt` (always visible in the read-only **Raw text** preview, with one-click **Detach to raw text** whenever you want freehand prose control).
- **Priority**: your Story rules, premise, Cast entries, clip beat, and shot rules take precedence over a [template](templates.md).
- **Looks**: when a character's appearance changes at a clip, record it as a look from that clip so later Story expansions and Vision checks stay consistent.

### Cast edits after Story expansion

Cast is a clean **Entity Registry**: manual edits to an entity's description, voice or look update the registry without rewriting your existing clip prompts. When you want AI to refresh unrendered clips against updated Cast entries, use **Revise clip with AI** in the clip's **Prompt** tab or **Update Downstream** in the **Story** tab.

## Voice clips

A character can have a **voice clip**: a recording H3 hears in clips where that character speaks, so the voice stays the same from clip to clip. On the Cast page open the character and press **Upload…** in its **Voice clip** row (or drop an audio file on the row). The file goes to `input/h3_audio`, and the Timeline keeps it on a slot of its own from `@audio4` up, so it doesn't use one of the three standard audio slots except in clips where it is sent.

- The row shows the file and its length with **Play**, **Upload…** and **Remove**. H3 hears the whole file each time, so a short sample costs less memory and time (a note appears above 30 s).
- A clip written from the bible sends the clip when the character has a line in it, voiceover included. Unnamed speakers never get a clip. Places and props have none.
- The voices take what is left of H3's three audios after the lane clips and mentioned audios; one that doesn't fit is left out with a note.
- Rendering such a clip needs an **audio VAE** connected to the Timeline, or it stops with *connect an audio VAE to Timeline*.
- A voice clip **never plays in the full video**.

## Remember the cast

With a bible, a clip's **Visual memory** can be **Cast**: it shows H3 earlier moments of what its pictures don't show (each scheduled character and prop as they look now, and the place).

**Pins** choose the moment: play a clip's take in the Studio, pause where a character, prop, or place shows well, and press **Pin moment for…** beside **Open in new tab** and **Download**. Buttons for the clip's scheduled characters, props, and place appear; choose one and the Cast page notes it, for example *Pinned clip 1 at 2.0 s for Mara.* Each entity lists its **Pinned moments**, newest first, with **Remove**. The button shows only on a clip's current take. A pin is a Cast edit, so Ctrl+Z undoes it.

A Cast clip remembers, in order and up to three moments in total: each scheduled character, then each scheduled prop, that no picture in the clip shows as it looks now (the latest pin since its current look began, otherwise the middle of its last shot in the first clip of that look), then the place (unless the clip continues the clip before at the same place). On multi-track timelines, active looks, reference pictures, and pins are scoped to the clip's track and ordered chronologically by clip start. A moment is remembered once and only moments from the current look count, so a look change drops the older ones. A clip needs a render again when its moments change or a clip it remembers renders again.

## Undo

Each Cast change is one step in the Studio's [editing history](../getting-started/studio-tour.md#undo-redo-and-history): it reverts the bible, the prompts and the links together. **Undo** (Ctrl+Z outside a field) goes back; **Redo** goes forward.

## Prepare references

The optional **Prepare references** workflow lives under **References → Prepare** (`Prepare | Pictures | Cached references`), with a **Prepare references** shortcut in the Cast header. It creates reviewable image candidates for characters, scheduled looks, locations and arbitrary objects with a native still generator. See [First and last frames](../build/frame-guides.md#optional-reusable-images-for-cast).

## Add an entry to a clip

In the selected clip's **Write** tab (under **Structured cues & dialogue → Subjects & references**), choose **Add from Cast**. It inserts the next unused Subject using the entry's look and pictures at this clip, links it to Cast, and updates the schedule as one undo step. Adding an already linked entry does not duplicate it. Place uses the same insertion for locations. Adding a picture can change the clip's H3 reference mode; missing, disabled or excessive references must be fixed first.

Remove from schedule leaves the prompt text in place. Subject text and its Cast link can be edited separately in **Structured cues & dialogue**. Cast bindings belong to the main video when a clip has alternate videos; adding Cast opens that video's prompt.
