# Takes

Each new render of a box moves the one before it into the sequence folder's `takes/`, and a new render of a bridge
does the same for the bridge. The Studio's Takes tab lists those takes: it plays them beside the take in use, puts one
back in place without rendering, renders several at once and deletes the ones you don't need. A Timeline whose takes
you never open renders exactly as before.

## The Takes section

In the Studio (**Open Studio** on the Timeline node), select a clip and open the **Takes** tab. A bridge before the
clip has its own list under the bridge's panel, **Takes of the bridge before box N** (for current Studio UI controls,
ratings, tags, comping, and shortcuts, see [the Takes guide](../guide/continuity/takes.md)). Each take entry records
when it was rendered, its seed, whether it can be used, and how it was made:

Under the take in use and under each take, a line says how it was made, such as "1280×720 · 97 frames at 24 fps ·
Model: h3_video · LoRAs: detail (0.8), style (1)". The size, length and frame rate are those of the take's video. The
model and the LoRAs are read from the prompt ComfyUI ran, following the links back from H3 Save Segment: every
`unet_name` and `ckpt_name`, and every LoRA a loader names (`lora_name`, the numbered `lora_name_2` of a stacking
loader, or a row of a loader that lists them), each with its model strength. A LoRA switched off or at strength 0 is
left out, a bypassed loader isn't in the prompt at all, and H3 Continuation Model is followed only through the model
it passed on for this box. The line's tip has the files' full names. A take saved before runs were recorded has only
its video's size and length.

A take can be used when it fits the box as it is now and both boxes beside it, so that using it never makes a
neighbour render again. Otherwise its row says why, from the first rule it fails:

| Line | Means |
| --- | --- |
| Can be used | Its seed on the box makes the box current, and it joins the boxes on both sides. |
| Can't be used: its files are missing | Its video or latents are gone from its folder. |
| Can't be used: seed not recorded | It was saved before takes recorded their seed. It can still be played and deleted. |
| Can't be used: it was rendered as box 4 | It was made for another place: boxes were added or removed before it. |
| Can't be used: the box changed after this take | Its prompt, length, cut, Studio pictures, RefMods, guides, clips, timed text or memory changed. |
| Can't be used: the node's settings changed | The node's width, height, context, audio or reference size changed since. |
| Can't be used: a box it remembers has another take | A box it remembers a frame of rendered again, or has another take in use. |
| Can't be used: the box before changed | It continued from the box before, which now ends with other frames. |
| Can't be used: the box after changed | The box after continued from this box, and this take ends with other frames. |

The joins compare the frames each box carried with the saved latents of the box beside it, within 0.001, the
tolerance H3 Save warns at. A take that carried no frames, as on a cut or box 1, has no join with the box before, and
a box after that is a cut or isn't rendered has none to check.

A bridge's take can be used when its files are there, its seed is recorded and, with its seed on the bridge, the
bridge is current. Otherwise its row gives the bridge's own reason, such as "box 3 rendered again" or "render box 3
first" (see [Bridges](TIMELINE-BRIDGES.md#when-a-bridge-needs-a-render)).

Like the Timeline's status, the list can't see the pictures connected to the node. A take rendered with other
connected pictures can be used, and the box's next run renders it again, as it would the take in use. Pictures chosen
in the Studio are part of the box, so a take made with other ones says "Can't be used: the box changed after this
take".

## Using a take

**Use** puts the take in place: the take in use moves to `takes/`, the chosen take's files move back into the
sequence folder, and the box gets the take's seed, as one Undo step. Nothing renders. While files move or are
deleted, the player lets go of its video and shows "Moving the take…", since Windows can't move a file that is open.
When a move fails, every file goes back where it was and the section says why.

Using a take can put other renders out of date. Use first lists them and asks:

- later rendered boxes that remember a frame of this box: "Boxes 7 and 9 remember a frame of box 3 and will need a
  new render.";
- a rendered bridge on either side of it: "The bridge before box 4 will need a new render."

**Use this take** goes ahead, and **Cancel** keeps the take in use. Those boxes and bridges then show as out of date
until they render. Each take keeps its files' stamps, so using the earlier take again makes them current again. Once
every box is done, the status rebuilds the [full video](TIMELINE-FULL-VIDEO.md) with the take, as after a render.

## Undo and older workflows

Whenever the Timeline names a seed that a saved take fits, that take is put back. Each time the Studio asks for the
Timeline's status, the server goes through the boxes that aren't current, in Timeline order, then the bridges, and
puts back the newest take that can be used and has the seed the Timeline names. So **Undo** (Ctrl+Z) after a Use or a
render brings the earlier take back with its seed, **Redo** (Ctrl+Y) brings the newer one back, and the same goes for
the Story's **Undo** and for opening an older copy of the workflow. The head says what was put back, for example "Put
back box 3's take rendered 10-06 13:50."

Takes saved before takes recorded their seed are never put back this way, and can't be used. A status request without
`"follow": true`, such as an outside tool's, moves nothing.

Two browser tabs, or two Timeline nodes, open on the same sequence with different seeds for a box each put back their
own take when they ask for the status, so the take in use can go back and forth. Keep one Timeline per sequence open.

## Comparing takes

Studio compares clip, bridge, and patch takes inline inside the Stage viewport via `ComparePlayer`
(`web/h3c_compare_player.mjs`) whenever at least two playable takes exist:

- **Entry points**: **Compare A/B** in the Stage toolbar or Takes section header (or **Compare** on an individual saved
  take row) launches inline comparison while preserving the current timestamp and play/pause state; **Exit compare** (or
  **Exit** / `Esc`) returns to the previous Stage view.
- **Capabilities**: synchronized Side-by-side, Wipe, and Flip layouts, arbitrary **Take A** / **Take B** pickers,
  **Audio** (`A`, `B`, or `Mute`), preceding-footage **Lead-in** pre-roll, clip `[In, Out]` range looping, and
  **Use Take B** promotion.

When the selected box gets a new take in use (from a render or an Undo follow restore), the player switches back to the
take in use—both while Studio is open and when reopening Studio after a node-triggered render. For full comparison
controls, keyboard shortcuts, and non-destructive take comping, see
[Compare takes and comp into a clip](../guide/continuity/takes.md#compare-takes-and-comp-into-a-clip).

## Making several takes

The number beside **Render box N · new seed** sets how many takes to render, from 1 to 10. With 3, the button reads
"Render box 2 · 3 takes" and queues three runs of that box, one after another, each with a new seed. The last one is in
use when they finish, the others are listed under Takes, and the number goes back to 1. **Retake** on the
[continuity check](CONTINUITY-CHECK.md) renders one take.

## Deleting takes

Each delete counts first and asks, with the count and size: "Delete 12 takes (1.4 GB)? This can't be undone." The
question shows under what was pressed, so a long list never puts it out of view: under the take's row, under the take
in use, or under the section's buttons. The warnings of **Use** show under the take's row the same way.

- **Delete** on a row deletes that take.
- **Delete other takes** deletes every saved take of this box, or of this bridge, and keeps the take in use.
- **Delete unusable takes in this sequence** deletes every take that can't be used now, for any box or bridge. That
  includes takes without a seed, takes of boxes the Timeline no longer has, and folders whose latent can't be read.

A deleted take is gone for good: its folder under `takes/` is removed with its entry in the manifest. The deletes never
touch the take in use or anything outside `takes/`.

## While the sequence renders

While a run of this sequence is running or waiting in ComfyUI's queue, Use and the deletes are off, with "Wait until
this sequence's runs finish." as their tip, and nothing is put back. A run counts when its H3 Timeline or H3 Sequence
node has this sequence's name, or a linked name that could be it. Play still works. Right after an edit they are off
too, with "Wait for the Timeline's status to catch up with the last edit.", until the Studio has read the new status.

Playing a take while its box renders again never costs the new render. Windows renames no file that a program has
open, and a take that is playing is open. So H3 Save Segment writes the new take first, under file names nothing
uses (`seg_0003-2` beside `seg_0003`), and only then moves the earlier take to `takes/`:

- A file that is open is copied to `takes/` instead of moved. The original stays in the sequence folder until it is
  closed; the next time the manifest is written after that (a save, a Use, a finished full video), it is removed.
- When a program lets a file be neither moved nor copied, the earlier take's files all stay where they are, H3 Save
  Segment's `info` says "Its earlier take is open in another program; it moves to takes/ once that program closes
  it.", and the same later write of the manifest moves the whole take. A take is never split between two folders.

Bridges, other videos and patches keep their file names from take to take: their earlier take moves first, with an
open file copied the same way.

What waits for a program to close a file is listed in the sequence folder's `held.json`, and the file is removed
when nothing is left. Deleting `held.json` only leaves those files where they are.

## Files

Takes live in the sequence folder, `output/h3_sequences/<name>/takes/`, one folder each, named for the files' stem and
when they moved there: `seg_0003_20261006-135000` or `bridge@<id>_20261006-135000`, with `-2`, `-3` and so on when two
move in the same second. The manifest lists them under `takes`, each with the box's `index` or the bridge's `bridge`
id, when it moved (`archived`) and its `folder`. A take's latent file keeps its own saved entry, which is how the list
knows what each take is.

The saved records of boxes and bridges have a `seed` key. An older H3 install ignores it, and its Studio doesn't list
takes.

A record saved by a run also has a `generation` key, `{"models": [name], "loras": [{"name", "strength"}]}`, which the
list sends with the video's `width`, `height`, `frames` and `fps` as each take's `generation`. A LoRA whose strength
comes from another node has no `strength`.

The MP4 of a take carries the run's `workflow` and `prompt` as file tags, written the way ComfyUI's Save Video writes
them, so dropping the file on the ComfyUI canvas loads the workflow. Other keys of the run's extra data are not
written, and nothing is when ComfyUI runs with `--disable-metadata`. The overlap video and the joined videos (full,
so far, partial) carry no tags.
