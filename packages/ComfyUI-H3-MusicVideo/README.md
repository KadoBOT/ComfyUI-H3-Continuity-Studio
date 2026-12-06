# ComfyUI-H3-MusicVideo

Companion open-source extension pack for **ComfyUI-H3-Continuity-Studio** focused on music-video production.

## Co-Installation & Isolation
- **Nodes:** Registered strictly under `H3MV_*` (category `"H3 Music Video"`). Zero collisions with `H3C_*` nodes.
- **Routes:** Registered strictly under `/h3mv/*` (`/h3mv/health`, `/h3mv/capabilities`). Zero collisions with `/h3c/*`.
- **Web UI:** Extension `h3mv.studio` plugs into `window.H3CStudioPlugins` (`registerCenterTab`, `registerInspectorMode`, `registerTimelineLane`, `registerPromptTemplate`) when Studio is in `workspace_mode: "music_video"`. Never patches `app.graphToPrompt`.

## Dependency Tiers
- **Tier 0 (Default — Core MV Studio):** Zero heavy ML weights required (`H3MV_BeatGrid`, `H3MV_LyricsTag`, Studio MV hooks).
- **Tier 1 (`stems`):** Audio stem separation & BPM analysis (`demucs`, `librosa`).
- **Tier 2 (`pose`):** Body & dance pose mapping (`controlnet_aux` / `DWPose` ONNX).
- **Tier 3 (`face`):** Dense facial landmark preview & expression driving (`mediapipe`, `opencv-python`, plus optional LivePortrait / Wan-Animate / LatentSync bridges).
