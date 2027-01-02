# The continuity check

After rendering, Studio's configured **AI source** (a Vision-capable ComfyUI Generate Text node or HTTP API endpoint) can check each rendered clip against [Cast](../story/cast.md), its pictures and the clip before it, and every check measures how far the clip's colours drifted. **The check only reads the renders.** Nothing renders again unless you press **Retake**.

!!! tip "Looking for pre-render Batch Render warnings?"
    To catch timing grid conflicts, missing upstream clips, disconnected same-scene cuts, and schedule gaps *before* spending GPU time, see [Continuity preflight](preflight.md).

## Check and Check rendered clips

In the Studio, the **Takes** tab of a rendered clip shows **Continuity check**.

[![The Continuity check panel with a drift-only result](../assets/screens/check.png){ align=right width=300 }](../assets/screens/check.png)

- **Check** checks that clip, even when it has a current result.
- **Check rendered clips**, in the **Story** tab, checks every rendered clip without a current result, in Timeline order.
- Progress shows in the **Story** toolbar and activity strip, and **Cancel** stops the check while keeping the clips it finished.

The check uses the AI provider configured in **Story → Brief → AI Provider & Settings** — either a ComfyUI **Generate Text** node wired to `H3C_Timeline.text_generator` or the external AI service saved in Studio's AI settings (with **Send pictures** and **Thinking**). For each clip it receives:

- **Frames of the render**: the middle of each shot (after any frames replayed from the clip before), then the last frame. More than 5 shots give 5, evenly chosen. A clip whose source has no shots gives 3 evenly spaced frames. Each frame is labelled with its shot and time.
- The **pictures of the clip's scheduled characters, props and place** as the look in force there has them, with the bible's wording.
- The **join**, its note and, unless the clip starts a new scene, the previous clip's last frame and how it ended.

It reports differences a viewer would notice: a character, prop or place that doesn't match its pictures or wording, a join or same-scene cut that shifts exposure/lighting or breaks framing/pose on a continuation, or unrequested screen FX (`fx`: visible vignette or darkened corners, heavy film grain, crackle, dust, scratches, lens flares, borders, letterboxing, or overlays). Minor motion blur during fast action is not reported.

## Reading the result

[![A finished check: Checked at 13:12 with a Vision model, No problems found](../assets/screens/check-vision.png){ align=right width=300 }](../assets/screens/check-vision.png)

The first line says where the clip stands: *Not checked yet.*, *Checked at 10:42 with vision-8b.* or *The last check was of an earlier render.* Below it, problems are grouped under the clip's characters and props by name, then **Place** and **Join**, with the shot where it shows when the model names one, such as *Her hood is down (shot 2).* *No problems found.* (as in the second screenshot, from a Vision model running locally) means the model found none; *The check couldn't read the Vision model's answer.* means its reply didn't fit, so press **Check** again.

**Retake** shows when the check found problems, drift, holds or an unreadable answer. It triggers **Render clip N** with a new seed: it renders that clip alone, and the old render moves to `takes/` where you can [play it and put it back](takes.md). Clips that continue from it keep their renders.

### Drift and screen-FX checks

**Drift** compares the clip's colour with its scene's first clip (the nearest clip at or before it that cuts to a new scene, or clip 1). The colour is the mean in CIELAB of the frames the check looks at. A shift of 8 or more on the a\*b\* plane names its larger direction (warmer or cooler, redder or greener); a change of **4.5 or more in L\*** reads as a percentage of the first clip's lightness. Together they read like *Drift: warmer and 12% darker than box 1.* Below both steps there is no drift line.

Drift also compares **texture**: the energy of the finest detail (features 2 to 8 pixels across, after removing a smooth lighting gradient) in the same frames. A rise of 25% or more adds, for example, *30% grainier*, the crunchy, etched look skin and flat backgrounds can take on over a long run of continuing clips. A drop is not named, because motion blur in a moving shot lowers it as well; `checks.json` keeps all three detail bands as ratios to the first clip under `drift.texture`.

Each check also saves quantitative continuity diagnostics under `continuity` in `checks.json`:

- **Adjacent-box exposure step (`adjacent_luma_step`):** CIELAB L\* jump between the end of the previous clip (`Box N-1`) and the start of the current clip (`Box N`) within the same scene (flagged at `>= 4.5 L*`), catching local brightness jumps even when drift against Box 1 is small.
- **Corner vignette (`vignette`, `vignette_step`):** symmetric corner-vs-edge darkening (ignoring linear lighting gradients and single-corner foreground objects), plus vignette jumps between adjacent clips.
- **Smooth-region grain/crackle (`crackle`, `crackle_ratio`):** high-frequency Laplacian RMS measured strictly on smooth regions (skies, walls, skin) to flag spontaneous grain/crackle spikes without false positives from crisp scene edges.
- **Native-FPS motion speed ratio (`speed_ratio`):** compares exit motion velocity of `Box N-1` against entry motion velocity of `Box N` (`v_after / v_before`) at native segment FPS, flagging `>= 2.0x` or `<= 0.5x` speed discontinuities across continuing joins.

### Holds and native-FPS seam freezes

The check looks for **holds**: two or more steps in a row at 24 fps where the picture barely changes (less than a third of the clip's typical change from frame to frame). For a continuing clip it includes the step from the previous clip's last frame (resolved on the same track), and also checks **native segment FPS** (without 24 fps downsampling) for **1-step duplicate/freeze** hitches at the join (such as interpolated last-frame repeats), recording them as a join hold (*Holds still: 2 frames at the join.*) and under `continuity.seam_freeze`. A shot that is still throughout has no holds. Holds turn on **Retake**.

## Without a Vision model

With no AI backend configured (neither a wired `text_generator` node nor an HTTP endpoint), Check and Check rendered clips measure **drift only**. Once an AI backend is configured in the **Story** drawer, **Check rendered clips** re-checks those clips with Vision.

## When a result is current

Results are saved in `checks.json` in the sequence folder, one per clip, with the render each was made for. Rendering the clip again (including Retake) makes its result stale: *The last check was of an earlier render.* Deleting `checks.json` forgets every result. A Timeline nobody checks has no `checks.json`.

## The queue and the GPU

A render that is running or waiting could replace the clips being checked and would share the GPU with a local Vision model, so the check starts only when ComfyUI's queue is empty: *ComfyUI is rendering or has prompts waiting. Check when its queue is empty.* It does not start while a Story job or another check runs, and while it runs Story writing says *A continuity check is running. Cancel it or wait.*
