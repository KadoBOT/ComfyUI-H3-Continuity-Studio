"""H3 Timeline node: one ComfyUI node orchestrating clips, bridges, layers, patches, and Studio status.

Facade re-exporting the layered submodules under ``h3_continuity.timeline_node_core``.
"""

from .node_contracts import StillRecipeType, StoryType  # noqa: F401
from .timeline_node_core.helpers import (  # noqa: F401
    AUDIO_SLOTS,
    EMPTY_TIMELINE,
    FULL_VIDEO_CRF,
    IMAGE_SLOTS,
    MAX_RESOLUTION,
    MediaHashes,
    _MISSING_IMPORTED_REASON,
    _bridge_item,
    _check_cancelled,
    _clock,
    _is_imported_entry,
    _layer_entries,
    _manifest_needs_master,
    _missing_media_error,
    _view,
    attach_soundtrack,
    box_media,
    layers_taken,
    read_request,
    replacement_states,
    saved_manifest,
    selections,
    slice_videos,
    video_clock,
    video_so_far,
)
from .timeline_node_core.media_frames import (  # noqa: F401
    _default_tail_digest,
    _load_loop_target_image,
    _read_video_frame_at_24fps,
    _read_video_frame_srgb,
    _resize_stretch_to_canvas,
    _resize_to_canvas,
    _resolve_loop_source,
    _resolve_tail_carry,
    _slice_audio_ticks,
    _tail_carry_digest,
    resolve_continuation_guide,
)
from .timeline_node_core.status import (  # noqa: F401
    _status,
    box_problem,
)
from .timeline_node_core.bridge_media import (  # noqa: F401
    _extract_edit_carry_clip,
    _extract_visible_frame_srgb,
    _extract_visible_frames_srgb,
    _render_flf2va_bridge,
    _resize_frames_srgb,
    _resolve_bridge_edge,
    _resolve_edit_audio_pin,
)
from .timeline_node_core.requests import (  # noqa: F401
    _finish_status_timed_text,
    _inspect_materialize_write,
    _needs_materialize_write,
    _request_status_prepared,
    describe,
    request_export_stems,
    request_status,
    request_video_build,
    status_test,
)
from .timeline_node_core.node import (  # noqa: F401
    H3C_Timeline,
)
