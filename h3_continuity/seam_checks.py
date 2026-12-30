"""Read-only CPU measurements; none is a perceptual quality verdict."""

import numpy as np
import torch

STALE_OVERLAP_MAD = 0.05
POST_GUIDE_RESET_RATIO = 3.5
POST_GUIDE_RESET_MIN_MAE = 12.0
LOCALIZED_POP_GRID = (16, 9)
LOCALIZED_POP_RATIO = 4.5
LOCALIZED_POP_MIN_MAE = 10.0
LOCALIZED_POP_EPS = 1.5
LOCALIZED_POP_MAX_MEDIAN = 22.0
AUDIO_RMS_STEP_DB = 6.0
AUDIO_SAMPLE_JUMP = 0.25
AUDIO_OVERLAP_LAG_MS = 12.0
_BT709 = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def _frame_luma_2d(frame):
    arr = np.asarray(frame, dtype=np.float32)
    rgb = arr[..., :3]
    if rgb.shape[-1] == 1:
        return rgb[..., 0]
    return rgb @ _BT709


def _frame_block_luma(frame):
    """~240 px wide block-averaged grayscale frame in float32, suppressing pixel-level codec shimmer."""
    luma = _frame_luma_2d(frame)
    h, w = luma.shape[0], luma.shape[1]
    k = max(1, w // 240)
    bh, bw = max(1, h // k) * k, max(1, w // k) * k
    if bh > h or bw > w:
        return luma
    return luma[:bh, :bw].reshape(bh // k, k, bw // k, k).mean(axis=(1, 3))


def _frame_vignette_drop(frame):
    """4-corner darkening relative to adjacent mid-edges for a single frame (positive = darker corners)."""
    luma = _frame_luma_2d(frame)
    h, w = luma.shape[0], luma.shape[1]
    ph, pw = max(1, h // 8), max(1, w // 8)
    corners = (
        float(luma[:ph, :pw].mean(dtype=np.float64))
        + float(luma[:ph, w - pw:].mean(dtype=np.float64))
        + float(luma[h - ph:, :pw].mean(dtype=np.float64))
        + float(luma[h - ph:, w - pw:].mean(dtype=np.float64))
    ) * 0.25
    if h >= 4 and w >= 4 and h > 2 * ph and w > 2 * pw:
        top_bot = (float(luma[:ph, pw:w - pw].sum(dtype=np.float64))
                   + float(luma[h - ph:, pw:w - pw].sum(dtype=np.float64)))
        left_right = (float(luma[ph:h - ph, :pw].sum(dtype=np.float64))
                      + float(luma[ph:h - ph, w - pw:].sum(dtype=np.float64)))
        edge_pixels = 2 * ph * (w - 2 * pw) + 2 * (h - 2 * ph) * pw
        edges = (top_bot + left_right) / edge_pixels
    else:
        edges = float(luma.mean(dtype=np.float64))
    return float(edges - corners)


def _vignette_drop(frames):
    """Mean 4-corner darkening relative to adjacent mid-edges (positive = darker corners)."""
    return float(np.mean([_frame_vignette_drop(frame) for frame in frames]))


def _pair_mae(a, b):
    """Exact 1:1 mean absolute pixel difference between two frames without allocating full-clip float64 stacks."""
    arr_a, arr_b = np.asarray(a), np.asarray(b)
    if arr_a.dtype == np.uint8 and arr_b.dtype == np.uint8:
        return float(np.abs(arr_b.astype(np.int16) - arr_a.astype(np.int16)).mean(dtype=np.float64))
    return float(np.abs(arr_b.astype(np.float32) - arr_a.astype(np.float32)).mean(dtype=np.float64))


def _downsample_pop_frame(frame, max_h=72, max_w=128):
    """Fast working RGB(1) float32 plane `(gh, gw, C)` (`<= ~72x128`) for <5 ms CPU spatial cell pop checks."""
    arr = np.asarray(frame)
    if arr.ndim == 2:
        arr = arr[..., None]
    else:
        arr = arr[..., :3]
    h, w = arr.shape[0], arr.shape[1]
    ky = max(1, h // max_h)
    kx = max(1, w // max_w)
    if ky == 1 and kx == 1:
        return np.asarray(arr, dtype=np.float32)
    gh, gw = h // ky, w // kx
    if gh < 9 or gw < 16:
        return np.asarray(arr, dtype=np.float32)
    bh, bw = gh * ky, gw * kx
    hy, hx = ky // 2, kx // 2
    if hy > 0 and hx > 0 and arr.dtype == np.uint8:
        acc = (
            arr[0:bh:ky, 0:bw:kx].astype(np.uint16)
            + arr[hy:bh:ky, hx:bw:kx]
            + arr[0:bh:ky, hx:bw:kx]
            + arr[hy:bh:ky, 0:bw:kx]
        )
        return acc.astype(np.float32) * np.float32(0.25)
    if hy > 0 and hx > 0:
        return (
            arr[0:bh:ky, 0:bw:kx].astype(np.float32)
            + arr[hy:bh:ky, hx:bw:kx].astype(np.float32)
            + arr[0:bh:ky, hx:bw:kx].astype(np.float32)
            + arr[hy:bh:ky, 0:bw:kx].astype(np.float32)
        ) * np.float32(0.25)
    c = arr.shape[2]
    return arr[:bh, :bw].reshape(gh, ky, gw, kx, c).mean(axis=(1, 3), dtype=np.float32)


def _plane_luma(plane):
    if plane.shape[2] == 1:
        return plane[..., 0]
    return plane[..., :3] @ _BT709


def _fast_1d_median(arr_1d: np.ndarray) -> float:
    n = arr_1d.size
    mid = n >> 1
    if n & 1:
        return float(np.partition(arr_1d, mid)[mid])
    part = np.partition(arr_1d, (mid - 1, mid))
    return 0.5 * (float(part[mid - 1]) + float(part[mid]))


def _cell_residuals_for_shift(plane_before, plane_after, dx, dy, row_edges, col_edges, cell_areas, cs_buf=None):
    """Compute motion-compensated `(rows, cols)` mean L1 residuals and valid (>=50% un-occluded) mask
    under global translation `(dx, dy)` (`after[y, x] ~ before[y - dy, x - dx]`) via 2D prefix sums."""
    gh, gw, channels = plane_after.shape
    rows = len(row_edges) - 1
    cols = len(col_edges) - 1
    idx = int(dx)
    idy = int(dy)
    x_lo = idx if idx > 0 else 0
    x_hi = gw + idx if idx < 0 else gw
    y_lo = idy if idy > 0 else 0
    y_hi = gh + idy if idy < 0 else gh
    if x_hi <= x_lo or y_hi <= y_lo:
        return np.zeros((rows, cols), dtype=np.float64), np.zeros((rows, cols), dtype=bool)

    bx_lo, bx_hi = x_lo - idx, x_hi - idx
    by_lo, by_hi = y_lo - idy, y_hi - idy
    diff_sub = np.abs(plane_after[y_lo:y_hi, x_lo:x_hi] - plane_before[by_lo:by_hi, bx_lo:bx_hi]).sum(axis=2)
    inv_ch = 1.0 / float(channels)

    oh, ow = y_hi - y_lo, x_hi - x_lo
    if cs_buf is not None and cs_buf.shape[0] >= oh + 1 and cs_buf.shape[1] >= ow + 1:
        cs = cs_buf[: oh + 1, : ow + 1]
        cs[0, :] = 0.0
        cs[1:, 0] = 0.0
    else:
        cs = np.zeros((oh + 1, ow + 1), dtype=np.float64)
    np.cumsum(diff_sub, axis=0, dtype=np.float64, out=cs[1:, 1:])
    np.cumsum(cs[1:, 1:], axis=1, dtype=np.float64, out=cs[1:, 1:])
    ry0 = np.clip(row_edges[:-1] - y_lo, 0, oh)
    ry1 = np.clip(row_edges[1:] - y_lo, 0, oh)
    cx0 = np.clip(col_edges[:-1] - x_lo, 0, ow)
    cx1 = np.clip(col_edges[1:] - x_lo, 0, ow)

    sums = (
        cs[ry1[:, None], cx1[None, :]]
        - cs[ry0[:, None], cx1[None, :]]
        - cs[ry1[:, None], cx0[None, :]]
        + cs[ry0[:, None], cx0[None, :]]
    ) * inv_ch
    ov_areas = np.maximum(0, ry1 - ry0)[:, None] * np.maximum(0, cx1 - cx0)[None, :]
    valid = ov_areas >= np.maximum(1.0, 0.5 * cell_areas)
    residuals = np.zeros((rows, cols), dtype=np.float64)
    np.divide(sums, ov_areas, out=residuals, where=ov_areas > 0)
    return residuals, valid


def _candidates_from_peak(ry: int, rx: int, flat_pair: bool, fh: int, fw: int, max_dx: int, max_dy: int):
    if flat_pair:
        return [(0, 0)]
    dy = ry - fh if ry > fh // 2 else ry
    dx = rx - fw if rx > fw // 2 else rx
    candidates = [(0, 0)]
    if abs(dx) <= max_dx and abs(dy) <= max_dy:
        for ox, oy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
            cdx = max(-max_dx, min(max_dx, dx + ox))
            cdy = max(-max_dy, min(max_dy, dy + oy))
            candidates.append((cdx, cdy))
    return list(dict.fromkeys(candidates))


def _fft_shift_candidates_from_spectra(fa, fb, flat_a, flat_b, fh, fw, max_dx, max_dy):
    """Return compact 5-point cross candidate `(dx, dy)` shifts around the top radix-2 2D FFT phase-correlation peak."""
    if flat_a or flat_b:
        return [(0, 0)]
    cross = fb * np.conj(fa)
    cps = cross / (np.abs(cross) + 1e-6)
    corr = np.fft.irfft2(cps, s=(fh, fw))
    best_idx = int(np.argmax(corr))
    ry, rx = divmod(best_idx, fw)
    return _candidates_from_peak(ry, rx, False, fh, fw, max_dx, max_dy)


def _max_pool_3x3(grid_2d):
    padded = np.pad(grid_2d, ((1, 1), (1, 1)), mode="edge")
    return np.maximum.reduce([
        padded[dy : dy + grid_2d.shape[0], dx : dx + grid_2d.shape[1]]
        for dy in range(3)
        for dx in range(3)
    ])


def detect_localized_pop(
    before_frames,
    after_frames,
    *,
    unit=1.0,
    grid=LOCALIZED_POP_GRID,
    ratio_threshold=LOCALIZED_POP_RATIO,
    min_cell_mae=LOCALIZED_POP_MIN_MAE,
    eps=LOCALIZED_POP_EPS,
):
    """Estimate global translation `(dx, dy)` between `before[-4:]` and `after[:4]` and flag localized
    subject/object pop-ins on a `16 x 9` spatial cell grid (`< 10 ms` CPU)."""
    empty = {
        "localized_pop": False,
        "localized_pop_ratio": None,
        "pop_cell": None,
        "pop_cell_mae": None,
        "pop_frame": None,
        "global_translation": (0, 0),
    }
    cols, rows = int(grid[0]), int(grid[1])
    b_tail = [_downsample_pop_frame(f) for f in before_frames[-3:]]
    a_head = [_downsample_pop_frame(f) for f in after_frames[:4]]
    if not b_tail or not a_head:
        return empty
    gh, gw = b_tail[0].shape[0], b_tail[0].shape[1]
    if gh < rows or gw < cols:
        return empty

    orig_h, orig_w = np.asarray(before_frames[-1]).shape[:2]
    sx = orig_w / float(gw)
    sy = orig_h / float(gh)
    max_dx = max(1, gw // 3)
    max_dy = max(1, gh // 3)

    row_edges = np.linspace(0, gh, rows + 1, dtype=int)
    col_edges = np.linspace(0, gw, cols + 1, dtype=int)
    cell_areas = np.maximum(1, (row_edges[1:] - row_edges[:-1])[:, None] * (col_edges[1:] - col_edges[:-1])[None, :])

    all_planes = [*b_tail, *a_head]
    planes_stack = np.stack(all_planes, axis=0)
    luma_stack = planes_stack[..., 0] if planes_stack.shape[3] == 1 else (planes_stack[..., :3] @ _BT709)
    centered = luma_stack - luma_stack.mean(axis=(1, 2), keepdims=True)
    is_flat = (np.abs(centered).max(axis=(1, 2)) < 1e-5).tolist()
    win = (np.hanning(gh)[:, None] * np.hanning(gw)[None, :]).astype(np.float32)
    fh = 1 << max(4, (gh - 1).bit_length())
    fw = 1 << max(4, (gw - 1).bit_length())
    spectra = np.fft.rfft2(centered * win[None, :, :], s=(fh, fw))
    nb = len(b_tail)

    # Batch all adjacent pair phase-correlation inverse FFTs in a single vectorized call
    cross_batch = spectra[1:] * np.conj(spectra[:-1])
    cps_batch = cross_batch / (np.abs(cross_batch) + np.float32(1e-6))
    corr_batch = np.fft.irfft2(cps_batch, s=(fh, fw))
    peak_flat = corr_batch.reshape(corr_batch.shape[0], -1).argmax(axis=1).tolist()
    pair_candidates = [
        _candidates_from_peak(
            p_idx // fw,
            p_idx % fw,
            bool(is_flat[i] or is_flat[i + 1]),
            fh,
            fw,
            max_dx,
            max_dy,
        )
        for i, p_idx in enumerate(peak_flat)
    ]
    cs_buf = np.zeros((gh + 1, gw + 1), dtype=np.float32)
    inv_ch = np.float32(1.0 / float(planes_stack.shape[3]))
    min_valid_area = np.maximum(1.0, 0.5 * cell_areas)
    shift_geom_cache: dict[tuple[int, int], tuple | None] = {}

    def _eval_shift_cached(p0, p1, cdx: int, cdy: int):
        key = (int(cdx), int(cdy))
        geom = shift_geom_cache.get(key, False)
        if geom is False:
            idx, idy = key
            x_lo = idx if idx > 0 else 0
            x_hi = gw + idx if idx < 0 else gw
            y_lo = idy if idy > 0 else 0
            y_hi = gh + idy if idy < 0 else gh
            if x_hi <= x_lo or y_hi <= y_lo:
                geom = None
            else:
                oh, ow = y_hi - y_lo, x_hi - x_lo
                ry0 = np.clip(row_edges[:-1] - y_lo, 0, oh)
                ry1 = np.clip(row_edges[1:] - y_lo, 0, oh)
                cx0 = np.clip(col_edges[:-1] - x_lo, 0, ow)
                cx1 = np.clip(col_edges[1:] - x_lo, 0, ow)
                ov_areas = np.maximum(0, ry1 - ry0)[:, None] * np.maximum(0, cx1 - cx0)[None, :]
                valid = ov_areas >= min_valid_area
                if not valid.any():
                    geom = None
                else:
                    inv_ov = np.where(ov_areas > 0, (1.0 / float(planes_stack.shape[3])) / np.maximum(1, ov_areas), 0.0)
                    geom = (
                        x_lo,
                        x_hi,
                        y_lo,
                        y_hi,
                        x_lo - idx,
                        x_hi - idx,
                        y_lo - idy,
                        y_hi - idy,
                        oh,
                        ow,
                        ry0[:, None],
                        ry1[:, None],
                        cx0[None, :],
                        cx1[None, :],
                        inv_ov,
                        valid,
                    )
            shift_geom_cache[key] = geom
        if geom is None:
            return None, None
        x_lo, x_hi, y_lo, y_hi, bx_lo, bx_hi, by_lo, by_hi, oh, ow, ry0_c, ry1_c, cx0_r, cx1_r, inv_ov, valid = geom
        diff_sub = np.abs(p1[y_lo:y_hi, x_lo:x_hi] - p0[by_lo:by_hi, bx_lo:bx_hi]).sum(axis=2)
        cs = cs_buf[: oh + 1, : ow + 1]
        cs[0, :] = 0.0
        cs[1:, 0] = 0.0
        np.cumsum(diff_sub, axis=0, dtype=np.float32, out=cs[1:, 1:])
        np.cumsum(cs[1:, 1:], axis=1, dtype=np.float32, out=cs[1:, 1:])
        sums = (
            cs[ry1_c, cx1_r].astype(np.float64)
            - cs[ry0_c, cx1_r].astype(np.float64)
            - cs[ry1_c, cx0_r].astype(np.float64)
            + cs[ry0_c, cx0_r].astype(np.float64)
        )
        return sums * inv_ov, valid

    def best_aligned(idx0, idx1, extra_shifts=()):
        base_cands = (
            pair_candidates[idx0]
            if idx1 == idx0 + 1
            else _fft_shift_candidates_from_spectra(
                spectra[idx0], spectra[idx1], is_flat[idx0], is_flat[idx1], fh, fw, max_dx, max_dy
            )
        )
        cands = list(dict.fromkeys([*base_cands, *extra_shifts])) if extra_shifts else base_cands
        p0, p1 = all_planes[idx0], all_planes[idx1]
        best_med = float("inf")
        best_res = None
        best_val = None
        best_shift = (0, 0)
        for cdx, cdy in cands:
            res, val = _eval_shift_cached(p0, p1, cdx, cdy)
            if res is None:
                continue
            med = _fast_1d_median(res[val])
            if med < best_med:
                best_med = med
                best_res = res
                best_val = val
                best_shift = (cdx, cdy)
        return best_res, best_val, best_shift

    # Measure pre-seam baseline cell motion across `before[-3:]` so an already-moving subject at `(cx, cy)`
    # is distinguished from a brand-new person/object popping into an empty background cell.
    pre_maps = []
    vel_hints = []
    for i in range(nb - 1):
        p_res, p_val, p_shift = best_aligned(i, i + 1)
        vel_hints.append(p_shift)
        if p_res is not None:
            pre_maps.append(np.where(p_val, p_res, 0.0))
    pre_nhood = _max_pool_3x3(np.mean(pre_maps, axis=0)) if pre_maps else np.zeros((rows, cols), dtype=np.float64)
    hint_shifts = [vel_hints[-1]] if vel_hints else []

    # Scan 1-step transitions across `[before[-1], after[0..3]]` so both immediate seam pop-ins (frame 0)
    # and post-guide frame 1..3 pop-ins are caught identically.
    eff_eps = float(eps) * float(unit)
    min_mae_scaled = float(min_cell_mae) * float(unit)
    max_med_scaled = float(LOCALIZED_POP_MAX_MEDIAN) * float(unit)

    best_ratio = None
    best_flagged = None
    best_unflagged_shift = (0, 0)

    for step_idx in range(len(a_head)):
        res, val, shift = best_aligned(
            (nb - 1) + step_idx,
            nb + step_idx,
            extra_shifts=hint_shifts,
        )
        if res is None or int(val.sum()) < 4:
            continue
        valid_vals = res[val]
        med_r = float(np.median(valid_vals))
        masked_res = np.where(val, res, -1.0)
        flat_idx = int(np.argmax(masked_res))
        cy, cx = divmod(flat_idx, cols)
        peak_r = float(res[cy, cx])
        ratio = float(peak_r / (med_r + eff_eps))

        if best_ratio is None or ratio > best_ratio:
            best_ratio = ratio
            best_unflagged_shift = shift

        novel = True if not pre_maps else (peak_r >= max(min_mae_scaled, 2.2 * float(pre_nhood[cy, cx])))
        is_pop = bool(
            ratio >= float(ratio_threshold)
            and peak_r >= min_mae_scaled
            and med_r <= max_med_scaled
            and novel
        )
        if is_pop and (best_flagged is None or ratio > best_flagged["localized_pop_ratio"]):
            best_flagged = {
                "localized_pop": True,
                "localized_pop_ratio": ratio,
                "pop_cell": (int(cx), int(cy)),
                "pop_cell_mae": peak_r,
                "pop_frame": int(step_idx),
                "global_translation": (int(round(shift[0] * sx)), int(round(shift[1] * sy))),
            }

    if best_flagged is not None:
        return best_flagged
    return {
        "localized_pop": False,
        "localized_pop_ratio": best_ratio,
        "pop_cell": None,
        "pop_cell_mae": None,
        "pop_frame": None,
        "global_translation": (int(round(best_unflagged_shift[0] * sx)), int(round(best_unflagged_shift[1] * sy))),
    }


def _unavailable_video(reason):
    return {"status": "unavailable", "reason": reason,
            "boundary_frame_mae": None, "nearby_frame_mae": [], "boundary_index": None,
            "boundary_luma_step": None, "ramp_luma_step": None, "ramp_luma_profile": [],
            "tail_step_mae": None, "duplicate_tail": False, "seam_freeze": False,
            "join_pop_ratio": None, "before_motion": None, "after_motion": None, "speed_ratio": None,
            "contrast_drop_ratio": None, "seam_flash": False,
            "before_vignette": None, "after_vignette": None, "vignette_delta": None,
            "post_guide_reset": False, "post_seam_jump_ratio": None, "post_reset_frame": None,
            "localized_pop": False, "localized_pop_ratio": None, "pop_cell": None}


def video_join(before, after, *, fps=24.0):
    fps_scale = max(1.0, float(fps or 24.0) / 24.0)
    ramp_window = max(4, round(4 * fps_scale))
    side_cap = max(12, ramp_window)
    before_seq = [np.asarray(frame) for frame in before[-side_cap:]]
    after_seq = [np.asarray(frame) for frame in after[:side_cap]]
    if not before_seq or not after_seq:
        return _unavailable_video("Both sides need a delivered frame.")
    shape = before_seq[0].shape
    if any(frame.shape != shape for frame in before_seq) or any(frame.shape != shape for frame in after_seq):
        return _unavailable_video("Delivered frame geometry differs across this cut.")
    all_seq = before_seq + after_seq
    for frame in all_seq:
        if np.issubdtype(frame.dtype, np.floating) and not np.isfinite(frame).all():
            return _unavailable_video("Video contains non-finite values.")

    # Compute pairwise MAEs one pair at a time to keep peak RAM small on 3K/4K clips.
    before_steps = np.array([_pair_mae(before_seq[i], before_seq[i + 1]) for i in range(len(before_seq) - 1)],
                            dtype=np.float64)
    after_steps = np.array([_pair_mae(after_seq[i], after_seq[i + 1]) for i in range(len(after_seq) - 1)],
                           dtype=np.float64)
    join_step = _pair_mae(before_seq[-1], after_seq[0])

    near_before = min(6, len(before_seq))
    near_after = min(6, len(after_seq))
    near_before_steps = before_steps[-(near_before - 1):].tolist() if near_before > 1 else []
    near_after_steps = after_steps[:near_after - 1].tolist() if near_after > 1 else []
    nearby_steps = near_before_steps + [join_step] + near_after_steps
    boundary = near_before - 1

    # Infer unit scale so thresholds work identically on uint8 [0..255] and float [0..1] inputs.
    is_float_unit = (all(np.issubdtype(frame.dtype, np.floating) for frame in all_seq)
                     and max(float(frame.max()) for frame in all_seq) <= 1.0 + 1e-6)
    unit = (1.0 / 255.0) if is_float_unit else 1.0

    # Block-averaged (~240 px) luma per frame: tiny footprint, used for luma steps and motion speed.
    before_blk = np.stack([_frame_block_luma(frame) for frame in before_seq], axis=0)
    after_blk = np.stack([_frame_block_luma(frame) for frame in after_seq], axis=0)
    before_luma_last = float(_frame_luma_2d(before_seq[-1]).mean(dtype=np.float64))
    ramp_count = min(ramp_window, len(after_seq))
    after_ramp_luma = np.array([float(_frame_luma_2d(frame).mean(dtype=np.float64)) for frame in after_seq[:ramp_count]],
                               dtype=np.float64)
    boundary_luma_step = float(after_ramp_luma[0] - before_luma_last)
    ramp = after_ramp_luma - before_luma_last
    ramp_profile = [float(v) for v in ramp]
    ramp_luma_step = float(ramp[int(np.argmax(np.abs(ramp)))])

    tail_step_mae = float(before_steps[-1]) if len(before_steps) else None
    med_after = float(np.median(after_steps)) if len(after_steps) else 0.0
    if len(before_steps) >= 2:
        prev_motion = float(np.median(before_steps[:-1]))
    elif len(before_steps) == 1:
        prev_motion = max(med_after, join_step)
    else:
        prev_motion = 0.0
    duplicate_tail = bool(
        tail_step_mae is not None
        and prev_motion >= 0.5 * unit
        and tail_step_mae <= min(0.5 * unit, 0.15 * prev_motion)
    )

    if len(before_steps) >= 2 and duplicate_tail:
        med_before = float(np.median(before_steps[:-1]))
    elif len(before_steps):
        med_before = float(np.median(before_steps))
    else:
        med_before = 0.0
    baseline = max(med_before, med_after)
    join_pop_ratio = float(join_step / baseline) if baseline > 1e-6 else None
    seam_freeze = bool(
        duplicate_tail
        or (baseline >= 0.5 * unit and (
            join_step <= 0.25 * baseline
            or (len(after_steps) >= 1 and float(after_steps[0]) <= 0.25 * baseline)
        ))
    )

    before_blk_steps = (np.abs(np.diff(before_blk, axis=0)).mean(axis=(1, 2), dtype=np.float64)
                        if len(before_blk) > 1 else np.array([], dtype=np.float64))
    after_blk_steps = (np.abs(np.diff(after_blk, axis=0)).mean(axis=(1, 2), dtype=np.float64)
                       if len(after_blk) > 1 else np.array([], dtype=np.float64))
    if duplicate_tail and len(before_blk_steps) >= 2:
        before_blk_steps = before_blk_steps[:-1]
    before_motion = float(np.median(before_blk_steps)) if len(before_blk_steps) else None
    after_motion = float(np.median(after_blk_steps)) if len(after_blk_steps) else None
    speed_ratio = (float(after_motion / before_motion)
                   if before_motion is not None and after_motion is not None and before_motion > 1e-6 else None)

    before_vig = _vignette_drop(before_seq[-4:])
    after_vig = _vignette_drop(after_seq[:4])
    vignette_delta = float(after_vig - before_vig)

    std_before = float(np.asarray(before_seq[-1], dtype=np.float32).std()) / unit
    std_after0 = float(np.asarray(after_seq[0], dtype=np.float32).std()) / unit
    std_after_settle = float(np.asarray(after_seq[min(3, len(after_seq) - 1)], dtype=np.float32).std()) / unit
    std_ref = min(std_before, std_after_settle)
    contrast_drop_ratio = float(std_after0 / std_ref) if std_ref >= 15.0 else None
    seam_flash = bool(contrast_drop_ratio is not None and contrast_drop_ratio < 0.70)

    # Delayed post-guide camera/scene reset scan across `after[0..4]` (fps-scaled) vs interior `after_steps[4:]`.
    scan_steps = min(len(after_steps), max(4, round(4 * fps_scale)))
    post_seam_jump_ratio = None
    post_guide_reset = False
    post_reset_frame = None
    if scan_steps > 0:
        early_steps = after_steps[:scan_steps]
        peak_idx = int(np.argmax(early_steps))
        peak_step = float(early_steps[peak_idx])
        if len(after_steps) > scan_steps:
            interior_after = float(np.median(after_steps[scan_steps:]))
        elif len(after_steps) >= 2:
            other = np.delete(early_steps, peak_idx)
            interior_after = float(np.median(other))
        else:
            interior_after = med_before
        denom = max(interior_after, 1.0 * unit)
        post_seam_jump_ratio = float(peak_step / denom)
        post_guide_reset = bool(
            post_seam_jump_ratio >= POST_GUIDE_RESET_RATIO
            and peak_step >= POST_GUIDE_RESET_MIN_MAE * unit
            and peak_step >= 1.8 * join_step
            and peak_step >= 2.0 * med_before
        )
        if post_guide_reset:
            post_reset_frame = int(peak_idx + 1)

    pop_info = detect_localized_pop(before_seq, after_seq, unit=unit)
    localized_pop = bool(pop_info["localized_pop"] and not post_guide_reset)
    pop_cell = pop_info["pop_cell"] if localized_pop else None

    return {
        "status": "ok",
        "boundary_frame_mae": join_step,
        "nearby_frame_mae": nearby_steps,
        "boundary_index": boundary,
        "boundary_luma_step": boundary_luma_step,
        "ramp_luma_step": ramp_luma_step,
        "ramp_luma_profile": ramp_profile,
        "tail_step_mae": tail_step_mae,
        "duplicate_tail": duplicate_tail,
        "seam_freeze": seam_freeze,
        "join_pop_ratio": join_pop_ratio,
        "before_motion": before_motion,
        "after_motion": after_motion,
        "speed_ratio": speed_ratio,
        "contrast_drop_ratio": contrast_drop_ratio,
        "seam_flash": seam_flash,
        "before_vignette": before_vig,
        "after_vignette": after_vig,
        "vignette_delta": vignette_delta,
        "post_guide_reset": post_guide_reset,
        "post_seam_jump_ratio": post_seam_jump_ratio,
        "post_reset_frame": post_reset_frame,
        "localized_pop": localized_pop,
        "localized_pop_ratio": pop_info["localized_pop_ratio"],
        "pop_cell": pop_cell,
    }


def audio_join(before, after, sample_rate):
    result = {"status": "unavailable", "before_rms": None, "after_rms": None, "rms_step_db": None,
              "sample_jump": None, "before_samples": 0, "after_samples": 0}
    if before is None or after is None or sample_rate is None or sample_rate <= 0:
        return {**result, "reason": "Both saved waveforms and a common sample rate are required."}
    count = max(1, round(sample_rate * 0.5))
    before, after = np.asarray(before[:, -count:], dtype=np.float64), np.asarray(after[:, :count], dtype=np.float64)
    result.update(before_samples=before.shape[-1], after_samples=after.shape[-1])
    if not before.size or not after.size:
        return {**result, "reason": "An audio side is empty."}
    if not np.isfinite(before).all() or not np.isfinite(after).all():
        return {**result, "reason": "Audio contains non-finite values."}
    a, b = float(np.sqrt(np.mean(before ** 2))), float(np.sqrt(np.mean(after ** 2)))
    result.update(before_rms=a, after_rms=b, sample_jump=float(np.abs(after[:, 0] - before[:, -1]).mean()))
    if a == 0 or b == 0:
        return {**result, "status": "partial", "reason": "Zero-energy audio has no finite level ratio."}
    result["rms_step_db"] = float(20 * np.log10(b / a))
    if min(before.shape[-1], after.shape[-1]) < count:
        return {**result, "status": "partial", "reason": "Less than 500 ms is available on a side."}
    return {**result, "status": "ok"}


def overlap_lag(reference, replay, sample_rate):
    """Positive delay means replay is delayed; only compare the same known source interval."""
    result = {"status": "unavailable", "delay_samples": None, "delay_ms": None,
              "correlation": None, "windows": 0}
    if sample_rate <= 0:
        return {**result, "reason": "A positive sample rate is required."}
    reference, replay = np.asarray(reference, dtype=np.float64), np.asarray(replay, dtype=np.float64)
    channels = max(reference.shape[0], replay.shape[0])
    reference, replay = np.broadcast_to(reference, (channels, reference.shape[-1])), np.broadcast_to(replay, (channels, replay.shape[-1]))
    window, hop = max(1, round(sample_rate * 0.05)), max(1, round(sample_rate * 0.025))
    limit = round(sample_rate * 0.04)
    stop = min(reference.shape[-1], replay.shape[-1]) - window - limit
    if stop < limit:
        return {**result, "reason": "Not enough known overlap for the window and lag search."}
    if not np.isfinite(reference).all() or not np.isfinite(replay).all():
        return {**result, "reason": "Known overlap contains non-finite values."}
    profiles = []
    for start in range(limit, stop + 1, hop):
        anchor = reference[:, start:start + window]
        anchor = anchor - anchor.mean(axis=-1, keepdims=True)
        anchor_energy = float(np.square(anchor).sum())
        if anchor_energy <= 1e-20:
            continue
        search = replay[:, start - limit:start + window + limit]
        sums = np.pad(np.cumsum(search, axis=-1), ((0, 0), (1, 0)))
        squares = np.pad(np.cumsum(np.square(search), axis=-1), ((0, 0), (1, 0)))
        means = sums[:, window:] - sums[:, :-window]
        energy = (squares[:, window:] - squares[:, :-window] - means ** 2 / window).sum(axis=0)
        norm = np.sqrt(anchor_energy * np.maximum(energy, 0))
        numerator = sum(np.correlate(row, template, mode="valid") for row, template in zip(search, anchor))
        correlation = np.divide(numerator, norm, out=np.zeros_like(numerator), where=norm > 1e-20)
        profiles.append(np.clip(correlation, -1, 1))
    result["windows"] = len(profiles)
    if not profiles:
        return {**result, "reason": "Known overlap has no usable energy."}
    scores = np.mean(profiles, axis=0)
    best = int(np.argmax(scores))
    score = float(scores[best])
    result["correlation"] = score
    if score < 0.8:
        return {**result, "reason": "Correlation is too weak to establish a lag."}
    separate = np.abs(np.arange(len(scores)) - best) >= max(1, round(sample_rate * 0.005))
    if np.any(scores[separate] >= score - 0.02):
        return {**result, "status": "ambiguous", "reason": "Competing lag peaks; periodic content cannot establish alignment."}
    delay = best - limit
    return {**result, "status": "ok", "delay_samples": delay, "delay_ms": 1000 * delay / sample_rate}


def unavailable_audio_join(reason):
    return {
        "status": "unavailable",
        "before_rms": None,
        "after_rms": None,
        "rms_step_db": None,
        "sample_jump": None,
        "before_samples": 0,
        "after_samples": 0,
        "reason": reason,
    }


def unavailable_overlap_lag(reason):
    return {
        "status": "unavailable",
        "delay_samples": None,
        "delay_ms": None,
        "correlation": None,
        "windows": 0,
        "reason": reason,
    }


def audio_seam_issues(
    audio_join_res,
    overlap_lag_res=None,
    *,
    prev_label=None,
    stage="raw",
    rms_step_db=AUDIO_RMS_STEP_DB,
    sample_jump=AUDIO_SAMPLE_JUMP,
    overlap_lag_ms=AUDIO_OVERLAP_LAG_MS,
):
    """Evaluate `audio_join` and optional `overlap_lag` results against thresholds into structured issue dicts."""
    issues = []
    suffix = f" from {prev_label}" if prev_label else ""
    if isinstance(audio_join_res, dict) and audio_join_res.get("status") in ("ok", "partial"):
        step = audio_join_res.get("rms_step_db")
        if step is not None and abs(float(step)) >= float(rms_step_db):
            direction = "louder" if float(step) > 0 else "quieter"
            issues.append({
                "stage": stage,
                "category": "audio",
                "kind": "audio_loudness",
                "message": f"audio loudness jumped {abs(float(step)):.1f} dB {direction}{suffix}",
            })
        jump = audio_join_res.get("sample_jump")
        if jump is not None and float(jump) >= float(sample_jump):
            issues.append({
                "stage": stage,
                "category": "audio",
                "kind": "audio_click",
                "message": f"audio click at seam (sample jump {float(jump):.2f}){suffix}",
            })
    if isinstance(overlap_lag_res, dict) and overlap_lag_res.get("status") == "ok":
        delay_ms = overlap_lag_res.get("delay_ms")
        if delay_ms is not None and abs(float(delay_ms)) >= float(overlap_lag_ms):
            issues.append({
                "stage": stage,
                "category": "audio",
                "kind": "audio_lag",
                "message": f"audio overlap lag {float(delay_ms):+.1f} ms{suffix}",
            })
    return issues


def phase_drift(previous, current, carried_tokens, *, ending_tokens=0):
    previous, current = previous.detach().cpu().float(), current.detach().cpu().float()
    pairs = []
    for phase in range(5):
        source = list(range(phase, previous.shape[2], 5))
        target = [i for i in range(carried_tokens, current.shape[2] - ending_tokens) if i % 5 == phase]
        if not source or not target:
            continue
        a = previous[0, :, source[-1]].flatten(1)
        b = current[0, :, target[0]].flatten(1)
        if not torch.isfinite(a).all() or not torch.isfinite(b).all():
            return {"status": "unavailable", "pairs": [], "reason": "Compared latent rows contain non-finite values."}
        pairs.append({"phase": phase, "source_token": source[-1], "target_token": target[0],
                      "mean_delta": float((b.mean(dim=1) - a.mean(dim=1)).abs().mean()),
                      "spread_delta": float((b.std(dim=1, unbiased=False) - a.std(dim=1, unbiased=False)).abs().mean())})
    return {"status": "ok" if pairs else "unavailable", "pairs": pairs,
            **({} if pairs else {"reason": "No free matching-phase token pair is available."})}


def latent_overlap_mismatch(previous, current, carried_tokens, *, threshold=STALE_OVERLAP_MAD):
    """Compare the carried video tokens of `current` (`[:carried_tokens]`) against the exit tail of `previous`
    (`[-carried_tokens:]`) to detect stale continuations whose predecessor was re-rendered."""
    tokens = int(carried_tokens or 0)
    base = {"status": "unavailable", "carried_tokens": tokens, "overlap_mad": None, "overlap_max": None, "stale": False}
    if tokens <= 0:
        return {**base, "reason": "No carried tokens to compare."}
    if previous is None or current is None:
        return {**base, "reason": "Both video latents are required."}
    prev = previous.detach()
    if prev.device.type != "cpu" or prev.dtype != torch.float32:
        prev = prev.to(device="cpu", dtype=torch.float32)
    curr = current.detach()
    if curr.device.type != "cpu" or curr.dtype != torch.float32:
        curr = curr.to(device="cpu", dtype=torch.float32)
    if prev.ndim != 5 or curr.ndim != 5 or prev.shape[1] != curr.shape[1] or prev.shape[3:] != curr.shape[3:]:
        return {**base, "reason": "Latent geometry differs across this continuation."}
    if prev.shape[2] < tokens or curr.shape[2] < tokens:
        return {**base, "reason": "Latents are shorter than the carried overlap."}
    a = prev[0, :, -tokens:]
    b = curr[0, :, :tokens]
    if not torch.isfinite(a).all() or not torch.isfinite(b).all():
        return {**base, "reason": "Compared overlap latents contain non-finite values."}
    diff = (b - a).abs()
    mad = float(diff.mean().item())
    peak = float(diff.max().item())
    return {"status": "ok", "carried_tokens": tokens, "overlap_mad": mad, "overlap_max": peak,
            "stale": bool(mad > float(threshold))}
