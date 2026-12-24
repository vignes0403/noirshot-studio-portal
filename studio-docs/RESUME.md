# NOIRSHOT Studio — Production Baseline (Verified)
- **Last Update:** 2026-12-25 | Pass 3B+3C complete: ComfyUI (:8188), Matchering 2.0, and stem separation wired into `studio` CLI, backend & portal UI; Dec 22 idle state synced (`709e198`) (Pass 3 ROCm `gfx1200` next)
- **Music Paths:** Weights `/media/vigneswaran-m/Shared1/AI_Models/{ComfyUI/checkpoints,ACE-Music-V1-Flash}` · Outputs `/media/vigneswaran-m/Shared1/Music_Bank` · Mastering `/mnt/ai_data/environments/matchering/`
- **Folder Format:** `<slug>_<monDDYY>` (e.g. `verify-3d_dec1626`) · `/projects/latest` & `/favicon.ico` HTTP 200
- **Policy:** Production baseline — keep single-GPU VRAM handoffs (`studio free|image|voice|3d|music`) and zero `/` bloat
- **Index (Read On Demand Only):** `/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md`
