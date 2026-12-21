# Phase 28 (`LP5`) — Long-Chain Anti-Degradation v2 GPU A/B Verification

**Date:** 2026-12-21  
**Branch:** `feat/long-chain-protection-v2` (worktree `.worktrees/feat-long-chain-protection-v2`)  
**Spec:** [`docs/superpowers/specs/2026-12-21-long-chain-protection-v2-design.md`](../superpowers/specs/2026-12-21-long-chain-protection-v2-design.md)  
**Test Host:** Isolated ComfyUI instance on `127.0.0.1:8189` (RTX 5090 Laptop 24 GB; `--base-directory .tmp/lp5/comfy_base`, `--output-directory .tmp/lp5/output`; shared `8188` and installed `custom_nodes/` untouched)

---

## 1. Fixture Isolation & Integrity Verification

All arms ran in independent copies under `.tmp/lp5/output/h3_sequences/<arm>/`. Both original sequence manifests stayed strictly read-only throughout every stage:

| Original Sequence | Manifest SHA-256 (Before) | Manifest SHA-256 (After) | Status |
|---|---|---|---|
| Stellar Jett (`generation_64933481474b4b2abef0f94d0afaff08`) | `fe983087ec99d0cf78829d2a538df53612abd4fc094281dfc46a237faad0e390` | `fe983087ec99d0cf78829d2a538df53612abd4fc094281dfc46a237faad0e390` | Unchanged |
| Observatory Orbit (`generation_2701108ee2f34004be88fe6fbf18f6e9`) | `2e955386a7e27c7121634bc36c92fe5a7b95f7be686aa9d3e91defffad9af43b` | `2e955386a7e27c7121634bc36c92fe5a7b95f7be686aa9d3e91defffad9af43b` | Unchanged |

GPU coordination used `/gpu` tickets `5ba13e8e-48dc-46e5-a4da-18eb82d04990` (Fixtures A & B), `b008403f-33dc-41d5-9213-c2b7fed04f98` (Fixture C), and `ef8c0154-a58f-42f4-bdd1-7ad4e4c0f89b` (Fixture D). After each stage, isolated `8189` was stopped (`0` listeners on `8189`, `0` remaining owned Python processes), VRAM returned to desktop baseline (`1,014–1,367 MiB / 24,463 MiB`), and shared `8188` remained alive and idle.

> **Contention note (Fixture A latency):** During `A3_photo_fg55` and `A4_best_tna06 seg 2`, a concurrent workload on `8188` shared VRAM, triggering ComfyUI async CPU offloading (`237–318s/clip` vs `134–197s/clip` uncontended). Async offloading is numerically deterministic (identical FP/BF16 outputs), so those clips remain valid for visual/color/texture metrics while latency overhead is measured strictly on uncontended runs (`A1` vs `A2`, Fixture C, and all 22 clips of Fixture D).

---

## 2. Fixture A — Stellar Jett 5-Clip Veda Chain (`b001`–`b005`)

**Stack:** `minimax_h3_ref2va_pruned_int8_convrot.safetensors` + `minimax_h3_ref2v_turbo_fusion_8step_v1.0_pruned_comfyui.safetensors` (1.0) + `VedaSparseAttention` (`minimax_h3_r2va_veda_preview_fp8.safetensors`, sparsity `32`/`32`) + `MiniMaxH3SigmaShift(12.0, 3.0)` + `euler` / `BetaSamplingScheduler(8, 0.5, 0.7)` + `minimax_h3_mt_video_vae_int8_convrot.safetensors`, `1152×640`, `context_frames=39`.  
**Anchor (`b001`):** `L*=35.80, a*=+0.32, b*=+1.37, sat=0.190, crush16=10.5%, crk=5.05×10⁻³, flow=0.79`.

### 2.1 Arm Summary (`b002`–`b005`; `b002`–`b004` continuations, `b005` `ctx=0` `cut_memory`)

| Arm | Settings (`strength=0.70`) | `dE76` (`b2 / b3 / b4 / b5`) | Mean `dE76` | `crk×10³` (`b2 / b3 / b4 / b5`) | `b004 tex_ratio` (`2–8 / 8–32 / 32–128px`) | `flow` (`b2 / b3 / b4 / b5`) | `bMAE` (`b2 / b3 / b4`) | `carryErr` (`b2..b4`) |
|---|---|---|---:|---|---|---|---:|---:|
| DP5 published (`full`, v1) | `full, fg=0, tna=0` (pre-LP2) | `1.09 / 0.98 / 0.28 / 1.47` | `0.96` | — | `— / 1.15x / —` | `0.80 / 0.61 / 0.55 / 3.50` | — | `0.0e+00` |
| **`A0_full_fg0`** (`LP2` baseline) | `full, fg=0.0, tna=0.0` | `0.38 / 0.27 / 0.46 / 0.69` | `0.45` | `4.10 / 3.72 / 3.84 / 3.94` | `0.853 / 1.164 / 0.950` | `0.87 / 0.62 / 0.59 / 0.68` | `5.97 / 2.29 / 2.68` | `0.0e+00` |
| **`A1_full_fg55`** (`+LP1`) | `full, fg=0.55, tna=0.0` | **`0.38 / 0.25 / 0.48 / 0.60`** | **`0.43`** | **`4.02 / 3.65 / 3.72 / 3.80`** | **`0.807 / 1.088 / 0.880`** | `0.85 / 0.61 / 0.61 / 0.81` | `5.88 / 2.42 / 2.62` | `0.0e+00` |
| **`A2_photo_fg0`** (`LP3`) | `photometric, fg=0.0, tna=0.0` | `3.20 / 3.36 / 1.46 / 3.66` | `2.92` | `3.29 / 2.57 / 3.19 / 4.48` | `0.789 / 1.032 / 0.984` | `0.77 / 0.40 / 1.14 / 1.21` | `5.89 / 1.50 / 1.48` | `0.0e+00` |
| **`A3_photo_fg55`** (`LP1 + LP3`) | `photometric, fg=0.55, tna=0.0` | `3.19 / 3.53 / 1.39 / 4.70` | `3.20` | `3.24 / 2.50 / 2.97 / 4.20` | `0.638 / 0.883 / 0.833` | `0.78 / 0.39 / 0.78 / 0.82` | `5.83 / 1.47 / 1.46` | `0.0e+00` |
| **`A4_best_tna06`** (`A1 + LP4`) | `full, fg=0.55, tna=0.06` | `0.36 / 0.31 / 0.39 / 0.36` | `0.36` | `4.04 / 3.73 / 3.94 / 3.97` | `1.083 / 1.202 / 1.048` | **`0.89 / 0.82 / 1.32 / 0.89`** | `5.90 / 2.33 / 2.47` | `0.0e+00` |

### 2.2 Per-Clip Detail (`A0` vs `A1` vs `A4`)

| Arm / Box | `L*` | `a*` | `b*` | `dE76` | `sat` | `crush16` | `crk×10³` | `dM` | `sR_max` | `bLStep` | `pop` | `prot` (`ao`, `fg`, `tna`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `A0 b002` | `35.47` | `+0.46` | `+1.23` | `0.38` | `0.219` | `17.1%` | `4.10` | `0.071` | `1.28` | `+0.76` | `1.03` | `full, ao=25, fg=0.0, tna=0.0` |
| `A0 b003` | `35.78` | `+0.58` | `+1.41` | `0.27` | `0.264` | `16.1%` | `3.72` | `0.065` | `1.29` | `+0.07` | `0.62` | `full, ao=25, fg=0.0, tna=0.0` |
| `A0 b004` | `36.16` | `+0.50` | `+1.15` | `0.46` | `0.265` | `15.7%` | `3.84` | `0.062` | `1.28` | `+0.19` | `0.75` | `full, ao=25, fg=0.0, tna=0.0` |
| `A0 b005` | `35.16` | `+0.29` | `+1.64` | `0.69` | `0.199` | `10.3%` | `3.94` | `0.012` | `1.14` | `-1.84` | `2.89` | `cut_memory, ao=0, fg=0.0` |
| `A1 b002` | `35.47` | `+0.45` | `+1.23` | `0.38` | `0.222` | `17.1%` | `4.02` | `0.070` | `1.29` | `+0.81` | `1.01` | `full, ao=25, fg=0.55 (8 blks)` |
| `A1 b003` | `35.81` | `+0.57` | `+1.38` | `0.25` | `0.267` | `16.0%` | `3.65` | `0.064` | `1.28` | `+0.19` | `0.63` | `full, ao=25, fg=0.55 (8 blks)` |
| `A1 b004` | `36.18` | `+0.51` | `+1.14` | `0.48` | `0.272` | `15.6%` | `3.72` | `0.062` | `1.29` | `+0.11` | `0.53` | `full, ao=25, fg=0.55 (8 blks)` |
| `A1 b005` | `35.24` | `+0.24` | `+1.58` | `0.60` | `0.194` | `10.8%` | `3.80` | `0.014` | `1.12` | `-1.94` | `3.00` | `cut_memory, ao=0, fg=0.0` |
| `A4 b002` | `35.50` | `+0.45` | `+1.25` | `0.36` | `0.222` | `17.0%` | `4.04` | `0.070` | `1.29` | `+0.81` | `1.02` | `full, ao=25, fg=0.55, tna=0.06` |
| `A4 b003` | `35.91` | `+0.61` | `+1.40` | `0.31` | `0.265` | `15.4%` | `3.73` | `0.064` | `1.29` | `+0.03` | `0.52` | `full, ao=25, fg=0.55, tna=0.06` |
| `A4 b004` | `35.88` | `+0.44` | `+1.01` | `0.39` | `0.235` | `13.2%` | `3.94` | `0.062` | `1.26` | `+0.07` | `0.54` | `full, ao=25, fg=0.55, tna=0.06` |
| `A4 b005` | `35.48` | `+0.29` | `+1.54` | `0.36` | `0.198` | `10.1%` | `3.97` | `0.012` | `1.14` | `-0.08` | `5.50` | `cut_memory, ao=0, fg=0.0, tna=0.0` |

**Visual inspection (`contact_fixture_A.png`):**
- `A0_full_fg0` and `A1_full_fg55` maintain tight exposure, skin-tone, wall, and yellow-notice match to `b001` across all 5 clips with crisp door/cabinet edges in 100% crops and no edge halos. `A1_full_fg55` produces visibly cleaner flat wall/door surfaces on `b004` (`crk 3.72` vs `3.84`, `8–32px` overshoot cut nearly in half from `1.164x -> 1.088x`) while preserving sharp locs, eyes, and skin pores.
- `A2_photo_fg0` and `A3_photo_fg55` show visible midtone dimming and warm shift (`L* = 31.3–34.5`, `dE76 = 1.39–4.70`) because 3D RGB `p95`/`y_p15` anchoring intentionally leaves midtone luminance/tint free when highlights stay anchored — though they reduced `b003`/`b004` seam `bMAE` (`1.46–1.50` vs `2.29–2.68`).
- `A4_best_tna06` notably increased motion vitality (`b002–b004` mean `flow 1.01` vs `0.69`), while nudging `b004` texture ratio slightly upward (`1.202x` vs `1.088x`) and crackle (`3.94` vs `3.72`).

---

## 3. Fixture B — `b011` (`ctx=0` Cut) & `b009` (Fresh Flashback Pass-Through + Cache)

| Arm / Box | `L*` | `a*` | `b*` | `dE76` vs `b001` | `sat` | `crush16` | `crk×10³` | `tex_ratio` (`2–8 / 8–32 / 32–128px`) | `flow` | `sR_max` | `prot` |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---|
| `B_b11_full` | `34.94` | `+0.24` | `+1.50` | **`0.88`** | `0.178` | `9.4%` | `3.91` | `0.915 / 1.072 / 0.899` | `0.88` | `1.06` | `cut_memory, full, fg=0.0` |
| `B_b11_photo` | `36.39` | `+0.62` | `+1.30` | **`0.66`** | `0.183` | `10.5%` | `4.02` | `1.012 / 1.195 / 0.985` | **`1.53`** | `1.17` | `cut_memory, photometric, fg=0.0` |
| `B_b09_pass` (run 1) | `20.97` | `+1.93` | `-3.76` | — (new scene) | `0.369` | `42.0%` | `2.60` | — | `0.52` | — | `None` (`prot=no`) |

- **Pass-through disk-cache verification (`B_b09_pass`):** Run 1 (`mode='full', fg=0.0, tna=0.0`) completed in **`115.45s`** with `prot=None`. Deleting `seg_0009` and re-running `b009` under the same sequence with changed `mode='photometric', fg=0.55, tna=0.06` hit `H3C_DiskCache` in **`7.47s`** (`prot=None`, byte-identical `first.png` SHA-256 and matching `636,731`-byte / `663,079`-byte keyframe PNGs), proving `LP4`'s `disk_cache.py` pass-through exclusion live on GPU.
- **Visual inspection (`contact_fixture_B.png`):** Both `B_b11_full` and `B_b11_photo` clear the `ΔE76 <= 1.5` gate cleanly (`0.88` and `0.66`), with clean skin/hoodie edges against the white fridge/cabinets and zero edge halos; `b009` renders the dark hospital flashback untouched with zero kitchen bleed.

---

## 4. Fixture C — Observatory Clip 2 (`orbit_01 -> orbit_02`, Native Dense Singularity V3)

**Stack (user-directed replacement for `10Eros`):** `Minimax-h3_Singularity_ref2va_v3_pruned_int8.safetensors` + `minimax_h3_ref2v_turbo_fusion_8step_v1.0_pruned_comfyui.safetensors` (1.0) + `MiniMaxH3SigmaShift(12.0, 3.0)` + `euler` / `BetaSamplingScheduler(8, 0.5, 0.7)` (native dense attention, `minimax_h3_sol_vae_int8_convrot.safetensors`).  
**Wall registration:** Exact DP2 SIFT homography from `orbit_01` frame 48 quad `(190,40)–(370,140)` (reference wall luma `78.0`) across **31 common valid frames** present in all 4 arms.

| Arm | Settings (`strength=0.70`) | Common `wall_luma` | Common `wall_dE` | Whole-clip `L*` / `dE76` | `crk×10³` | `crush16` | `flow` | `bMAE` / `bLStep` / `pop` | `carryErr` | `exec_sec` |
|---|---|---:|---:|---|---:|---:|---:|---|---:|---:|
| **`C_full`** | `full, fg=0.0` | **`70.22`** | `4.90` | `42.09 / 5.58` | `3.50` | `4.02%` | **`1.31`** | `6.35 / +2.83 / 1.19` | `0.0e+00` | `217.3s` |
| **`C_photo`** | `photometric, fg=0.0` | `65.15` | `6.99` | `39.53 / 3.15` | `3.19` | `5.10%` | `1.19` | `5.24 / +0.21 / 1.05` | `0.0e+00` | `210.0s` |
| **`C_photo_fg55`** | `photometric, fg=0.55` | `64.78` | `6.94` | `39.60 / 3.28` | **`3.15`** | `4.85%` | `1.19` | **`5.23 / +0.24 / 1.05`** | `0.0e+00` | **`197.5s`** |
| **`C_contrast`** | `contrast_only, fg=0.0` | **`70.22`** | **`4.11`** | `41.90 / 6.06` | `3.26` | `4.17%` | `1.25` | `5.33 / +0.65 / 1.07` | `0.0e+00` | `198.9s` |

**Visual inspection (`contact_fixture_C.png`) & analysis:**
- `C_full` (with `LP2`'s exit-tail anchor `ao=15` and `flat_mask` soft-knee HF) matched `C_contrast`'s bright tracked plaster wall (`70.22`), while `C_contrast` achieved the closest wall color (`wall_dE = 4.11`).
- `C_photo` darkened the plaster wall (`65.15`, `wall_dE = 6.99`) because panning closer to the bright arched window raised `curr_p95` above `root_p95`, causing `p95` highlight anchoring to pull the frame down — though it achieved the lowest seam brightness step (`+0.21` vs `+2.83`) and lowest `bMAE` (`5.24` vs `6.35`).
- Single-variable `C_photo_fg55` vs `C_photo` on native dense Singularity V3 again lowered crackle (`3.19 -> 3.15`), lowered shadow crush (`5.10% -> 4.85%`), preserved motion (`1.19` vs `1.19`), preserved `carryErr = 0.0`, and added zero latency penalty (`197.5s` vs `210.0s`).

---

## 5. Fixture D — 12-Clip Continuous `same_shot=True` Veda Stress Chain (`orbit_01`–`orbit_12`)

**Stack:** Fixture A's production Veda stack (`Ref2VA INT8 + 8-step Turbo Fusion + VedaSparseAttention 32/32 + Sol VAE`), `1152×640`, `context_frames=39`, `memory='scene'`, 11 sequential 39-frame carry hops starting from copied `orbit_01` (`L*=36.90, sat=0.551, crush16=13.28%, crk=3.56×10⁻³, flow=0.73`). Both arms ran 100% uncontended (`8188` idle).

### 5.1 Chain-Wide Drift Slopes & Late-Chain Summary (`orbit_09`–`orbit_12`)

| Metric | `D0_full_fg0` (`full, fg=0.0`) | **`D1_full_fg55` (`full, fg=0.55`)** | Delta (`D1` vs `D0`) |
|---|---:|---:|---|
| **`L*` slope (per clip, clips 1–12)** | `-0.562` | **`-0.018`** | **31× flatter (near-zero drift)** |
| **`dE76` slope (per clip, clips 1–12)** | `+0.113` | **`+0.003`** | **34× flatter** |
| **`sat` slope (per clip, clips 1–12)** | `+0.0040` | **`+0.0002`** | **20× flatter** |
| **Late clips 9–12 mean `dE76`** | `4.00` | **`3.64`** | `-9.0%` |
| **Clip 12 (`orbit_12`) `L*` / `dE76`** | `31.41 / 5.85` | **`38.85 / 2.29`** | **`-60.9% dE76`, no late darkening** |
| **Late clips 9–12 mean `crush16`** | `12.89%` | **`6.53%`** | **-49.3% (cut in half)** |
| **Late clips 9–12 mean `crk×10³`** | `3.82` | **`3.76`** | **Lower on 11 / 11 hops** |
| **Clip 12 `tex_ratio` (`2–8 / 8–32 / 32–128px`)** | `1.060 / 1.115 / 1.149` | **`0.898 / 0.964 / 1.018`** | **Zero HF/mid-band burn** |
| **Mean `flow` (clips 2–12 / clips 9–12)** | `0.642 / 0.405` | **`0.695 / 0.392`** | Preserved (`+8.3%` overall, `0.39` vs `0.36` on Clip 12) |
| **Max `carryErr` across all 11 hops** | `0.0e+00` | **`0.0e+00`** | Exact carry preservation |
| **Mean `exec_sec` (clips 3–12, uncontended)** | `137.06s` | **`135.12s`** | **`-1.4%` (`< 2%` latency gate passed)** |

### 5.2 Per-Clip Trajectory (`orbit_01`–`orbit_12`)

| Clip | `D0 L*` | `D1 L*` | `D0 dE76` | `D1 dE76` | `D0 crk×10³` | `D1 crk×10³` | `D0 cr16` | `D1 cr16` | `D0 tex_mid` | `D1 tex_mid` | `D0 ao` | `D1 ao` | `D0 sec` | `D1 sec` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbit_01` | `36.90` | `36.90` | `0.00` | `0.00` | `3.56` | `3.56` | `13.3%` | `13.3%` | `1.000` | `1.000` | — | — | — | — |
| `orbit_02` | `42.28` | `42.32` | `5.86` | `5.90` | `3.39` | `3.38` | `4.2%` | `4.2%` | `0.938` | `0.898` | `15` | `15` | `155.2s` | `138.7s` |
| `orbit_03` | `41.88` | `41.84` | `5.38` | `5.37` | `3.42` | `3.38` | `4.2%` | `4.1%` | `0.986` | `0.931` | `15` | `15` | `147.8s` | `140.8s` |
| `orbit_04` | `41.50` | `41.38` | `5.18` | `5.16` | `3.86` | `3.72` | `1.7%` | `0.8%` | `0.971` | `0.901` | `15` | `15` | `137.5s` | `138.5s` |
| `orbit_05` | `36.50` | `37.03` | `0.96` | `1.17` | `3.86` | `3.58` | `6.5%` | `6.4%` | `1.012` | `1.051` | `0` | `0` | `143.5s` | `144.3s` |
| `orbit_06` | `38.16` | `38.47` | `1.71` | `1.99` | `3.84` | `3.32` | `5.8%` | `5.2%` | `1.062` | `1.018` | `15` | `15` | `130.6s` | `132.4s` |
| `orbit_07` | `40.68` | `40.94` | `4.25` | `4.51` | `3.53` | `3.38` | `4.1%` | `3.7%` | `1.021` | `0.955` | `15` | `15` | `133.0s` | `132.6s` |
| `orbit_08` | `41.70` | `41.91` | `5.31` | `5.45` | `3.53` | `3.49` | `3.8%` | `3.8%` | `1.018` | `1.002` | `15` | `15` | `133.1s` | `132.4s` |
| `orbit_09` | `41.65` | `42.05` | `5.34` | `5.67` | `3.91` | `3.87` | `3.6%` | `4.2%` | `1.069` | `1.025` | `15` | `15` | `135.3s` | `133.5s` |
| `orbit_10` | `36.76` | `41.91` | `0.68` | `5.50` | `3.75` | `3.72` | `15.3%` | `4.6%` | `1.038` | `0.952` | `0` | `15` | `133.3s` | `132.3s` |
| `orbit_11` | `33.01` | `37.02` | `4.14` | `1.11` | `3.66` | `3.63` | `21.3%` | `11.2%` | `1.049` | `0.927` | `0` | `0` | `134.2s` | `132.0s` |
| `orbit_12` | `31.41` | `38.85` | `5.85` | `2.29` | `3.96` | `3.80` | `11.3%` | `6.1%` | `1.115` | `0.964` | `0` | `15` | `142.3s` | `132.4s` |

**Visual inspection (`contact_fixture_D.png`):**
- Both arms hold crisp props (brass telescope, star atlas, blue cup, red planet) and smooth joins (`seam_flash=False`, `seam_freeze=False`, `carryErr=0.0`) across all 11 hops, and the `LP2` `8×8` RGB framing matcher dynamically tracks the camera orbit between `ao=15` (bright window framing) and `ao=0` (opening wall framing).
- By `orbit_10`–`orbit_12`, `D0_full_fg0` accumulates darkening (`L* = 31.41`, `crush16` up to `21.3%`) and warm wall heaviness, whereas **`D1_full_fg55` keeps the observatory luminous and clean through Clip 12 (`L* = 38.85, dE76 = 2.29, crush16 = 6.1%, tex_ratio = 0.898/0.964/1.018`)** with sharp window mullions, warm sunlit plaster, and zero visible burn.

---

## 6. Promotion & Pruning Verdicts for `LP6` (Spec §6.2 Rules)

| Mechanism | `LP6` Verdict | Evidence Basis |
|---|---|---|
| **`LP1` DiT Feature Guard (`feature_guard`)** | **PROMOTE default `0.0 -> 0.55`** | Strictly reduced crackle on **4/4** Fixture A clips, **11/11** Fixture D hops, and native-dense Singularity V3 Fixture C; flattened 12-clip `L*` drift **31×** (`-0.562 -> -0.018 L*/clip`); cut Clip 12 `dE76` (`5.85 -> 2.29`) and late shadow crush (`12.89% -> 6.53%`); eliminated Clip 12 texture burn (`1.115x -> 0.964x`); preserved/improved optical flow; `carryErr = 0.0`; **~0% latency overhead** (`135.12s` vs `137.06s`). |
| **`LP2` `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF + `8×8` RGB framing matcher** | **PROMOTED (automatic under `strength`)** | Improved Fixture A `dE76` vs DP5 (`0.38–0.69` vs `0.28–1.47`), matched Fixture C `contrast_only` wall luma (`70.22`), dynamically selected framing-matched anchor windows (`ao=15` vs `ao=0`) across the 12-clip orbit, `carryErr = 0.0`. |
| **`LP3` 3D RGB Photometric Subspace (`mode='photometric'`)** | **KEEP SELECTABLE; KEEP `mode='full'` DEFAULT** | `mode='full'` beat `'photometric'` on Fixture A (`dE 0.43` vs `2.92`) and Fixture C (`wall_luma 70.22 / dE 4.90` vs `65.15 / 6.99`); `'photometric'` excelled on `b011` cut (`dE 0.66, flow 1.53`) and gave the smoothest seam step (`bMAE 1.48/5.24`, `bLStep +0.21`), making it a strong opt-in mode. |
| **`LP4` Tapered Flow-Matching `tail_noise_aug`** | **KEEP OPT-IN (`DEFAULT_TAIL_NOISE_AUG = 0.0`)** | Boosted Fixture A continuation motion (`flow 0.69 -> 1.01`, `carryErr = 0.0`), but nudged `b004` texture ratio (`1.088x -> 1.202x`) and crackle (`3.72 -> 3.94`) slightly higher; remains opt-in (`0.04–0.10`) for long chains where motion stalls. |

**Bundled workflow action for `LP6`:** Because `DEFAULT_FEATURE_GUARD` promotes from `0.0 -> 0.55`, update all 5 bundled workflows in `examples/` (preserving indices `0..4`, appending `[0.55, 0.0]` at indices `5–6` and updating `widgets_values_named`) and extend `BundledWorkflowProtectionTest` to enforce defaults parity.
