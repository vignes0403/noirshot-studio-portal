from contextlib import asynccontextmanager
from datetime import datetime
import os
import re
import threading
import time
from typing import Any, Literal

from pathlib import Path
from urllib.parse import quote
import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastmcp import FastMCP
from pydantic import BaseModel, Field

from tools.assistant import process_instruction
from tools.diagnostics import TOOLS as DIAG_TOOLS, run_diagnostic
from tools.jobs_db import (
    claim_next_queued_job,
    create_job,
    finish_job,
    get_job,
    init_db,
    list_jobs,
    record_stage,
    set_job_approval,
)
from tools.studio_tools import (
    ACEMUSIC_OUT_DIR,
    IMAGE_MODEL_PRESETS,
    LLM_MODEL_PRESETS,
    ensure_project_dir,
    normalize_studio_profile,
    run_local_llm,
    sanitize_slug,
    studio_free,
    validate_media_input,
)
from tools.studio_tools import (
    ALLOWED_IMAGE_ROOT,
    IMAGES_DATASETS_DIR,
    IMAGES_EDITS_DIR,
    IMAGES_EDITS_INPUTS_DIR,
    IMAGES_GENERATED_DIR,
    MUSIC_MASTERED_DIR,
    MUSIC_STEMS_DIR,
    TRAINER_DATASETS_DIR,
    _DATASET_IMG_EXTS,
    _safe_dataset_name,
    _safe_image_basename,
    create_dataset,
    free_comfyui_vram,
    generate_music_track,
    get_assetfurnace_status,
    get_comfyui_status,
    get_dataset,
    get_music_status,
    get_trainer_status,
    get_watchdog_telemetry,
    launch_assetfurnace_ui,
    launch_comfyui,
    launch_music_ui,
    launch_trainer,
    list_assetfurnace_library,
    list_comfyui_workflows,
    list_datasets,
    list_image_library,
    list_image_loras,
    list_music_library,
    list_music_references,
    resolve_assetfurnace_file,
    resolve_image_file,
    resolve_music_file,
    save_dataset_caption,
    start_comfyui_idle_watchdog,
    start_studio_idle_watchdog,
    stop_comfyui,
    stop_comfyui_idle_watchdog,
    stop_studio_idle_watchdog,
    stop_trainer,
    touch_service_activity,
)
from tools.catalog import get_live_catalog
from tools.chat_store import compress_thread_to_memory, create_project, create_thread, get_thread_messages, list_projects, list_threads, send_chat_turn, update_project_memory
from tools.usage_stats import get_all_usage_stats
from tools.worker import get_worker_control_state, start_cpu_job_thread, start_worker, stop_worker

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_LOG_NOISE_TOKENS = (
    "/jobs/active-live",
    "/diagnostics/",
    "GET /jobs",
    "GET /health",
    "GET /projects/latest",
)
_SSD_THERMALS_LOCK = threading.Lock()
_SSD_THERMALS_CACHE: tuple[float, dict[str, Any]] | None = None
_SSD_THERMALS_TTL_S = 1.5

mcp = FastMCP("NOIRSHOT Studio Control")


@mcp.tool()
def get_studio_diagnostics(checks: list[str] | None = None) -> dict[str, Any]:
    """Run allowlisted read-only workstation diagnostics (gpu, memory, cpu, disk, ollama, docker)."""
    selected = checks or ["gpu", "memory", "disk", "ollama"]
    out = {}
    for name in selected:
        out[name] = run_diagnostic(name) if name in DIAG_TOOLS else {"error": "Diagnostic not permitted"}
    return out


@mcp.tool()
def get_studio_overview() -> dict[str, Any]:
    """Return full workstation health: CPU %, RAM, GPU/VRAM, CPU/GPU/SSD temps, fan RPMs, drives, storage, Ollama, Docker, and ports."""
    return run_diagnostic("overview")


@mcp.tool()
def get_token_usage() -> dict[str, Any]:
    """Return unified token and credit stats across local Ollama, OpenCode, OpenRouter, and Google AGY (passive)."""
    return get_all_usage_stats()


@mcp.tool()
def list_available_models() -> dict[str, Any]:
    """List verified local image, voice, subtitle, and LLM models available for NOIRSHOT jobs."""
    return {
        "image_models": IMAGE_MODEL_PRESETS,
        "llm_models": LLM_MODEL_PRESETS,
        "voice_models": {
            "English Clone": "Qwen3-TTS-12Hz-1.7B-Base",
        },
        "subtitle_model": "openai/whisper-large-v3 (ROCm offline)",
        "music_models": {
            "Flow B: Flash + YuE2 BF16 (Primary)": "ComfyUI v0.50.0 (:8188, solo creator waiver in yue2__MODEL_LICENSE)",
            "Flow A: Flash BF16 (Commercial Backup)": "ComfyUI v0.50.0 (:8188, VAEDecodeAudioTiled 64/16)",
            "ACE-Step 1.5 XL Base": "ComfyUI v0.50.0 (:8188, editing / LoRA)",
            "ACE Music V1 Flash (Legacy)": "Vulkan C++ (:23765, /mnt/ai_vault/models/ACE-Music-V1-Flash)",
        },
    }


@mcp.tool()
def list_studio_jobs(limit: int = 15) -> list[dict[str, Any]]:
    """List recent NOIRSHOT studio pipeline jobs and stage checkpoints."""
    return list_jobs(limit=limit)


@mcp.tool()
def get_studio_job(job_id: str) -> dict[str, Any]:
    """Fetch full status, stage VRAM telemetry, and output paths for one job."""
    job = get_job(job_id)
    if not job:
        return {"error": f"Job not found: {job_id}"}
    return job


@mcp.tool()
def submit_script_to_assets_job(
    project_slug: str,
    script_lines: list[str] | None = None,
    still_prompts: list[str] | None = None,
    language: str = "English",
    image_model: str = "FLUX 3 Image Klein (ComfyUI)",
    steps: int = 16,
    cfg_scale: float = 1.0,
) -> dict[str, Any]:
    """Queue a Script -> Qwen3-TTS Voice job (stills retired pending Pass 4B ComfyUI FLUX 3 Klein wiring)."""
    if not script_lines and not still_prompts:
        return {"error": "Provide at least one script line or still prompt"}
    slug = sanitize_slug(project_slug)
    proj_dir = ensure_project_dir(slug)
    return create_job(
        workflow="script_to_assets",
        project_slug=slug,
        project_dir=str(proj_dir),
        payload={
            "script_lines": script_lines or [],
            "still_prompts": still_prompts or [],
            "language": language,
            "image_model": image_model,
            "steps": int(steps),
            "cfg_scale": float(cfg_scale),
        },
        require_approval=True,
    )


@mcp.tool()
def submit_tamil_dub_job(
    project_slug: str,
    input_media: str,
    synthesize_dub: bool = True,
) -> dict[str, Any]:
    """Queue a Tamil OBS Video -> Whisper SRT -> ASS -> Qwen3-TTS Dub job (requires human approval)."""
    validated = validate_media_input(input_media)
    slug = sanitize_slug(project_slug)
    proj_dir = ensure_project_dir(slug)
    return create_job(
        workflow="tamil_video_to_dub",
        project_slug=slug,
        project_dir=str(proj_dir),
        payload={
            "input_media": str(validated),
            "offline": True,
            "num_beams": 5,
            "synthesize_dub": bool(synthesize_dub),
        },
        require_approval=True,
    )


mcp_app = mcp.http_app(path="/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    start_worker()
    start_comfyui_idle_watchdog()
    start_studio_idle_watchdog()
    mcp_lifespan = getattr(mcp_app, "lifespan", None)
    try:
        if mcp_lifespan is not None:
            async with mcp_lifespan(app):
                yield
        else:
            yield
    finally:
        stop_studio_idle_watchdog()
        stop_comfyui_idle_watchdog()
        stop_worker()


app = FastAPI(title="NOIRSHOT Studio Control API", lifespan=lifespan)
app.mount("/mcp", mcp_app)


@app.middleware("http")
async def _watchdog_activity_middleware(request, call_next):
    path = request.url.path or ""
    if path.startswith("/3d/"):
        touch_service_activity("assetfurnace")
    elif path.startswith("/music/"):
        touch_service_activity("acemusic")
    return await call_next(request)


class InstructionRequest(BaseModel):
    instruction: str


class MusicGenerateRequest(BaseModel):
    prompt: str
    track_name: str = "noirshot-track"
    duration: int = 30
    format: Literal["flac", "wav", "mp3"] = "flac"
    instrumental: bool = True


class MusicMasterRequest(BaseModel):
    target_path: str
    reference_path: str
    out_name: str = "mastered"
    highpass: bool = False
    tame_treble: bool = False


class MusicSeparateRequest(BaseModel):
    song_path: str
    format: Literal["flac", "wav"] = "flac"


class CreateDatasetRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class SaveCaptionRequest(BaseModel):
    filename: str
    caption: str = ""


class ImageBatchRequest(BaseModel):
    prompts: list[str]
    slug: str = "flux3-batch"
    variations: int = 1
    width: int = 1024
    height: int = 1024
    seed: int = -1
    steps: int = 16
    upsampler: bool = True
    lora_name: str = ""
    lora_strength: float = 0.0
    require_approval: bool = False


class ImageEditRequest(BaseModel):
    input_image: str
    prompt: str
    output_name: str = "flux3-edit"
    width: int = 1024
    height: int = 1024
    seed: int = -1
    steps: int = 16
    upsampler: bool = True
    lora_name: str = ""
    lora_strength: float = 0.0
    require_approval: bool = False


class CreateJobRequest(BaseModel):
    workflow: Literal["script_to_assets", "tamil_video_to_dub", "image_or_prompt_to_3d", "image_batch", "image_edit", "music", "music_master", "music_stems"]
    project_slug: str = Field(..., min_length=1, max_length=60)
    payload: dict[str, Any]
    require_approval: bool = True


class ApprovalRequest(BaseModel):
    approved: bool = True
    actor: str = "user"


@app.get("/health")
def health():
    return {"status": "online", "mcp_endpoint": "/mcp"}


DIAG_TOOLS = set(DIAG_TOOLS) | {"storage", "dock"}

@app.get("/diagnostics/{name}")
def diagnostic_endpoint(name: str):
    if name == "ssd-thermals":
        return _collect_all_ssd_thermals()
    if name not in DIAG_TOOLS:
        raise HTTPException(status_code=400, detail="Diagnostic not permitted")
    data = run_diagnostic(name)
    if name == "dock" and isinstance(data, dict):
        wd = get_watchdog_telemetry()
        data["watchdog"] = wd
        svcs = data.get("services") or []
        name_to_key = {"AssetFurnace": "assetfurnace", "ACE Music": "acemusic"}
        for svc in svcs:
            wkey = name_to_key.get(svc.get("name"))
            if wkey and wkey in wd.get("services", {}):
                wstate = wd["services"][wkey]
                svc["idle_sec"] = wstate["idle_sec"]
                svc["auto_stop_in_sec"] = wstate["auto_stop_in_sec"]
    return data


@app.post("/assistant")
def assistant(request: InstructionRequest):
    if not request.instruction.strip():
        raise HTTPException(status_code=400, detail="Instruction cannot be empty")
    if len(request.instruction) > 8000:
        raise HTTPException(status_code=400, detail="Instruction too long")
    try:
        return process_instruction(request.instruction)
    except Exception:
        raise HTTPException(status_code=500, detail="Assistant processing failed")


@app.post("/studio/free")
def api_studio_free():
    return studio_free()


@app.get("/3d/status")
def api_3d_status():
    return get_assetfurnace_status()


@app.post("/3d/launch")
def api_3d_launch():
    try:
        return launch_assetfurnace_ui()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/music/status")
def api_music_status():
    return get_music_status()


@app.post("/music/launch")
def api_music_launch():
    try:
        return launch_music_ui()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/comfyui/status")
def api_comfyui_status():
    return get_comfyui_status()


@app.post("/comfyui/launch")
def api_comfyui_launch():
    try:
        return launch_comfyui()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/comfyui/stop")
def api_comfyui_stop():
    return stop_comfyui()


@app.post("/comfyui/free-vram")
def api_comfyui_free_vram():
    try:
        return free_comfyui_vram()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/comfyui/workflows")
def api_comfyui_workflows():
    return list_comfyui_workflows()


@app.get("/images/loras")
def api_images_loras():
    return {"items": list_image_loras()}


@app.get("/images/library")
def api_images_library(limit: int = 30):
    return {"items": list_image_library(limit=limit)}


@app.get("/images/file")
def api_images_file(path: str):
    try:
        target = resolve_image_file(path)
    except PermissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Image file not found")
    return FileResponse(str(target), filename=target.name)


@app.get("/images/datasets")
def api_images_list_datasets():
    return {"items": list_datasets()}


@app.post("/images/datasets")
def api_images_create_dataset(req: CreateDatasetRequest):
    try:
        return create_dataset(req.name)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/images/datasets/{name}")
def api_images_get_dataset(name: str):
    try:
        return get_dataset(name)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/images/datasets/{name}/upload")
async def api_images_upload_dataset(name: str, files: list[UploadFile] = File(...)):
    try:
        safe_ds = _safe_dataset_name(name)
        ds_dir = (IMAGES_DATASETS_DIR / safe_ds).resolve()
        if not ds_dir.is_relative_to(IMAGES_DATASETS_DIR.resolve()):
            raise HTTPException(status_code=400, detail="Invalid dataset path")
        ds_dir.mkdir(parents=True, exist_ok=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    saved: list[str] = []
    for uf in files:
        if not uf.filename:
            continue
        try:
            safe_fn = _safe_image_basename(uf.filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        dst = (ds_dir / safe_fn).resolve()
        if not dst.is_relative_to(ds_dir):
            raise HTTPException(status_code=400, detail="Invalid filename")
        data = await uf.read()
        if len(data) > 40 * 1024 * 1024:
            raise HTTPException(status_code=400, detail=f"File too large (>40MB): {safe_fn}")
        dst.write_bytes(data)
        saved.append(safe_fn)
    if not saved:
        raise HTTPException(status_code=400, detail="No valid image files uploaded")
    return {"ok": True, "uploaded": saved, "dataset": get_dataset(safe_ds)}


@app.post("/images/datasets/{name}/caption")
def api_images_save_caption(name: str, req: SaveCaptionRequest):
    try:
        return save_dataset_caption(name, req.filename, req.caption)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/images/upload")
async def api_images_upload_input(file: UploadFile = File(...)):
    import uuid
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")
    try:
        safe_fn = _safe_image_basename(file.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    IMAGES_EDITS_INPUTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = Path(safe_fn).stem
    ext = Path(safe_fn).suffix.lower()
    out_name = f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
    dst = (IMAGES_EDITS_INPUTS_DIR / out_name).resolve()
    if not dst.is_relative_to(IMAGES_EDITS_INPUTS_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Invalid upload path")
    data = await file.read()
    if len(data) > 40 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (>40MB)")
    dst.write_bytes(data)
    rel = dst.relative_to(ALLOWED_IMAGE_ROOT).as_posix()
    return {"ok": True, "filename": out_name, "path": str(dst), "rel_path": rel, "url": f"/images/file?path={quote(rel)}"}


@app.post("/images/batch")
def api_images_batch(req: ImageBatchRequest):
    clean_prompts = [p.strip() for p in (req.prompts or []) if p and p.strip()]
    if not clean_prompts:
        raise HTTPException(status_code=400, detail="Provide at least one prompt")
    slug = sanitize_slug(req.slug or "flux3-batch")
    IMAGES_GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    return create_job(
        workflow="image_batch",
        project_slug=slug,
        project_dir=str(IMAGES_GENERATED_DIR),
        payload={
            "prompts": clean_prompts,
            "slug": slug,
            "variations": max(1, min(int(req.variations or 1), 4)),
            "width": int(req.width or 1024),
            "height": int(req.height or 1024),
            "seed": int(req.seed if req.seed is not None else -1),
            "steps": int(req.steps or 16),
            "upsampler": bool(req.upsampler),
            "lora_name": str(req.lora_name or ""),
            "lora_strength": float(req.lora_strength or 0.0),
        },
        require_approval=bool(req.require_approval),
    )


@app.post("/images/edit")
def api_images_edit(req: ImageEditRequest):
    if not (req.input_image or "").strip():
        raise HTTPException(status_code=400, detail="input_image is required")
    if not (req.prompt or "").strip():
        raise HTTPException(status_code=400, detail="prompt is required")
    # Validate path stays under ALLOWED_IMAGE_ROOT
    raw = req.input_image.strip()
    p = Path(raw)
    if not p.is_absolute():
        p = ALLOWED_IMAGE_ROOT / p
    rp = p.resolve()
    if not rp.is_relative_to(ALLOWED_IMAGE_ROOT.resolve()) or not rp.is_file() or rp.suffix.lower() not in _DATASET_IMG_EXTS:
        raise HTTPException(status_code=400, detail="input_image must be an existing image inside /mnt/ai_data/outputs/images")
    slug = sanitize_slug(req.output_name or "flux3-edit")
    IMAGES_EDITS_DIR.mkdir(parents=True, exist_ok=True)
    return create_job(
        workflow="image_edit",
        project_slug=slug,
        project_dir=str(IMAGES_EDITS_DIR),
        payload={
            "input_image": str(rp),
            "prompt": req.prompt.strip(),
            "output_name": slug,
            "width": int(req.width or 1024),
            "height": int(req.height or 1024),
            "seed": int(req.seed if req.seed is not None else -1),
            "steps": int(req.steps or 16),
            "upsampler": bool(req.upsampler),
            "lora_name": str(req.lora_name or ""),
            "lora_strength": float(req.lora_strength or 0.0),
        },
        require_approval=bool(req.require_approval),
    )


@app.get("/trainer/status")
def api_trainer_status():
    return get_trainer_status()


class TrainerActionRequest(BaseModel):
    trainer: str = "unsloth"


@app.post("/trainer/launch")
def api_trainer_launch(trainer: str | None = None, req: TrainerActionRequest | None = None):
    tid = (trainer or (req.trainer if req else "") or "unsloth").strip()
    try:
        return launch_trainer(tid)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/trainer/stop")
def api_trainer_stop(trainer: str | None = None, req: TrainerActionRequest | None = None):
    tid = (trainer or (req.trainer if req else "") or "unsloth").strip()
    try:
        return stop_trainer(tid)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/music/references")
def api_music_references(limit: int = 50):
    return {"items": list_music_references(limit=limit)}


@app.post("/music/master")
def api_music_master(req: MusicMasterRequest):
    try:
        target = validate_media_input(req.target_path)
        reference = validate_media_input(req.reference_path)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    slug = sanitize_slug(req.out_name or f"{target.stem}_master")
    MUSIC_MASTERED_DIR.mkdir(parents=True, exist_ok=True)
    job = create_job(
        workflow="music_master",
        project_slug=slug,
        project_dir=str(MUSIC_MASTERED_DIR),
        payload={
            "target_path": str(target),
            "reference_path": str(reference),
            "out_name": slug,
            "highpass": bool(req.highpass),
            "tame_treble": bool(req.tame_treble),
        },
        require_approval=False,
    )
    return start_cpu_job_thread(job)


@app.post("/music/separate")
def api_music_separate(req: MusicSeparateRequest):
    try:
        song = validate_media_input(req.song_path)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    slug = sanitize_slug(f"{song.stem}_stems")
    MUSIC_STEMS_DIR.mkdir(parents=True, exist_ok=True)
    return create_job(
        workflow="music_stems",
        project_slug=slug,
        project_dir=str(MUSIC_STEMS_DIR),
        payload={"song_path": str(song), "format": req.format},
        require_approval=False,
    )


@app.post("/music/generate")
def api_music_generate(req: MusicGenerateRequest):
    slug = sanitize_slug(req.track_name or "noirshot-track")
    ACEMUSIC_OUT_DIR.mkdir(parents=True, exist_ok=True)
    job = create_job(
        workflow="music",
        project_slug=slug,
        project_dir=str(ACEMUSIC_OUT_DIR),
        payload=req.model_dump(),
        require_approval=False,
    )
    job_id = job["id"]
    from tools.jobs_db import _connect, _now
    with _connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='running', started_at=?, updated_at=? WHERE id=?",
            (_now(), _now(), job_id),
        )
    record_stage(job_id, "ace_music_flash", "running")
    t0 = time.monotonic()
    try:
        res = generate_music_track(
            prompt=req.prompt,
            track_name=req.track_name,
            duration=req.duration,
            fmt=req.format,
            instrumental=req.instrumental,
        )
        elapsed = round(time.monotonic() - t0, 2)
        note_str = f"{res.get('duration')}s {str(res.get('format') or 'flac').upper()} ({res.get('size_mb')} MB)"
        record_stage(job_id, "ace_music_flash", "completed", artifact_path=res.get("file"), notes=note_str, elapsed_s=elapsed)
        finish_job(job_id, "completed", result={"music": res, "output_file": res.get("file"), "audio_url": res.get("audio_url"), "project_dir": str(ACEMUSIC_OUT_DIR)}, elapsed_s=elapsed)
        return {**res, "job_id": job_id}
    except ValueError as exc:
        elapsed = round(time.monotonic() - t0, 2)
        record_stage(job_id, "ace_music_flash", "failed", notes=str(exc)[:400], elapsed_s=elapsed)
        finish_job(job_id, "failed", error=str(exc), elapsed_s=elapsed)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        elapsed = round(time.monotonic() - t0, 2)
        record_stage(job_id, "ace_music_flash", "failed", notes=str(exc)[:400], elapsed_s=elapsed)
        finish_job(job_id, "failed", error=str(exc), elapsed_s=elapsed)
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/music/library")
def api_music_library(limit: int = 20):
    return {"items": list_music_library(limit=limit)}


@app.get("/music/file")
def api_music_file(path: str):
    try:
        target = resolve_music_file(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Music file not found")
    return FileResponse(str(target), filename=target.name)


@app.get("/3d/library")
def api_3d_library(limit: int = 20):
    return {"items": list_assetfurnace_library(limit=limit)}


@app.get("/3d/file")
def api_3d_file(path: str):
    try:
        target = resolve_assetfurnace_file(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="3D file not found")
    return FileResponse(str(target), filename=target.name)


@app.get("/jobs")
def api_list_jobs(limit: int = 25):
    return {"jobs": list_jobs(limit=limit)}


@app.post("/jobs")
def api_create_job(req: CreateJobRequest):
    slug = sanitize_slug(req.project_slug)
    payload = dict(req.payload)
    if "profile" in payload:
        payload["profile"] = normalize_studio_profile(str(payload.get("profile") or ""))
    if req.workflow == "tamil_video_to_dub":
        if not payload.get("input_media"):
            raise HTTPException(status_code=400, detail="payload.input_media is required")
        try:
            payload["input_media"] = str(validate_media_input(str(payload["input_media"])))
        except (FileNotFoundError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    elif req.workflow == "image_or_prompt_to_3d":
        if not (payload.get("input_image") or "").strip() and not (payload.get("prompt") or "").strip():
            raise HTTPException(status_code=400, detail="Provide payload.input_image or payload.prompt for 3D workflow")
    elif req.workflow == "image_batch":
        if not (payload.get("prompts") or []):
            raise HTTPException(status_code=400, detail="Provide payload.prompts for image_batch workflow")
        IMAGES_GENERATED_DIR.mkdir(parents=True, exist_ok=True)
        return create_job(
            workflow=req.workflow,
            project_slug=slug,
            project_dir=str(IMAGES_GENERATED_DIR),
            payload=payload,
            require_approval=req.require_approval,
        )
    elif req.workflow == "image_edit":
        if not (payload.get("input_image") or "").strip() or not (payload.get("prompt") or "").strip():
            raise HTTPException(status_code=400, detail="Provide payload.input_image and payload.prompt for image_edit workflow")
        IMAGES_EDITS_DIR.mkdir(parents=True, exist_ok=True)
        return create_job(
            workflow=req.workflow,
            project_slug=slug,
            project_dir=str(IMAGES_EDITS_DIR),
            payload=payload,
            require_approval=req.require_approval,
        )
    elif req.workflow == "music":
        if not (payload.get("prompt") or "").strip():
            raise HTTPException(status_code=400, detail="Provide payload.prompt for Music workflow")
        ACEMUSIC_OUT_DIR.mkdir(parents=True, exist_ok=True)
        return create_job(
            workflow=req.workflow,
            project_slug=slug,
            project_dir=str(ACEMUSIC_OUT_DIR),
            payload=payload,
            require_approval=req.require_approval,
        )
    elif req.workflow == "music_master":
        if not payload.get("target_path") or not payload.get("reference_path"):
            raise HTTPException(status_code=400, detail="Provide payload.target_path and payload.reference_path")
        try:
            payload["target_path"] = str(validate_media_input(str(payload["target_path"])))
            payload["reference_path"] = str(validate_media_input(str(payload["reference_path"])))
        except (FileNotFoundError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        MUSIC_MASTERED_DIR.mkdir(parents=True, exist_ok=True)
        job = create_job(
            workflow=req.workflow,
            project_slug=slug,
            project_dir=str(MUSIC_MASTERED_DIR),
            payload=payload,
            require_approval=False,
        )
        return start_cpu_job_thread(job)
    elif req.workflow == "music_stems":
        if not payload.get("song_path"):
            raise HTTPException(status_code=400, detail="Provide payload.song_path")
        try:
            payload["song_path"] = str(validate_media_input(str(payload["song_path"])))
        except (FileNotFoundError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if str(payload.get("format") or "flac").lower() not in {"flac", "wav"}:
            raise HTTPException(status_code=400, detail="format must be flac or wav")
        MUSIC_STEMS_DIR.mkdir(parents=True, exist_ok=True)
        return create_job(
            workflow=req.workflow,
            project_slug=slug,
            project_dir=str(MUSIC_STEMS_DIR),
            payload=payload,
            require_approval=False,
        )
    else:
        if not payload.get("script_lines") and not payload.get("still_prompts"):
            raise HTTPException(status_code=400, detail="Provide script_lines or still_prompts")

    proj_dir = ensure_project_dir(slug)
    return create_job(
        workflow=req.workflow,
        project_slug=slug,
        project_dir=str(proj_dir),
        payload=payload,
        require_approval=req.require_approval,
    )


@app.get("/jobs/active-live")
def api_active_job_live():
    ctrl = get_worker_control_state()
    jobs = list_jobs(limit=15)
    active = next((j for j in jobs if j.get("status") == "running"), None)
    if not active:
        active = next((j for j in jobs if j.get("status") == "paused"), None)
    if not active:
        active = next((j for j in jobs if j.get("status") == "queued"), None)

    if not active:
        latest = jobs[0] if jobs else None
        return {
            "active": False,
            "queue_paused": ctrl["queue_paused"],
            "latest_id": latest.get("id") if latest else None,
            "latest_status": latest.get("status") if latest else None,
            "latest_slug": latest.get("project_slug") if latest else None,
        }

    job = get_job(active["id"]) or active
    wf = job.get("workflow") or ""
    payload = job.get("payload") or {}
    stages = job.get("stages") or []

    wf_labels = {
        "script_to_assets": "Voice (TTS)",
        "tamil_video_to_dub": "Tamil -> English Dub",
        "image_to_3d": "3D Asset Studio",
        "image_or_prompt_to_3d": "3D Asset Studio",
        "assetfurnace_3d": "3D Asset Studio",
        "image_batch": "Image Batch (FLUX 3)",
        "image_edit": "Image Edit (FLUX 3)",
        "music": "Music & Riffs",
        "music_master": "Music Master (Matchering)",
        "music_stems": "Stem Separation",
    }
    wf_colors = {
        "script_to_assets": "cyan",
        "tamil_video_to_dub": "amber",
        "image_to_3d": "emerald",
        "image_or_prompt_to_3d": "emerald",
        "assetfurnace_3d": "emerald",
        "image_batch": "blue",
        "image_edit": "blue",
        "music": "pink",
        "music_master": "pink",
        "music_stems": "pink",
    }

    if wf == "script_to_assets":
        flow_steps = [{"key": "queued", "label": "Queued"}]
        if payload.get("script_lines"):
            flow_steps.append({"key": "qwen_tts_voice", "label": "Voice (TTS)"})
            flow_steps.append({"key": "ffmpeg_loudnorm", "label": "Audio -14 LUFS"})
        if payload.get("still_prompts"):
            flow_steps.append({"key": "image_stills_retired", "label": "Images (Pass 4B)"})
    elif wf == "tamil_video_to_dub":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "whisper_translate", "label": "Whisper En"},
            {"key": "build_subtitles", "label": "Subtitles"},
        ]
        if payload.get("synthesize_dub", True):
            flow_steps.append({"key": "qwen_tts_dub", "label": "Voice Dub"})
    elif wf == "image_batch":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "flux3_batch", "label": "FLUX 3 Klein Batch (:8188)"},
        ]
    elif wf == "image_edit":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "flux3_edit", "label": "FLUX 3 Klein Edit (:8188)"},
        ]
    elif wf == "music":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "ace_music_flash", "label": "ACE Music (Vulkan0)"},
        ]
    elif wf == "music_master":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "matchering_master", "label": "Matchering 2.0 (CPU)"},
        ]
    elif wf == "music_stems":
        flow_steps = [
            {"key": "queued", "label": "Queued"},
            {"key": "stem_separation", "label": "ACE Music Stems"},
        ]
    else:
        flow_steps = [{"key": "queued", "label": "Queued"}]
        for st in stages:
            sn = st.get("stage_name") or ""
            if sn and not any(x["key"] == sn for x in flow_steps):
                flow_steps.append({"key": sn, "label": sn.replace("_", " ").title()})

    stage_by_name = {s.get("stage_name"): s for s in stages if s.get("stage_name")}
    running_stage = next((s for s in reversed(stages) if s.get("status") == "running"), None)
    current_stage_name = running_stage.get("stage_name") if running_stage else (
        "queued" if job.get("status") in ("queued", "paused") else (stages[-1].get("stage_name") if stages else "initializing")
    )

    for step in flow_steps:
        k = step["key"]
        if k == "queued":
            step["state"] = "active" if job.get("status") == "queued" else "done"
        elif k in stage_by_name:
            st = stage_by_name[k].get("status")
            step["state"] = "done" if st == "completed" else ("active" if st == "running" else ("failed" if st in ("failed", "cancelled") else "pending"))
        else:
            step["state"] = "pending"

    ref_ts = (running_stage or {}).get("started_at") or job.get("started_at") or job.get("created_at")
    elapsed_s = 0.0
    if ref_ts and job.get("status") != "paused":
        try:
            dt_val = datetime.fromisoformat(str(ref_ts).replace("Z", "+00:00"))
            now_val = datetime.now(dt_val.tzinfo) if dt_val.tzinfo else datetime.now()
            elapsed_s = max(0.0, (now_val - dt_val).total_seconds())
        except Exception:
            elapsed_s = 0.0

    def _read_last_meaningful(log_path: Path) -> tuple[str, float | None]:
        if not log_path.is_file():
            return ("", None)
        try:
            age_s = max(0.0, time.time() - os.path.getmtime(log_path))
            raw = log_path.read_bytes()[-12000:].decode("utf-8", errors="ignore")
            for line in reversed(raw.splitlines()):
                clean = _ANSI_RE.sub("", line).strip()
                if not clean or len(clean) < 4:
                    continue
                if any(tok in clean for tok in _LOG_NOISE_TOKENS):
                    continue
                return (clean[:190], round(age_s, 1))
            return ("", round(age_s, 1))
        except Exception:
            return ("", None)

    log_source = "Worker"
    if job.get("status") == "paused":
        log_source = "Paused"
        detail_line = "Flow paused — VRAM is free. Click Resume to continue from the next incomplete stage, or Stop to cancel."
        log_age_s = None
    elif job.get("status") == "queued":
        detail_line = "Flow queue is paused — click Resume to start." if ctrl["queue_paused"] else "Approved and queued — waiting for worker pickup..."
        log_age_s = None
    elif "3d" in wf or "assetfurnace" in str(current_stage_name).lower():
        log_source = "AssetFurnace"
        detail_line, log_age_s = _read_last_meaningful(Path("/tmp/noirshot-studio/assetfurnace.log"))
        if not detail_line:
            detail_line, log_age_s = _read_last_meaningful(Path("/tmp/noirshot-studio/control-api.log"))
    elif wf == "music" or "music" in str(current_stage_name).lower():
        log_source = "ACE Music"
        detail_line, log_age_s = _read_last_meaningful(Path.home() / ".config/acemusic/service.log")
        if not detail_line:
            detail_line, log_age_s = _read_last_meaningful(Path("/tmp/noirshot-studio/music.log"))
        if not detail_line:
            detail_line = "Starting ACE Music V1 Flash (Vulkan0) and rendering 48 kHz audio..."
    else:
        log_source = "Worker"
        detail_line, log_age_s = _read_last_meaningful(Path("/tmp/noirshot-studio/control-api.log"))
        if not detail_line:
            detail_line = f"Executing stage: {current_stage_name}"

    work_steps = [s for s in flow_steps if s["key"] != "queued"]
    done_count = sum(1 for s in work_steps if s["state"] == "done")
    total_work = max(1, len(work_steps))

    percent = None
    indeterminate = True
    if job.get("status") == "paused":
        percent = max(8, round((done_count / total_work) * 100)) if done_count > 0 else 12
        indeterminate = False
    elif job.get("status") == "queued":
        percent = 4
        indeterminate = not ctrl["queue_paused"]
    elif done_count > 0:
        percent = max(10, min(92, round((done_count / total_work) * 100)))
        indeterminate = True

    stale = bool(job.get("status") == "running" and log_age_s is not None and log_age_s >= 45)
    stage_label = next((s["label"] for s in flow_steps if s["key"] == current_stage_name), str(current_stage_name))

    pause_pending = bool(job.get("id") in ctrl["paused_jobs"])
    cancel_pending = bool(job.get("id") in ctrl["cancelled_jobs"])
    if cancel_pending:
        detail_line = "Stopping active job and releasing GPU VRAM..."
    elif pause_pending and job.get("status") == "running":
        detail_line = f"Pause armed (will pause cleanly after {stage_label}) · {detail_line}"

    return {
        "active": True,
        "job_id": job.get("id"),
        "project_slug": job.get("project_slug"),
        "workflow": wf,
        "workflow_label": wf_labels.get(wf, wf or "Studio Flow"),
        "workflow_color": "amber" if job.get("status") == "paused" else wf_colors.get(wf, "cyan"),
        "status": job.get("status"),
        "stage_name": current_stage_name,
        "stage_label": stage_label,
        "flow_steps": flow_steps,
        "percent": percent,
        "indeterminate": indeterminate,
        "sd_progress_pct": None,
        "sd_step": None,
        "sd_steps": None,
        "sd_eta_s": None,
        "sd_job": "",
        "elapsed_s": round(elapsed_s, 1),
        "log_source": log_source,
        "log_line": detail_line,
        "log_age_s": log_age_s,
        "stale": stale,
        "queue_paused": ctrl["queue_paused"],
        "pause_pending": pause_pending,
        "cancel_pending": cancel_pending,
    }


@app.post("/jobs/{job_id}/pause")
def api_pause_job(job_id: str):
    from tools.worker import pause_job_or_queue
    return pause_job_or_queue(job_id)


@app.post("/jobs/{job_id}/resume")
def api_resume_job(job_id: str):
    from tools.worker import resume_job_or_queue
    return resume_job_or_queue(job_id)


@app.post("/jobs/{job_id}/stop")
def api_stop_job(job_id: str):
    from tools.worker import stop_job
    return stop_job(job_id)


@app.post("/worker/pause")
def api_worker_pause():
    from tools.worker import pause_job_or_queue
    return pause_job_or_queue(None)


@app.post("/worker/resume")
def api_worker_resume():
    from tools.worker import resume_job_or_queue
    return resume_job_or_queue(None)


@app.get("/jobs/{job_id}")
def api_get_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.post("/jobs/{job_id}/approve")
def api_approve_job(job_id: str, req: ApprovalRequest):
    job = set_job_approval(job_id, approved=req.approved, actor=req.actor)
    if not job:
        raise HTTPException(status_code=409, detail="Job not found or not pending_approval")
    return job


@app.post("/jobs/{job_id}/retry")
def api_retry_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job["status"] not in ("failed", "rejected", "cancelled", "paused"):
        raise HTTPException(status_code=409, detail=f"Cannot retry job in status: {job['status']}")
    finish_job(job_id, "queued", result=job.get("result"), error=None)
    return get_job(job_id)


class ReasonRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=12000)
    model: str = ""
    system_prompt: str = ""
    unload_after: bool = True


@app.get("/models")
def api_list_models():
    return list_available_models()


@app.post("/reason")
def api_reason(req: ReasonRequest):
    try:
        return run_local_llm(
            prompt=req.prompt,
            model=req.model,
            system_prompt=req.system_prompt,
            unload_after=req.unload_after,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/usage")
def api_usage():
    return get_all_usage_stats()


PROJECTS_ROOT = Path("/mnt/ai_data/outputs/projects").resolve()
UI_DIR = Path("/mnt/ai_data/agents/ubuntu-assistant/web")
UI_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/catalog/live")
def api_live_catalog(force: bool = False):
    return get_live_catalog(force=force)


@app.get("/jobs/{job_id}/files")
def api_job_files(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("workflow") == "music":
        music_audio: list[dict[str, str]] = []
        res = job.get("result") or {}
        music_res = res.get("music") if isinstance(res.get("music"), dict) else {}
        cand = music_res.get("rel_path") or res.get("output_file") or music_res.get("file")
        if not cand:
            for st in job.get("stages") or []:
                if st.get("artifact_path"):
                    cand = st["artifact_path"]
                    break
        if cand:
            try:
                target = resolve_music_file(Path(str(cand)).name)
                music_audio.append({
                    "name": target.name,
                    "audio_url": f"/music/file?path={quote(target.name)}",
                })
            except FileNotFoundError:
                pass
        return {"audio": [], "music_audio": music_audio, "images": [], "subtitles": [], "videos": [], "models": [], "provenance": []}
    pdir = Path(job["project_dir"]).resolve()
    if not pdir.is_relative_to(PROJECTS_ROOT) or not pdir.exists():
        return {"audio": [], "images": [], "subtitles": []}
    rel = lambda p: str(p.relative_to(PROJECTS_ROOT))
    audio = [rel(p) for p in sorted((pdir / "voice").glob("*.wav"))] if (pdir / "voice").exists() else []
    imgs = [rel(p) for p in sorted((pdir / "images").glob("*")) if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")] if (pdir / "images").exists() else []
    subs = [rel(p) for p in sorted((pdir / "subtitles").glob("*")) if p.suffix.lower() in (".srt", ".ass")] if (pdir / "subtitles").exists() else []
    vids = [rel(p) for p in sorted((pdir / "video").glob("*.mp4"))] if (pdir / "video").exists() else []
    models_3d = [rel(p) for p in sorted((pdir / "3d").glob("*.glb"))] if (pdir / "3d").exists() else []
    prov_3d = [rel(p) for p in sorted((pdir / "3d").glob("*.provenance.json"))] if (pdir / "3d").exists() else []
    return {"audio": audio, "images": imgs, "subtitles": subs, "videos": vids, "models": models_3d, "provenance": prov_3d}


@app.get("/media")
def api_media(path: str):
    target = (PROJECTS_ROOT / path).resolve()
    if not target.is_relative_to(PROJECTS_ROOT) or not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(str(target))


app.mount("/ui", StaticFiles(directory=str(UI_DIR), html=True), name="noirshot_ui")

class ProjectReq(BaseModel):
    name: str
    system_prompt: str = ""
    memory_notes: str = ""

class ProjectMemReq(BaseModel):
    system_prompt: str = ""
    memory_notes: str = ""

class ThreadReq(BaseModel):
    project_id: str
    title: str = "New Chat"
    model: str = ""

class ChatTurnReq(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=12000)
    model: str = ""
    unload_after: bool = False

@app.get("/chat/projects")
def api_chat_projects():
    return {"projects": list_projects()}

@app.post("/chat/projects")
def api_chat_create_project(req: ProjectReq):
    return create_project(req.name, req.system_prompt, req.memory_notes)

@app.post("/chat/projects/{project_id}/memory")
def api_chat_update_memory(project_id: str, req: ProjectMemReq):
    return update_project_memory(project_id, req.system_prompt, req.memory_notes)

@app.get("/chat/projects/{project_id}/threads")
def api_chat_threads(project_id: str):
    return {"threads": list_threads(project_id)}

@app.post("/chat/threads")
def api_chat_create_thread(req: ThreadReq):
    return create_thread(req.project_id, req.title, req.model)

@app.get("/chat/threads/{thread_id}/messages")
def api_chat_messages(thread_id: str):
    return {"messages": get_thread_messages(thread_id)}

@app.post("/chat/threads/{thread_id}/send")
def api_chat_send(thread_id: str, req: ChatTurnReq):
    try:
        return send_chat_turn(thread_id, req.prompt, req.model, req.unload_after)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@app.post("/chat/threads/{thread_id}/compress")
def api_chat_compress(thread_id: str, model: str = ""):
    try:
        return compress_thread_to_memory(thread_id, model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/media/obs-clips")
def api_obs_clips():
    import os
    from datetime import datetime

    base = Path("/media/vigneswaran-m/Shared1")
    if not base.exists():
        return {"mounted": False, "clips": []}
    exts = {".mkv", ".mp4", ".mov", ".ts"}
    found = []
    scan_dirs = [base] + [base / sub for sub in ("Videos", "OBS", "Recordings") if (base / sub).is_dir()]
    seen = set()
    for d in scan_dirs:
        try:
            with os.scandir(d) as it:
                for entry in it:
                    if not entry.is_file() or entry.path in seen:
                        continue
                    if Path(entry.name).suffix.lower() not in exts:
                        continue
                    seen.add(entry.path)
                    st = entry.stat()
                    found.append({
                        "name": entry.name,
                        "path": entry.path,
                        "size_mb": round(st.st_size / (1024 * 1024), 1),
                        "mtime": st.st_mtime,
                        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    })
        except OSError:
            continue
    found.sort(key=lambda x: x["mtime"], reverse=True)
    return {"mounted": True, "clips": found[:15]}


@app.get("/projects/latest")
def api_projects_latest():
    try:
        PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
        latest = PROJECTS_ROOT / "latest"
        pdir = None
        if latest.is_symlink() or latest.exists():
            cand = latest.resolve(strict=False)
            if cand.is_dir() and cand.is_relative_to(PROJECTS_ROOT):
                pdir = cand
        if pdir is None:
            dirs = sorted(
                (d for d in PROJECTS_ROOT.iterdir() if d.is_dir() and not d.is_symlink()),
                key=lambda d: d.stat().st_mtime,
                reverse=True,
            )
            pdir = dirs[0] if dirs else None
        if pdir is None or not pdir.exists():
            return {"exists": False, "project_dir": "", "audio": [], "images": [], "subtitles": [], "models_3d": []}
        rel = lambda fp: str(fp.relative_to(PROJECTS_ROOT))
        audio = [rel(fp) for fp in sorted((pdir / "voice").glob("*.wav"))] if (pdir / "voice").is_dir() else []
        imgs = (
            [rel(fp) for fp in sorted((pdir / "images").glob("*")) if fp.is_file() and fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")]
            if (pdir / "images").is_dir()
            else []
        )
        subs = (
            [rel(fp) for fp in sorted((pdir / "subtitles").glob("*")) if fp.is_file() and fp.suffix.lower() in (".srt", ".ass")]
            if (pdir / "subtitles").is_dir()
            else []
        )
        models_3d = (
            [rel(fp) for fp in sorted((pdir / "3d").glob("*.glb")) if fp.is_file()]
            if (pdir / "3d").is_dir()
            else []
        )
        return {
            "exists": True,
            "project_dir": str(pdir),
            "audio": audio,
            "images": imgs,
            "subtitles": subs,
            "models_3d": models_3d,
        }
    except Exception as exc:
        return {"exists": False, "project_dir": "", "audio": [], "images": [], "subtitles": [], "models_3d": [], "warning": str(exc)}


@app.get("/favicon.ico", include_in_schema=False)
def api_favicon():
    from fastapi.responses import Response
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#080B10"/><rect x="4" y="4" width="24" height="24" rx="4" fill="none" stroke="#168FFF" stroke-width="2.5"/><circle cx="16" cy="16" r="5" fill="#E4E8ED"/></svg>'
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/docs/studio-state")
def api_studio_state():
    docs_dir = Path("/home/vigneswaran-m/agent-workspace/studio-docs")
    state_p = docs_dir / "STUDIO_STATE.md"
    resume_p = docs_dir / "RESUME.md"
    state_txt = state_p.read_text(encoding="utf-8") if state_p.exists() else "STUDIO_STATE.md not found."
    resume_txt = resume_p.read_text(encoding="utf-8") if resume_p.exists() else ""
    handoff = (
        "Read `/home/vigneswaran-m/agent-workspace/studio-docs/RESUME.md` and "
        "`/home/vigneswaran-m/agent-workspace/studio-docs/STUDIO_STATE.md` as ground truth. "
        "Preserve working ROCm/Python installs, follow /mnt/ai_data storage rules, and execute one verified step at a time.\n\n"
        + resume_txt.strip()
    )
    return {"state": state_txt, "resume": resume_txt, "handoff_prompt": handoff}


class OpenFolderRequest(BaseModel):
    path: str | None = None


@app.post("/projects/open-folder")
def api_open_project_folder(req: OpenFolderRequest | None = None):
    import os
    import shutil
    import subprocess

    root = Path("/mnt/ai_data/outputs/projects").resolve()
    music_root = ACEMUSIC_OUT_DIR.resolve()
    images_root = ALLOWED_IMAGE_ROOT.resolve()
    datasets_root = TRAINER_DATASETS_DIR.resolve()
    raw_path = (req.path or "").strip() if req else ""
    if raw_path:
        target = Path(raw_path).resolve()
    else:
        latest_link = root / "latest"
        target = latest_link.resolve() if latest_link.exists() else root

    allowed = (
        target.is_relative_to(root)
        or target.is_relative_to(music_root)
        or target.is_relative_to(images_root)
        or target.is_relative_to(datasets_root)
    )
    if not allowed or not target.is_dir():
        raise HTTPException(status_code=400, detail="Folder not permitted or not found")

    opener = shutil.which("xdg-open") or shutil.which("nautilus")
    if not opener:
        raise HTTPException(status_code=500, detail="No file manager opener found")

    env = os.environ.copy()
    uid = os.getuid()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    if "DISPLAY" not in env and "WAYLAND_DISPLAY" not in env:
        if (Path(env["XDG_RUNTIME_DIR"]) / "wayland-0").exists():
            env["WAYLAND_DISPLAY"] = "wayland-0"
        else:
            env["DISPLAY"] = ":0"

    subprocess.Popen(
        [opener, str(target)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"opened": True, "path": str(target)}


# === All-SSD Live Thermals & Zero-Key Tech/Gaming News Feed ===
import concurrent.futures as _cf
import email.utils as _email_utils
import html as _html
import json as _json
import re as _re
import time as _time
import xml.etree.ElementTree as _ET
from pathlib import Path as _Path
import httpx as _httpx

_NEWS_CACHE_FILE = _Path("/tmp/noirshot-studio/news_cache.json")
_NEWS_TTL_S = 2700  # 45 minutes
_NEWS_FEEDS = [
    ("Phoronix", "tech", "https://www.phoronix.com/rss.php"),
    ("Tom's Hardware", "tech", "https://www.tomshardware.com/feeds/all"),
    ("VideoCardz", "tech", "https://videocardz.com/rss-feed"),
    ("PC Gamer", "gaming", "https://www.pcgamer.com/rss/"),
    ("IGN Gaming", "gaming", "https://feeds.feedburner.com/ign/games-all"),
]


def _read_txt(fp: _Path) -> str:
    try:
        return fp.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_millic(fp: _Path) -> float | None:
    raw = _read_txt(fp)
    if not raw:
        return None
    try:
        val = int(raw) / 1000.0
        return round(val, 1) if -20.0 < val < 150.0 else None
    except ValueError:
        return None


def _mount_map() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    try:
        for line in _Path("/proc/mounts").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith("/dev/"):
                dev_name = parts[0].split("/")[-1]
                mp = parts[1].replace("\\040", " ")
                out.setdefault(dev_name, [])
                if mp not in out[dev_name]:
                    out[dev_name].append(mp)
    except OSError:
        pass
    return out


def _collect_all_ssd_thermals() -> dict[str, Any]:
    drivetemp_loaded = False
    try:
        mods = _Path("/proc/modules").read_text(encoding="utf-8", errors="ignore")
        drivetemp_loaded = "drivetemp " in mods
    except OSError:
        pass

    # Map resolved hwmon device paths -> hwmon dir
    hwmon_by_dev: dict[str, _Path] = {}
    hwmon_root = _Path("/sys/class/hwmon")
    if hwmon_root.is_dir():
        for h in sorted(hwmon_root.iterdir()):
            name = _read_txt(h / "name").lower()
            if name in ("drivetemp", "nvme"):
                dev_link = h / "device"
                if dev_link.exists():
                    try:
                        hwmon_by_dev[str(dev_link.resolve())] = h
                    except OSError:
                        pass

    mounts_by_part = _mount_map()
    drives: list[dict[str, Any]] = []
    sys_block = _Path("/sys/block")
    if sys_block.is_dir():
        for blk in sorted(sys_block.iterdir()):
            bname = blk.name
            if not (bname.startswith("nvme") or bname.startswith("sd")):
                continue
            if bname.startswith("nvme") and "c" in bname and "n" in bname and bname.find("c") < bname.find("n"):
                continue  # skip multipath controller alias nodes like nvme0c0n1
            dev_dir = blk / "device"
            if not dev_dir.exists():
                continue

            model = _read_txt(dev_dir / "model") or bname
            sectors = _read_txt(blk / "size")
            size_gb = round((int(sectors) * 512) / 1e9, 1) if sectors.isdigit() else None
            bus = "NVMe" if bname.startswith("nvme") else "SATA"
            rot = _read_txt(blk / "queue/rotational")
            media_type = "HDD" if rot == "1" else "SSD"

            # Find matching hwmon directory
            h_dir: _Path | None = None
            direct_hw = dev_dir / "hwmon"
            if direct_hw.is_dir():
                cands = sorted(direct_hw.glob("hwmon*"))
                if cands:
                    h_dir = cands[0]
            if h_dir is None:
                try:
                    resolved = str(dev_dir.resolve())
                    h_dir = hwmon_by_dev.get(resolved)
                    if h_dir is None:
                        for k, v in hwmon_by_dev.items():
                            if resolved.startswith(k) or k.startswith(resolved):
                                h_dir = v
                                break
                except OSError:
                    pass
            if h_dir is None and bname.startswith("nvme"):
                ctrl = bname.split("n")[0]
                for cand_root in (_Path(f"/sys/class/nvme/{ctrl}"), _Path(f"/sys/class/nvme/{ctrl}/device")):
                    cands = sorted(cand_root.glob("hwmon*")) + sorted((cand_root / "hwmon").glob("hwmon*"))
                    if cands:
                        h_dir = cands[0]
                        break

            temp_c = None
            crit_c = None
            sensors: list[dict[str, Any]] = []
            sensor_driver = ""
            if h_dir and h_dir.is_dir():
                sensor_driver = _read_txt(h_dir / "name")
                for tinp in sorted(h_dir.glob("temp*_input")):
                    idx = tinp.name.replace("temp", "").replace("_input", "")
                    val = _read_millic(tinp)
                    if val is None:
                        continue
                    lbl = _read_txt(h_dir / f"temp{idx}_label") or (f"Sensor {idx}" if idx != "1" else "Composite")
                    sensors.append({"label": lbl, "temp_c": val})
                    if temp_c is None:
                        temp_c = val
                        crit_c = _read_millic(h_dir / f"temp{idx}_crit") or _read_millic(h_dir / f"temp{idx}_max")

            # Gather mountpoints for all partitions on this disk
            mps: list[str] = []
            for part_name, part_mps in mounts_by_part.items():
                if part_name == bname or part_name.startswith(bname):
                    for mp in part_mps:
                        if mp not in mps:
                            mps.append(mp)

            drives.append(
                {
                    "name": bname,
                    "device": f"/dev/{bname}",
                    "model": " ".join(model.split()),
                    "bus": bus,
                    "media_type": media_type,
                    "size_gb": size_gb,
                    "mounts": mps,
                    "temp_c": temp_c,
                    "crit_c": crit_c,
                    "sensor_driver": sensor_driver,
                    "sensors": sensors,
                }
            )

    temps = [d["temp_c"] for d in drives if d["temp_c"] is not None]
    return {
        "drivetemp_loaded": drivetemp_loaded,
        "drive_count": len(drives),
        "max_temp_c": max(temps) if temps else None,
        "drives": drives,
    }


@app.get("/diagnostics/ssd-thermals")
def api_ssd_thermals():
    global _SSD_THERMALS_CACHE
    with _SSD_THERMALS_LOCK:
        now = time.monotonic()
        if _SSD_THERMALS_CACHE is not None and (now - _SSD_THERMALS_CACHE[0]) < _SSD_THERMALS_TTL_S:
            return _SSD_THERMALS_CACHE[1]
        data = _collect_all_ssd_thermals()
        _SSD_THERMALS_CACHE = (now, data)
        return data


def _clean_text(s: str) -> str:
    txt = _re.sub(r"<[^>]+>", " ", s or "")
    txt = _html.unescape(txt)
    return " ".join(txt.split())[:220]


def _parse_pub_ts(raw: str) -> float:
    if not raw:
        return 0.0
    try:
        dt_obj = _email_utils.parsedate_to_datetime(raw)
        return dt_obj.timestamp()
    except Exception:
        pass
    try:
        from datetime import datetime as _dt
        return _dt.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _fetch_single_feed(source_name: str, category: str, url: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        with _httpx.Client(timeout=4.0, follow_redirects=True, headers={"User-Agent": "NOIRSHOT-Studio/1.0"}) as client:
            r = client.get(url)
            r.raise_for_status()
            root = _ET.fromstring(r.content)
        # RSS 2.0 items
        for item in root.findall(".//item")[:8]:
            title = _clean_text(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date") or "").strip()
            desc = _clean_text(item.findtext("description") or "")
            if title and link:
                items.append({
                    "title": title, "link": link, "source": source_name,
                    "category": category, "published": pub, "ts": _parse_pub_ts(pub), "summary": desc,
                })
        # Atom entries fallback
        if not items:
            ns = "{http://www.w3.org/2005/Atom}"
            for entry in root.findall(f".//{ns}entry")[:8]:
                title = _clean_text(entry.findtext(f"{ns}title") or "")
                link_el = entry.find(f"{ns}link")
                link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
                pub = (entry.findtext(f"{ns}updated") or entry.findtext(f"{ns}published") or "").strip()
                desc = _clean_text(entry.findtext(f"{ns}summary") or "")
                if title and link:
                    items.append({
                        "title": title, "link": link, "source": source_name,
                        "category": category, "published": pub, "ts": _parse_pub_ts(pub), "summary": desc,
                    })
    except Exception:
        return []
    return items


@app.get("/news/feed")
def api_news_feed(category: str = "all", force: bool = False):
    now = _time.time()
    cached: dict[str, Any] = {}
    if _NEWS_CACHE_FILE.is_file():
        try:
            cached = _json.loads(_NEWS_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            cached = {}

    if not force and cached.get("items") and (now - float(cached.get("fetched_at", 0))) < _NEWS_TTL_S:
        items = cached["items"]
        fetched_at = cached["fetched_at"]
        from_cache = True
    else:
        all_items: list[dict[str, Any]] = []
        with _cf.ThreadPoolExecutor(max_workers=5) as ex:
            futs = [ex.submit(_fetch_single_feed, name, cat, url) for name, cat, url in _NEWS_FEEDS]
            for fut in futs:
                all_items.extend(fut.result() or [])
        # Deduplicate by title and sort newest first
        seen: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for it in sorted(all_items, key=lambda x: x.get("ts", 0.0), reverse=True):
            k = it["title"].lower()
            if k not in seen:
                seen.add(k)
                deduped.append(it)
        if deduped:
            items = deduped[:24]
            fetched_at = now
            from_cache = False
            try:
                _NEWS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                _NEWS_CACHE_FILE.write_text(_json.dumps({"fetched_at": fetched_at, "items": items}), encoding="utf-8")
            except OSError:
                pass
        else:
            items = cached.get("items", [])
            fetched_at = cached.get("fetched_at", 0)
            from_cache = True

    cat = (category or "all").lower()
    if cat in ("tech", "gaming"):
        filtered = [i for i in items if i.get("category") == cat]
    else:
        filtered = items

    return {
        "category": cat,
        "cached": from_cache,
        "fetched_at": fetched_at,
        "count": len(filtered),
        "items": filtered[:16],
    }
