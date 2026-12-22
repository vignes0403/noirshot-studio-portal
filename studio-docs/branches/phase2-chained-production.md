# Branch: Phase 2 — Chained Production Automation (Frozen Baseline)
- **Status:** COMPLETED (PRODUCTION FREEZE)
- **Owner Agent:** `opencode` (backup: `agy`)
- **Last Updated:** 2026-12-16

## 1. Entry Points & Paths
- **Control Plane & Portal (0-VRAM):** `/mnt/ai_data/environments/studio-control` (`studio control` / `studio control-stop`) -> `http://127.0.0.1:8000/ui/` (`:7862` legacy board retired)
- **API + Streamable HTTP MCP:** `/mnt/ai_data/agents/ubuntu-assistant/tools/api.py` (`/health`, `/mcp`, `/jobs`, `/projects/latest`, `/3d/status`, `/diagnostics/live`, `/reason`)
- **Job DB & Worker:** `/mnt/ai_data/agents/ubuntu-assistant/jobs.sqlite` (WAL + auto-checkpoint) + `tools/worker.py` (serialized single-GPU runner)
- **Batch Helpers:** `/mnt/ai_data/agents/qwen_tts_batch.py` (auto `x_vector_only` fallback), `/mnt/ai_data/agents/tamil_to_en_srt.py` (offline Whisper `large-v3`)
- **3D Pipeline:** `/mnt/ai_data/apps/assetfurnace` (`Pixal3D SV` + `BiRefNet-lite` + Blender 5.3.0 via `I2L_BLENDER` & `--skip-paint`)
- **Project Output Root:** `/mnt/ai_data/outputs/projects/<slug>_<monDDYY>/{voice,images,subtitles,3d,notes}` (`latest` symlink)

## 2. Active Local Workflows (Video & GIF Retired -> Online)
- [x] **Local Chat:** Ollama `gemma4:26b-a4b-it-qat` & `qwen4:35b-a3b-q4_K_M`
- [x] **Voice & Images:** `Qwen3-TTS` (`-14 LUFS` master) + `Z-Image-Turbo` & `Qwen Image 2.1 Turbo` (`0` broken symlinks)
- [x] **3D Models:** `Pixal3D SV` + `BiRefNet` + Blender 5.3.0 Finish (`--skip-paint` keeps Pixel Match on Linux/ROCm) -> `.glb`
- [x] **Tamil -> English Dub:** Offline `Whisper large-v3` -> `.en.srt` / `.noirshot.ass` + `Qwen3-TTS` dub

## 3. Guardrails & Policy
- **Production freeze:** No experimental model installs or portal rewrites.
- **16 GB RX 9060 XT safety:** Keep `Confirm Before Running` checked and run `studio free` between/after sessions.

## 4. Verification Proof (2026-12-16)
- **Local Chat:** `gemma4:26b-a4b-it-qat` verified (`11.9s`).
- **Voice + Image:** `verify-av_dec1626_2` completed (`163.95s`, 2 WAVs + `still_001.png`).
- **3D Model:** `verify-3d_dec1626` completed (`520.04s`, `still_001_raw.glb` 32.13 MB -> `still_001_5k.glb` 1.05 MB).
- **Storage & Health:** All portal endpoints `HTTP 200`; `Qwen Image 2.1 Turbo` restored (`0` broken symlinks); VRAM returns `< 1 GiB` via `studio free`.
