import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from tools.studio_tools import IMAGE_MODEL_PRESETS, LLM_MODEL_PRESETS

_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_CACHE_TTL_S = 300.0


def _run_ro(args: list[str], timeout: int = 8) -> str:
    if not shutil.which(args[0]):
        return ""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _fetch_openrouter_free() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=12.0) as client:
            r = client.get("https://openrouter.ai/api/v1/models")
            r.raise_for_status()
            items = r.json().get("data") or []
    except Exception as exc:
        return {"status": "error", "error": str(exc), "free_models": [], "total_models": 0}

    free_models = []
    for m in items:
        mid = str(m.get("id") or "")
        pricing = m.get("pricing") or {}
        is_free = mid.endswith(":free") or (
            str(pricing.get("prompt")) == "0" and str(pricing.get("completion")) == "0"
        )
        if not is_free:
            continue
        created = int(m.get("created") or 0)
        arch = m.get("architecture") or {}
        free_models.append(
            {
                "id": mid,
                "name": str(m.get("name") or mid),
                "context_length": int(m.get("context_length") or 0),
                "modality": str(arch.get("modality") or "text->text"),
                "created": created,
                "created_date": datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%d")
                if created > 0
                else "-",
            }
        )
    free_models.sort(key=lambda x: x["created"], reverse=True)
    return {
        "status": "ok",
        "total_models": len(items),
        "free_count": len(free_models),
        "free_models": free_models[:60],
    }


def _fetch_opencode_info() -> dict[str, Any]:
    version = _run_ro(["opencode", "--version"]) or "not_in_path"
    raw_models = _run_ro(["opencode", "models"], timeout=10)
    models = [line.strip() for line in raw_models.splitlines() if line.strip()][:80]
    mcp_linked = False
    cfg_path = Path.home() / ".config/opencode/opencode.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            mcp_linked = "noirshot-studio" in (cfg.get("mcp") or {})
        except Exception:
            pass
    return {
        "version": version,
        "mcp_linked": mcp_linked,
        "model_count": len(models),
        "models": models,
    }


def get_live_catalog(force: bool = False) -> dict[str, Any]:
    now = time.time()
    if not force and _CACHE["data"] and (now - _CACHE["ts"] < _CACHE_TTL_S):
        return _CACHE["data"]

    ollama_raw = _run_ro(["ollama", "list"])
    ollama_models = [ln.split()[0] for ln in ollama_raw.splitlines()[1:] if ln.strip()]
    data = {
        "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "openrouter": _fetch_openrouter_free(),
        "opencode": _fetch_opencode_info(),
        "local": {
            "ollama_installed": ollama_models,
            "llm_allowlist": LLM_MODEL_PRESETS,
            "image_presets": IMAGE_MODEL_PRESETS,
        },
    }
    _CACHE["ts"] = now
    _CACHE["data"] = data
    return data
