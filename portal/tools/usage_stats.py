import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from tools.jobs_db import get_llm_usage_summary

USAGE_ENV_PATH = Path("/mnt/ai_data/agents/ubuntu-assistant/config/usage.env")


def _load_env_keys() -> dict[str, str]:
    vals: dict[str, str] = {}
    if USAGE_ENV_PATH.exists():
        for raw in USAGE_ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v:
                vals[k] = v
    for key in ("OPENROUTER_API_KEY", "OPENROUTER_MANAGEMENT_API_KEY", "OPENROUTER_MGMT_KEY", "OPENCODE_DB", "OPENCODE_DATA"):
        if os.environ.get(key):
            vals[key] = os.environ[key]
    return vals


def _find_opencode_db(env: dict[str, str]) -> Path | None:
    candidates = []
    if env.get("OPENCODE_DB"):
        candidates.append(Path(env["OPENCODE_DB"]).expanduser())
    if env.get("OPENCODE_DATA"):
        candidates.append(Path(env["OPENCODE_DATA"]).expanduser() / "opencode.db")
    candidates.append(Path.home() / ".local/share/opencode/opencode.db")
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def _to_epoch_s(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) / 1000.0 if val > 1e12 else float(val)
    if isinstance(val, str):
        try:
            num = float(val)
            return num / 1000.0 if num > 1e12 else num
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt.timestamp()
        except ValueError:
            return None
    return None


def get_opencode_usage(env: dict[str, str]) -> dict[str, Any]:
    db_path = _find_opencode_db(env)
    if not db_path:
        return {"status": "not_found", "expected_path": str(Path.home() / ".local/share/opencode/opencode.db")}

    now_s = time.time()
    cut_24h = now_s - 86400
    cut_7d = now_s - 7 * 86400
    models: dict[str, dict[str, Any]] = {}
    totals = {"24h_tokens": 0, "7d_tokens": 0, "all_tokens": 0, "messages": 0, "sessions": 0, "reported_cost_usd": 0.0}

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
    except Exception as exc:
        return {"status": "error", "db_path": str(db_path), "error": str(exc)}

    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "session" in tables:
            totals["sessions"] = int(conn.execute("SELECT COUNT(*) FROM session").fetchone()[0])
        if "message" not in tables:
            return {"status": "no_message_table", "db_path": str(db_path), "tables": sorted(tables)}

        cols = {r["name"] for r in conn.execute("PRAGMA table_info(message)").fetchall()}
        select_cols = [c for c in ("data", "role", "model_id", "model", "provider_id", "tokens_input", "tokens_output", "cost", "time_created", "created_at") if c in cols]
        rows = conn.execute(f"SELECT {', '.join(select_cols)} FROM message").fetchall()

        for row in rows:
            d: dict[str, Any] = {}
            if "data" in cols and row["data"]:
                try:
                    parsed = json.loads(row["data"])
                    if isinstance(parsed, dict):
                        d = parsed
                except ValueError:
                    pass

            role = d.get("role") or (row["role"] if "role" in cols else None)
            if role and role != "assistant":
                continue

            tokens_obj = d.get("tokens") if isinstance(d.get("tokens"), dict) else {}
            cache_obj = tokens_obj.get("cache") if isinstance(tokens_obj.get("cache"), dict) else {}

            inp = int(tokens_obj.get("input") or (row["tokens_input"] if "tokens_input" in cols and row["tokens_input"] else 0) or 0)
            out = int(tokens_obj.get("output") or (row["tokens_output"] if "tokens_output" in cols and row["tokens_output"] else 0) or 0)
            reas = int(tokens_obj.get("reasoning") or 0)
            cache_r = int(cache_obj.get("read") or 0)
            cache_w = int(cache_obj.get("write") or 0)
            tot = inp + out + reas + cache_r + cache_w
            if tot == 0:
                continue

            cost = float(d.get("cost") or (row["cost"] if "cost" in cols and row["cost"] else 0.0) or 0.0)
            prov = str(d.get("providerID") or d.get("provider") or (row["provider_id"] if "provider_id" in cols and row["provider_id"] else "") or "").strip()
            mod = str(d.get("modelID") or d.get("model") or (row["model_id"] if "model_id" in cols and row["model_id"] else "") or (row["model"] if "model" in cols and row["model"] else "") or "unknown").strip()
            key = f"{prov}/{mod}" if prov and "/" not in mod else mod

            t_obj = d.get("time") if isinstance(d.get("time"), dict) else {}
            ts = _to_epoch_s(
                t_obj.get("created")
                or (row["time_created"] if "time_created" in cols else None)
                or (row["created_at"] if "created_at" in cols else None)
            )

            bucket = models.setdefault(
                key,
                {
                    "model": key,
                    "messages": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "cache_read_tokens": 0,
                    "total_tokens": 0,
                    "reported_cost_usd": 0.0,
                },
            )
            bucket["messages"] += 1
            bucket["input_tokens"] += inp
            bucket["output_tokens"] += out
            bucket["reasoning_tokens"] += reas
            bucket["cache_read_tokens"] += cache_r
            bucket["total_tokens"] += tot
            bucket["reported_cost_usd"] = round(bucket["reported_cost_usd"] + cost, 6)

            totals["messages"] += 1
            totals["all_tokens"] += tot
            totals["reported_cost_usd"] = round(totals["reported_cost_usd"] + cost, 6)
            if ts and ts >= cut_24h:
                totals["24h_tokens"] += tot
            if ts and ts >= cut_7d:
                totals["7d_tokens"] += tot
    finally:
        conn.close()

    ranked = sorted(models.values(), key=lambda x: x["total_tokens"], reverse=True)[:20]
    return {"status": "ok", "db_path": str(db_path), "totals": totals, "by_model": ranked}


def get_openrouter_usage(env: dict[str, str]) -> dict[str, Any]:
    api_key = env.get("OPENROUTER_API_KEY", "").strip()
    mgmt_key = (env.get("OPENROUTER_MANAGEMENT_API_KEY") or env.get("OPENROUTER_MGMT_KEY") or "").strip()

    if not api_key and not mgmt_key:
        return {
            "status": "not_configured",
            "config_file": str(USAGE_ENV_PATH),
            "hint": "Add OPENROUTER_API_KEY and/or OPENROUTER_MANAGEMENT_API_KEY in config/usage.env (chmod 600)",
        }

    out: dict[str, Any] = {"status": "ok", "key_info": None, "credits": None, "activity_30d": None, "errors": []}

    with httpx.Client(timeout=12.0) as client:
        if api_key:
            try:
                r = client.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {api_key}"})
                r.raise_for_status()
                kd = r.json().get("data") or {}
                out["key_info"] = {
                    "label": kd.get("label"),
                    "is_free_tier": kd.get("is_free_tier"),
                    "usage_usd": kd.get("usage"),
                    "usage_daily_usd": kd.get("usage_daily"),
                    "usage_weekly_usd": kd.get("usage_weekly"),
                    "usage_monthly_usd": kd.get("usage_monthly"),
                    "limit_usd": kd.get("limit"),
                    "limit_remaining_usd": kd.get("limit_remaining"),
                }
            except Exception as exc:
                out["errors"].append(f"/key: {exc}")

        if mgmt_key:
            headers = {"Authorization": f"Bearer {mgmt_key}"}
            try:
                rc = client.get("https://openrouter.ai/api/v1/credits", headers=headers)
                rc.raise_for_status()
                cd = rc.json().get("data") or {}
                tot_c = float(cd.get("total_credits") or 0.0)
                tot_u = float(cd.get("total_usage") or 0.0)
                out["credits"] = {
                    "total_credits_usd": round(tot_c, 4),
                    "total_usage_usd": round(tot_u, 4),
                    "balance_usd": round(tot_c - tot_u, 4),
                    "free_daily_tier": "1,000 req/day" if tot_c >= 9.0 else "50 req/day",
                }
            except Exception as exc:
                out["errors"].append(f"/credits: {exc}")

            try:
                ra = client.get("https://openrouter.ai/api/v1/activity", headers=headers)
                ra.raise_for_status()
                rows = ra.json().get("data") or []
                free_summary = {"requests": 0, "tokens": 0, "models": {}}
                paid_summary = {"requests": 0, "tokens": 0, "usage_usd": 0.0, "models": {}}
                for item in rows:
                    mod = str(item.get("model") or item.get("model_permaslug") or "unknown")
                    reqs = int(item.get("requests") or 0)
                    toks = int(item.get("prompt_tokens") or 0) + int(item.get("completion_tokens") or 0) + int(item.get("reasoning_tokens") or 0)
                    spend = float(item.get("usage") or 0.0)
                    is_free = mod.endswith(":free") or spend == 0.0
                    target = free_summary if is_free else paid_summary
                    target["requests"] += reqs
                    target["tokens"] += toks
                    if not is_free:
                        paid_summary["usage_usd"] = round(paid_summary["usage_usd"] + spend, 6)
                    mb = target["models"].setdefault(mod, {"model": mod, "requests": 0, "tokens": 0, "usage_usd": 0.0})
                    mb["requests"] += reqs
                    mb["tokens"] += toks
                    mb["usage_usd"] = round(mb["usage_usd"] + spend, 6)

                out["activity_30d"] = {
                    "free_requests": free_summary["requests"],
                    "free_tokens": free_summary["tokens"],
                    "free_by_model": sorted(free_summary["models"].values(), key=lambda x: x["requests"], reverse=True)[:15],
                    "paid_requests": paid_summary["requests"],
                    "paid_tokens": paid_summary["tokens"],
                    "paid_usage_usd": paid_summary["usage_usd"],
                    "paid_by_model": sorted(paid_summary["models"].values(), key=lambda x: x["usage_usd"], reverse=True)[:15],
                }
            except Exception as exc:
                out["errors"].append(f"/activity: {exc}")
        else:
            out["management_key_note"] = "Add OPENROUTER_MANAGEMENT_API_KEY in config/usage.env for credit balance & 30-day :free vs paid breakdown."

    return out


def get_agy_passive_status() -> dict[str, Any]:
    dirs = []
    for p in (
        Path.home() / ".config/antigravity",
        Path.home() / ".local/share/antigravity",
        Path.home() / ".gemini",
    ):
        if p.exists():
            try:
                count = sum(1 for _ in p.glob("*"))
            except OSError:
                count = 0
            dirs.append({"path": str(p), "entries": count})
    return {
        "mode": "passive_policy_safe",
        "local_dirs_found": dirs,
        "quota_note": "Live Google AGY weekly quota % is checked directly in the official AGY client or interactive /usage (automated agy -p polling intentionally disabled per policy).",
    }


def get_all_usage_stats() -> dict[str, Any]:
    env = _load_env_keys()
    return {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "local_ollama": get_llm_usage_summary(),
        "opencode": get_opencode_usage(env),
        "openrouter": get_openrouter_usage(env),
        "google_agy": get_agy_passive_status(),
    }
