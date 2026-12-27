"""ComfyUI nodes: H3 Sequence, H3 Continue, H3 Continuation Model and H3 Save Segment.

Facade re-exporting the cohesive submodules under ``h3_continuity.nodes_core``.
"""

from .node_contracts import CATEGORY, SegmentType, SequenceType  # noqa: F401
from .nodes_core.locks import (  # noqa: F401
    PREVIEW_FRAMES,
    SEQUENCE_LOCK,
    SegmentPlan,
    SequenceRef,
    UNSAVED,
    _ReadLockContext,
    _SEQUENCE_LOCKS,
    _SEQUENCE_LOCKS_GUARD,
    _SequenceRWLock,
    _UNCONNECTED,
    _frame_to_token,
    _notify,
    _plural,
    _prune_video_files,
    _rw_lock,
    decode_raw_audio_latent,
    patch_stem,
    sequence_lock,
    sequence_read_lock,
    sequences_root,
    unique_created,
)
from .nodes_core.assembly import (  # noqa: F401
    BUILDING,
    VIDEO_KINDS,
    _BUILDS,
    _BUILDS_LOCK,
    _assemble_routed_audio,
    _entry_trim_bounds,
    _finish_full_video,
    _generated_audio,
    _not_rebuilt,
    _plan_full_video,
    _prev_segment_for,
    _replaced,
    _soundtrack_audio,
    _spliced_bridges,
    _start_full_video,
    _video_seams,
    _video_windows,
    _write_video,
    audio_parts,
    full_video_state,
    guide_frame,
    ordered_parts,
    rebuild_full_video,
    wait_full_video,
    write_previews,
)
from .nodes_core.sequence_nodes import (  # noqa: F401
    H3C_ClipLoraRouter,
    H3C_ContinuationModel,
    H3C_Continue,
    H3C_Sequence,
    H3C_SigmasTail,
    _iter_router_loras,
    apply_clip_loras,
    prepare_segment,
)
from .nodes_core.save_segment import (  # noqa: F401
    H3C_SaveSegment,
)
