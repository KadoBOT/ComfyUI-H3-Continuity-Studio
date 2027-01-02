"""Shared preflight validation helpers and safe lifecycle guards for H3 Continuity V3 nodes.

All helpers are fast, side-effect free, and treat ``None`` as a linked/omitted runtime input
(returning ``None`` to indicate no preflight error). Individual validators return either ``None``
(valid or skipped) or an actionable error message string; ``first_error()`` combines them into
ComfyUI's ``validate_inputs`` contract (``True`` or error string).
"""

import json
import math


def _prefix(node: str) -> str:
    return f"{node}: " if node else ""


def first_error(*errors) -> bool | str:
    """Return the first non-empty error string, or ``True`` when all checks pass."""
    for error in errors:
        if isinstance(error, str) and error:
            return error
    return True


def safe_fingerprint(fn, *args, **kwargs):
    """Run a fingerprint calculation, returning ``float('nan')`` on recoverable input/IO errors."""
    try:
        return fn(*args, **kwargs)
    except (OSError, ValueError, TypeError):
        return float("nan")


def validate_callable(fn, *args, **kwargs) -> str | None:
    """Run an existing validator callable and convert recoverable errors into a message string."""
    try:
        fn(*args, **kwargs)
    except (OSError, ValueError, TypeError) as error:
        return str(error)
    return None


def validate_bool(value, *, label: str, node: str = "") -> str | None:
    """Validate that ``value`` is a boolean (or ``None`` for a linked/omitted input)."""
    if value is None:
        return None
    if not isinstance(value, bool):
        return f"{_prefix(node)}{label} must be a boolean; got {value!r}."
    return None


def validate_choice(value, options, *, label: str, node: str = "") -> str | None:
    """Validate that ``value`` is one of ``options``."""
    if value is None:
        return None
    if value not in options:
        allowed = ", ".join(repr(opt) for opt in options)
        return f"{_prefix(node)}{label} must be one of {allowed}; got {value!r}."
    return None


def validate_int_range(
    value,
    *,
    label: str,
    min_value: int | None = None,
    max_value: int | None = None,
    multiple: int | None = None,
    node: str = "",
) -> str | None:
    """Validate that ``value`` is an integer (not bool) within bounds and optional step alignment."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{_prefix(node)}{label} must be an integer; got {value!r}."
    if min_value is not None and value < min_value:
        return f"{_prefix(node)}{label} must be at least {min_value}; got {value}."
    if max_value is not None and value > max_value:
        return f"{_prefix(node)}{label} must be at most {max_value}; got {value}."
    if multiple is not None and value % multiple != 0:
        return f"{_prefix(node)}{label} must be a multiple of {multiple}; got {value}."
    return None


def validate_float_range(
    value,
    *,
    label: str,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    node: str = "",
) -> str | None:
    """Validate that ``value`` is a finite number (not bool) within bounds."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"{_prefix(node)}{label} must be a number; got {value!r}."
    num = float(value)
    if not math.isfinite(num):
        return f"{_prefix(node)}{label} must be finite; got {value!r}."
    if min_value is not None:
        if strict_min and num <= min_value:
            return f"{_prefix(node)}{label} must be greater than {min_value:g}; got {num:g}."
        if not strict_min and num < min_value:
            return f"{_prefix(node)}{label} must be at least {min_value:g}; got {num:g}."
    if max_value is not None and num > max_value:
        return f"{_prefix(node)}{label} must be at most {max_value:g}; got {num:g}."
    return None


def validate_dimension(
    value,
    *,
    label: str,
    min_value: int,
    max_value: int,
    multiple: int = 32,
    node: str = "",
) -> str | None:
    """Validate an image/video dimension for bounds and pixel alignment."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{_prefix(node)}{label} must be an integer; got {value!r}."
    if value < min_value or value > max_value or (multiple and value % multiple != 0):
        if multiple:
            return (
                f"{_prefix(node)}{label} must be a multiple of {multiple} "
                f"between {min_value} and {max_value}; got {value}."
            )
        return f"{_prefix(node)}{label} must be between {min_value} and {max_value}; got {value}."
    return None


def validate_non_empty_text(value, *, label: str, node: str = "") -> str | None:
    """Validate that ``value`` is a non-empty string after stripping whitespace."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return f"{_prefix(node)}{label} must not be empty."
    return None


def validate_frame_range(start_frame, end_frame, *, node: str = "") -> str | None:
    """Validate a half-open ``[start_frame, end_frame)`` integer frame range."""
    err = first_error(
        validate_int_range(start_frame, label="start_frame", min_value=0, node=node),
        validate_int_range(end_frame, label="end_frame", min_value=1, node=node),
    )
    if err is not True:
        return err
    if start_frame is not None and end_frame is not None and end_frame <= start_frame:
        return f"{_prefix(node)}invalid frame range [{start_frame}, {end_frame}); end_frame must be greater than start_frame."
    return None


def validate_segment_range(first_segment, last_segment, *, node: str = "") -> str | None:
    """Validate a 1-based segment range where ``last_segment == 0`` means through the last saved segment."""
    err = first_error(
        validate_int_range(first_segment, label="first_segment", min_value=1, node=node),
        validate_int_range(last_segment, label="last_segment", min_value=0, node=node),
    )
    if err is not True:
        return err
    if first_segment is not None and last_segment is not None and last_segment > 0 and last_segment < first_segment:
        return f"{_prefix(node)}last_segment ({last_segment}) must be 0 or >= first_segment ({first_segment})."
    return None


def validate_context_frames(value, valid_options, *, node: str = "") -> str | None:
    """Validate ``context_frames`` against the allowed H3 context options (accepts str or int)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return f"{_prefix(node)}context_frames must be one of {', '.join(valid_options)}; got {value!r}."
    text = str(value).strip()
    if text not in valid_options:
        return f"{_prefix(node)}context_frames must be one of {', '.join(valid_options)}; got {value!r}."
    return None


def validate_model_file(value, choose_fn, *choose_args, allow_placeholders=()) -> str | None:
    """Validate a model filename using the node's ``choose_fn`` without loading weights."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return "Model file selection must be a non-empty filename."
    if value in allow_placeholders:
        return None
    return validate_callable(choose_fn, *choose_args, value)


def validate_json_object(value, *, label: str, required_keys=(), node: str = "") -> str | None:
    """Validate that ``value`` parses as a JSON object (``dict``) containing any ``required_keys``."""
    if value is None:
        return None
    if not isinstance(value, str):
        return f"{_prefix(node)}{label} must be a JSON string."
    try:
        parsed = json.loads(value)
    except ValueError as error:
        return f"{_prefix(node)}{label} is not valid JSON: {error}"
    if not isinstance(parsed, dict):
        return f"{_prefix(node)}{label} must be a JSON object."
    for key in required_keys:
        if key not in parsed:
            return f"{_prefix(node)}{label} is missing required key {key!r}."
    return None


def validate_timeline_json(value, parse_fn, *, node: str = "") -> str | None:
    """Validate Timeline JSON via ``timeline.parse``."""
    if value is None:
        return None
    if not isinstance(value, str):
        return f"{_prefix(node)}timeline must be a JSON string."
    try:
        parse_fn(value)
    except (ValueError, TypeError) as error:
        return str(error)
    return None
