"""Pure-Python `.cube` 1D/3D LUT parser, bounded Studio LUT directory loader, and NumPy color grader.

Supports Adobe/Iridas `.cube` 1D and 3D LUT files (up to 65x65x65 3D grids), strict path-traversal
and size validation, trilinear and tetrahedral 3D interpolation, and primary color grading matching
the WebGL2 preview shader in `web/h3c_color_grade.mjs`.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
import tempfile
from typing import Any

from . import clip_edits

MAX_LUT_3D_SIZE = 65
MIN_LUT_3D_SIZE = 2
MAX_LUT_1D_SIZE = 65536
MIN_LUT_1D_SIZE = 2
MAX_LUT_FILE_BYTES = 16 * 1024 * 1024  # 16 MiB cap (65^3 text .cube is ~8-10 MiB)

_LUMA_R = 0.2126729
_LUMA_G = 0.7151522
_LUMA_B = 0.0721750

# Process-local cache keyed by (resolved_path, size_bytes, mtime_ns) -> CubeLUT
_LUT_CACHE: dict[tuple[str, int, int], "CubeLUT"] = {}


@dataclass(frozen=True)
class CubeLUT:
    """Parsed `.cube` 1D or 3D LUT with content SHA-256 fingerprint."""

    title: str
    kind: str  # "1D" or "3D"
    size: int
    domain_min: tuple[float, float, float]
    domain_max: tuple[float, float, float]
    table: Any  # np.ndarray float32: (N, 3) for 1D, (N, N, N, 3) [B, G, R, C] for 3D (or list if numpy unavailable)
    sha256: str
    name: str = ""

    def metadata(self, *, size_bytes: int | None = None) -> dict[str, Any]:
        info: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "kind": self.kind,
            "size": self.size,
            "domain_min": list(self.domain_min),
            "domain_max": list(self.domain_max),
            "sha256": self.sha256,
        }
        if size_bytes is not None:
            info["bytes"] = int(size_bytes)
        return info


def _parse_triplet(parts: list[str], label: str) -> tuple[float, float, float]:
    if len(parts) != 3:
        raise ValueError(f"Malformed {label}: expected 3 numeric values, got {len(parts)}")
    vals: list[float] = []
    for token in parts:
        try:
            v = float(token)
        except ValueError as err:
            raise ValueError(f"Malformed {label}: non-numeric value {token!r}") from err
        if not math.isfinite(v):
            raise ValueError(f"Malformed {label}: non-finite value {token!r}")
        vals.append(v)
    return (vals[0], vals[1], vals[2])


def parse_cube_lut(
    text: str,
    *,
    name: str = "",
    max_3d_size: int = MAX_LUT_3D_SIZE,
    max_1d_size: int = MAX_LUT_1D_SIZE,
) -> CubeLUT:
    """Parse and validate an Adobe/Iridas `.cube` 1D or 3D LUT from text.

    In `.cube` 3D LUTs, Red varies fastest, then Green, then Blue, so the returned
    NumPy array has shape `(size, size, size, 3)` indexed as `table[b, g, r]`.
    """
    if not isinstance(text, str):
        raise ValueError("LUT content must be a UTF-8 string")
    if "\x00" in text:
        raise ValueError("LUT content contains null bytes")

    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    title = ""
    size_1d: int | None = None
    size_3d: int | None = None
    domain_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    domain_max: tuple[float, float, float] = (1.0, 1.0, 1.0)
    rows: list[tuple[float, float, float]] = []
    max_rows_cap = max(max_3d_size * max_3d_size * max_3d_size, max_1d_size)

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        # Strip BOM on first line if present
        if line_no == 1 and raw_line.startswith("\ufeff"):
            raw_line = raw_line[1:]
        # Remove inline comments
        comment_idx = raw_line.find("#")
        if comment_idx >= 0:
            raw_line = raw_line[:comment_idx]
        line = raw_line.strip()
        if not line:
            continue

        parts = line.split()
        keyword = parts[0].upper()

        if keyword == "TITLE":
            rest = line[len(parts[0]):].strip()
            if len(rest) >= 2 and rest[0] == '"' and rest[-1] == '"':
                rest = rest[1:-1]
            title = rest
            continue
        if keyword == "LUT_1D_SIZE":
            if size_1d is not None:
                raise ValueError(f"Duplicate LUT_1D_SIZE header on line {line_no}")
            if len(parts) != 2:
                raise ValueError(f"Malformed LUT_1D_SIZE header on line {line_no}")
            try:
                val = int(parts[1])
            except ValueError as err:
                raise ValueError(f"Invalid LUT_1D_SIZE value on line {line_no}: {parts[1]!r}") from err
            if val < MIN_LUT_1D_SIZE or val > max_1d_size:
                raise ValueError(
                    f"LUT_1D_SIZE {val} out of supported range [{MIN_LUT_1D_SIZE}, {max_1d_size}]"
                )
            size_1d = val
            max_rows_cap = min(max_rows_cap, size_1d)
            continue
        if keyword == "LUT_3D_SIZE":
            if size_3d is not None:
                raise ValueError(f"Duplicate LUT_3D_SIZE header on line {line_no}")
            if len(parts) != 2:
                raise ValueError(f"Malformed LUT_3D_SIZE header on line {line_no}")
            try:
                val = int(parts[1])
            except ValueError as err:
                raise ValueError(f"Invalid LUT_3D_SIZE value on line {line_no}: {parts[1]!r}") from err
            if val < MIN_LUT_3D_SIZE or val > max_3d_size:
                raise ValueError(
                    f"LUT_3D_SIZE {val} out of supported range [{MIN_LUT_3D_SIZE}, {max_3d_size}]"
                )
            size_3d = val
            max_rows_cap = min(max_rows_cap, size_3d * size_3d * size_3d)
            continue
        if keyword == "DOMAIN_MIN":
            domain_min = _parse_triplet(parts[1:], f"DOMAIN_MIN on line {line_no}")
            continue
        if keyword == "DOMAIN_MAX":
            domain_max = _parse_triplet(parts[1:], f"DOMAIN_MAX on line {line_no}")
            continue
        if keyword in ("LUT_1D_INPUT_RANGE", "LUT_3D_INPUT_RANGE"):
            # Legacy Resolve/Iridas range keyword: 2 floats min max
            if len(parts) != 3:
                raise ValueError(f"Malformed {keyword} on line {line_no}")
            try:
                lo, hi = float(parts[1]), float(parts[2])
            except ValueError as err:
                raise ValueError(f"Invalid {keyword} values on line {line_no}") from err
            if not (math.isfinite(lo) and math.isfinite(hi)):
                raise ValueError(f"Non-finite {keyword} values on line {line_no}")
            domain_min = (lo, lo, lo)
            domain_max = (hi, hi, hi)
            continue

        # Data row: must be exactly 3 finite floats
        if len(parts) != 3:
            raise ValueError(f"Unexpected header or malformed data row on line {line_no}: {line!r}")
        if len(rows) >= max_rows_cap:
            raise ValueError(f"LUT data exceeds maximum allowed row count ({max_rows_cap})")
        rows.append(_parse_triplet(parts, f"LUT data row on line {line_no}"))

    if size_1d is not None and size_3d is not None:
        raise ValueError("LUT declares both LUT_1D_SIZE and LUT_3D_SIZE")
    if size_1d is None and size_3d is None:
        raise ValueError("LUT is missing required LUT_1D_SIZE or LUT_3D_SIZE header")

    for ch in range(3):
        if domain_min[ch] >= domain_max[ch]:
            raise ValueError(
                f"Invalid LUT domain: DOMAIN_MIN[{ch}] ({domain_min[ch]}) must be < DOMAIN_MAX[{ch}] ({domain_max[ch]})"
            )

    if size_3d is not None:
        expected = size_3d * size_3d * size_3d
        if len(rows) != expected:
            raise ValueError(
                f"3D LUT size {size_3d} requires {expected} RGB entries, found {len(rows)}"
            )
        kind = "3D"
        size = size_3d
        try:
            import numpy as np

            table: Any = np.asarray(rows, dtype=np.float32).reshape((size_3d, size_3d, size_3d, 3))
        except ImportError:
            table = rows
    else:
        assert size_1d is not None
        expected = size_1d
        if len(rows) != expected:
            raise ValueError(
                f"1D LUT size {size_1d} requires {expected} RGB entries, found {len(rows)}"
            )
        kind = "1D"
        size = size_1d
        try:
            import numpy as np

            table = np.asarray(rows, dtype=np.float32).reshape((size_1d, 3))
        except ImportError:
            table = rows

    return CubeLUT(
        title=title or (Path(name).stem if name else ""),
        kind=kind,
        size=size,
        domain_min=domain_min,
        domain_max=domain_max,
        table=table,
        sha256=sha256,
        name=name,
    )


def resolve_lut_directory(lut_dir: str | Path | None = None) -> Path:
    """Resolve the configured Studio `.cube` LUT directory."""
    if lut_dir is not None:
        return Path(lut_dir)
    env_dir = os.environ.get("H3C_LUT_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    try:
        import folder_paths

        user_dir = folder_paths.get_system_user_directory("h3c_luts")
        if user_dir:
            return Path(user_dir)
    except Exception:
        pass
    return Path.cwd() / "h3c_luts"


def validate_lut_path(lut_dir: str | Path, lut_name: str) -> Path:
    """Resolve `lut_name` inside `lut_dir`, blocking traversal, symlinks outside root, and non-.cube files."""
    clean_name = clip_edits.validate_lut_name(lut_name, label="lut_name")
    if clean_name is None:
        raise ValueError("lut_name is required")
    base = Path(lut_dir).resolve()
    candidate = base / clean_name
    resolved = candidate.resolve()
    try:
        resolved.relative_to(base)
    except ValueError as err:
        raise ValueError(f"LUT path escapes configured LUT directory: {lut_name!r}") from err
    if resolved.suffix.lower() != ".cube":
        raise ValueError(f"LUT file must have .cube extension: {lut_name!r}")
    return resolved


def read_lut_text(lut_dir: str | Path, lut_name: str) -> tuple[str, Path, int]:
    """Read raw UTF-8 `.cube` text from `lut_dir`, enforcing path safety and file size bounds."""
    resolved = validate_lut_path(lut_dir, lut_name)
    if not resolved.is_file():
        raise FileNotFoundError(f"LUT file not found: {lut_name!r}")
    stat = resolved.stat()
    if stat.st_size > MAX_LUT_FILE_BYTES:
        raise ValueError(f"LUT file {lut_name!r} exceeds {MAX_LUT_FILE_BYTES} byte limit")
    text = resolved.read_text(encoding="utf-8")
    return text, resolved, int(stat.st_size)


def save_lut_to_dir(
    lut_dir: str | Path,
    lut_name: str,
    raw_bytes: bytes,
) -> tuple[CubeLUT, Path, int]:
    """Validate and atomically save a `.cube` LUT file into `lut_dir`."""
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        raise ValueError("LUT file content must be non-empty")
    if len(raw_bytes) > MAX_LUT_FILE_BYTES:
        raise ValueError(f"LUT file {lut_name!r} exceeds {MAX_LUT_FILE_BYTES} byte limit")

    root = Path(lut_dir)
    root.mkdir(parents=True, exist_ok=True)
    base = root.resolve()
    resolved = validate_lut_path(base, lut_name)
    if resolved.is_symlink():
        raise ValueError(f"Refusing to write LUT through symlink: {lut_name!r}")

    text = bytes(raw_bytes).decode("utf-8")
    parsed = parse_cube_lut(text, name=resolved.name)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=base,
            prefix=".h3c_lut_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, resolved)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    resolved_str = str(resolved)
    for key in [k for k in _LUT_CACHE if k[0] == resolved_str]:
        _LUT_CACHE.pop(key, None)

    return parsed, resolved, len(raw_bytes)


def load_lut_from_dir(lut_dir: str | Path, lut_name: str) -> CubeLUT:
    """Load, validate, and cache a `.cube` LUT from `lut_dir`."""
    resolved = validate_lut_path(lut_dir, lut_name)
    if not resolved.is_file():
        raise FileNotFoundError(f"LUT file not found: {lut_name!r}")
    stat = resolved.stat()
    if stat.st_size > MAX_LUT_FILE_BYTES:
        raise ValueError(f"LUT file {lut_name!r} exceeds {MAX_LUT_FILE_BYTES} byte limit")
    cache_key = (str(resolved), int(stat.st_size), int(stat.st_mtime_ns))
    cached = _LUT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    text = resolved.read_text(encoding="utf-8")
    lut = parse_cube_lut(text, name=resolved.name)
    if len(_LUT_CACHE) >= 64:
        _LUT_CACHE.clear()
    _LUT_CACHE[cache_key] = lut
    return lut


def list_luts(lut_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """List valid `.cube` LUT files inside `lut_dir` with parsed metadata."""
    root = resolve_lut_directory(lut_dir)
    if not root.is_dir():
        return []
    base = root.resolve()
    items: list[dict[str, Any]] = []
    seen_resolved: set[Path] = set()
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith(".") or entry.suffix.lower() != ".cube":
            continue
        try:
            resolved = entry.resolve()
            resolved.relative_to(base)
            if resolved in seen_resolved:
                continue
            if not resolved.is_file():
                continue
            stat = resolved.stat()
            if stat.st_size > MAX_LUT_FILE_BYTES:
                continue
            lut = load_lut_from_dir(base, entry.name)
            seen_resolved.add(resolved)
            items.append(lut.metadata(size_bytes=stat.st_size))
        except (ValueError, OSError, UnicodeDecodeError):
            continue
    return items


# ---------------------------------------------------------------------------
# NumPy LUT evaluation & primary color grading
# ---------------------------------------------------------------------------

def _srgb_to_linear_np(rgb: Any) -> Any:
    import numpy as np

    v = np.clip(np.asarray(rgb, dtype=np.float32), np.float32(0.0), np.float32(1.0))
    return np.where(
        v <= np.float32(0.04045),
        v * np.float32(1.0 / 12.92),
        ((v + np.float32(0.055)) * np.float32(1.0 / 1.055)) ** np.float32(2.4),
    )


def _linear_to_srgb_np(linear: Any) -> Any:
    import numpy as np

    v = np.clip(np.asarray(linear, dtype=np.float32), np.float32(0.0), np.float32(1.0))
    out = np.where(
        v <= np.float32(0.0031308),
        v * np.float32(12.92),
        np.float32(1.055) * (np.maximum(v, np.float32(0.0)) ** np.float32(1.0 / 2.4)) - np.float32(0.055),
    )
    return np.clip(out, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)


def _soft_gamut_clamp_linear(linear: Any) -> Any:
    """Constant-luminance soft-shoulder chroma clamp into `[0, 1]^3` matching sequence_mastering."""
    import numpy as np

    arr = np.asarray(linear, dtype=np.float32)
    y = np.clip(
        arr[..., 0] * np.float32(_LUMA_R)
        + arr[..., 1] * np.float32(_LUMA_G)
        + arr[..., 2] * np.float32(_LUMA_B),
        np.float32(0.0),
        np.float32(1.0),
    )[..., None]
    d = arr - y
    eps = np.float32(1e-7)
    alpha_low = np.where(d < -eps, -y / np.minimum(d, -eps), np.float32(1e6))
    alpha_high = np.where(d > eps, (np.float32(1.0) - y) / np.maximum(d, eps), np.float32(1e6))
    alpha_max = np.maximum(np.minimum(alpha_low, alpha_high).min(axis=-1, keepdims=True), np.float32(0.0))
    knee = np.float32(0.96) * alpha_max
    need = (alpha_max < np.float32(1.0416667)) & (np.abs(d).max(axis=-1, keepdims=True) > eps)
    headroom = np.maximum(alpha_max - knee, eps)
    excess = np.maximum(np.float32(1.0) - knee, np.float32(0.0))
    compressed = knee + headroom * (np.float32(1.0) - np.exp(-excess / headroom))
    alpha = np.where(need & (np.float32(1.0) > knee), np.minimum(compressed, alpha_max), np.float32(1.0))
    return np.clip(y + alpha * d, np.float32(0.0), np.float32(1.0))


def evaluate_lut_1d(rgb: Any, lut: CubeLUT) -> Any:
    """Evaluate a 1D `.cube` LUT on `[..., 3]` float32 RGB with linear interpolation."""
    import numpy as np

    arr = np.asarray(rgb, dtype=np.float32)
    table = np.asarray(lut.table, dtype=np.float32)
    dmin = np.asarray(lut.domain_min, dtype=np.float32)
    dmax = np.asarray(lut.domain_max, dtype=np.float32)
    norm = np.clip((arr - dmin) / np.maximum(dmax - dmin, np.float32(1e-7)), np.float32(0.0), np.float32(1.0))
    n = lut.size
    scaled = norm * np.float32(n - 1)
    idx0 = np.floor(scaled).astype(np.int32)
    idx1 = np.minimum(idx0 + 1, n - 1)
    frac = scaled - idx0.astype(np.float32)
    out = np.empty_like(arr, dtype=np.float32)
    for ch in range(3):
        v0 = table[idx0[..., ch], ch]
        v1 = table[idx1[..., ch], ch]
        out[..., ch] = v0 + (v1 - v0) * frac[..., ch]
    return np.clip(out, np.float32(0.0), np.float32(1.0))


def evaluate_lut_3d_trilinear(rgb: Any, lut: CubeLUT) -> Any:
    """Evaluate a 3D `.cube` LUT on `[..., 3]` float32 RGB with trilinear interpolation."""
    import numpy as np

    arr = np.asarray(rgb, dtype=np.float32)
    table = np.asarray(lut.table, dtype=np.float32)  # shape (N, N, N, 3) indexed [b, g, r]
    dmin = np.asarray(lut.domain_min, dtype=np.float32)
    dmax = np.asarray(lut.domain_max, dtype=np.float32)
    norm = np.clip((arr - dmin) / np.maximum(dmax - dmin, np.float32(1e-7)), np.float32(0.0), np.float32(1.0))
    n = lut.size
    scaled = norm * np.float32(n - 1)
    r0 = np.floor(scaled[..., 0]).astype(np.int32)
    g0 = np.floor(scaled[..., 1]).astype(np.int32)
    b0 = np.floor(scaled[..., 2]).astype(np.int32)
    r1 = np.minimum(r0 + 1, n - 1)
    g1 = np.minimum(g0 + 1, n - 1)
    b1 = np.minimum(b0 + 1, n - 1)

    dr = (scaled[..., 0] - r0.astype(np.float32))[..., None]
    dg = (scaled[..., 1] - g0.astype(np.float32))[..., None]
    db = (scaled[..., 2] - b0.astype(np.float32))[..., None]

    c000 = table[b0, g0, r0]
    c100 = table[b0, g0, r1]
    c010 = table[b0, g1, r0]
    c110 = table[b0, g1, r1]
    c001 = table[b1, g0, r0]
    c101 = table[b1, g0, r1]
    c011 = table[b1, g1, r0]
    c111 = table[b1, g1, r1]

    c00 = c000 + (c100 - c000) * dr
    c10 = c010 + (c110 - c010) * dr
    c01 = c001 + (c101 - c001) * dr
    c11 = c011 + (c111 - c011) * dr

    c0 = c00 + (c10 - c00) * dg
    c1 = c01 + (c11 - c01) * dg
    out = c0 + (c1 - c0) * db
    return np.clip(out, np.float32(0.0), np.float32(1.0))


def evaluate_lut_3d_tetrahedral(rgb: Any, lut: CubeLUT) -> Any:
    """Evaluate a 3D `.cube` LUT on `[..., 3]` float32 RGB with tetrahedral interpolation."""
    import numpy as np

    arr = np.asarray(rgb, dtype=np.float32)
    table = np.asarray(lut.table, dtype=np.float32)  # shape (N, N, N, 3) indexed [b, g, r]
    dmin = np.asarray(lut.domain_min, dtype=np.float32)
    dmax = np.asarray(lut.domain_max, dtype=np.float32)
    norm = np.clip((arr - dmin) / np.maximum(dmax - dmin, np.float32(1e-7)), np.float32(0.0), np.float32(1.0))
    n = lut.size
    scaled = norm * np.float32(n - 1)
    r0 = np.floor(scaled[..., 0]).astype(np.int32)
    g0 = np.floor(scaled[..., 1]).astype(np.int32)
    b0 = np.floor(scaled[..., 2]).astype(np.int32)
    r1 = np.minimum(r0 + 1, n - 1)
    g1 = np.minimum(g0 + 1, n - 1)
    b1 = np.minimum(b0 + 1, n - 1)

    fr = (scaled[..., 0] - r0.astype(np.float32))[..., None]
    fg = (scaled[..., 1] - g0.astype(np.float32))[..., None]
    fb = (scaled[..., 2] - b0.astype(np.float32))[..., None]

    c000 = table[b0, g0, r0]
    c100 = table[b0, g0, r1]
    c010 = table[b0, g1, r0]
    c110 = table[b0, g1, r1]
    c001 = table[b1, g0, r0]
    c101 = table[b1, g0, r1]
    c011 = table[b1, g1, r0]
    c111 = table[b1, g1, r1]

    # 6 tetrahedra partitioning the unit cube along the diagonal (0,0,0) -> (1,1,1)
    t1 = c000 + (c100 - c000) * fr + (c110 - c100) * fg + (c111 - c110) * fb  # fr >= fg >= fb
    t2 = c000 + (c100 - c000) * fr + (c111 - c101) * fg + (c101 - c100) * fb  # fr >= fb >= fg
    t3 = c000 + (c101 - c001) * fr + (c111 - c101) * fg + (c001 - c000) * fb  # fb >= fr >= fg
    t4 = c000 + (c110 - c010) * fr + (c010 - c000) * fg + (c111 - c110) * fb  # fg >= fr >= fb
    t5 = c000 + (c111 - c011) * fr + (c010 - c000) * fg + (c011 - c010) * fb  # fg >= fb >= fr
    t6 = c000 + (c111 - c011) * fr + (c011 - c001) * fg + (c001 - c000) * fb  # fb >= fg >= fr

    out = np.where(
        fr >= fg,
        np.where(fg >= fb, t1, np.where(fr >= fb, t2, t3)),
        np.where(fr >= fb, t4, np.where(fg >= fb, t5, t6)),
    )
    return np.clip(out, np.float32(0.0), np.float32(1.0))


def apply_lut(
    rgb: Any,
    lut: CubeLUT,
    *,
    intensity: float = 1.0,
    interpolation: str = "trilinear",
) -> Any:
    """Apply a 1D or 3D `CubeLUT` to float32 sRGB `[..., 3]` with intensity blending in `[0, 1]`."""
    import numpy as np

    arr = np.asarray(rgb, dtype=np.float32)
    alpha = float(max(0.0, min(1.0, intensity)))
    if alpha <= 1e-6:
        return arr
    if lut.kind == "1D":
        mapped = evaluate_lut_1d(arr, lut)
    elif interpolation == "tetrahedral":
        mapped = evaluate_lut_3d_tetrahedral(arr, lut)
    else:
        mapped = evaluate_lut_3d_trilinear(arr, lut)
    if alpha >= 1.0 - 1e-6:
        return mapped
    return np.clip(arr + np.float32(alpha) * (mapped - arr), np.float32(0.0), np.float32(1.0))


def apply_primary_grade_srgb(rgb: Any, grade: dict[str, Any] | None) -> Any:
    """Apply primary color grading (exposure, WB, lift/gamma/gain, contrast, saturation) to float32 sRGB `[..., 3]`.

    Matches the WebGL2 preview fragment shader in `web/h3c_color_grade.mjs`.
    """
    import numpy as np

    arr = np.asarray(rgb, dtype=np.float32)
    if not clip_edits.has_primary_grade_adjustments(grade):
        return arr
    assert grade is not None

    exposure = float(grade.get("exposure", 0.0))
    contrast = float(grade.get("contrast", 1.0))
    saturation = float(grade.get("saturation", 1.0))
    temperature = float(grade.get("temperature", 0.0))
    tint = float(grade.get("tint", 0.0))
    lift = np.asarray(grade.get("lift", [0.0, 0.0, 0.0]), dtype=np.float32)
    gamma = np.asarray(grade.get("gamma", [1.0, 1.0, 1.0]), dtype=np.float32)
    gain = np.asarray(grade.get("gain", [1.0, 1.0, 1.0]), dtype=np.float32)

    out = np.clip(arr, np.float32(0.0), np.float32(1.0))

    # 1. Exposure & White Balance in linear sRGB with constant-luminance soft gamut compression
    if abs(exposure) > 1e-6 or abs(temperature) > 1e-6 or abs(tint) > 1e-6:
        lin = _srgb_to_linear_np(out)
        if abs(exposure) > 1e-6:
            lin = lin * np.float32(2.0 ** exposure)
        if abs(temperature) > 1e-6 or abs(tint) > 1e-6:
            wb = np.array(
                [
                    1.0 + temperature * 0.25 + tint * 0.08,
                    1.0 - tint * 0.16,
                    1.0 - temperature * 0.25 + tint * 0.08,
                ],
                dtype=np.float32,
            )
            lin = lin * wb
        lin = _soft_gamut_clamp_linear(np.maximum(lin, np.float32(0.0)))
        out = _linear_to_srgb_np(lin)

    # 2. Gain / Lift / Gamma (primary wheels in sRGB working space)
    if np.any(np.abs(gain - np.float32(1.0)) > 1e-6):
        out = out * gain
    if np.any(np.abs(lift) > 1e-6):
        out = out + lift * (np.float32(1.0) - out)
    out = np.clip(out, np.float32(0.0), np.float32(1.0))
    if np.any(np.abs(gamma - np.float32(1.0)) > 1e-6):
        inv_gamma = np.float32(1.0) / np.maximum(gamma, np.float32(0.1))
        out = np.power(np.maximum(out, np.float32(0.0)), inv_gamma)

    # 3. Contrast around 0.5 pivot
    if abs(contrast - 1.0) > 1e-6:
        out = (out - np.float32(0.5)) * np.float32(contrast) + np.float32(0.5)

    # 4. Saturation using Rec.709 luma
    if abs(saturation - 1.0) > 1e-6:
        luma = (
            out[..., 0] * np.float32(_LUMA_R)
            + out[..., 1] * np.float32(_LUMA_G)
            + out[..., 2] * np.float32(_LUMA_B)
        )[..., None]
        out = luma + (out - luma) * np.float32(saturation)

    return np.clip(out, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)


def apply_color_grade_srgb(
    rgb: Any,
    grade: dict[str, Any] | None = None,
    *,
    clip_lut: CubeLUT | None = None,
    look_lut: CubeLUT | None = None,
    look_lut_intensity: float = 1.0,
    interpolation: str = "trilinear",
) -> Any:
    """Apply primary grade, optional per-clip `.cube` LUT, and optional sequence `look_lut` to float32 sRGB."""
    import numpy as np

    out = np.asarray(rgb, dtype=np.float32)
    if clip_edits.has_primary_grade_adjustments(grade):
        out = apply_primary_grade_srgb(out, grade)
    if clip_lut is not None and isinstance(grade, dict) and grade.get("enabled", True) is not False:
        lut_int = float(grade.get("lut_intensity", 1.0))
        if lut_int > 1e-6:
            out = apply_lut(out, clip_lut, intensity=lut_int, interpolation=interpolation)
    if look_lut is not None and look_lut_intensity > 1e-6:
        out = apply_lut(out, look_lut, intensity=look_lut_intensity, interpolation=interpolation)
    return np.clip(out, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)
