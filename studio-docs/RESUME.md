# NOIRSHOT Studio — Production Baseline (Verified)
- **Last Update:** 2026-12-25 | Streamlined Portal (direct `Image`/`Voice`/`3D`/`Music` sidebar, 2-mode `Balanced`/`Performance` header toggle), 3-trainer vault registry (`/mnt/ai_vault/training/`), & Pass 3E 15m auto-idle watchdog
- **Image/Music Paths:** Weights `/mnt/ai_vault/models/{ComfyUI,pixal3d-cpp,ACE-Music-V1-Flash,u2net}` · Training `/mnt/ai_vault/training/{envs/{unsloth,qwen3-tts-ft,acestep-train},base_weights,datasets/{images,voice,music},checkpoints/{images,voice,music},cache/{hf,uv}}` · Images `/mnt/ai_data/outputs/images/{generated,edits}` · Bridge/Music `/media/vigneswaran-m/Shared1/{Music_Bank,Output,Edits}`
- **Folder Format:** `<slug>_<monDDYY>` (e.g. `verify-3d_dec1626`) · `/projects/latest` & `/favicon.ico` HTTP 200
- **Policy:** Production baseline — single-GPU VRAM handoffs (`studio free|voice|3d|music|comfyui`), 15m auto-idle watchdogs (`:8188`, `:8777`, `:23765`), and zero `/` bloat
- **Index (Read On Demand Only):** `/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md`
