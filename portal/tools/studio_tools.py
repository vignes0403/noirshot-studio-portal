import base64
import datetime as dt
import json
import os
import re
import shutil
import socket as _af_socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from tools.diagnostics import get_vram_used_mb_fast
from tools.jobs_db import has_active_jobs_for_workflows, log_llm_usage

STUDIO_BIN = "/home/vigneswaran-m/.local/bin/studio"
QWEN_PY = "/mnt/ai_data/environments/qwen3-tts/bin/python"
QWEN_BATCH_SCRIPT = "/mnt/ai_data/agents/qwen_tts_batch.py"
WHISPER_SCRIPT = "/mnt/ai_data/agents/tamil_to_en_srt.py"
ACEMUSIC_BIN = "/home/vigneswaran-m/.local/bin/acemusic"
ACEMUSIC_URL = "http://127.0.0.1:23765"
ACEMUSIC_MODELS_HOME = Path("/mnt/ai_vault/models/ACE-Music-V1-Flash")
ACEMUSIC_OUT_DIR = Path("/media/vigneswaran-m/Shared1/Music_Bank")
COMFYUI_URL = "http://127.0.0.1:8188"
COMFYUI_APP_DIR = Path("/mnt/ai_data/environments/comfyui/app")
COMFYUI_OUT_DIR = COMFYUI_APP_DIR / "output"
COMFYUI_AUDIO_OUT_DIR = COMFYUI_OUT_DIR / "audio"
COMFYUI_WORKFLOWS_DIR = COMFYUI_APP_DIR / "user" / "default" / "workflows"
MATCHERING_PY = "/mnt/ai_data/environments/matchering/venv/bin/python"
MATCHERING_SCRIPT = "/mnt/ai_data/environments/matchering/master.py"
MUSIC_MASTERED_DIR = Path("/mnt/ai_data/outputs/music/mastered")
MUSIC_STEMS_DIR = Path("/mnt/ai_data/outputs/music/stems")
MUSIC_REFERENCES_DIR = Path("/mnt/ai_data/outputs/music/references")
COMFYUI_MANIFEST_FILE = COMFYUI_WORKFLOWS_DIR / "workflows_manifest.json"
COMFYUI_IDLE_TIMEOUT_S = 900.0
_comfy_last_active = time.monotonic()
_comfy_watchdog_stop = threading.Event()
_comfy_watchdog_thread: threading.Thread | None = None

PROJECTS_ROOT = Path("/mnt/ai_data/outputs/projects")
ALLOWED_MEDIA_ROOTS = (
    Path("/mnt/ai_data/outputs").resolve(),
    Path("/mnt/ai_vault").resolve(),
    Path("/media/vigneswaran-m/Shared1").resolve(),
    COMFYUI_OUT_DIR.resolve(),
    Path("/tmp").resolve(),
)


STUDIO_PROFILES: tuple[str, ...] = ("balanced", "performance")


def normalize_studio_profile(profile: str | None) -> str:
    """Return 'balanced' or 'performance'; legacy 'speed' or unknown values normalize to 'balanced'."""
    key = (profile or "").strip().lower()
    if key == "performance":
        return "performance"
    return "balanced"


def sanitize_slug(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (slug or "session").lower().strip()).strip("-")
    return cleaned[:60] or "session"


def ensure_project_dir(slug: str) -> Path:
    clean = sanitize_slug(slug) or "session"
    date_tag = dt.datetime.now().strftime("%b%d%y").lower()  # e.g. dec1626, jan3027
    base = PROJECTS_ROOT / f"{clean}_{date_tag}"
    target = base
    idx = 2
    while target.exists():
        target = PROJECTS_ROOT / f"{clean}_{date_tag}_{idx}"
        idx += 1
    for sub in ("voice", "images", "subtitles", "3d", "notes"):
        (target / sub).mkdir(parents=True, exist_ok=True)
    latest = PROJECTS_ROOT / "latest"
    try:
        if latest.is_symlink() or latest.exists():
            latest.unlink()
        latest.symlink_to(target)
    except OSError:
        pass
    return target


def validate_media_input(path_str: str) -> Path:
    p = Path(path_str).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    for root in ALLOWED_MEDIA_ROOTS:
        try:
            p.relative_to(root)
            return p
        except ValueError:
            continue
    raise PermissionError(f"Path outside allowlisted media roots: {p}")


def get_vram_used_mb() -> int | None:
    return get_vram_used_mb_fast()


def _run_allowlisted(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Command failed").strip()
        raise RuntimeError(f"{Path(cmd[0]).name} failed ({proc.returncode}): {err[-600:]}")
    return proc


def studio_free() -> dict[str, Any]:
    stop_comfyui()
    _run_allowlisted([STUDIO_BIN, "free"], timeout=60)
    return {"vram_used_mb": get_vram_used_mb()}


def run_whisper_translate(
    input_media: str,
    out_srt: Path,
    offline: bool = True,
    num_beams: int = 5,
) -> dict[str, Any]:
    media = validate_media_input(input_media)
    out_srt.parent.mkdir(parents=True, exist_ok=True)
    studio_free()
    cmd = [
        QWEN_PY,
        WHISPER_SCRIPT,
        str(media),
        "-o",
        str(out_srt),
        "--num-beams",
        str(int(num_beams)),
    ]
    if offline:
        cmd.append("--offline")
    proc = _run_allowlisted(cmd, timeout=1800)
    return {"srt_path": str(out_srt), "stdout": proc.stdout.strip()[-400:]}


def run_qwen_tts_lines(
    lines: list[str],
    out_dir: Path,
    prefix: str = "line",
    language: str = "English",
    x_vector_only: bool = True,
) -> dict[str, Any]:
    clean_lines = [ln.strip() for ln in lines if ln and ln.strip()]
    if not clean_lines:
        raise ValueError("No text lines provided for Qwen3-TTS")
    out_dir.mkdir(parents=True, exist_ok=True)
    studio_free()
    manifest_path = out_dir / f"{prefix}_manifest.json"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(clean_lines, tmp)
        tmp_path = Path(tmp.name)
    try:
        cmd = [
            QWEN_PY,
            QWEN_BATCH_SCRIPT,
            "--input-json",
            str(tmp_path),
            "--output-dir",
            str(out_dir),
            "--prefix",
            sanitize_slug(prefix),
            "--language",
            language,
            "--manifest-out",
            str(manifest_path),
        ]
        if x_vector_only:
            cmd.append("--x-vector-only")
        _run_allowlisted(cmd, timeout=1800)
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    finally:
        tmp_path.unlink(missing_ok=True)


def run_qwen_tts_from_srt(
    srt_path: Path,
    out_dir: Path,
    prefix: str = "dub",
    language: str = "English",
) -> dict[str, Any]:
    if not srt_path.exists():
        raise FileNotFoundError(f"SRT not found: {srt_path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    studio_free()
    manifest_path = out_dir / f"{prefix}_manifest.json"
    cmd = [
        QWEN_PY,
        QWEN_BATCH_SCRIPT,
        "--srt",
        str(srt_path),
        "--output-dir",
        str(out_dir),
        "--prefix",
        sanitize_slug(prefix),
        "--language",
        language,
        "--manifest-out",
        str(manifest_path),
    ]
    _run_allowlisted(cmd, timeout=1800)
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def normalize_audio_lufs(wav_in: Path, wav_out: Path) -> Path:
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    _run_allowlisted(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(wav_in),
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-ar",
            "48000",
            "-ac",
            "1",
            str(wav_out),
        ],
        timeout=300,
    )
    return wav_out


def concat_and_normalize_wavs(wav_paths: list[Path], out_wav: Path) -> Path:
    if not wav_paths:
        raise ValueError("No WAV files to concatenate")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    if len(wav_paths) == 1:
        return normalize_audio_lufs(wav_paths[0], out_wav)
    with tempfile.TemporaryDirectory() as tmpdir:
        lst = Path(tmpdir) / "concat.txt"
        raw_join = Path(tmpdir) / "joined.wav"
        lst.write_text(
            "\n".join(f"file '{p.resolve()}'" for p in wav_paths) + "\n",
            encoding="utf-8",
        )
        _run_allowlisted(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(lst),
                "-c:a",
                "pcm_s16le",
                str(raw_join),
            ],
            timeout=300,
        )
        return normalize_audio_lufs(raw_join, out_wav)


def _srt_ts_to_ass(ts: str) -> str:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", ts.strip())
    if not m:
        return "0:00:00.00"
    hh, mm, ss, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)[:3].ljust(3, "0"))
    cs = min(99, round(ms / 10.0))
    return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"


def srt_to_noirshot_ass(srt_path: Path, ass_path: Path) -> Path:
    raw = srt_path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\r?\n\r?\n+", raw.strip())
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: NOIRSHOT,DejaVu Sans,54,&H00EDE8E4,&H00FF8F16,&H00100B08,&H90100B08,"
        "-1,0,0,0,100,100,0,0,1,3,1,2,80,80,75,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) >= 3 and "-->" in lines[1]:
            start_s, end_s = lines[1].split("-->", 1)
            text = r"\N".join(lines[2:]).replace("{", "(").replace("}", ")")
            events.append(
                f"Dialogue: 0,{_srt_ts_to_ass(start_s)},{_srt_ts_to_ass(end_s)},NOIRSHOT,,0,0,0,,{text}"
            )
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path


IMAGE_MODEL_PRESETS = {
    "FLUX 3 Image Klein (ComfyUI)": "Distilled INT8 (:8188, /mnt/ai_vault/models/ComfyUI)",
}

LLM_MODEL_PRESETS: list[str] = []  # Idle: pull a model with Ollama and add its tag here later


def run_local_llm(
    prompt: str,
    model: str = "",
    system_prompt: str = "",
    unload_after: bool = True,
) -> dict[str, Any]:
    if not LLM_MODEL_PRESETS:
        raise ValueError("Local LLM is currently idle (no models installed). Pull a model with Ollama to enable.")
    if model not in LLM_MODEL_PRESETS:
        raise ValueError(f"Model not in allowlist: {model}")
    if not (prompt or "").strip():
        raise ValueError("Prompt cannot be empty")
    studio_free()
    messages = []
    if system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt.strip()})
    messages.append({"role": "user", "content": prompt.strip()})
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": 0 if unload_after else "5m",
    }
    t0 = time.time()
    with httpx.Client(timeout=300.0) as client:
        resp = client.post("http://127.0.0.1:11434/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
    reply = (data.get("message") or {}).get("content", "").strip()
    elapsed = round(time.time() - t0, 2)
    p_tok = int(data.get("prompt_eval_count") or 0)
    c_tok = int(data.get("prompt_eval_cached_count") or 0)
    o_tok = int(data.get("eval_count") or 0)
    eval_ns = int(data.get("eval_duration") or 0)
    tps = round(o_tok / (eval_ns / 1e9), 2) if (o_tok and eval_ns > 0) else 0.0
    try:
        log_llm_usage(
            model=model,
            source="studio_reason",
            prompt_tokens=p_tok,
            cached_tokens=c_tok,
            completion_tokens=o_tok,
            elapsed_s=elapsed,
            tok_per_sec=tps,
        )
    except Exception:
        pass
    return {
        "model": model,
        "elapsed_s": elapsed,
        "vram_used_mb": get_vram_used_mb(),
        "prompt_tokens": p_tok,
        "completion_tokens": o_tok,
        "tok_per_sec": tps,
        "response": reply,
    }


# === AssetFurnace 3D Studio Integration (:8777) ===
import re as _af_re
import subprocess as _af_subprocess

AF_ROOT = Path("/mnt/ai_data/apps/assetfurnace")
AF_PY = AF_ROOT / ".venv/bin/python"
AF_URL = "http://127.0.0.1:8777"
AF_OUTPUT_ROOT = (AF_ROOT / "output").resolve()
AF_MODELS_HOME = Path("/mnt/ai_vault/models")
_AF_HELP_CACHE: dict[str, str] = {}


def _af_port_open() -> bool:
    try:
        with _af_socket.create_connection(("127.0.0.1", 8777), timeout=1.0):
            return True
    except OSError:
        return False


def _af_csrf_headers() -> dict[str, str]:
    headers: dict[str, str] = {"X-Requested-With": "XMLHttpRequest"}
    for rel in ("viewer/request-header.js", "viewer/request_utils.py"):
        fp = AF_ROOT / rel
        if fp.is_file():
            content = fp.read_text(encoding="utf-8", errors="ignore")
            m = _af_re.search(r"""['"](X-[A-Za-z0-9-]+)['"]\s*[,:=]\s*['"]([^'"]+)['"]""", content)
            if m:
                headers[m.group(1)] = m.group(2)
            else:
                m2 = _af_re.search(r"""['"](X-[A-Za-z0-9-]+)['"]""", content)
                if m2:
                    headers[m2.group(1)] = "1"
    return headers


def _af_blender_bin() -> str:
    cand = Path.home() / "Applications/blender-5.3.0-linux-x64/blender"
    if cand.is_file():
        return str(cand)
    return shutil.which("blender") or ""


def _af_script_help(script_rel: str) -> str:
    if script_rel in _AF_HELP_CACHE:
        return _AF_HELP_CACHE[script_rel]
    script_path = AF_ROOT / script_rel
    if not script_path.is_file() or not AF_PY.is_file():
        _AF_HELP_CACHE[script_rel] = ""
        return ""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(AF_ROOT)
    res = _af_subprocess.run(
        [str(AF_PY), str(script_path), "--help"],
        cwd=str(AF_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    out = (res.stdout or "") + "\n" + (res.stderr or "")
    _AF_HELP_CACHE[script_rel] = out
    return out


def _af_run_py(script_rel: str, args: list[str], timeout: int = 2400) -> str:
    script_path = AF_ROOT / script_rel
    if not script_path.is_file():
        raise FileNotFoundError(f"AssetFurnace script not found: {script_path}")
    if not AF_PY.is_file():
        raise FileNotFoundError(f"AssetFurnace venv python not found: {AF_PY}")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(AF_ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    res = _af_subprocess.run(
        [str(AF_PY), "-u", str(script_path), *args],
        cwd=str(AF_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    tail = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()[-1800:]
    if res.returncode != 0:
        raise RuntimeError(f"{script_rel} failed (exit {res.returncode}): {tail}")
    return tail


def get_assetfurnace_status() -> dict[str, Any]:
    sv_dir = AF_MODELS_HOME / "pixal3d-cpp/pixal3d-sv"
    mv_dir = AF_MODELS_HOME / "pixal3d-cpp/pixal3d-q8_0-v1"
    sv_ggufs = list(sv_dir.glob("*.gguf")) if sv_dir.is_dir() else []
    mv_ggufs = list(mv_dir.glob("*.gguf")) if mv_dir.is_dir() else []

    biref_ready = (
        any(
            d.is_dir() and any("birefnet" in f.name.lower() and f.suffix.lower() == ".onnx" for f in d.iterdir())
            for d in (sv_dir, AF_MODELS_HOME / "u2net", AF_MODELS_HOME, Path.home() / ".u2net")
        )
        or (
            AF_MODELS_HOME.is_dir()
            and any(
                "birefnet" in f.name.lower()
                for f in AF_MODELS_HOME.glob("*/*.onnx")
            )
        )
    )

    skintokens_dir = AF_ROOT / "vendor/SkinTokens"
    skintokens_venv = (
        any(skintokens_dir.glob(".venv*/bin/python")) or any(skintokens_dir.glob("venv*/bin/python"))
        if skintokens_dir.is_dir()
        else False
    )
    hub_dirs = (
        AF_MODELS_HOME / "huggingface/hub",
        AF_MODELS_HOME / "hf_cache/hub",
        AF_MODELS_HOME / "hub",
        Path.home() / ".cache/huggingface/hub",
    )
    skintokens_weights = any(
        hd.is_dir() and any("skintoken" in entry.name.lower() for entry in hd.iterdir())
        for hd in hub_dirs
    )

    gltfpack = shutil.which("gltfpack") or (
        str(AF_ROOT / "vendor/gltfpack/gltfpack")
        if (AF_ROOT / "vendor/gltfpack/gltfpack").is_file()
        else ""
    )
    blender_bin = _af_blender_bin()

    return {
        "online": _af_port_open(),
        "url": f"{AF_URL}/viewer/studio.html",
        "installed": (AF_ROOT / "lab").is_file(),
        "vault_mounted": AF_MODELS_HOME.exists(),
        "shared1_mounted": Path("/media/vigneswaran-m/Shared1").exists(),
        "components": {
            "pixal3d_sv": {"ready": len(sv_ggufs) > 0, "gguf_files": len(sv_ggufs)},
            "pixal3d_mv": {"ready": len(mv_ggufs) > 0, "gguf_files": len(mv_ggufs)},
            "birefnet": {"ready": biref_ready},
            "blender_finish": {"ready": bool(blender_bin), "path": blender_bin},
            "skintokens_rig": {
                "ready": bool(skintokens_dir.is_dir() and (skintokens_venv or skintokens_weights)),
                "venv_found": skintokens_venv,
                "weights_found": skintokens_weights,
            },
            "gltfpack": {"ready": bool(gltfpack), "path": gltfpack},
        },
    }


def _stop_pattern_local(pattern: str) -> bool:
    """Stop processes matching regex pattern cleanly (TERM -> wait 5s -> KILL)."""
    check = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, check=False)
    if check.returncode != 0:
        return False
    subprocess.run(["pkill", "-TERM", "-f", pattern], capture_output=True, check=False)
    for _ in range(5):
        time.sleep(1.0)
        if subprocess.run(["pgrep", "-f", pattern], capture_output=True, check=False).returncode != 0:
            return True
    subprocess.run(["pkill", "-KILL", "-f", pattern], capture_output=True, check=False)
    return True


def _acemusic_port_open() -> bool:
    try:
        with _af_socket.create_connection(("127.0.0.1", 23765), timeout=0.15):
            return True
    except OSError:
        return False


def stop_assetfurnace() -> dict[str, Any]:
    """Stop only AssetFurnace (:8777) cleanly without disturbing other GPU services."""
    stopped = _stop_pattern_local(r"[v]iewer/serve\.py")
    with _STUDIO_WATCHDOG_LOCK:
        _WATCHED_LAST_ACTIVE.pop("assetfurnace", None)
    return {"ok": True, "stopped": stopped, "online": _af_port_open()}


def stop_music() -> dict[str, Any]:
    """Stop only legacy ACE Music (:23765) cleanly without disturbing other GPU services."""
    had_proc = _acemusic_port_open()
    if Path(ACEMUSIC_BIN).is_file() and had_proc:
        subprocess.run([ACEMUSIC_BIN, "service", "stop"], capture_output=True, text=True, timeout=20, check=False)
    stopped_extra = _stop_pattern_local(r"[a]cemusic-lm|[a]cemusic-audio|[a]cemusic serve")
    with _STUDIO_WATCHDOG_LOCK:
        _WATCHED_LAST_ACTIVE.pop("acemusic", None)
    return {"ok": True, "stopped": bool(had_proc or stopped_extra), "online": _acemusic_port_open()}


# === PASS 3E: 15-MINUTE AUTO-IDLE WATCHDOG (:8777 & :23765) ===
try:
    STUDIO_IDLE_TIMEOUT_SEC = max(0, int(os.environ.get("STUDIO_IDLE_TIMEOUT_SEC", "900")))
except ValueError:
    STUDIO_IDLE_TIMEOUT_SEC = 900
STUDIO_WATCHDOG_POLL_SEC = 60.0
_STUDIO_WATCHDOG_LOCK = threading.Lock()
_STUDIO_WATCHDOG_STOP = threading.Event()
_STUDIO_WATCHDOG_THREAD: threading.Thread | None = None
_WATCHED_LAST_ACTIVE: dict[str, float] = {}
_WATCHED_SERVICES: dict[str, dict[str, Any]] = {
    "assetfurnace": {
        "label": "AssetFurnace (:8777)",
        "port": 8777,
        "workflows": ("image_or_prompt_to_3d",),
    },
    "acemusic": {
        "label": "ACE Music (:23765)",
        "port": 23765,
        "workflows": ("music", "music_stems"),
    },
}


def touch_service_activity(service: str, now: float | None = None) -> None:
    """Record activity for a watched service so its auto-idle timer resets."""
    if service not in _WATCHED_SERVICES:
        return
    ts = time.monotonic() if now is None else float(now)
    with _STUDIO_WATCHDOG_LOCK:
        _WATCHED_LAST_ACTIVE[service] = ts


def _is_watched_service_running(service: str) -> bool:
    if service == "assetfurnace":
        return _af_port_open()
    if service == "acemusic":
        return _acemusic_port_open()
    return False


def _is_assetfurnace_busy() -> bool:
    if has_active_jobs_for_workflows(_WATCHED_SERVICES["assetfurnace"]["workflows"]):
        return True
    proc = subprocess.run(
        ["pgrep", "-f", r"[p]ixal3d|[r]etopo_repaint|[f]inish_props|[b]lender_split_props|[b]lender.*--background|[s]kintokens"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _is_acemusic_busy() -> bool:
    if has_active_jobs_for_workflows(_WATCHED_SERVICES["acemusic"]["workflows"]):
        return True
    if not Path(ACEMUSIC_BIN).is_file():
        return False
    try:
        proc = subprocess.run([ACEMUSIC_BIN, "ps", "--json"], capture_output=True, text=True, timeout=3, check=False)
        if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            info = json.loads(proc.stdout)
            if info.get("busy") or (info.get("generating") or []):
                return True
    except Exception:
        pass
    return False


def _is_watched_service_busy(service: str) -> bool:
    if service == "assetfurnace":
        return _is_assetfurnace_busy()
    if service == "acemusic":
        return _is_acemusic_busy()
    return False


def _stop_watched_service(service: str) -> dict[str, Any]:
    if service == "assetfurnace":
        return stop_assetfurnace()
    if service == "acemusic":
        return stop_music()
    return {"ok": False, "stopped": False}


def run_idle_watchdog_sweep(now: float | None = None, timeout_sec: int | None = None) -> dict[str, Any]:
    """Evaluate AssetFurnace (:8777) and ACE Music (:23765) and stop only genuinely idle services."""
    timeout = STUDIO_IDLE_TIMEOUT_SEC if timeout_sec is None else max(0, int(timeout_sec))
    ts = time.monotonic() if now is None else float(now)
    result: dict[str, Any] = {
        "idle_timeout_sec": timeout,
        "enabled": timeout > 0,
        "checked": [],
        "seeded": [],
        "busy": [],
        "stopped": [],
    }
    if timeout <= 0:
        return result

    for service, meta in _WATCHED_SERVICES.items():
        result["checked"].append(service)
        if not _is_watched_service_running(service):
            with _STUDIO_WATCHDOG_LOCK:
                _WATCHED_LAST_ACTIVE.pop(service, None)
            continue

        with _STUDIO_WATCHDOG_LOCK:
            last_active = _WATCHED_LAST_ACTIVE.get(service)
            if last_active is None:
                # Seed full window for externally launched services.
                _WATCHED_LAST_ACTIVE[service] = ts
                result["seeded"].append(service)
                continue

        if _is_watched_service_busy(service):
            with _STUDIO_WATCHDOG_LOCK:
                _WATCHED_LAST_ACTIVE[service] = ts
            result["busy"].append(service)
            continue

        idle_s = max(0.0, ts - last_active)
        if idle_s >= timeout:
            _stop_watched_service(service)
            with _STUDIO_WATCHDOG_LOCK:
                _WATCHED_LAST_ACTIVE.pop(service, None)
            print(f"[watchdog] Auto-stopped {meta['label']} after {int(idle_s)}s idle", flush=True)
            result["stopped"].append({"service": service, "idle_sec": int(idle_s)})
    return result


def get_watchdog_telemetry(now: float | None = None) -> dict[str, Any]:
    """Return lightweight idle-watchdog state for /diagnostics/dock."""
    timeout = STUDIO_IDLE_TIMEOUT_SEC
    ts = time.monotonic() if now is None else float(now)
    services_out: dict[str, Any] = {}
    for service, meta in _WATCHED_SERVICES.items():
        running = _is_watched_service_running(service)
        if not running:
            with _STUDIO_WATCHDOG_LOCK:
                _WATCHED_LAST_ACTIVE.pop(service, None)
            services_out[service] = {
                "port": meta["port"],
                "running": False,
                "idle_sec": None,
                "auto_stop_in_sec": None,
            }
            continue
        with _STUDIO_WATCHDOG_LOCK:
            last_active = _WATCHED_LAST_ACTIVE.get(service)
            if last_active is None:
                last_active = ts
                _WATCHED_LAST_ACTIVE[service] = ts
        idle_sec = max(0, int(ts - last_active))
        remaining = max(0, int(timeout - idle_sec)) if timeout > 0 else None
        services_out[service] = {
            "port": meta["port"],
            "running": True,
            "idle_sec": idle_sec,
            "auto_stop_in_sec": remaining,
        }
    return {
        "idle_timeout_sec": timeout,
        "enabled": timeout > 0,
        "poll_interval_sec": int(STUDIO_WATCHDOG_POLL_SEC),
        "services": services_out,
    }


def _studio_idle_watchdog_loop() -> None:
    while not _STUDIO_WATCHDOG_STOP.wait(STUDIO_WATCHDOG_POLL_SEC):
        try:
            run_idle_watchdog_sweep()
        except Exception as exc:
            print(f"[watchdog] error: {exc}", flush=True)


def start_studio_idle_watchdog() -> None:
    global _STUDIO_WATCHDOG_THREAD
    if STUDIO_IDLE_TIMEOUT_SEC <= 0:
        return
    if _STUDIO_WATCHDOG_THREAD and _STUDIO_WATCHDOG_THREAD.is_alive():
        return
    _STUDIO_WATCHDOG_STOP.clear()
    now = time.monotonic()
    for service in _WATCHED_SERVICES:
        if _is_watched_service_running(service):
            touch_service_activity(service, now=now)
    _STUDIO_WATCHDOG_THREAD = threading.Thread(
        target=_studio_idle_watchdog_loop,
        name="studio-idle-watchdog",
        daemon=True,
    )
    _STUDIO_WATCHDOG_THREAD.start()


def stop_studio_idle_watchdog() -> None:
    _STUDIO_WATCHDOG_STOP.set()


def launch_assetfurnace_ui() -> dict[str, Any]:
    if not AF_MODELS_HOME.exists():
        raise RuntimeError("/mnt/ai_vault/models is not mounted")
    _run_allowlisted([STUDIO_BIN, "3d"], timeout=60)
    touch_service_activity("assetfurnace")
    return get_assetfurnace_status()


def get_music_status() -> dict[str, Any]:
    """Return live TCP reachability, backend device, and paths for ACE Music V1 Flash (:23765)."""
    online = False
    device = "Vulkan0"
    try:
        with _af_socket.create_connection(("127.0.0.1", 23765), timeout=0.15):
            online = True
    except OSError:
        online = False
    if online:
        try:
            proc = subprocess.run([ACEMUSIC_BIN, "ps", "--json"], capture_output=True, text=True, timeout=2, check=False)
            if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
                info = json.loads(proc.stdout)
                device = str(info.get("device") or "Vulkan0")
        except Exception:
            pass
    return {
        "online": online,
        "port": 23765,
        "url": ACEMUSIC_URL + "/",
        "device": device,
        "models_ready": ACEMUSIC_MODELS_HOME.is_dir() and (ACEMUSIC_MODELS_HOME / "gguf" / "dit.gguf").is_file(),
        "models_dir": str(ACEMUSIC_MODELS_HOME),
        "out_dir": str(ACEMUSIC_OUT_DIR),
    }


def launch_music_ui() -> dict[str, Any]:
    """Free GPU workloads via `studio music` and start ACE Music V1 Flash on :23765."""
    if not ACEMUSIC_MODELS_HOME.exists():
        raise RuntimeError("/mnt/ai_vault/models/ACE-Music-V1-Flash is not mounted")
    _run_allowlisted([STUDIO_BIN, "music"], timeout=120)
    touch_service_activity("acemusic")
    return get_music_status()


_MUSIC_LIB_ROOTS: tuple[tuple[str, str, Path], ...] = (
    ("music_bank", "", ACEMUSIC_OUT_DIR),
    ("comfyui", "comfyui/", COMFYUI_AUDIO_OUT_DIR),
    ("mastered", "mastered/", MUSIC_MASTERED_DIR),
    ("stems", "stems/", MUSIC_STEMS_DIR),
    ("references", "references/", MUSIC_REFERENCES_DIR),
)


def list_music_references(limit: int = 50) -> list[dict[str, Any]]:
    """List audio reference tracks in /mnt/ai_data/outputs/music/references/."""
    MUSIC_REFERENCES_DIR.mkdir(parents=True, exist_ok=True)
    exts = {".flac", ".wav", ".mp3"}
    files = sorted(
        (p for p in MUSIC_REFERENCES_DIR.iterdir() if p.is_file() and p.suffix.lower() in exts),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items: list[dict[str, Any]] = []
    for p in files[: max(1, min(limit, 100))]:
        st = p.stat()
        rel = f"references/{p.name}"
        items.append(
            {
                "name": p.name,
                "source": "references",
                "rel_path": rel,
                "path": str(p),
                "format": p.suffix.lstrip(".").lower(),
                "audio_url": f"/music/file?path={quote(rel)}",
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "modified": int(st.st_mtime),
            }
        )
    return items


def _music_audio_url_for_path(p: Path) -> str | None:
    """Return a /music/file URL if `p` resides inside one of the music library roots."""
    rp = p.resolve()
    for _source, prefix, root in _MUSIC_LIB_ROOTS:
        if not root.exists():
            continue
        try:
            rel = rp.relative_to(root.resolve()).as_posix()
            return f"/music/file?path={quote(prefix + rel)}"
        except ValueError:
            continue
    return None


def list_music_library(limit: int = 20) -> list[dict[str, Any]]:
    """List recent generated, mastered, and stem audio tracks across Music_Bank, ComfyUI, and outputs/music."""
    exts = {".flac", ".wav", ".mp3"}
    found: list[tuple[Path, str, str]] = []
    for source, prefix, root in _MUSIC_LIB_ROOTS:
        if not root.is_dir():
            continue
        iterator = root.rglob("*") if source in ("comfyui", "stems") else root.iterdir()
        for p in iterator:
            if p.is_file() and p.suffix.lower() in exts:
                rel = f"{prefix}{p.relative_to(root).as_posix()}"
                found.append((p, source, rel))
    found.sort(key=lambda item: item[0].stat().st_mtime, reverse=True)
    items: list[dict[str, Any]] = []
    for p, source, rel in found[: max(1, min(limit, 100))]:
        st = p.stat()
        items.append(
            {
                "name": p.name,
                "source": source,
                "rel_path": rel,
                "path": str(p),
                "format": p.suffix.lstrip(".").lower(),
                "audio_url": f"/music/file?path={quote(rel)}",
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "modified": int(st.st_mtime),
            }
        )
    return items


def resolve_music_file(rel_path: str) -> Path:
    """Resolve a track path safely inside Music_Bank, ComfyUI audio output, or outputs/music/{mastered,stems}."""
    raw = (rel_path or "").strip()
    if not raw or "\x00" in raw:
        raise FileNotFoundError("Music file not found")
    for source, prefix, root in _MUSIC_LIB_ROOTS:
        if prefix and raw.startswith(prefix):
            root_res = root.resolve()
            sub = raw[len(prefix) :]
            target = (root_res / sub).resolve()
            if target.is_relative_to(root_res) and target.is_file():
                return target
            raise FileNotFoundError("Music file not found")
    out_root = ACEMUSIC_OUT_DIR.resolve()
    target = (out_root / raw).resolve()
    if target.is_relative_to(out_root) and target.is_file():
        return target
    raise FileNotFoundError("Music file not found")


_COMFYUI_WORKFLOW_META: dict[str, dict[str, str]] = {
    "flowB_primary_flash_yue2_bf16.json": {
        "label": "Flow B: Flash + YuE2 BF16",
        "role": "primary",
        "note": "Solo creator primary (per 2026-09-16 waiver in yue2__MODEL_LICENSE)",
    },
    "flowA_commercial_flash_bf16.json": {
        "label": "Flow A: Flash BF16 (Tiled VAE 64/16)",
        "role": "commercial_backup",
        "note": "Commercial-safe backup using VAEDecodeAudioTiled (tile=64, overlap=16)",
    },
}


def get_comfyui_status() -> dict[str, Any]:
    """Query ComfyUI (:8188) /api/system_stats for online status, device, and VRAM."""
    online = False
    device: str | None = None
    vram_free_mb: float | None = None
    vram_total_mb: float | None = None
    comfy_version: str | None = None
    try:
        with httpx.Client(timeout=1.0) as client:
            r = client.get(f"{COMFYUI_URL}/api/system_stats")
            if r.status_code == 200:
                online = True
                data = r.json()
                sys_info = data.get("system") or {}
                comfy_version = sys_info.get("comfyui_version")
                devices = data.get("devices") or []
                if devices:
                    d0 = devices[0]
                    device = str(d0.get("name") or d0.get("type") or "")
                    if d0.get("vram_free") is not None:
                        vram_free_mb = round(float(d0["vram_free"]) / (1024 * 1024), 1)
                    if d0.get("vram_total") is not None:
                        vram_total_mb = round(float(d0["vram_total"]) / (1024 * 1024), 1)
    except Exception:
        online = False
    return {
        "online": online,
        "port": 8188,
        "url": f"{COMFYUI_URL}/",
        "version": comfy_version,
        "device": device,
        "vram_free_mb": vram_free_mb,
        "vram_total_mb": vram_total_mb,
        "gpu_vram_used_mb": get_vram_used_mb(),
        "workflows_dir": str(COMFYUI_WORKFLOWS_DIR),
        "audio_out_dir": str(COMFYUI_AUDIO_OUT_DIR),
    }


def list_comfyui_workflows() -> dict[str, Any]:
    """Load and order ComfyUI workflows from workflows_manifest.json, appending unlisted JSONs."""
    workflows: list[dict[str, Any]] = []
    builtin_models: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    manifest_entries: list[dict[str, Any]] = []

    if COMFYUI_MANIFEST_FILE.is_file():
        try:
            data = json.loads(COMFYUI_MANIFEST_FILE.read_text(encoding="utf-8"))
            raw_entries = data.get("entries") or []
            if isinstance(raw_entries, list):
                manifest_entries = sorted(
                    (e for e in raw_entries if isinstance(e, dict)),
                    key=lambda e: int(e.get("order", 999)),
                )
        except Exception:
            manifest_entries = []

    for entry in manifest_entries:
        if entry.get("builtin"):
            builtin_models.append(
                {
                    "order": int(entry.get("order", 999)),
                    "name": entry.get("name") or entry.get("label") or entry.get("filename") or "Built-in Model",
                    "label": entry.get("label") or entry.get("name") or "Built-in Model",
                    "role": entry.get("role", "editing_lora"),
                    "badge": entry.get("badge") or str(entry.get("role", "builtin")).upper(),
                    "note": entry.get("note", "Built-in ComfyUI template"),
                    "builtin": True,
                }
            )
            continue
        fname = str(entry.get("filename") or "").strip()
        if not fname:
            continue
        fpath = COMFYUI_WORKFLOWS_DIR / fname
        if fpath.is_file():
            seen_files.add(fname)
            workflows.append(
                {
                    "order": int(entry.get("order", 999)),
                    "filename": fname,
                    "path": str(fpath),
                    "label": entry.get("label") or _COMFYUI_WORKFLOW_META.get(fname, {}).get("label", fpath.stem.replace("_", " ").title()),
                    "role": entry.get("role") or _COMFYUI_WORKFLOW_META.get(fname, {}).get("role", "custom"),
                    "badge": entry.get("badge") or str(entry.get("role", "custom")).upper(),
                    "note": entry.get("note") or _COMFYUI_WORKFLOW_META.get(fname, {}).get("note", "Saved ComfyUI workflow"),
                    "builtin": False,
                    "size_bytes": fpath.stat().st_size,
                }
            )

    if COMFYUI_WORKFLOWS_DIR.is_dir():
        for p in sorted(COMFYUI_WORKFLOWS_DIR.glob("*.json")):
            if p.name == COMFYUI_MANIFEST_FILE.name or p.name in seen_files:
                continue
            meta = _COMFYUI_WORKFLOW_META.get(p.name, {})
            workflows.append(
                {
                    "order": 999,
                    "filename": p.name,
                    "path": str(p),
                    "label": meta.get("label", p.stem.replace("_", " ").title()),
                    "role": meta.get("role", "custom"),
                    "badge": str(meta.get("role", "custom")).upper(),
                    "note": meta.get("note", "Saved ComfyUI workflow"),
                    "builtin": False,
                    "size_bytes": p.stat().st_size,
                }
            )

    ordered = sorted(workflows + builtin_models, key=lambda item: int(item.get("order", 999)))
    return {
        "workflows_dir": str(COMFYUI_WORKFLOWS_DIR),
        "manifest_path": str(COMFYUI_MANIFEST_FILE),
        "entries": ordered,
        "workflows": workflows,
        "builtin_models": builtin_models,
    }


def _touch_comfy_active() -> None:
    global _comfy_last_active
    _comfy_last_active = time.monotonic()


def _comfy_idle_watchdog_loop() -> None:
    while not _comfy_watchdog_stop.wait(60.0):
        try:
            status = get_comfyui_status()
            if not status.get("online"):
                continue
            active = False
            try:
                with httpx.Client(timeout=2.0) as client:
                    r = client.get(f"{COMFYUI_URL}/queue")
                    if r.status_code == 200:
                        q = r.json()
                        if (q.get("queue_running") or []) or (q.get("queue_pending") or []):
                            active = True
            except Exception:
                pass
            if active:
                _touch_comfy_active()
            else:
                idle_s = time.monotonic() - _comfy_last_active
                if idle_s >= COMFYUI_IDLE_TIMEOUT_S:
                    print(f"[comfyui-watchdog] Idle for {int(idle_s)}s (>= {int(COMFYUI_IDLE_TIMEOUT_S)}s); stopping ComfyUI (:8188).", flush=True)
                    stop_comfyui()
                    _touch_comfy_active()
        except Exception as exc:
            print(f"[comfyui-watchdog] error: {exc}", flush=True)


def start_comfyui_idle_watchdog() -> None:
    global _comfy_watchdog_thread
    if _comfy_watchdog_thread and _comfy_watchdog_thread.is_alive():
        return
    _comfy_watchdog_stop.clear()
    _touch_comfy_active()
    _comfy_watchdog_thread = threading.Thread(
        target=_comfy_idle_watchdog_loop,
        name="comfyui-idle-watchdog",
        daemon=True,
    )
    _comfy_watchdog_thread.start()


def stop_comfyui_idle_watchdog() -> None:
    _comfy_watchdog_stop.set()


def launch_comfyui() -> dict[str, Any]:
    """Free GPU workloads and launch ComfyUI on :8188 via studio CLI."""
    _run_allowlisted([STUDIO_BIN, "comfyui"], timeout=120)
    _touch_comfy_active()
    return get_comfyui_status()


def stop_comfyui() -> dict[str, Any]:
    """Stop ComfyUI (:8188) cleanly via studio CLI."""
    try:
        _run_allowlisted([STUDIO_BIN, "comfyui-stop"], timeout=30)
    except Exception:
        pass
    return get_comfyui_status()


def free_comfyui_vram() -> dict[str, Any]:
    """Ask running ComfyUI (:8188) to unload models and free cached VRAM via POST /api/free."""
    status = get_comfyui_status()
    if not status["online"]:
        return {"ok": False, "reason": "ComfyUI is offline", "status": status}
    with httpx.Client(timeout=15.0) as client:
        r = client.post(
            f"{COMFYUI_URL}/api/free",
            json={"unload_models": True, "free_memory": True},
        )
        r.raise_for_status()
    time.sleep(0.5)
    return {"ok": True, "status": get_comfyui_status()}


def _measure_lufs_and_peak(audio_path: Path) -> dict[str, float | None]:
    """Measure integrated LUFS (I) and true peak (dBTP) via ffmpeg ebur128."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(audio_path),
            "-filter_complex",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    txt = proc.stderr or ""
    lufs: float | None = None
    peak: float | None = None
    m_i = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", txt)
    if m_i:
        lufs = float(m_i[-1])
    m_p = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", txt)
    if m_p:
        peak = float(m_p[-1])
    return {"lufs": lufs, "true_peak_dbtp": peak}


def _infer_flow_license_hint(target: Path) -> str:
    low = str(target).lower()
    if "flowb" in low or "yue2" in low:
        return "Flow B (Flash+YuE2 BF16) — solo creator primary (per 2026-09-16 waiver in yue2__MODEL_LICENSE)"
    if "flowa" in low:
        return "Flow A (Flash BF16) — commercial-safe backup"
    return "General / check source track license"


def run_matchering(
    target_path: str,
    reference_path: str,
    out_name: str = "mastered",
    highpass: bool = False,
    tame_treble: bool = False,
) -> dict[str, Any]:
    """Run CPU-only Matchering 2.0.6 with optional Pre-EQ, LUFS/dBTP measurement, and .meta.json sidecar."""
    target = validate_media_input(target_path)
    reference = validate_media_input(reference_path)
    if not Path(MATCHERING_PY).is_file() or not Path(MATCHERING_SCRIPT).is_file():
        raise RuntimeError("Matchering environment or master.py not found")
    MUSIC_MASTERED_DIR.mkdir(parents=True, exist_ok=True)
    safe = sanitize_slug(out_name or f"{target.stem}_master")
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = MUSIC_MASTERED_DIR / f"{safe}_{ts}"
    out_16 = Path(f"{prefix}_16bit.wav")
    out_24 = Path(f"{prefix}_24bit.wav")
    sidecar = Path(f"{prefix}.meta.json")
    t0 = time.monotonic()

    tmp_eq_path: Path | None = None
    mg_target = target
    filters: list[str] = []
    if highpass:
        filters.append("highpass=f=30")
    if tame_treble:
        filters.append("treble=g=-2.5:f=4500")

    try:
        before_stats = _measure_lufs_and_peak(target)
        if filters:
            fd, tmp_name = tempfile.mkstemp(prefix="mg_preeq_", suffix=".wav", dir="/tmp")
            os.close(fd)
            tmp_eq_path = Path(tmp_name)
            _run_allowlisted(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(target),
                    "-af",
                    ",".join(filters),
                    "-c:a",
                    "pcm_s24le",
                    str(tmp_eq_path),
                ],
                timeout=300,
            )
            mg_target = tmp_eq_path

        _run_allowlisted([MATCHERING_PY, MATCHERING_SCRIPT, str(mg_target), str(reference), str(prefix)], timeout=600)
        if not out_16.is_file() or not out_24.is_file():
            raise RuntimeError("Matchering completed without creating both 16-bit and 24-bit WAV files")

        after_stats = _measure_lufs_and_peak(out_16)
    finally:
        if tmp_eq_path is not None and tmp_eq_path.exists():
            try:
                tmp_eq_path.unlink()
            except OSError:
                pass

    lufs_delta: float | None = None
    if before_stats["lufs"] is not None and after_stats["lufs"] is not None:
        lufs_delta = round(after_stats["lufs"] - before_stats["lufs"], 2)

    elapsed = round(time.monotonic() - t0, 2)
    rel_16 = f"mastered/{out_16.name}"
    rel_24 = f"mastered/{out_24.name}"
    license_hint = _infer_flow_license_hint(target)
    meta_doc = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "target": str(target),
        "reference": str(reference),
        "eq_flags": {"highpass_30hz": bool(highpass), "tame_treble_minus_2_5db_4500hz": bool(tame_treble)},
        "before": before_stats,
        "after": after_stats,
        "lufs_delta": lufs_delta,
        "license_hint": license_hint,
        "output_16bit": str(out_16),
        "output_24bit": str(out_24),
        "elapsed_s": elapsed,
    }
    sidecar.write_text(json.dumps(meta_doc, indent=2) + "\n", encoding="utf-8")

    return {
        "status": "completed",
        "target": str(target),
        "target_audio_url": _music_audio_url_for_path(target),
        "reference": str(reference),
        "eq_flags": meta_doc["eq_flags"],
        "before": before_stats,
        "after": after_stats,
        "lufs_delta": lufs_delta,
        "license_hint": license_hint,
        "sidecar": str(sidecar),
        "output_16bit": str(out_16),
        "output_24bit": str(out_24),
        "audio_url_16bit": f"/music/file?path={quote(rel_16)}",
        "audio_url_24bit": f"/music/file?path={quote(rel_24)}",
        "output_file": str(out_24),
        "audio_url": f"/music/file?path={quote(rel_24)}",
        "out_dir": str(MUSIC_MASTERED_DIR),
        "size_mb_16bit": round(out_16.stat().st_size / (1024 * 1024), 2),
        "size_mb_24bit": round(out_24.stat().st_size / (1024 * 1024), 2),
        "elapsed_s": elapsed,
    }


def _find_or_upload_acemusic_song(song: Path) -> str:
    """Return an ACE Music library song ID for `song`, uploading it if absent."""
    proc = subprocess.run([ACEMUSIC_BIN, "list", "--json"], capture_output=True, text=True, timeout=30, check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        raw = proc.stdout.strip()
        try:
            data = json.loads(raw)
            rows = data if isinstance(data, list) else data.get("songs") or data.get("items") or []
            for row in rows:
                if isinstance(row, dict) and (
                    row.get("title") == song.stem
                    or row.get("title") == song.name
                    or str(row.get("source_path") or "") == str(song)
                ):
                    sid = str(row.get("id") or "").strip()
                    if sid:
                        return sid
        except json.JSONDecodeError:
            pass
    up = _run_allowlisted([ACEMUSIC_BIN, "upload", "--json", str(song)], timeout=120)
    raw = (up.stdout or "").strip()
    brace = raw.find("{")
    if brace != -1:
        try:
            info = json.loads(raw[brace:])
            sid = str(info.get("id") or info.get("song_id") or "").strip()
            if sid:
                return sid
        except json.JSONDecodeError:
            pass
    return song.stem


def run_stem_separation(song_path: str, fmt: str = "flac") -> dict[str, Any]:
    """Run ACE Music stem separation on a validated audio file into outputs/music/stems/<safe>_<ts>/."""
    song = validate_media_input(song_path)
    clean_fmt = (fmt or "flac").lower().strip()
    if clean_fmt not in {"flac", "wav"}:
        raise ValueError("Format must be flac or wav")
    if not Path(ACEMUSIC_BIN).is_file():
        raise RuntimeError("acemusic CLI not found")
    # acemusic separate requires :23765 running (otherwise CLI auto-bootstraps Python 3.14 + ROCm vLLM on /).
    # Stop ComfyUI (:8188) first to guarantee single-GPU VRAM exclusivity.
    if get_comfyui_status().get("online"):
        stop_comfyui()
    if not get_music_status()["online"]:
        launch_music_ui()
    touch_service_activity("acemusic")
    MUSIC_STEMS_DIR.mkdir(parents=True, exist_ok=True)
    safe = sanitize_slug(song.stem)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = MUSIC_STEMS_DIR / f"{safe}_{ts}"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    song_ref = _find_or_upload_acemusic_song(song)
    proc = _run_allowlisted(
        [ACEMUSIC_BIN, "separate", "--format", clean_fmt, "-o", str(out_dir), "--json", song_ref],
        timeout=900,
    )
    stems = sorted(p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() in {".flac", ".wav"})
    meta: dict[str, Any] = {}
    raw = proc.stdout or ""
    brace = raw.find("{")
    if brace != -1:
        try:
            meta = json.loads(raw[brace:])
        except json.JSONDecodeError:
            meta = {}
    return {
        "status": "completed",
        "source": str(song),
        "song_ref": song_ref,
        "format": clean_fmt,
        "out_dir": str(out_dir),
        "stems": [
            {
                "name": p.name,
                "path": str(p),
                "audio_url": f"/music/file?path={quote('stems/' + p.relative_to(MUSIC_STEMS_DIR).as_posix())}",
                "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            }
            for p in stems
        ],
        "meta": meta,
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def generate_music_track(
    prompt: str,
    track_name: str = "noirshot-track",
    duration: int = 30,
    fmt: str = "flac",
    instrumental: bool = True,
) -> dict[str, Any]:
    """Ensure ACE Music (:23765) is active and generate a 48 kHz track into Shared1/Music_Bank."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("Prompt cannot be empty")
    if fmt not in ("flac", "wav", "mp3"):
        raise ValueError("Format must be flac, wav, or mp3")
    dur = max(10, min(int(duration), 600))
    if not ACEMUSIC_MODELS_HOME.exists():
        raise RuntimeError("/mnt/ai_vault/models/ACE-Music-V1-Flash is not mounted")

    ACEMUSIC_OUT_DIR.mkdir(parents=True, exist_ok=True)
    status = get_music_status()
    if not status["online"]:
        launch_music_ui()
    touch_service_activity("acemusic")

    slug = sanitize_slug(track_name) or "noirshot-track"
    date_tag = dt.datetime.now().strftime("%b%d%y").lower()
    out_file = ACEMUSIC_OUT_DIR / f"{slug}_{date_tag}.{fmt}"
    idx = 2
    while out_file.exists():
        out_file = ACEMUSIC_OUT_DIR / f"{slug}_{date_tag}_{idx}.{fmt}"
        idx += 1

    desc = clean_prompt
    if instrumental and "instrumental" not in desc.lower():
        desc = f"{desc}, instrumental"

    t0 = time.monotonic()
    cmd = [
        ACEMUSIC_BIN,
        "run",
        desc,
        "--duration",
        str(dur),
        "--format",
        fmt,
        "-o",
        str(out_file),
        "--json",
    ]
    proc = _run_allowlisted(cmd, timeout=600)
    if not out_file.is_file():
        raise RuntimeError("ACE Music finished without creating output audio file")

    meta: dict[str, Any] = {}
    raw = proc.stdout or ""
    brace = raw.find("{")
    if brace != -1:
        try:
            meta = json.loads(raw[brace:])
        except json.JSONDecodeError:
            meta = {}

    return {
        "status": "completed",
        "file": str(out_file),
        "rel_path": out_file.name,
        "audio_url": f"/music/file?path={quote(out_file.name)}",
        "format": fmt,
        "duration": meta.get("seconds", dur),
        "size_mb": round(out_file.stat().st_size / (1024 * 1024), 2),
        "seed": meta.get("seed"),
        "plan": meta.get("plan"),
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def list_assetfurnace_library(limit: int = 20) -> list[dict[str, Any]]:
    if not AF_OUTPUT_ROOT.is_dir():
        return []
    glbs = sorted(
        (p for p in AF_OUTPUT_ROOT.rglob("*.glb") if "steps" not in p.parts and "input" not in p.parts),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items: list[dict[str, Any]] = []
    for p in glbs[: max(1, min(limit, 100))]:
        rel = str(p.relative_to(AF_OUTPUT_ROOT))
        stage = "raw"
        if rel.startswith("animate/"):
            stage = "rigged/animated"
        elif rel.startswith("finish/"):
            stage = "finished"
        elif rel.startswith("props/"):
            stage = "prop-lod"
        items.append(
            {
                "name": p.name,
                "rel_path": rel,
                "stage": stage,
                "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
                "modified": int(p.stat().st_mtime),
            }
        )
    return items


def resolve_assetfurnace_file(rel_path: str) -> Path:
    target = (AF_OUTPUT_ROOT / rel_path).resolve()
    if not target.is_relative_to(AF_OUTPUT_ROOT) or not target.is_file():
        raise FileNotFoundError("AssetFurnace file not found")
    return target


def _validate_af_image(image_path: str) -> Path:
    p = Path(image_path).expanduser().resolve()
    allowed = (
        Path("/mnt/ai_data/outputs/projects").resolve(),
        Path("/media/vigneswaran-m/Shared1").resolve(),
        AF_OUTPUT_ROOT,
        Path("/tmp").resolve(),
    )
    if not any(p.is_relative_to(r) for r in allowed):
        raise PermissionError(f"Image outside allowed roots: {p}")
    if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise FileNotFoundError(f"Valid image file not found: {p}")
    return p


def _af_poll_job(client: httpx.Client, status_url: str, timeout_s: int = 1800) -> dict[str, Any]:
    url = status_url if status_url.startswith("http") else f"{AF_URL}{status_url}"
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        r = client.get(url, headers=_af_csrf_headers())
        r.raise_for_status()
        last = r.json()
        st = str(last.get("status", "")).lower()
        if st in ("done", "completed", "finished"):
            return last
        if st in ("error", "failed", "cancelled"):
            raise RuntimeError(f"AssetFurnace job failed: {last.get('error') or last}")
        time.sleep(2.5)
    raise TimeoutError(f"AssetFurnace job timed out after {timeout_s}s: {last}")


def _af_try_rig_and_animate(
    source_glb: Path,
    out_dir: Path,
    bone_names: str = "standard",
    animation_move: str = "",
    in_place: bool = True,
) -> dict[str, Any]:
    info: dict[str, Any] = {"rigged_glb": "", "animated_glb": "", "note": ""}
    _run_allowlisted([STUDIO_BIN, "3d"], timeout=60)
    for _ in range(30):
        if _af_port_open():
            break
        time.sleep(1.0)
    if not _af_port_open():
        info["note"] = "AssetFurnace :8777 did not bind in time for auto-rig"
        return info

    stamp = time.strftime("%Y%m%d-%H%M%S")
    stage_dir = AF_OUTPUT_ROOT / "finish" / f"mc_{sanitize_slug(source_glb.stem)}__finish__{stamp}"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged_glb = stage_dir / source_glb.name
    shutil.copy2(source_glb, staged_glb)
    rel_model = str(staged_glb.relative_to(AF_OUTPUT_ROOT))

    headers = _af_csrf_headers()
    with httpx.Client(timeout=1800.0) as client:
        r = client.post(
            f"{AF_URL}/api/animate/rig",
            headers=headers,
            data={"model": rel_model, "bone_names": bone_names},
        )
        if r.status_code >= 400:
            info["note"] = f"Auto-rig skipped ({r.status_code}): {r.text[:300]}"
            return info
        start = r.json()
        st_url = start.get("status_url") or f"/api/animate/{start.get('job_id')}/status"
        done = _af_poll_job(client, st_url, timeout_s=1800)

        rig_rel = done.get("path") or (done.get("last_event") or {}).get("path") or ""
        rig_src = (AF_OUTPUT_ROOT / rig_rel).resolve() if rig_rel else None
        if rig_src and rig_src.is_file():
            dst_rig = out_dir / f"{source_glb.stem}_rigged.glb"
            shutil.copy2(rig_src, dst_rig)
            if bone_names == "unity" and (AF_ROOT / "scripts/name_bones.py").is_file():
                unity_glb = out_dir / f"{source_glb.stem}_rigged_unity.glb"
                try:
                    _af_run_py("scripts/name_bones.py", [str(dst_rig), str(unity_glb), "--preset", "unity"], timeout=120)
                    if unity_glb.is_file():
                        dst_rig = unity_glb
                except Exception as exc:
                    info["note"] = f"Bone rename note: {exc}"
            info["rigged_glb"] = str(dst_rig)

            if animation_move.strip():
                p_resp = client.post(
                    f"{AF_URL}/api/animate/play",
                    headers=headers,
                    data={
                        "model": rig_rel,
                        "move": animation_move.strip().lower(),
                        "in_place": "true" if in_place else "false",
                    },
                )
                if p_resp.status_code < 400:
                    p_start = p_resp.json()
                    p_url = p_start.get("status_url") or f"/api/animate/{p_start.get('job_id')}/status"
                    p_done = _af_poll_job(client, p_url, timeout_s=1200)
                    anim_rel = p_done.get("path") or (p_done.get("last_event") or {}).get("path") or ""
                    anim_src = (AF_OUTPUT_ROOT / anim_rel).resolve() if anim_rel else None
                    if anim_src and anim_src.is_file():
                        dst_anim = out_dir / f"{source_glb.stem}_{sanitize_slug(animation_move)}.glb"
                        shutil.copy2(anim_src, dst_anim)
                        info["animated_glb"] = str(dst_anim)
                else:
                    info["note"] = (info["note"] + f" | Animation skipped ({p_resp.status_code}): {p_resp.text[:240]}").strip(" |")
        else:
            info["note"] = f"Auto-rig finished without readable GLB path: {done}"
    return info



def _maybe_upscale_front_3d(front_path: Path, out_dir: Path) -> Path:
    helper = Path("/mnt/ai_data/agents/upscale_front_realesrgan.py")
    weights = Path("/mnt/ai_data/apps/assetfurnace/vendor/realesrgan/RealESRGAN_x4plus.pth")
    if not helper.is_file() or not weights.is_file() or not front_path.is_file():
        return front_path
    af_py = next(
        (c for c in (Path("/mnt/ai_data/apps/assetfurnace/.venv/bin/python"), Path("/mnt/ai_data/apps/assetfurnace/venv/bin/python")) if c.is_file()),
        Path(sys.executable),
    )
    up_out = out_dir / f"{front_path.stem}_up.png"
    res = subprocess.run([str(af_py), str(helper), str(front_path), str(up_out)], capture_output=True, text=True, timeout=120)
    if res.returncode == 0 and up_out.is_file():
        return up_out
    return front_path


def run_assetfurnace_3d(
    out_dir: Path,
    input_image: str = "",
    back_image: str = "",
    prompt: str = "",
    prop_sheet: bool = False,
    resolution: int = 1024,
    seed: int = 42,
    remove_bg: bool = True,
    finish_mesh: bool = True,
    pixel_match: bool = True,
    target_faces: int = 20000,
    target_height_m: float = 1.8,
    texture_size: int = 1024,
    cleanup_mode: str = "auto",
    upright: bool = False,
    auto_rig: bool = False,
    bone_names: str = "standard",
    animation_move: str = "",
    in_place: bool = True,
    export_roblox: bool = False,
    lods: str = "5000,2500,1000",
) -> dict[str, Any]:
    if not AF_MODELS_HOME.exists():
        raise RuntimeError("/mnt/ai_vault/models is not mounted")

    front_path = _validate_af_image(input_image) if (input_image or "").strip() else None
    back_path = _validate_af_image(back_image) if (back_image or "").strip() else None
    if not front_path:
        raise ValueError("Front image path is required for AssetFurnace 3D run")

    out_dir.mkdir(parents=True, exist_ok=True)
    status = get_assetfurnace_status()
    t0 = time.monotonic()
    notes: list[str] = []
    models_out: list[str] = []

    studio_free()
    touch_service_activity("assetfurnace")
    try:
        # 1. Pixal3D Mesh Generation
        stem = sanitize_slug(front_path.stem or "asset")
        raw_glb = out_dir / f"{stem}_raw.glb"
        gen_help = _af_script_help("scripts/pixal3d_generate.py")
        gen_args = [str(front_path), str(raw_glb)]
        if "--res" in gen_help:
            gen_args += ["--res", str(int(resolution))]
        if "--seed" in gen_help:
            gen_args += ["--seed", str(int(seed))]
        if back_path and "--back" in gen_help:
            if status["components"]["pixal3d_mv"]["ready"]:
                gen_args += ["--back", str(back_path)]
            else:
                notes.append("Multi-view back weights (pixal3d-q8_0-v1) not downloaded; ran single-view")
        if not remove_bg and "--no-rembg" in gen_help:
            gen_args.append("--no-rembg")
        elif not remove_bg and "--no-matte" in gen_help:
            gen_args.append("--no-matte")

        front_path = _maybe_upscale_front_3d(front_path, out_dir)
        _af_run_py("scripts/pixal3d_generate.py", gen_args, timeout=2400)
        if not raw_glb.is_file():
            raise RuntimeError("Pixal3D completed without creating raw GLB")
        models_out.append(str(raw_glb))
        active_glb = raw_glb

        # 2A. Prop Sheet Split & LOD Bake
        if prop_sheet:
            split_dir = out_dir / "split_props"
            props_dir = out_dir / "props_finished"
            split_dir.mkdir(parents=True, exist_ok=True)
            props_dir.mkdir(parents=True, exist_ok=True)
            _af_run_py("scripts/blender_split_props.py", [str(raw_glb), str(split_dir)], timeout=900)
            fp_args = [str(split_dir), str(props_dir), "--lods", lods, "--atlas", str(int(texture_size))]
            blender_bin = _af_blender_bin()
            if blender_bin:
                fp_args += ["--blender", blender_bin]
            _af_run_py("scripts/finish_props.py", fp_args, timeout=2400)
            for p_glb in sorted(props_dir.rglob("*.glb")):
                flat = out_dir / f"prop_{p_glb.name}"
                shutil.copy2(p_glb, flat)
                models_out.append(str(flat))

        # 2B. Blender 5.3.0 Finish & Pixel Match
        elif finish_mesh:
            fin_glb = out_dir / f"{stem}_{max(1, int(target_faces) // 1000)}k.glb"
            fin_help = _af_script_help("scripts/retopo_repaint.py")
            fin_args = [str(raw_glb), str(front_path), str(fin_glb)]
            if "--faces" in fin_help:
                fin_args += ["--faces", str(int(target_faces))]
            if "--atlas" in fin_help:
                fin_args += ["--atlas", str(int(texture_size))]
            if target_height_m and float(target_height_m) > 0 and "--height-m" in fin_help:
                fin_args += ["--height-m", str(float(target_height_m))]
            if upright and "--upright" in fin_help:
                fin_args.append("--upright")
            if not pixel_match and "--no-pixel-match" in fin_help:
                fin_args.append("--no-pixel-match")
            if cleanup_mode and cleanup_mode != "auto" and "--cleanup" in fin_help:
                fin_args += ["--cleanup", cleanup_mode]
            if "--skip-paint" not in fin_args:
                fin_args.append("--skip-paint")  # Linux/ROCm (skip Apple MLX repaint; keeps Pixel Match)
            _af_run_py("scripts/retopo_repaint.py", fin_args, timeout=2400)
            if fin_glb.is_file():
                models_out.append(str(fin_glb))
                active_glb = fin_glb

        # 3. Optional SkinTokens Auto-Rig & Animation
        rig_info: dict[str, Any] = {}
        if auto_rig and not prop_sheet:
            try:
                rig_info = _af_try_rig_and_animate(
                    source_glb=active_glb,
                    out_dir=out_dir,
                    bone_names=bone_names,
                    animation_move=animation_move,
                    in_place=in_place,
                )
                if rig_info.get("rigged_glb"):
                    models_out.append(rig_info["rigged_glb"])
                    active_glb = Path(rig_info["rigged_glb"])
                if rig_info.get("animated_glb"):
                    models_out.append(rig_info["animated_glb"])
                if rig_info.get("note"):
                    notes.append(rig_info["note"])
            except Exception as exc:
                notes.append(f"Auto-rig stage note: {exc}")

        # 4. Optional Roblox Export
        roblox_dir = ""
        if export_roblox and (AF_ROOT / "scripts/export_roblox.py").is_file():
            rb_out = out_dir / f"{stem}_roblox"
            try:
                _af_run_py("scripts/export_roblox.py", [str(active_glb), "--out", str(rb_out)], timeout=300)
                roblox_dir = str(rb_out)
            except Exception as exc:
                notes.append(f"Roblox export note: {exc}")

        prov_path = out_dir / f"{stem}_assetfurnace.provenance.json"
        prov_data = {
            "pipeline": "AssetFurnace",
            "front_image": str(front_path),
            "back_image": str(back_path) if back_path else "",
            "prompt": prompt,
            "prop_sheet": bool(prop_sheet),
            "resolution": int(resolution),
            "seed": int(seed),
            "finish_mesh": bool(finish_mesh),
            "target_faces": int(target_faces),
            "texture_size": int(texture_size),
            "target_height_m": float(target_height_m),
            "auto_rig": bool(auto_rig),
            "bone_names": bone_names,
            "animation_move": animation_move,
            "roblox_dir": roblox_dir,
            "models": models_out,
            "notes": notes,
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
        prov_path.write_text(json.dumps(prov_data, indent=2), encoding="utf-8")

        return {
            "primary_model": str(active_glb),
            "models": models_out,
            "provenance": str(prov_path),
            "notes": notes,
            "elapsed_s": prov_data["elapsed_s"],
        }
    finally:
        studio_free()

# Auto-wire Blender 5.3.0 for AssetFurnace scripts/retopo_repaint.py
if Path("/home/vigneswaran-m/Applications/blender-5.3.0-linux-x64/blender").is_file():
    os.environ["I2L_BLENDER"] = "/home/vigneswaran-m/Applications/blender-5.3.0-linux-x64/blender"


# === PASS 4B: FLUX 3 IMAGE KLEIN STUDIO (COMFYUI :8188) & DATASETS ===
import random as _img_random
import uuid as _img_uuid

ALLOWED_IMAGE_ROOT = Path("/mnt/ai_data/outputs/images")
IMAGES_GENERATED_DIR = ALLOWED_IMAGE_ROOT / "generated"
IMAGES_EDITS_DIR = ALLOWED_IMAGE_ROOT / "edits"
IMAGES_EDITS_INPUTS_DIR = IMAGES_EDITS_DIR / "_inputs"

TRAINING_ROOT = Path("/mnt/ai_vault/training")
TRAINER_ENVS_DIR = TRAINING_ROOT / "envs"
UNSLOTH_VENV = TRAINER_ENVS_DIR / "unsloth"
UNSLOTH_ENV_DIR = UNSLOTH_VENV  # backwards-compatible alias
QWEN_TTS_FT_VENV = TRAINER_ENVS_DIR / "qwen3-tts-ft"
ACESTEP_TRAIN_VENV = TRAINER_ENVS_DIR / "acestep-train"
TRAINER_BASE_WEIGHTS_DIR = TRAINING_ROOT / "base_weights"
TRAINER_DATASETS_DIR = TRAINING_ROOT / "datasets"
TRAINER_CHECKPOINTS_DIR = TRAINING_ROOT / "checkpoints"
TRAINER_CACHE_DIR = TRAINING_ROOT / "cache"
IMAGES_DATASETS_DIR = TRAINER_DATASETS_DIR / "images"

TRAINERS: dict[str, dict[str, Any]] = {
    "unsloth": {
        "id": "unsloth",
        "phase": "Phase 1",
        "workload": "Image & LLM",
        "label": "Unsloth Studio (FLUX 3 Klein Base)",
        "venv": UNSLOTH_VENV,
        "port": 8888,
        "datasets_dir": TRAINER_DATASETS_DIR / "images",
        "checkpoints_dir": TRAINER_CHECKPOINTS_DIR / "images",
        "base_weights_path": TRAINER_BASE_WEIGHTS_DIR / "flux3_klein_base/diffusion_models/flux3-image-klein-base-bf16.safetensors",
        "parked": False,
    },
    "qwen3-tts-ft": {
        "id": "qwen3-tts-ft",
        "phase": "Phase 2",
        "workload": "Voice",
        "label": "Qwen3-TTS Fine-Tune (12Hz-1.7B-Base)",
        "venv": QWEN_TTS_FT_VENV,
        "port": 8889,
        "launcher": QWEN_TTS_FT_VENV / "launch.sh",
        "log_path": TRAINER_CACHE_DIR / "tmp" / "qwen3_tts_ft.log",
        "datasets_dir": TRAINER_DATASETS_DIR / "voice",
        "checkpoints_dir": TRAINER_CHECKPOINTS_DIR / "voice",
        "base_weights_path": Path("/mnt/ai_data/models/qwen3-tts/Qwen3-TTS-12Hz-1.7B-Base"),
        "parked": False,
    },
    "acestep-train": {
        "id": "acestep-train",
        "phase": "Phase 3",
        "workload": "Music",
        "label": "ACE-Step 1.5 Trainer (2B / XL 4B)",
        "venv": ACESTEP_TRAIN_VENV,
        "port": 8890,
        "launcher": ACESTEP_TRAIN_VENV / "launch.sh",
        "log_path": TRAINER_CACHE_DIR / "tmp" / "acestep_train.log",
        "datasets_dir": TRAINER_DATASETS_DIR / "music",
        "checkpoints_dir": TRAINER_CHECKPOINTS_DIR / "music",
        "base_weights_path": TRAINER_BASE_WEIGHTS_DIR / "acestep_15",
        "parked": False,
    },
}

COMFY_LORAS_DIR = Path("/mnt/ai_vault/models/ComfyUI/loras")
FLUX3_EDIT_WORKFLOW_PATH = Path("/mnt/ai_data/agents/ubuntu-assistant/workflows/flux3_klein_edit_api.json")
FLUX3_T2I_WORKFLOW_PATH = Path("/mnt/ai_data/agents/ubuntu-assistant/workflows/flux3_klein_t2i_api.json")
TRAINER_PORT = 8888
_DATASET_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _ensure_image_dirs() -> None:
    for d in (IMAGES_GENERATED_DIR, IMAGES_EDITS_DIR, IMAGES_EDITS_INPUTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    if TRAINING_ROOT.parent.exists():
        for d in (
            TRAINER_ENVS_DIR,
            TRAINER_BASE_WEIGHTS_DIR,
            TRAINER_DATASETS_DIR / "images",
            TRAINER_DATASETS_DIR / "voice",
            TRAINER_DATASETS_DIR / "music",
            TRAINER_CHECKPOINTS_DIR / "images",
            TRAINER_CHECKPOINTS_DIR / "voice",
            TRAINER_CHECKPOINTS_DIR / "music",
            TRAINER_CACHE_DIR / "hf",
            TRAINER_CACHE_DIR / "uv",
        ):
            d.mkdir(parents=True, exist_ok=True)


def _safe_dataset_name(name: str) -> str:
    raw = (name or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise ValueError("Invalid dataset name")
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw).strip("-_")[:60]
    if not clean:
        raise ValueError("Invalid dataset name")
    return clean


def _safe_image_basename(filename: str) -> str:
    raw = (filename or "").strip()
    if not raw or "\x00" in raw or "/" in raw or "\\" in raw or raw in (".", ".."):
        raise ValueError("Invalid filename")
    base = Path(raw).name
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(base).stem).strip("._-")[:80] or "image"
    ext = Path(base).suffix.lower()
    if ext not in _DATASET_IMG_EXTS:
        raise ValueError(f"Unsupported image extension: {ext or 'none'}")
    return f"{stem}{ext}"


def _resolve_under_root(candidate: Path, root: Path) -> Path:
    root_res = root.resolve()
    cand_res = candidate.resolve()
    if not cand_res.is_relative_to(root_res):
        raise PermissionError("Path outside allowed image root")
    return cand_res


def _resolve_image_input_path(path_str: str) -> Path:
    raw = (path_str or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Image path is required")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = ALLOWED_IMAGE_ROOT / p
    rp = _resolve_under_root(p, ALLOWED_IMAGE_ROOT)
    if not rp.is_file() or rp.suffix.lower() not in _DATASET_IMG_EXTS:
        raise FileNotFoundError(f"Image file not found: {rp.name}")
    return rp


def list_image_loras() -> list[dict[str, Any]]:
    """List trained *.safetensors LoRA files in /mnt/ai_vault/models/ComfyUI/loras/."""
    if not COMFY_LORAS_DIR.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(COMFY_LORAS_DIR.iterdir(), key=lambda x: x.name.lower()):
        if p.is_file() and p.suffix.lower() == ".safetensors":
            out.append({
                "name": p.name,
                "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            })
    return out


def list_datasets() -> list[dict[str, Any]]:
    """List LoRA training datasets under /mnt/ai_vault/training/datasets/images/."""
    _ensure_image_dirs()
    if not IMAGES_DATASETS_DIR.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for d in sorted(IMAGES_DATASETS_DIR.iterdir(), key=lambda x: x.name.lower()):
        if not d.is_dir() or d.is_symlink():
            continue
        imgs = [p for p in d.iterdir() if p.is_file() and p.suffix.lower() in _DATASET_IMG_EXTS]
        captioned = sum(
            1
            for p in imgs
            if p.with_suffix(".txt").is_file() and p.with_suffix(".txt").read_text(encoding="utf-8", errors="ignore").strip()
        )
        out.append({
            "name": d.name,
            "path": str(d),
            "images": len(imgs),
            "captioned": captioned,
            "missing_captions": len(imgs) - captioned,
        })
    return out


def create_dataset(name: str) -> dict[str, Any]:
    """Create a new dataset folder inside /mnt/ai_vault/training/datasets/images/."""
    _ensure_image_dirs()
    safe = _safe_dataset_name(name)
    target = _resolve_under_root(IMAGES_DATASETS_DIR / safe, IMAGES_DATASETS_DIR)
    target.mkdir(parents=True, exist_ok=True)
    return get_dataset(safe)


def get_dataset(name: str) -> dict[str, Any]:
    """Return image list, paired .txt captions, and readiness counts for one dataset."""
    _ensure_image_dirs()
    safe = _safe_dataset_name(name)
    d = _resolve_under_root(IMAGES_DATASETS_DIR / safe, IMAGES_DATASETS_DIR)
    if not d.is_dir():
        raise FileNotFoundError(f"Dataset not found: {safe}")
    items: list[dict[str, Any]] = []
    captioned = 0
    for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file() or p.suffix.lower() not in _DATASET_IMG_EXTS:
            continue
        txt_p = p.with_suffix(".txt")
        caption = txt_p.read_text(encoding="utf-8", errors="ignore").strip() if txt_p.is_file() else ""
        if caption:
            captioned += 1
        rel = f"datasets/{safe}/{p.name}"
        items.append({
            "filename": p.name,
            "rel_path": rel,
            "url": f"/images/file?path={quote(rel)}",
            "caption": caption,
            "has_caption": bool(caption),
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
        })
    return {
        "name": safe,
        "path": str(d),
        "images": len(items),
        "captioned": captioned,
        "missing_captions": len(items) - captioned,
        "recommended_min": 10,
        "recommended_max": 50,
        "items": items,
    }


def save_dataset_caption(name: str, filename: str, caption: str) -> dict[str, Any]:
    """Write or update the paired .txt caption file for one dataset image."""
    _ensure_image_dirs()
    safe_ds = _safe_dataset_name(name)
    safe_fn = _safe_image_basename(filename)
    d = _resolve_under_root(IMAGES_DATASETS_DIR / safe_ds, IMAGES_DATASETS_DIR)
    if not d.is_dir():
        raise FileNotFoundError(f"Dataset not found: {safe_ds}")
    img_p = _resolve_under_root(d / safe_fn, d)
    if not img_p.is_file():
        raise FileNotFoundError(f"Dataset image not found: {safe_fn}")
    txt_p = _resolve_under_root(img_p.with_suffix(".txt"), d)
    clean_caption = (caption or "").strip()
    txt_p.write_text(clean_caption, encoding="utf-8")
    return {
        "ok": True,
        "dataset": safe_ds,
        "filename": safe_fn,
        "caption_file": txt_p.name,
        "caption": clean_caption,
        "has_caption": bool(clean_caption),
    }


def _trainer_port_open(port: int | None) -> bool:
    if not port:
        return False
    try:
        with _af_socket.create_connection(("127.0.0.1", int(port)), timeout=0.15):
            return True
    except OSError:
        return False


def get_trainer_status() -> dict[str, Any]:
    """Report all 3 registered local trainers under /mnt/ai_vault/training/ (Unsloth keys top-level for compat)."""
    installed = UNSLOTH_VENV.is_dir()
    online = _trainer_port_open(TRAINER_PORT)

    registry_out: dict[str, dict[str, Any]] = {}
    for tid, meta in TRAINERS.items():
        t_venv = Path(meta["venv"])
        t_installed = t_venv.is_dir()
        t_port = meta.get("port")
        t_online = _trainer_port_open(t_port)
        t_state = "online" if t_online else ("ready" if t_installed else ("parked" if meta.get("parked") else "not_installed"))
        registry_out[tid] = {
            "id": tid,
            "phase": meta["phase"],
            "workload": meta["workload"],
            "label": meta["label"],
            "venv": str(t_venv),
            "port": t_port,
            "url": f"http://127.0.0.1:{t_port}/" if t_port else None,
            "installed": t_installed,
            "online": t_online,
            "parked": bool(meta.get("parked")),
            "status": t_state,
            "datasets_dir": str(meta["datasets_dir"]),
            "checkpoints_dir": str(meta["checkpoints_dir"]),
            "base_weights_path": str(meta["base_weights_path"]),
            "base_weights_present": Path(meta["base_weights_path"]).exists(),
        }

    return {
        "installed": installed,
        "online": online,
        "port": TRAINER_PORT,
        "url": f"http://127.0.0.1:{TRAINER_PORT}/",
        "training_root": str(TRAINING_ROOT),
        "envs_dir": str(TRAINER_ENVS_DIR),
        "env_dir": str(UNSLOTH_VENV),
        "base_weights_dir": str(TRAINER_BASE_WEIGHTS_DIR),
        "datasets_dir": str(TRAINER_DATASETS_DIR),
        "image_datasets_dir": str(IMAGES_DATASETS_DIR),
        "checkpoints_dir": str(TRAINER_CHECKPOINTS_DIR),
        "cache_dir": str(TRAINER_CACHE_DIR),
        "vault_mounted": TRAINING_ROOT.parent.exists(),
        "trainers": registry_out,
        "note": (
            f"Ready to launch on :8888 ({UNSLOTH_VENV})." if installed
            else f"Unsloth Studio not installed yet (expected at {UNSLOTH_VENV})"
        ),
    }


def _trainer_env() -> dict[str, str]:
    """Pin trainer caches, weights, datasets, and checkpoints onto /mnt/ai_vault/training/ (off / and /mnt/ai_data)."""
    env = os.environ.copy()
    hf_home = TRAINER_CACHE_DIR / "hf"
    uv_cache = TRAINER_CACHE_DIR / "uv"
    pip_cache = TRAINER_CACHE_DIR / "pip"
    tmp_dir = TRAINER_CACHE_DIR / "tmp"
    for d in (
        TRAINER_ENVS_DIR,
        TRAINER_BASE_WEIGHTS_DIR,
        TRAINER_DATASETS_DIR / "images",
        TRAINER_DATASETS_DIR / "voice",
        TRAINER_DATASETS_DIR / "music",
        TRAINER_CHECKPOINTS_DIR / "images",
        TRAINER_CHECKPOINTS_DIR / "voice",
        TRAINER_CHECKPOINTS_DIR / "music",
        hf_home,
        uv_cache,
        pip_cache,
        tmp_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)
    env["UNSLOTH_STUDIO_HOME"] = str(UNSLOTH_VENV)
    env["TRAINING_ROOT"] = str(TRAINING_ROOT)
    env["TRAINER_BASE_WEIGHTS_DIR"] = str(TRAINER_BASE_WEIGHTS_DIR)
    env["TRAINER_DATASETS_DIR"] = str(TRAINER_DATASETS_DIR)
    env["TRAINER_CHECKPOINTS_DIR"] = str(TRAINER_CHECKPOINTS_DIR)
    env["HF_HOME"] = str(hf_home)
    env["UV_CACHE_DIR"] = str(uv_cache)
    env["PIP_CACHE_DIR"] = str(pip_cache)
    env["TMPDIR"] = str(tmp_dir)
    env["XDG_CACHE_HOME"] = str(TRAINER_CACHE_DIR)
    return env


def launch_trainer(name: str = "unsloth") -> dict[str, Any]:
    """Free GPU VRAM and start a registered trainer ('unsloth' :8888 or 'qwen3-tts-ft' :8889)."""
    tid = (name or "unsloth").strip()
    if tid not in TRAINERS:
        raise ValueError(f"Unknown trainer: {tid}")
    if not TRAINING_ROOT.parent.exists():
        raise RuntimeError("/mnt/ai_vault is not mounted")
    meta = TRAINERS[tid]
    t_venv = Path(meta["venv"])
    t_port = meta.get("port")
    if not t_venv.is_dir():
        raise FileNotFoundError(f"Trainer '{tid}' not installed yet (expected at {t_venv})")
    if tid == "unsloth":
        unsloth_bin = t_venv / "bin" / "unsloth"
        if not unsloth_bin.is_file():
            raise FileNotFoundError(f"Unsloth binary not found: {unsloth_bin}")
        cmd = [str(unsloth_bin), "studio", "-p", str(t_port or TRAINER_PORT), "-H", "127.0.0.1"]
        log_path = TRAINER_CACHE_DIR / "tmp" / "unsloth_studio.log"
    else:
        launcher = Path(meta.get("launcher") or (t_venv / "launch.sh"))
        if not launcher.is_file():
            raise FileNotFoundError(f"Trainer '{tid}' launcher not found: {launcher}")
        cmd = ["bash", str(launcher)]
        log_path = Path(meta.get("log_path") or (TRAINER_CACHE_DIR / "tmp" / f"{tid}.log"))
    studio_free()
    env = _trainer_env()
    if t_port:
        env["GRADIO_SERVER_NAME"] = "127.0.0.1"
        env["GRADIO_SERVER_PORT"] = str(t_port)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = log_path.open("ab")
    try:
        subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
        )
    finally:
        log_fh.close()
    if t_port:
        for _ in range(45):
            if _trainer_port_open(t_port):
                break
            time.sleep(1.0)
    return get_trainer_status()


def stop_trainer(name: str = "unsloth") -> dict[str, Any]:
    """Stop a registered trainer cleanly using a pattern strictly scoped to its /mnt/ai_vault/training/envs/<name> path."""
    tid = (name or "unsloth").strip()
    if tid not in TRAINERS:
        raise ValueError(f"Unknown trainer: {tid}")
    t_venv = Path(TRAINERS[tid]["venv"])
    if not t_venv.is_dir():
        raise FileNotFoundError(f"Trainer '{tid}' not installed yet (expected at {t_venv})")
    _stop_pattern_local(re.escape(str(t_venv)))
    time.sleep(0.5)
    return get_trainer_status()


def _apply_lora_guard(
    wf: dict[str, Any],
    base_model_node_id: str,
    lora_node_id: str,
    sampler_node_id: str,
    lora_name: str,
    lora_strength: float,
) -> dict[str, Any]:
    clean_lora = (lora_name or "").strip()
    try:
        strength = float(lora_strength)
    except (TypeError, ValueError):
        strength = 0.0
    if not clean_lora or clean_lora.lower() == "none" or strength <= 0.0:
        wf.pop(lora_node_id, None)
        wf[sampler_node_id]["inputs"]["model"] = [base_model_node_id, 0]
        return {"applied": False, "lora_name": "", "strength_model": 0.0}

    available = {row["name"] for row in list_image_loras()}
    if clean_lora not in available:
        raise ValueError(f"LoRA file not found in ComfyUI loras/: {clean_lora}")
    strength = max(0.0, min(strength, 1.5))
    wf[lora_node_id]["inputs"]["model"] = [base_model_node_id, 0]
    wf[lora_node_id]["inputs"]["lora_name"] = clean_lora
    wf[lora_node_id]["inputs"]["strength_model"] = strength
    wf[sampler_node_id]["inputs"]["model"] = [lora_node_id, 0]
    return {"applied": True, "lora_name": clean_lora, "strength_model": strength}


def _resolve_flux3_seed(seed: int | str | None) -> int:
    try:
        val = int(seed) if seed is not None else -1
    except (TypeError, ValueError):
        val = -1
    if val < 0:
        return _img_random.randint(1, 2**32 - 1)
    return val


def _ensure_comfyui_online() -> None:
    if not get_comfyui_status().get("online"):
        launch_comfyui()
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        if get_comfyui_status().get("online"):
            return
        time.sleep(1.0)
    raise TimeoutError("ComfyUI (:8188) did not come online in time")


def _comfy_upload_image(image_path: Path) -> str:
    safe_name = f"noirshot_{_img_uuid.uuid4().hex[:10]}{image_path.suffix.lower()}"
    with httpx.Client(timeout=30.0) as client:
        with image_path.open("rb") as fh:
            r = client.post(
                f"{COMFYUI_URL}/upload/image",
                files={"image": (safe_name, fh, "application/octet-stream")},
                data={"overwrite": "true"},
            )
        r.raise_for_status()
        data = r.json()
    return str(data.get("name") or safe_name)


def _comfy_submit_and_wait(wf: dict[str, Any], save_node_id: str, timeout_s: int = 600) -> list[Path]:
    _touch_comfy_active()
    with httpx.Client(timeout=30.0) as client:
        r = client.post(f"{COMFYUI_URL}/prompt", json={"prompt": wf})
        if r.status_code >= 400:
            raise RuntimeError(f"ComfyUI /prompt rejected ({r.status_code}): {r.text[:500]}")
        prompt_id = str((r.json() or {}).get("prompt_id") or "")
        if not prompt_id:
            raise RuntimeError("ComfyUI /prompt returned no prompt_id")

    deadline = time.monotonic() + timeout_s
    with httpx.Client(timeout=15.0) as client:
        while time.monotonic() < deadline:
            time.sleep(1.0)
            _touch_comfy_active()
            hr = client.get(f"{COMFYUI_URL}/api/history/{prompt_id}")
            if hr.status_code != 200:
                continue
            hist = hr.json() or {}
            if prompt_id not in hist:
                continue
            entry = hist[prompt_id]
            status = entry.get("status") or {}
            if status.get("status_str") != "success":
                raise RuntimeError(f"ComfyUI execution failed: {json.dumps(status.get('messages') or [])[:500]}")
            imgs = ((entry.get("outputs") or {}).get(save_node_id) or {}).get("images") or []
            out_paths: list[Path] = []
            out_root = COMFYUI_OUT_DIR.resolve()
            for img in imgs:
                sub = str(img.get("subfolder") or "")
                fn = str(img.get("filename") or "")
                if not fn:
                    continue
                cand = (out_root / sub / fn).resolve()
                if cand.is_relative_to(out_root) and cand.is_file():
                    out_paths.append(cand)
            if not out_paths:
                raise RuntimeError("ComfyUI finished without saving any output PNG")
            return out_paths
    raise TimeoutError(f"ComfyUI prompt {prompt_id} timed out after {timeout_s}s")


def run_flux3_batch(
    prompts: list[str],
    slug: str = "flux3-batch",
    variations: int = 1,
    width: int = 1024,
    height: int = 1024,
    seed: int = -1,
    steps: int = 16,
    upsampler: bool = True,
    lora_name: str = "",
    lora_strength: float = 0.0,
) -> dict[str, Any]:
    """Generate a batch of FLUX 3 Image Klein T2I PNGs into outputs/images/generated/<slug>_<ts>/."""
    _ensure_image_dirs()
    clean_prompts = [str(p).strip() for p in (prompts or []) if str(p).strip()]
    if not clean_prompts:
        raise ValueError("Provide at least one prompt")
    if not FLUX3_T2I_WORKFLOW_PATH.is_file():
        raise FileNotFoundError(f"Missing workflow: {FLUX3_T2I_WORKFLOW_PATH}")

    var_n = max(1, min(int(variations or 1), 4))
    w = max(256, min(int(width or 1024), 2048))
    h = max(256, min(int(height or 1024), 2048))
    step_n = max(1, min(int(steps or 16), 50))
    safe_slug = sanitize_slug(slug or "flux3-batch")
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_dir = _resolve_under_root(IMAGES_GENERATED_DIR / f"{safe_slug}_{ts}", IMAGES_GENERATED_DIR)
    batch_dir.mkdir(parents=True, exist_ok=True)

    _ensure_comfyui_online()
    base_wf = json.loads(FLUX3_T2I_WORKFLOW_PATH.read_text(encoding="utf-8"))
    t0 = time.monotonic()
    saved: list[dict[str, Any]] = []
    lora_meta: dict[str, Any] = {"applied": False, "lora_name": "", "strength_model": 0.0}

    for p_idx, prompt_text in enumerate(clean_prompts, start=1):
        for v_idx in range(1, var_n + 1):
            wf = json.loads(json.dumps(base_wf))
            lora_meta = _apply_lora_guard(wf, "1", "12", "13", lora_name, lora_strength)
            run_seed = _resolve_flux3_seed(seed if (int(seed) >= 0 and v_idx == 1 and p_idx == 1) else -1)
            if int(seed) >= 0 and (var_n > 1 or len(clean_prompts) > 1):
                run_seed = int(seed) + (p_idx - 1) * 100 + (v_idx - 1)
            wf["5"]["inputs"]["value"] = prompt_text
            wf["8"]["inputs"]["switch"] = bool(upsampler)
            wf["11"]["inputs"]["width"] = w
            wf["11"]["inputs"]["height"] = h
            wf["13"]["inputs"]["seed"] = run_seed
            wf["13"]["inputs"]["steps"] = step_n
            wf["15"]["inputs"]["filename_prefix"] = f"flux3_t2i_{safe_slug}"

            out_files = _comfy_submit_and_wait(wf, save_node_id="15", timeout_s=600)
            dst = batch_dir / f"p{p_idx:02d}_v{v_idx:02d}.png"
            shutil.copy2(out_files[0], dst)
            rel = dst.relative_to(ALLOWED_IMAGE_ROOT).as_posix()
            saved.append({
                "filename": dst.name,
                "path": str(dst),
                "rel_path": rel,
                "url": f"/images/file?path={quote(rel)}",
                "prompt": prompt_text,
                "variation": v_idx,
                "seed": run_seed,
                "size_mb": round(dst.stat().st_size / (1024 * 1024), 2),
            })

    elapsed = round(time.monotonic() - t0, 2)
    meta_path = batch_dir / "batch.meta.json"
    meta = {
        "workflow": "flux3_klein_t2i",
        "slug": safe_slug,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "prompts": clean_prompts,
        "variations": var_n,
        "width": w,
        "height": h,
        "steps": step_n,
        "upsampler": bool(upsampler),
        "lora": lora_meta,
        "count": len(saved),
        "elapsed_s": elapsed,
        "images": saved,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    _touch_comfy_active()
    return {
        "out_dir": str(batch_dir),
        "meta_file": str(meta_path),
        "count": len(saved),
        "images": saved,
        "primary_image": saved[0]["path"] if saved else "",
        "elapsed_s": elapsed,
        "lora": lora_meta,
    }


def run_flux3_edit(
    input_image: str,
    prompt: str,
    output_name: str = "flux3-edit",
    width: int = 1024,
    height: int = 1024,
    seed: int = -1,
    steps: int = 16,
    upsampler: bool = True,
    lora_name: str = "",
    lora_strength: float = 0.0,
) -> dict[str, Any]:
    """Run one FLUX 3 Image Klein edit and save PNG + .meta.json into outputs/images/edits/."""
    _ensure_image_dirs()
    src = _resolve_image_input_path(input_image)
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("Edit prompt cannot be empty")
    if not FLUX3_EDIT_WORKFLOW_PATH.is_file():
        raise FileNotFoundError(f"Missing workflow: {FLUX3_EDIT_WORKFLOW_PATH}")

    w = max(256, min(int(width or 1024), 2048))
    h = max(256, min(int(height or 1024), 2048))
    step_n = max(1, min(int(steps or 16), 50))
    run_seed = _resolve_flux3_seed(seed)
    safe_name = sanitize_slug(output_name or src.stem or "flux3-edit")
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

    _ensure_comfyui_online()
    uploaded_name = _comfy_upload_image(src)
    wf = json.loads(FLUX3_EDIT_WORKFLOW_PATH.read_text(encoding="utf-8"))
    lora_meta = _apply_lora_guard(wf, "1", "15", "16", lora_name, lora_strength)
    wf["5"]["inputs"]["image"] = uploaded_name
    wf["6"]["inputs"]["value"] = clean_prompt
    wf["10"]["inputs"]["switch"] = bool(upsampler)
    wf["14"]["inputs"]["width"] = w
    wf["14"]["inputs"]["height"] = h
    wf["16"]["inputs"]["seed"] = run_seed
    wf["16"]["inputs"]["steps"] = step_n
    wf["18"]["inputs"]["filename_prefix"] = f"flux3_edit_{safe_name}"

    t0 = time.monotonic()
    out_files = _comfy_submit_and_wait(wf, save_node_id="18", timeout_s=600)
    dst = _resolve_under_root(IMAGES_EDITS_DIR / f"{safe_name}_{ts}.png", IMAGES_EDITS_DIR)
    shutil.copy2(out_files[0], dst)
    elapsed = round(time.monotonic() - t0, 2)
    rel = dst.relative_to(ALLOWED_IMAGE_ROOT).as_posix()
    meta_path = dst.with_suffix(".meta.json")
    meta = {
        "workflow": "flux3_klein_edit",
        "input_image": str(src),
        "output_image": str(dst),
        "rel_path": rel,
        "url": f"/images/file?path={quote(rel)}",
        "prompt": clean_prompt,
        "width": w,
        "height": h,
        "steps": step_n,
        "seed": run_seed,
        "upsampler": bool(upsampler),
        "lora": lora_meta,
        "elapsed_s": elapsed,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    _touch_comfy_active()
    return {
        "output_image": str(dst),
        "rel_path": rel,
        "url": meta["url"],
        "meta_file": str(meta_path),
        "out_dir": str(IMAGES_EDITS_DIR),
        "seed": run_seed,
        "size_mb": round(dst.stat().st_size / (1024 * 1024), 2),
        "elapsed_s": elapsed,
        "lora": lora_meta,
    }


def list_image_library(limit: int = 30) -> list[dict[str, Any]]:
    """List recent BATCH (generated/) and EDIT (edits/) images newest-first."""
    _ensure_image_dirs()
    found: list[tuple[Path, str, str]] = []
    if IMAGES_GENERATED_DIR.is_dir():
        for p in IMAGES_GENERATED_DIR.rglob("*"):
            if p.is_file() and p.suffix.lower() in _DATASET_IMG_EXTS:
                found.append((p, "BATCH", "generated"))
    if IMAGES_EDITS_DIR.is_dir():
        for p in IMAGES_EDITS_DIR.iterdir():
            if p.is_file() and p.suffix.lower() in _DATASET_IMG_EXTS:
                found.append((p, "EDIT", "edits"))
    found.sort(key=lambda item: item[0].stat().st_mtime, reverse=True)
    items: list[dict[str, Any]] = []
    for p, tag, source in found[: max(1, min(int(limit or 30), 100))]:
        st = p.stat()
        rel = p.relative_to(ALLOWED_IMAGE_ROOT).as_posix()
        items.append({
            "name": p.name,
            "tag": tag,
            "source": source,
            "folder": str(p.parent),
            "rel_path": rel,
            "path": str(p),
            "url": f"/images/file?path={quote(rel)}",
            "size_mb": round(st.st_size / (1024 * 1024), 2),
            "modified": int(st.st_mtime),
        })
    return items


def resolve_image_file(rel_path: str) -> Path:
    """Resolve datasets/* strictly under /mnt/ai_vault/training/datasets/images/ and other images under outputs/images/."""
    raw = (rel_path or "").strip()
    if not raw or "\x00" in raw or ".." in Path(raw).parts:
        raise PermissionError("Invalid image path")
    p = Path(raw)
    if p.is_absolute():
        raise PermissionError("Absolute paths are not permitted")
    parts = p.parts
    if parts and parts[0] == "datasets":
        sub = Path(*parts[1:]) if len(parts) > 1 else Path("")
        target = _resolve_under_root(IMAGES_DATASETS_DIR / sub, IMAGES_DATASETS_DIR)
    else:
        target = _resolve_under_root(ALLOWED_IMAGE_ROOT / p, ALLOWED_IMAGE_ROOT)
    if not target.is_file() or target.suffix.lower() not in _DATASET_IMG_EXTS:
        raise FileNotFoundError("Image file not found")
    return target
