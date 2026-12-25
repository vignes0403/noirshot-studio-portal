# NOIRSHOT Studio — Live State Index
- **Host:** `noirshot-ai` (LAN `192.168.1.14`) | Ubuntu 24.04.5 LTS (Core) / Windows 11 (Backup)
- **Compute:** Ryzen 7 5700X | 32 GB RAM | RX 9060 XT 16 GB VRAM (ROCm 7.14, PyTorch 2.15.0+rocm7.14)
- **Agents:** `opencode` (Primary core tasks) | `agy` / Gemini (Backup)
- **Last Updated:** 2026-12-25

## Quick Navigation Index
- **Sections:** [1. Paths](#1-paths-ground-truth) · [2. Models](#2-models-active-vs-retired) · [3. Work in Progress](#3-work-in-progress-active-branches) · [4. Completed](#4-completed-verified-milestones)
- **Branches:** [Phase 1: Studio Switching](branches/phase1-studio-switching.md) · [Phase 2: Chained Production](branches/phase2-chained-production.md) · [Branch Template](branches/_TEMPLATE.md)
- **Resume & Rules:** [RESUME.md](RESUME.md) · [AGENTS.md (Rulebook)](AGENTS.md) · [audit.sh](audit.sh)

---

## 1. Paths (Ground Truth)
| Component | Exact Path / Endpoint | Status |
| :--- | :--- | :--- |
| Root OS SSD | `/` (ext4 — OS, binaries, Ollama models; no large caches) | VERIFIED |
| AI Data Partition | `/mnt/ai_data` (ext4 — venvs, apps, active projects) | VERIFIED |
| AI Vault (Active Models) | `/mnt/ai_vault` (`/dev/sda3`, 351G ext4, 1% reserved — `models/` active weights; `training/{envs,base_weights,datasets,checkpoints,exports,cache}` 3-trainer layout; `exports/` holds curated LoRAs + `card.json`) | VERIFIED |
| Shared Bridge (NTFS) | `/media/vigneswaran-m/Shared1` (`/dev/sda2`, 120G NTFS3 rw — `Music_Bank`, `Output`, `Edits`, OBS clips; old `AI_Models/` pending manual delete) | VERIFIED |
| **Docs Repo Root** | `/home/vigneswaran-m/agent-workspace/studio-docs` (private remote: `https://github.com/vignes0403/noirshot-studio-docs.git`) | VERIFIED |
| **Master Index File** | `/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md` | VERIFIED |
| **Branches Folder** | `/home/vigneswaran-m/agent-workspace/studio-docs/branches/` | VERIFIED |
| **Quick Resume Pointer** | `/home/vigneswaran-m/agent-workspace/studio-docs/RESUME.md` (auto-loaded by `opencode`) | VERIFIED |
| **Global Agent Wiring** | `/home/vigneswaran-m/agent-workspace/studio-docs/AGENTS.md` (symlinked to `~/.config/opencode/` & `~/.gemini/`) · `~/.config/opencode/{opencode.jsonc,plugins/doc-audit.js}` | VERIFIED |
| **Docs Desktop Shortcut** | `/home/vigneswaran-m/Desktop/NOIRSHOT-Docs.desktop` (`open-docs.sh`) | VERIFIED |
| ComfyUI (Image + Music) | `/mnt/ai_data/environments/comfyui/app` · `http://127.0.0.1:8188` (`studio comfyui`, 15m auto-idle) · Workflows: `ubuntu-assistant/workflows/flux3_klein_{edit,t2i}_api.json` | VERIFIED |
| AssetFurnace (3D) | `/mnt/ai_data/apps/assetfurnace` · `http://127.0.0.1:8777` (`./lab`) · Blender 5.3.0 `/home/vigneswaran-m/Applications/blender-5.3.0-linux-x64/blender` | VERIFIED |
| Voice Studio (Qwen3-TTS) | `/mnt/ai_data/environments/qwen3-tts` · `/mnt/ai_data/agents/voice_studio.py` · Mic `plughw:1,0` · Port: `:7861` | VERIFIED |
| ACE Music V1 Flash (Music) | `~/.local/bin/acemusic` · `/mnt/ai_data/environments/acemusic` (324 MB base) · `/mnt/ai_data/apps/acemusic-cpp` (Vulkan) · `http://127.0.0.1:23765` · Out: `/media/vigneswaran-m/Shared1/Music_Bank` | VERIFIED |
| Ollama (Local LLM) | `http://127.0.0.1:11434` · repointed to `/mnt/ai_vault` (idle; `gemma4:26b` skipped in Pass 5A) | VERIFIED |
| Open WebUI | Docker `http://localhost:8080` (`192.168.1.14:8080`) | VERIFIED |
| n8n + Python Assistant | Docker `http://127.0.0.1:5678` · `/mnt/ai_data/agents/ubuntu-assistant` (`http://172.17.0.1:8000/assistant`) | VERIFIED |
| Studio Switcher Infra | `UNVERIFIED` (update path once infra flow finalizes) | UNVERIFIED |

## 2. Models (Active vs. Retired)
| Workload | Role | Active Model / Exact Vault Path |
| :--- | :--- | :--- |
| Image | Edit / T2I (Distilled) | `black-forest-labs/flux-3-image-klein-comfy` INT8 + `qwen3vl_4b_int8_convrot` + `qwen3.5_9b_flux3_prompt_upsampler_w4a8` + `flux2-vae` (`/mnt/ai_vault/models/ComfyUI/`, `loras/` ready) |
| 3D | Mesh / Matte / Detail | Pixal3D C++ (`/mnt/ai_vault/models/pixal3d-cpp/pixal3d-sv`) · BiRefNet-lite (`/mnt/ai_vault/models/u2net/birefnet-lite-lean.onnx`) · Real-ESRGAN (ready) |
| Voice | TTS / Cloning | Qwen3-TTS (`/mnt/ai_data/models/qwen3-tts/Qwen3-TTS-12Hz-1.7B-Base`, `vignes_ref.wav` verified) · Indic-Speak *(removed 2026-12-24)* |
| LLM (Local) | Everyday+Vision / Complex | `gemma4:26b-a4b-it-qat` (15 GB, 60.38 tok/s, 97% GPU / 3% CPU) · `qwen4:35b-a3b-q4_K_M` (36 GB, 34.96 tok/s, 4.42/5) |
| Music | Instrumental / Full Song | ACE Music V1 Flash (`--backend cpp --lm-backend cpp`, `Vulkan0` `RADV GFX1200`, `/mnt/ai_vault/models/ACE-Music-V1-Flash`) |
| LLM (Cloud) | Zero-VRAM Infra | OpenCode Free (`DeepSeek V4.1 Flash Free`, `Hy4 flash Free`) · OpenRouter (`$10` loaded, `$7` key cap, `1,000 :free/day`) |

- **Retired / Dropped (Do Not Re-Suggest):** SD.Next (`:7860`, app + venv + 30G `Shared1/AI_Models/SDNext` + Z-Image Turbo / Qwen Image 2.1 removed 2026-12-25), Chatterbox (venv + 3.0 GB NTFS removed), Indic-Speak (6.7G NTFS + scratch + API label removed 2026-12-24), TRELLIS2_HF (12K stub removed 2026-12-24), WAN 2.1/2.2 video blobs (deleted), FLUX.1-dev (removed), FLUX.2 Klein 4B (marked for removal), SkinTokens & TRELLIS.2 (skipped), Gemma 4 12B Q8 (excluded), `gpt-oss:20b` (removed), `qwen2.5:0.5b-instruct` (removed), Rofi (dropped).

## 3. Work in Progress (Active Branches)
| Branch Sheet | Scope | Status | Immediate Next Step |
| :--- | :--- | :--- | :--- |
| [phase1-studio-switching.md](branches/phase1-studio-switching.md) | Non-root GPU switching & desktop/menu launchers | IN PROGRESS | Record verified launcher paths/ports once infra flow completes |
| [phase2-chained-production.md](branches/phase2-chained-production.md) | Multi-step chained content pipelines (`n8n` + Python + tools) | PLANNED | Define first chained pipeline after Phase 1 switching stabilizes |

## 4. Completed (Verified Milestones)
- **2026-12-08 | 3D Pipeline:** AssetFurnace Pixal3D + BiRefNet-lite + Blender 5.3.0 verified (`output/finish/..._20k.glb` & transparent PNG render).
- **2026-12-09 | Local LLM + Diagnostics:** `gpt-oss:20b`, `qwen4:35b-a3b-q4_K_M`, Open WebUI, and n8n -> Python diagnostic pipeline verified end-to-end.
- **2026-12-11 | Image Lineup & Cleanup:** Z-Image Turbo & Qwen Image 2.1 Turbo cached on `Shared1/AI_Models/SDNext/Diffusers/`; 88 orphaned WAN blobs (55.04 GB) + Chatterbox NTFS (3.0 GB) cleared.
- **2026-12-13 | Documentation Flow:** Option B index + branches, Desktop shortcut, and global `opencode` + `agy` resume-first auto-audit verified at `/home/vigneswaran-m/agent-workspace/studio-docs`.

- **Master Studio Switcher:** `/home/vigneswaran-m/.local/bin/studio` (`image|voice|3d|music|llm|free|status|new`, non-root, `Shared1` pre-flight verified 2026-12-13, `music` added 2026-12-23)

- **Voice Cloning (Qwen3-TTS — COMPLETED 2026-12-13):** `Qwen/Qwen3-TTS-12Hz-1.7B-Base` at `/mnt/ai_data/models/qwen3-tts/Qwen3-TTS-12Hz-1.7B-Base`; reference clip `/mnt/ai_data/models/qwen3-tts/voice_refs/vignes_ref.wav` (10s, 24 kHz mono, -3 dB norm, peak 0.564); verified on RX 9060 XT (12.1s load, 10.16s clip in 33.85s); removed unused `custom_voice` from `Shared1`.

- **Voice Studio UI (`:7861` — COMPLETED 2026-12-13):** Upgraded `/mnt/ai_data/agents/voice_studio.py` with automatic RX 9060 XT VRAM hot-swapping between `Qwen3-TTS-12Hz-1.7B-Base` (English clone, `/mnt/ai_data/models/qwen3-tts`) and `Indic-Speak` (Tamil/Tanglish, `Shared1`). Verified 5.4s hot-load and 8.72s WAV render in UI.

- **Offline Subtitles (Whisper large-v3 — COMPLETED 2026-12-13):** `openai/whisper-large-v3` cached at `/mnt/ai_data/models/whisper-large-v3` via `/mnt/ai_data/agents/tamil_to_en_srt.py` (native ROCm `float16` + SDPA, `--num-beams 5`, `--offline` mode); verified 10s live Tamil mic input -> English `.srt` in 6.5s.

- **Phase 2 Chained Production & Control Plane (COMPLETED 2026-12-13):** Isolated 0-VRAM `/mnt/ai_data/environments/studio-control` (`studio control`) running FastAPI + Streamable HTTP MCP (`:8000/mcp`), serialized SQLite worker (`jobs.sqlite`), and Gradio Producer Board (`:7862`) with `[y/N]` approval gates, model pickers (`Z-Image Turbo` / `Qwen Image 2.1` / `gemma4` / `qwen4`), and single-take re-rolls. Verified `phase2-smoke` (`job_9a4221db84`) end-to-end with clean VRAM release (450.8 MB idle).

- **Mission Control Cockpit, Hardware Telemetry & Token Vault (COMPLETED 2026-12-14):** Deployed custom Obsidian/Electric-Blue SPA at `http://127.0.0.1:8000/ui/` (`web/{index.html,style.css,app.js}`), sub-ms `/diagnostics/live` stream (CPU/GPU/VRAM/GTT/temps + `drivetemp` SATA SSDs), per-stage/job timing in `jobs.sqlite`, `/usage` unified token tracker (Ollama, read-only `opencode.db`, OpenRouter, passive AGY), and `/catalog/live` (OpenRouter `:free` + `opencode v2.5.1`).
- **2026-12-15 | Mission Control & 3D Integration:** Added Workflow D (AssetFurnace 3D), Create Studio sub-tabs (Voice & Images, Tamil Dub, Video Generator, 3D Models), Speed/Balanced/Performance presets, 4 themes, 3 HiDPI charts + all-SSD thermals, full-height Local Chat, 07 // Quick Guide, and retired :7862 board.
- **2026-12-16 | Production Freeze & Full E2E Verification (`stable-baseline-dec1626`):** Retired local Video/GIF (moved online); fixed `/projects/latest` (HTTP 500) & `/favicon.ico` (HTTP 404); switched project folders to `<slug>_<monDDYY>` (e.g. `verify-3d_dec1626`); added Qwen3-TTS `x_vector_only` auto-fallback, `I2L_BLENDER` + `--skip-paint` for Blender 5.3.0 Linux/ROCm finishing, and restored Qwen Image 2.1 Turbo (`0` broken symlinks). Verified Local Chat, Voice+Image, 3D GLB, and offline Whisper Tamil Dub pre-flight.
- **2026-12-16 | Recommended & Optional Polish Applied:** Added cached `RealESRGAN_x4plus.pth` front-image pre-upscale before `Pixal3D`, 5-minute `SD.Next` warm-hold timer (auto-cancels on `studio free`), `vignes_ref.txt` sidecar loader for `Qwen3-TTS`, `f3d` native `.glb` viewer, and Blender 5.3.0 `BLENDER_EEVEE` + mipmap cache settings.
- **2026-12-17 | Efficiency & Cleanup Pass:** Added sysfs path caching + `0.35s` coalescing lock to `get_live_metrics()` and direct sysfs `get_vram_used_mb_fast()` (`0.44 ms`, no `amd-smi` subprocess); cached `/diagnostics/ssd-thermals` (`1.5s`), hoisted `/jobs/active-live` imports/regex, removed duplicate `run_local_llm()` & shadowed `get_storage_status()`, fixed stale Video guide table in `web/index.html`, and paused hidden/off-tab polling & canvas redraws in `web/app.js`.
- **2026-12-23 | ACE Music V1 Flash Integration:** Installed `acemusic 0.3.4` (`~/.local/bin/acemusic`), prebuilt Vulkan C++ workers (`/mnt/ai_data/apps/acemusic-cpp`), and lightweight base Python venv (`/mnt/ai_data/environments/acemusic`, 324 MB, zero ROCm/PyTorch bloat) with all weights + GGUFs on `Shared1/AI_Models/ACE-Music-V1-Flash` and outputs in `Shared1/Music_Bank`. Verified 30s 48 kHz `.flac` on `Vulkan0 (RADV GFX1200)` in `24.69s` (`10.98 GiB` VRAM, `0.81 GiB` GTT), integrated `studio music`/`studio free` (`:23765`), Portal Apps dock, 4th Create Studio tab (`Music & Riffs`), and `jobs.sqlite`/`worker.py` `music` queue workflow (Home & Jobs `Preview`, `Folder`, `Quick Create`, and `Open Output Folder`).
- **2026-12-24 | Pass 1–2 Cleanup & `AI_Models` Unification:**
  - **Pass 1:** `ollama.service` confirmed disabled/inactive (backup + empty `/mnt/ai_data/models/ollama` retained); removed `Indic-Speak` (6.7G), `TRELLIS2_HF` (12K), and scratch artifacts (~3.9M); removed dead `Indic-Speak` label from live `api.py` and synced `acemusic` wiring into `noirshot-studio-portal` (commit `2ee5637`, unpushed); skipped `source.post.bin` (219M, hardlinked `nlink=3`).
  - **Pass 2:** Unified `Shared1/AI-Models` into `Shared1/AI_Models` (`SDNext` + `ACE-Music-V1-Flash`) and updated all config/code/doc references (`sdnext`, `acemusic`, `ubuntu-assistant`, `~/.local/bin/studio`, `noirshot-studio-portal`, `studio-docs`).
  - **Pending sync:** 2026-12-22 Ollama-idle code changes (`chat_store.py`, `planner.py`, and idle-LLM hunks in `api.py`, `studio_tools.py`, `web/index.html`, `web/app.js`, plus `~/.local/bin/studio`) remain live in `ubuntu-assistant` only and are queued for a separate clean commit in `noirshot-studio-portal`.
  - **Queued next:** Pass 3 (ROCm/venv single-arch `gfx1200` migration check); Tamil voice cloning deferred.
- **2026-12-25 | Pass 2B Music Stack Consolidation (ComfyUI + Matchering + Choice A):**
  - **ComfyUI v0.50.0 (ROCm 10.2.0 `gfx1200`):** Flow B (`Flash+YuE2` BF16) primary for solo creator (per 2026-09-16 waiver in `yue2__MODEL_LICENSE`); Flow A (`Flash` BF16 + `VAEDecodeAudioTiled` 64/16) commercial backup; ACE-Step 1.5 XL Base installed for editing/LoRA.
  - **Choice A Cleanup:** Deleted 5 redundant files (`19,024,292,627` bytes / ~17.72 GiB: `ace_music_v1_flash_int8_convrot.safetensors`, `yue2_3b_int8_convrot.safetensors`, `ACE-Music-V1-Flash/{dit,decoder}/weights.safetensors`, `gguf/lm-Q4_K_M.gguf`); `Shared1` now 94G used / 384G avail.
  - **Matchering 2.0.6 & Workflows:** Isolated CPU-only venv + CLI at `/mnt/ai_data/environments/matchering/` (`venv/` 595M, `master.py` verified via 4.99s smoke test -> 16/24-bit WAV); `~/.local/bin/acemusic separate` verified available; saved `flowB_primary_flash_yue2_bf16.json` and `flowA_commercial_flash_bf16.json` in `/mnt/ai_data/environments/comfyui/app/user/default/workflows/`.
- **2026-12-25 | Pass 3B+3C Portal & CLI Wiring (ComfyUI + Matchering 2.0 + Stem Separation):**
  - **CLI & Fixes (`~/.local/bin/studio`):** Added `comfyui` (`:8188`, ROCm, `--reserve-vram 3 --use-pytorch-cross-attention --disable-auto-launch`), `comfyui-stop`, and ComfyUI stop in `free_gpu()`; switched `control` & `comfyui` to `setsid ... </dev/null >>log 2>&1 &` and added `|| true` to `unload_ollama()` for disabled Ollama.
  - **Backend & Portal UI:** Wired `/comfyui/{status,launch,stop,free-vram,workflows}`, `/music/{master,separate}` (strict `ALLOWED_MEDIA_ROOTS`, `jobs.sqlite` queue, zero `shell=True`), extended `/music/library` + `/music/file` (`Music_Bank`, `comfyui/`, `mastered/`, `stems/`), updated `music_models` in `/models`, and added ComfyUI card, workflow quick-cards, Matchering 2.0 form, Stem Separation form, shared `<datalist>`, and source tags in `#gen-pane-music` (legacy ACE Music `:23765` preserved).
  - **Mirror Sync:** Committed Dec 22 Ollama-idle baseline to `noirshot-studio-portal` (`709e198`, 0 stale refs), followed by Pass 3B+3C sync.
- **2026-12-25 | Pass 3D Final Music Pipeline Freeze:**
  - **Architecture:** Created `/mnt/ai_data/outputs/music/{references,mastered,stems,vocals,releases}` and `workflows_manifest.json` (`Flow B` primary → `Flow A` commercial backup → `ACE-Step 1.5 XL Base` editing/LoRA).
  - **CLI & Backend:** ComfyUI `--reserve-vram 2`, added `studio sync`, 15-min ComfyUI auto-idle watchdog (`GET /queue`), CPU daemon-thread bypass for `music_master` (`CPU_WORKFLOWS`), Pre-EQ (`highpass=f=30`, `treble=g=-2.5:f=4500`) + `ebur128` LUFS/dBTP + `.meta.json` sidecar in `run_matchering()`, `GET /music/references`, and stem guard (stops `:8188` first; ensures `:23765` online because `acemusic separate` auto-bootstraps Python 3.14 + ROCm vLLM on `/` if offline).
  - **UI:** Manifest-ordered quick-cards with `Copy` & `Launch & Open`, `STUDIO MODE` updated (`48 kHz BF16 Flow B`), dedicated `#music-reference-paths` datalist, auto-fill output name + Flow A treble auto-check, LUFS/dBTP readout, and level-matched A/B toggle (`Match Volume`).
- **2026-12-25 | Pass 4A+4B Retire SD.Next + FLUX 3 Image Klein + 5-Tab Image Studio:**
  - **Cleanup & Weights (4A):** Removed SD.Next (`:7860`, 19G `du`/3G net `/mnt/ai_data` + 30G `Shared1`), `~/klein-monitor`, and 20 old `.backups`; verified `torch 2.15.0+rocm10.2.0`/`comfy-kitchen 0.2.45` (`comfyui`) & `qwen3-tts` intact; downloaded lean FLUX 3 Image Klein Distilled INT8 + `qwen3vl_4b_int8_convrot` + `qwen3.5_9b_flux3_prompt_upsampler_w4a8` + `flux2-vae` + `licenses/flux3_klein__LICENSE` (`Shared1/AI_Models/ComfyUI/`, 16.5 GiB). Edit API smoke test passed in `39.35s` (`15358.8 MiB` peak VRAM, native ROCm `asym_w4a8_int8`).
  - **T2I, Backend & 5-Tab UI (4B):** Added `workflows/flux3_klein_t2i_api.json` (smoke test `54.62s`, `14802.0 MiB` peak VRAM, `mtp: "off"`, LoRA guard); extended `studio sync` allowlist (`diagnostics.py`, `flux3_klein_{edit,t2i}_api.json`); added `/images/{loras,library,file,datasets,upload,batch,edit}` + `/trainer/{status,launch,stop}` (`jobs.sqlite` queue, strict `ALLOWED_IMAGE_ROOT` checks); split Create Studio into 5 tabs (`Voice`, `Image Studio`, `Tamil → English Dub`, `3D Models`, `Music & Riffs`) with training-first datasets/captions/LoRA UI, zero stale `SD.Next`/`Qwen 2.1`/`Z-Image`/`WAN 2.2` strings.
- **2026-12-25 | AI Vault Model Migration (`sda3`, 357G ext4, 1% reserved):** Repointed ComfyUI (`extra_model_paths.yaml`), ACE Music (`~/.config/acemusic/settings.json`), AssetFurnace (`output/.models-folder`), `studio` CLI (`check_vault` + dual mount status), `studio_tools.py`, `diagnostics.py`, `api.py`, `web/{index.html,app.js}`, and `voice_studio.py` from `Shared1/AI_Models/` to `/mnt/ai_vault/models/`. Preserved all `Shared1` media-bridge paths (`Music_Bank`, `Output`, `Edits`, OBS clip scanner, `worker.py:354`) and left old `Shared1/AI_Models/` intact for manual deletion. Smoke-tested Portal `:8000`, ComfyUI `:8188`, AssetFurnace `:8777`, and ACE Music `:23765` (all passed; ended idle via `studio free`).
- **2026-12-25 | Portal UI Streamline, 3-Trainer Vault Registry & Pass 3E:** Removed `Create Studio` umbrella tab and 3-tier `STUDIO MODE` / `Speed` preset; promoted `Image` (default view), `Voice` (inline `Voiceover | Tamil → English Dub` sub-switcher), `3D`, and `Music` directly into the left sidebar with a compact header 2-way toggle (`Balanced` default | `Performance`) and legacy `"speed"` → `"balanced"` normalization. Registered all 3 lazy-install trainers (`unsloth` `:8888`, `qwen3-tts-ft`, `acestep-train`) in `TRAINERS` under `/mnt/ai_vault/training/{envs,base_weights,datasets/{images,voice,music},checkpoints/{images,voice,music},cache/{hf,uv}}` (Image datasets moved to `datasets/images/`; `HF_HOME` & `UV_CACHE_DIR` pinned off `/`). Pass 3E 15m auto-idle watchdog (`:8777`, `:23765`, `/diagnostics/dock` telemetry) verified live.
- **2026-12-25 | Passes 5A–5D (3 ROCm Trainers + LoRA Exports + `jdupes`):**
  - **5A (Ollama/Docs):** Ollama repointed to `/mnt/ai_vault` (`gemma4:26b` skipped; Local Chat stays idle); private `noirshot-studio-docs` remote linked.
  - **5B (Unsloth `:8888` + FLUX 3 Base + LoRAs):** Installed Unsloth Studio (`2026.12.16`, Python `3.13.18`, `torch 2.11.0+rocm7.13.0`, `HIP 7.13.99004`, `llama.cpp` ROCm) at `/mnt/ai_vault/training/envs/unsloth` (zero `~/.unsloth` writes); downloaded `flux3-image-klein-base-bf16.safetensors` (`11G`) to `base_weights/flux3_klein_base/diffusion_models/`; wrote `card.json` + flat symlinks for `flux3_{truerelight,consistency,outpaint}.safetensors` from `exports/images/flux3_klein/` into `ComfyUI/loras/` (`GET /images/loras` verified); `:8888` launch/stop HTTP 200 verified.
  - **5C (Qwen3-TTS-FT `:8889`):** Installed `mozi1924/Qwen3-TTS-EasyFinetuning` (Python `3.12.3`, `torch/torchaudio 2.11.0+rocm7.13.0`, `transformers==4.57.3`, `qwen-tts==0.1.1`, `qwen-asr==0.0.6 --no-deps`, `gradio==6.17.3`) at `/mnt/ai_vault/training/envs/qwen3-tts-ft`; patched all 5 `app/src/` files `flash_attention_2` → `sdpa` & `webui.py` `127.0.0.1:8889`; reused `/mnt/ai_data/models/qwen3-tts/Qwen3-TTS-12Hz-1.7B-Base`; `:8889` launch/stop HTTP 200 verified.
  - **5D (ACE-Step 1.5 `:8890` + UI + `jdupes`):** Installed `ACE-Step/ACE-Step-1.5` (Python `3.12.3`, `torch/torchaudio 2.11.0+rocm7.13.0`, `torchvision 0.26.0+rocm7.13.0`, `gradio==6.2.0`, `ACESTEP_LM_BACKEND=pt`, `CHECK_UPDATE=false`, CPU offload, no `HSA_OVERRIDE_GFX_VERSION`) at `/mnt/ai_vault/training/envs/acestep-train`; downloaded main bundle (`9.4G`) to `base_weights/acestep_15` (`app/checkpoints` symlinked); added Voice (`:8889`) & Music (`:8890`) Launch/Stop/Open Trainer cards in `web/{index.html,app.js}`; `:8890` launch/stop HTTP 200 verified; `jdupes -rL` reduced `training/envs/` `15G` → `13G` (`2 GiB` saved); all 5 venvs `torch` + `HIP` + `is_available: True` intact; `/` (`62G`) and `/mnt/ai_data` (`48G`) unchanged.
