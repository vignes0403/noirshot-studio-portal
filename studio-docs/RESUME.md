# NOIRSHOT Studio — Production Baseline (Verified)
- **Last Update:** 2026-12-25 | Passes 5A–5D complete: 3 ROCm trainers live (`:8888` Unsloth, `:8889` Qwen3-TTS-FT, `:8890` ACE-Step 1.5, `jdupes` 15G→13G), 3 vetted FLUX 3 Klein LoRAs + `card.json` symlinked, Ollama idle/skipped
- **Image/Music Paths:** Weights `/mnt/ai_vault/models/{ComfyUI,pixal3d-cpp,ACE-Music-V1-Flash,u2net}` · Training `/mnt/ai_vault/training/{envs,base_weights,datasets,checkpoints,exports,cache}` · Images `/mnt/ai_data/outputs/images/{generated,edits}` · Bridge/Music `/media/vigneswaran-m/Shared1/{Music_Bank,Output,Edits}`
- **Folder Format:** `<slug>_<monDDYY>` (e.g. `verify-3d_dec1626`) · `/projects/latest` & `/favicon.ico` HTTP 200
- **Policy:** Single-GPU VRAM handoffs (`studio free|voice|3d|music|comfyui`), 15m auto-idle watchdogs (`:8188`, `:8777`, `:23765`), zero `/` bloat, Local Chat idle (`gemma4:26b` skipped)
- **Index (Read On Demand Only):** `/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md` (remote: `noirshot-studio-docs` private)
