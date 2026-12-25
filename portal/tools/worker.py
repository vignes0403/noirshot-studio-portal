import threading
import time
from pathlib import Path
from typing import Any

from tools.jobs_db import claim_next_queued_job, finish_job, init_db, record_stage, recover_stale_jobs
from tools.studio_tools import (
    concat_and_normalize_wavs,
    generate_music_track,
    get_vram_used_mb,
    run_qwen_tts_from_srt,
    run_qwen_tts_lines,
    run_whisper_translate,
    srt_to_noirshot_ass,
    studio_free,
)
from tools.studio_tools import (
    run_assetfurnace_3d,
    run_flux3_batch,
    run_flux3_edit,
    run_matchering,
    run_stem_separation,
)

_STOP_EVENT = threading.Event()
_WORKER_THREAD: threading.Thread | None = None


def _completed_stages(job: dict[str, Any]) -> dict[str, str]:
    done = {}
    for st in job.get("stages", []):
        if st.get("status") == "completed" and st.get("artifact_path"):
            if Path(st["artifact_path"]).exists():
                done[st["stage_name"]] = st["artifact_path"]
    return done


# === PORTAL V6: UNIVERSAL JOB FLOW CONTROLS ===
_CONTROL_LOCK = threading.Lock()
_QUEUE_PAUSED = False
_CANCEL_JOBS: set[str] = set()
_PAUSE_AFTER_STAGE_JOBS: set[str] = set()
_CURRENT_JOB_ID: str | None = None


class JobCancelledError(Exception):
    pass


class JobPausedError(Exception):
    pass


def get_worker_control_state() -> dict[str, Any]:
    with _CONTROL_LOCK:
        cur = _CURRENT_JOB_ID
        return {
            "queue_paused": _QUEUE_PAUSED,
            "current_job_id": cur,
            "pause_pending": bool(cur and cur in _PAUSE_AFTER_STAGE_JOBS),
            "cancel_pending": bool(cur and cur in _CANCEL_JOBS),
            "paused_jobs": sorted(_PAUSE_AFTER_STAGE_JOBS),
            "cancelled_jobs": sorted(_CANCEL_JOBS),
        }


def pause_job_or_queue(job_id: str | None = None) -> dict[str, Any]:
    global _QUEUE_PAUSED
    from tools.jobs_db import finish_job, get_job
    with _CONTROL_LOCK:
        _QUEUE_PAUSED = True
        if job_id:
            job = get_job(job_id)
            if job and job.get("status") == "queued":
                finish_job(job_id, "paused", result=job.get("result"), error="Paused by user")
                return {"ok": True, "mode": "paused_immediately", "job_id": job_id, "queue_paused": True}
            if job and job.get("status") == "running":
                _PAUSE_AFTER_STAGE_JOBS.add(job_id)
                return {"ok": True, "mode": "pause_after_stage", "job_id": job_id, "queue_paused": True}
    return {"ok": True, "mode": "queue_paused", "job_id": job_id, "queue_paused": True}


def resume_job_or_queue(job_id: str | None = None) -> dict[str, Any]:
    global _QUEUE_PAUSED
    from tools.jobs_db import finish_job, get_job, list_jobs
    resumed: list[str] = []
    with _CONTROL_LOCK:
        _QUEUE_PAUSED = False
        if job_id:
            _PAUSE_AFTER_STAGE_JOBS.discard(job_id)
            _CANCEL_JOBS.discard(job_id)
            job = get_job(job_id)
            if job and job.get("status") == "paused":
                finish_job(job_id, "queued", result=job.get("result"), error=None)
                resumed.append(job_id)
        else:
            _PAUSE_AFTER_STAGE_JOBS.clear()
            for j in list_jobs(limit=25):
                if j.get("status") == "paused":
                    finish_job(j["id"], "queued", result=j.get("result"), error=None)
                    resumed.append(j["id"])
    return {"ok": True, "queue_paused": False, "resumed_jobs": resumed}


def stop_job(job_id: str) -> dict[str, Any]:
    from tools.jobs_db import finish_job, get_job
    job = get_job(job_id)
    if not job:
        return {"ok": False, "error": "Job not found"}
    st = job.get("status")
    with _CONTROL_LOCK:
        _PAUSE_AFTER_STAGE_JOBS.discard(job_id)
        if st in ("queued", "paused", "pending_approval"):
            finish_job(job_id, "cancelled", result=job.get("result"), error="Stopped by user")
            return {"ok": True, "mode": "cancelled_immediately", "job_id": job_id}
        if st == "running":
            _CANCEL_JOBS.add(job_id)

    if st == "running":
        try:
            studio_free()
        except Exception:
            pass
        return {"ok": True, "mode": "stopping_active_job", "job_id": job_id}
    return {"ok": True, "mode": f"already_{st}", "job_id": job_id}


def _run_stage(job_id: str, stage_name: str, done_map: dict[str, str], fn):
    with _CONTROL_LOCK:
        if job_id in _CANCEL_JOBS:
            raise JobCancelledError("Stopped by user")
        if job_id in _PAUSE_AFTER_STAGE_JOBS or _QUEUE_PAUSED:
            raise JobPausedError("Paused after stage by user")
    if stage_name in done_map:
        return {"skipped": True, "artifact_path": done_map[stage_name]}
    stage_t0 = time.monotonic()
    vram_before = get_vram_used_mb()
    record_stage(job_id, stage_name, "running", vram_before_mb=vram_before)
    try:
        artifact_path, notes, data = fn()
        vram_after = get_vram_used_mb()
        record_stage(
            job_id,
            stage_name,
            "completed",
            vram_before_mb=vram_before,
            vram_after_mb=vram_after,
            artifact_path=str(artifact_path) if artifact_path else None,
            notes=notes,
            elapsed_s=round(time.monotonic() - stage_t0, 2),
        )
        with _CONTROL_LOCK:
            if job_id in _CANCEL_JOBS:
                raise JobCancelledError("Stopped by user")
            if job_id in _PAUSE_AFTER_STAGE_JOBS:
                raise JobPausedError("Paused after stage by user")
        return data
    except (JobCancelledError, JobPausedError):
        raise
    except Exception as exc:
        vram_after = get_vram_used_mb()
        with _CONTROL_LOCK:
            is_cancelled = job_id in _CANCEL_JOBS
        record_stage(
            job_id,
            stage_name,
            "cancelled" if is_cancelled else "failed",
            vram_before_mb=vram_before,
            vram_after_mb=vram_after,
            notes="Stopped by user" if is_cancelled else str(exc)[:400],
            elapsed_s=round(time.monotonic() - stage_t0, 2),
        )
        if is_cancelled:
            raise JobCancelledError("Stopped by user") from exc
        raise


def _exec_script_to_assets(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    proj_dir = Path(job["project_dir"])
    payload = job["payload"]
    done = _completed_stages(job)
    summary: dict[str, Any] = {"project_dir": str(proj_dir)}

    script_lines = [str(x).strip() for x in (payload.get("script_lines") or []) if str(x).strip()]
    still_prompts = [str(x).strip() for x in (payload.get("still_prompts") or []) if str(x).strip()]
    voice_prefix = str(payload.get("voice_prefix") or "line")
    still_prefix = str(payload.get("still_prefix") or "still")

    if script_lines:
        voice_dir = proj_dir / "voice"

        def _stage_tts():
            res = run_qwen_tts_lines(
                lines=script_lines,
                out_dir=voice_dir,
                prefix=voice_prefix,
                language=str(payload.get("language") or "English"),
                x_vector_only=bool(payload.get("x_vector_only", False)),
            )
            clips = [c["path"] for c in res.get("clips", [])]
            return clips[0] if clips else voice_dir, f"Rendered {len(clips)} WAV clip(s)", res

        tts_res = _run_stage(job_id, "qwen_tts_voice", done, _stage_tts)
        summary["voice"] = tts_res

        def _stage_norm():
            wavs = sorted(voice_dir.glob(f"{voice_prefix}_*.wav"))
            master = voice_dir / f"{voice_prefix}_master_lufs14.wav"
            concat_and_normalize_wavs(wavs, master)
            return master, "Normalized to -14 LUFS (48 kHz mono)", {"master_wav": str(master)}

        summary["voice_master"] = _run_stage(job_id, "ffmpeg_loudnorm", done, _stage_norm)

    if still_prompts:
        note = "SD.Next was retired in Pass 4A; ComfyUI FLUX 3 Image Klein wiring arrives in Pass 4B."
        record_stage(job_id, "image_stills_retired", "skipped", notes=note)
        summary["stills"] = {"skipped": True, "reason": note, "requested_prompts": len(still_prompts)}

    studio_free()
    return summary


def _exec_tamil_video_to_dub(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    proj_dir = Path(job["project_dir"])
    payload = job["payload"]
    done = _completed_stages(job)
    input_media = str(payload["input_media"])
    stem = Path(input_media).stem
    srt_path = proj_dir / "subtitles" / f"{stem}.en.srt"
    ass_path = proj_dir / "subtitles" / f"{stem}.noirshot.ass"
    summary: dict[str, Any] = {"project_dir": str(proj_dir), "input_media": input_media}

    def _stage_whisper():
        res = run_whisper_translate(
            input_media=input_media,
            out_srt=srt_path,
            offline=bool(payload.get("offline", True)),
            num_beams=int(payload.get("num_beams") or 5),
        )
        return srt_path, "Translated Tamil -> English SRT (ROCm)", res

    summary["whisper"] = _run_stage(job_id, "whisper_translate", done, _stage_whisper)

    def _stage_ass():
        srt_to_noirshot_ass(srt_path, ass_path)
        return ass_path, "Generated NOIRSHOT styled ASS captions", {"ass_path": str(ass_path)}

    summary["captions"] = _run_stage(job_id, "noirshot_ass", done, _stage_ass)

    if bool(payload.get("synthesize_dub", True)):
        voice_dir = proj_dir / "voice"

        def _stage_dub():
            res = run_qwen_tts_from_srt(
                srt_path=srt_path,
                out_dir=voice_dir,
                prefix="dub",
                language="English",
            )
            clips = [c["path"] for c in res.get("clips", [])]
            return clips[0] if clips else voice_dir, f"Synthesized {len(clips)} English dub clip(s)", res

        summary["dub"] = _run_stage(job_id, "qwen_tts_dub", done, _stage_dub)

        def _stage_norm():
            wavs = sorted(voice_dir.glob("dub_*.wav"))
            master = voice_dir / "dub_master_lufs14.wav"
            concat_and_normalize_wavs(wavs, master)
            return master, "Normalized dub master to -14 LUFS", {"master_wav": str(master)}

        summary["dub_master"] = _run_stage(job_id, "ffmpeg_loudnorm", done, _stage_norm)

    studio_free()
    return summary






def _exec_image_or_prompt_to_3d(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    pdir = Path(job["project_dir"])
    payload = job["payload"]
    done: dict[str, str] = {}

    input_img = (payload.get("input_image") or "").strip()
    prompt = (payload.get("prompt") or "").strip()
    prop_sheet = bool(payload.get("prop_sheet", False))

    if not input_img and prompt:
        raise RuntimeError(
            "Text-prompt 3D reference generation is unavailable: SD.Next was retired in Pass 4A "
            "(awaiting Pass 4B ComfyUI FLUX 3 Image Klein wiring). Provide a front input_image instead."
        )

    def _stage_3d():
        res = run_assetfurnace_3d(
            out_dir=pdir / "3d",
            input_image=input_img,
            back_image=(payload.get("back_image") or "").strip(),
            prompt=prompt,
            prop_sheet=prop_sheet,
            resolution=int(payload.get("resolution", 1024)),
            seed=int(payload.get("seed", 42)),
            remove_bg=bool(payload.get("remove_bg", True)),
            finish_mesh=bool(payload.get("finish_mesh", True)),
            pixel_match=bool(payload.get("pixel_match", True)),
            target_faces=int(payload.get("target_faces", 20000)),
            target_height_m=float(payload.get("target_height_m", 1.8)),
            texture_size=int(payload.get("texture_size", 1024)),
            cleanup_mode=str(payload.get("cleanup_mode", "auto")),
            upright=bool(payload.get("upright", False)),
            auto_rig=bool(payload.get("auto_rig", False)),
            bone_names=str(payload.get("bone_names", "standard")),
            animation_move=str(payload.get("animation_move", "")),
            in_place=bool(payload.get("in_place", True)),
            export_roblox=bool(payload.get("export_roblox", False)),
            lods=str(payload.get("lods", "5000,2500,1000")),
        )
        note_str = f"{len(res.get('models', []))} GLB(s) in {res.get('elapsed_s')}s"
        if res.get("notes"):
            note_str += " | " + "; ".join(res["notes"][:2])
        return res.get("primary_model"), note_str, res

    res_3d = _run_stage(job_id, "assetfurnace_3d", done, _stage_3d)
    studio_free()
    return {"3d": res_3d, "project_dir": str(pdir)}

def _exec_music(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    payload = job["payload"]
    done = _completed_stages(job)

    def _stage_music():
        res = generate_music_track(
            prompt=str(payload.get("prompt") or ""),
            track_name=str(payload.get("track_name") or job.get("project_slug") or "noirshot-track"),
            duration=int(payload.get("duration") or 30),
            fmt=str(payload.get("format") or "flac"),
            instrumental=bool(payload.get("instrumental", True)),
        )
        note_str = f"{res.get('duration')}s {str(res.get('format') or 'flac').upper()} ({res.get('size_mb')} MB)"
        return res.get("file"), note_str, res

    res_music = _run_stage(job_id, "ace_music_flash", done, _stage_music)
    studio_free()
    return {
        "music": res_music,
        "output_file": res_music.get("file"),
        "audio_url": res_music.get("audio_url"),
        "project_dir": str(job.get("project_dir") or "/media/vigneswaran-m/Shared1/Music_Bank"),
    }


def _exec_music_master(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    payload = job["payload"]
    done = _completed_stages(job)

    def _stage_master():
        res = run_matchering(
            target_path=str(payload.get("target_path") or ""),
            reference_path=str(payload.get("reference_path") or ""),
            out_name=str(payload.get("out_name") or job.get("project_slug") or "mastered"),
            highpass=bool(payload.get("highpass", False)),
            tame_treble=bool(payload.get("tame_treble", False)),
        )
        after_lufs = (res.get("after") or {}).get("lufs")
        note_str = f"16-bit ({res.get('size_mb_16bit')} MB) & 24-bit ({res.get('size_mb_24bit')} MB)"
        if after_lufs is not None:
            note_str += f" · {after_lufs} LUFS"
        return res.get("output_24bit"), note_str, res

    res_master = _run_stage(job_id, "matchering_master", done, _stage_master)
    return {
        "master": res_master,
        "output_file": res_master.get("output_24bit"),
        "audio_url": res_master.get("audio_url_24bit"),
        "project_dir": res_master.get("out_dir") or "/mnt/ai_data/outputs/music/mastered",
    }


def _exec_music_stems(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    payload = job["payload"]
    done = _completed_stages(job)

    def _stage_stems():
        res = run_stem_separation(
            song_path=str(payload.get("song_path") or ""),
            fmt=str(payload.get("format") or "flac"),
        )
        note_str = f"{len(res.get('stems') or [])} stems ({res.get('format', 'flac').upper()})"
        return res.get("out_dir"), note_str, res

    res_stems = _run_stage(job_id, "stem_separation", done, _stage_stems)
    studio_free()
    return {
        "stems": res_stems,
        "output_file": res_stems.get("out_dir"),
        "project_dir": res_stems.get("out_dir") or "/mnt/ai_data/outputs/music/stems",
    }


CPU_WORKFLOWS: tuple[str, ...] = ("music_master",)


def start_cpu_job_thread(job: dict[str, Any]) -> dict[str, Any]:
    """Run a CPU-only workflow (e.g. music_master) immediately on a daemon thread, bypassing the GPU queue."""
    job_id = job["id"]
    workflow = job["workflow"]
    handler = WORKFLOW_HANDLERS.get(workflow)
    if handler is None:
        raise ValueError(f"Unsupported CPU workflow: {workflow}")
    from tools.jobs_db import _connect, _now
    with _connect() as conn:
        conn.execute(
            "UPDATE jobs SET status='running', started_at=?, finished_at=NULL, updated_at=? WHERE id=?",
            (_now(), _now(), job_id),
        )

    def _runner():
        t0 = time.monotonic()
        try:
            result = handler(job)
            finish_job(job_id, "completed", result=result, elapsed_s=round(time.monotonic() - t0, 2))
        except Exception as exc:
            finish_job(job_id, "failed", error=str(exc), elapsed_s=round(time.monotonic() - t0, 2))

    threading.Thread(target=_runner, name=f"cpu-job-{job_id}", daemon=True).start()
    from tools.jobs_db import get_job
    return get_job(job_id) or job


def _exec_image_batch(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    payload = job["payload"]
    done = _completed_stages(job)

    def _stage_batch():
        res = run_flux3_batch(
            prompts=list(payload.get("prompts") or []),
            slug=str(payload.get("slug") or job.get("project_slug") or "flux3-batch"),
            variations=int(payload.get("variations") or 1),
            width=int(payload.get("width") or 1024),
            height=int(payload.get("height") or 1024),
            seed=int(payload.get("seed") if payload.get("seed") is not None else -1),
            steps=int(payload.get("steps") or 16),
            upsampler=bool(payload.get("upsampler", True)),
            lora_name=str(payload.get("lora_name") or ""),
            lora_strength=float(payload.get("lora_strength") or 0.0),
        )
        note_str = f"{res.get('count', 0)} PNG(s) in {res.get('elapsed_s')}s"
        return res.get("primary_image"), note_str, res

    res_batch = _run_stage(job_id, "flux3_batch", done, _stage_batch)
    return {
        "batch": res_batch,
        "output_dir": res_batch.get("out_dir") if isinstance(res_batch, dict) else "",
        "project_dir": res_batch.get("out_dir") if isinstance(res_batch, dict) else str(job.get("project_dir") or ""),
    }


def _exec_image_edit(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job["id"]
    payload = job["payload"]
    done = _completed_stages(job)

    def _stage_edit():
        res = run_flux3_edit(
            input_image=str(payload.get("input_image") or ""),
            prompt=str(payload.get("prompt") or ""),
            output_name=str(payload.get("output_name") or job.get("project_slug") or "flux3-edit"),
            width=int(payload.get("width") or 1024),
            height=int(payload.get("height") or 1024),
            seed=int(payload.get("seed") if payload.get("seed") is not None else -1),
            steps=int(payload.get("steps") or 16),
            upsampler=bool(payload.get("upsampler", True)),
            lora_name=str(payload.get("lora_name") or ""),
            lora_strength=float(payload.get("lora_strength") or 0.0),
        )
        note_str = f"Edited PNG ({res.get('size_mb')} MB) in {res.get('elapsed_s')}s"
        return res.get("output_image"), note_str, res

    res_edit = _run_stage(job_id, "flux3_edit", done, _stage_edit)
    return {
        "edit": res_edit,
        "output_file": res_edit.get("output_image") if isinstance(res_edit, dict) else "",
        "image_url": res_edit.get("url") if isinstance(res_edit, dict) else "",
        "project_dir": res_edit.get("out_dir") if isinstance(res_edit, dict) else str(job.get("project_dir") or ""),
    }


WORKFLOW_HANDLERS = {
    "image_batch": _exec_image_batch,
    "image_edit": _exec_image_edit,
    "image_or_prompt_to_3d": _exec_image_or_prompt_to_3d,
    "music": _exec_music,
    "music_master": _exec_music_master,
    "music_stems": _exec_music_stems,
    "script_to_assets": _exec_script_to_assets,
    "tamil_video_to_dub": _exec_tamil_video_to_dub,
}


def _worker_loop() -> None:
    global _CURRENT_JOB_ID
    init_db()
    while not _STOP_EVENT.is_set():
        with _CONTROL_LOCK:
            paused = _QUEUE_PAUSED
        if paused:
            _STOP_EVENT.wait(1.0)
            continue
        job = claim_next_queued_job(exclude_workflows=CPU_WORKFLOWS)
        if not job:
            _STOP_EVENT.wait(1.5)
            continue
        job_id = job["id"]
        with _CONTROL_LOCK:
            _CURRENT_JOB_ID = job_id
            _CANCEL_JOBS.discard(job_id)
            _PAUSE_AFTER_STAGE_JOBS.discard(job_id)
        handler = WORKFLOW_HANDLERS.get(job["workflow"])
        if handler is None:
            finish_job(job_id, "failed", error=f"Unsupported workflow: {job['workflow']}")
            with _CONTROL_LOCK:
                _CURRENT_JOB_ID = None
            continue
        job_t0 = time.monotonic()
        try:
            result = handler(job)
            with _CONTROL_LOCK:
                was_cancelled = job_id in _CANCEL_JOBS
                was_paused = job_id in _PAUSE_AFTER_STAGE_JOBS
            if was_cancelled:
                finish_job(job_id, "cancelled", result=result, error="Stopped by user", elapsed_s=round(time.monotonic() - job_t0, 2))
            elif was_paused:
                finish_job(job_id, "paused", result=result, error="Paused by user — click Resume to continue")
            else:
                finish_job(job_id, "completed", result=result, elapsed_s=round(time.monotonic() - job_t0, 2))
        except JobCancelledError:
            try:
                studio_free()
            except Exception:
                pass
            finish_job(job_id, "cancelled", error="Stopped by user", elapsed_s=round(time.monotonic() - job_t0, 2))
        except JobPausedError:
            try:
                studio_free()
            except Exception:
                pass
            finish_job(job_id, "paused", error="Paused by user — click Resume to continue")
        except Exception as exc:
            try:
                studio_free()
            except Exception:
                pass
            with _CONTROL_LOCK:
                was_cancelled = job_id in _CANCEL_JOBS
            if was_cancelled:
                finish_job(job_id, "cancelled", error="Stopped by user", elapsed_s=round(time.monotonic() - job_t0, 2))
            else:
                finish_job(job_id, "failed", error=str(exc), elapsed_s=round(time.monotonic() - job_t0, 2))
        finally:
            with _CONTROL_LOCK:
                _CURRENT_JOB_ID = None
                _CANCEL_JOBS.discard(job_id)
                _PAUSE_AFTER_STAGE_JOBS.discard(job_id)



def start_worker() -> None:
    global _WORKER_THREAD
    if _WORKER_THREAD and _WORKER_THREAD.is_alive():
        return
    recover_stale_jobs()
    _STOP_EVENT.clear()
    _WORKER_THREAD = threading.Thread(target=_worker_loop, name="studio-job-worker", daemon=True)
    _WORKER_THREAD.start()


def stop_worker() -> None:
    _STOP_EVENT.set()
    if _WORKER_THREAD and _WORKER_THREAD.is_alive():
        _WORKER_THREAD.join(timeout=3.0)
