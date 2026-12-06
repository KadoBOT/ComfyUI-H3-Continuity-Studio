"""ComfyUI V3 extension entrypoint for ComfyUI-H3-MusicVideo (`H3MV_*`)."""

from comfy_api.latest import ComfyExtension, io

from .nodes import (
    H3MV_AudioStemAnalyzer,
    H3MV_BeatGrid,
    H3MV_BeatMultiAngleCutter,
    H3MV_DWPoseExtractor,
    H3MV_FPSNormalize24,
    H3MV_FaceExpressionAuthor,
    H3MV_FaceLandmarkOverlay,
    H3MV_FacePerformancePass,
    H3MV_LyricsTag,
    H3MV_MasterExport,
    H3MV_MultiPerformerPoseMerge,
    H3MV_PoseClipIngest,
    H3MV_PoseGuideExport,
    H3MV_PrevizStage3D,
    H3MV_StereoStemPacker,
    H3MV_VocalLipSyncPass,
)


class H3MusicVideoExtension(ComfyExtension):
    async def get_node_list(self) -> list[type[io.ComfyNode]]:
        return [
            H3MV_BeatGrid,
            H3MV_LyricsTag,
            H3MV_AudioStemAnalyzer,
            H3MV_StereoStemPacker,
            H3MV_FPSNormalize24,
            H3MV_DWPoseExtractor,
            H3MV_PrevizStage3D,
            H3MV_MultiPerformerPoseMerge,
            H3MV_PoseGuideExport,
            H3MV_PoseClipIngest,
            H3MV_FaceLandmarkOverlay,
            H3MV_FaceExpressionAuthor,
            H3MV_FacePerformancePass,
            H3MV_VocalLipSyncPass,
            H3MV_BeatMultiAngleCutter,
            H3MV_MasterExport,
        ]


async def comfy_entrypoint() -> H3MusicVideoExtension:
    return H3MusicVideoExtension()
