# ComfyUI-H3-MusicVideo

Companion open-source extension pack for **ComfyUI-H3-Continuity-Studio** dedicated to music-video production.

## Co-Installation & Isolation
- **Nodes:** Registered strictly under `H3MV_*` (category `"H3 Music Video"`). Zero collisions with `H3C_*` nodes.
- **Routes:** Registered strictly under `/h3mv/*`. Zero collisions with `/h3c/*`.
- **Web UI:** Extension `h3mv.studio` plugs into `window.H3CStudioPlugins` (`registerCenterTab`, `registerInspectorMode`, `registerTimelineLane`, `registerPromptTemplate`) when Studio is in `workspace_mode: "music_video"`. Never patches `app.graphToPrompt`.

## Installation by Dependency Tier

All heavy ML dependencies are strictly optional and checked lazily via `importlib.util.find_spec` so ComfyUI startup stays fast:

```bash
# Tier 0 (Default — Core MV Studio: beat grids, lyrics, spectral stems, fallbacks, master export)
pip install -e packages/ComfyUI-H3-MusicVideo

# Tier 1 — Neural Audio Stems & BPM Analysis (Demucs + Librosa)
pip install -e "packages/ComfyUI-H3-MusicVideo[stems]"

# Tier 2 — Body & Dance Pose Maps (DWPose / ONNX)
pip install -e "packages/ComfyUI-H3-MusicVideo[pose]"

# Tier 3 — Dense Facial Landmarks & Expression Driving (MediaPipe / OpenCV / InsightFace)
pip install -e "packages/ComfyUI-H3-MusicVideo[face]"
```

## Included Nodes (`13 H3MV_*` Nodes)

| Node ID | Tier | Purpose |
| --- | --- | --- |
| `H3MV_BeatGrid` | Tier 0 | Compute 24 fps H3 `17k+5 / 17k` beat/bar clip grids |
| `H3MV_LyricsTag` | Tier 0 | Wrap on-screen singing prompts in `<|lyrics_start|>...<|lyrics_end|>` |
| `H3MV_AudioStemAnalyzer` | Tier 0 / 1 | Separate `vocals`/`drums`/`bass`/`other` stems + BPM/beats (`mv_cache/stems/`) |
| `H3MV_StereoStemPacker` | Tier 0 | Pack `CH-L` gated/AGC vocals + `CH-R` weighted rhythm for `pin_target_audio=True` |
| `H3MV_FPSNormalize24` | Tier 0 | Smooth `16 -> 24 fps` CFR VFI + 32 px alignment |
| `H3MV_DWPoseExtractor` | Tier 0 / 2 | Extract 24 fps skeleton sequences & 17f pose keyframes (`mv_cache/pose/`) |
| `H3MV_PoseGuideExport` | Tier 0 | Export 17f pose guides to `output/h3_previews/` for H3 `AddGuide` / `First` / `Last` |
| `H3MV_PoseClipIngest` | Tier 0 | Normalize & ingest Wan-Animate/VACE dance clips via `imported-videos-1` |
| `H3MV_FaceLandmarkOverlay` | Tier 0 / 3 | Color-coded dense facial landmarks + side-by-side artist-to-character QC |
| `H3MV_FacePerformancePass` | Tier 0 / 3 | Video-driven facial expression transfer with feathered ROI compositing |
| `H3MV_VocalLipSyncPass` | Tier 0 / 3 | Audio-driven vocal lip-sync fallback from isolated vocal stem |
| `H3MV_BeatMultiAngleCutter` | Tier 0 | Generate schema-valid `video-layers-1` beat-synced cuts (`0–6f` crossfade) |
| `H3MV_MasterExport` | Tier 0 | One-click 24 fps CFR H.264 MP4 + exact-clock 24-bit PCM WAV master |

## HTTP Endpoints (`7 /h3mv/*` Routes)
- `GET /h3mv/health`
- `GET /h3mv/capabilities`
- `GET /h3mv/pose/list` · `POST /h3mv/pose/preview`
- `GET /h3mv/face/list` · `POST /h3mv/face/plan`
- `POST /h3mv/master/cut-plan`

See [`guide/music-video/README.md`](../../guide/music-video/README.md) for the complete music-video workflow guide.
