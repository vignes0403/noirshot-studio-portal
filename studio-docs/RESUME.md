# NOIRSHOT Studio — Production Baseline (Verified)
- **Last Update:** 2026-12-25 | Pass 3D frozen: music pipeline complete (`workflows_manifest.json`, Pre-EQ + LUFS + level-matched A/B, CPU bypass, 15m ComfyUI auto-idle, `studio sync`) (Pass 3 ROCm `gfx1200` next)
- **Music Paths:** Weights `/media/vigneswaran-m/Shared1/AI_Models/{ComfyUI/checkpoints,ACE-Music-V1-Flash}` · Outputs `/media/vigneswaran-m/Shared1/Music_Bank` · Mastering `/mnt/ai_data/environments/matchering/`
- **Folder Format:** `<slug>_<monDDYY>` (e.g. `verify-3d_dec1626`) · `/projects/latest` & `/favicon.ico` HTTP 200
- **Policy:** Production baseline — keep single-GPU VRAM handoffs (`studio free|image|voice|3d|music`) and zero `/` bloat
- **Index (Read On Demand Only):** `/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md`
