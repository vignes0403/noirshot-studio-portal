import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from tools.jobs_db import DB_PATH, log_llm_usage
from tools.studio_tools import LLM_MODEL_PRESETS, get_vram_used_mb

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_chat_db() -> None:
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS chat_projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                system_prompt TEXT NOT NULL,
                memory_notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_threads (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                model TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES chat_projects(id)
            );
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                tokens INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(thread_id) REFERENCES chat_threads(id)
            );
            """
        )
        if not c.execute("SELECT 1 FROM chat_projects LIMIT 1").fetchone():
            c.execute(
                "INSERT INTO chat_projects VALUES (?, ?, ?, ?, ?)",
                (
                    "proj_noirshot",
                    "NOIRSHOT Studio",
                    "You are a concise NOIRSHOT producer. Write sharp voiceover lines, scripts, or image prompts.",
                    "Brand: Obsidian #080B10, Electric Blue #168FFF, Soft Platinum #E4E8ED. Tone: crisp, technical, zero fluff.",
                    _now(),
                ),
            )


def list_projects() -> list[dict[str, Any]]:
    init_chat_db()
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM chat_projects ORDER BY created_at ASC").fetchall()]


def create_project(name: str, system_prompt: str = "", memory_notes: str = "") -> dict[str, Any]:
    init_chat_db()
    pid = f"proj_{uuid.uuid4().hex[:8]}"
    with _conn() as c:
        c.execute(
            "INSERT INTO chat_projects VALUES (?, ?, ?, ?, ?)",
            (pid, name.strip() or "New Project", system_prompt.strip(), memory_notes.strip(), _now()),
        )
        return dict(c.execute("SELECT * FROM chat_projects WHERE id = ?", (pid,)).fetchone())


def update_project_memory(project_id: str, system_prompt: str, memory_notes: str) -> dict[str, Any]:
    init_chat_db()
    with _conn() as c:
        c.execute(
            "UPDATE chat_projects SET system_prompt = ?, memory_notes = ? WHERE id = ?",
            (system_prompt.strip(), memory_notes.strip(), project_id),
        )
        row = c.execute("SELECT * FROM chat_projects WHERE id = ?", (project_id,)).fetchone()
        return dict(row) if row else {}


def list_threads(project_id: str) -> list[dict[str, Any]]:
    init_chat_db()
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT * FROM chat_threads WHERE project_id = ? ORDER BY updated_at DESC LIMIT 40",
                (project_id,),
            ).fetchall()
        ]


def create_thread(project_id: str, title: str = "New Chat", model: str = "") -> dict[str, Any]:
    init_chat_db()
    tid = f"th_{uuid.uuid4().hex[:8]}"
    with _conn() as c:
        c.execute(
            "INSERT INTO chat_threads VALUES (?, ?, ?, ?, ?)",
            (tid, project_id, title.strip() or "New Chat", model, _now()),
        )
        return dict(c.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())


def get_thread_messages(thread_id: str) -> list[dict[str, Any]]:
    init_chat_db()
    with _conn() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT id, role, content, tokens, created_at FROM chat_messages WHERE thread_id = ? ORDER BY id ASC",
                (thread_id,),
            ).fetchall()
        ]


def send_chat_turn(
    thread_id: str,
    prompt: str,
    model: str = "",
    unload_after: bool = False,
) -> dict[str, Any]:
    init_chat_db()
    if not LLM_MODEL_PRESETS or not (model or "").strip():
        raise ValueError("Local LLM is currently idle (no models installed).")
    ts = _now()
    with _conn() as c:
        th = c.execute("SELECT * FROM chat_threads WHERE id = ?", (thread_id,)).fetchone()
        if not th:
            raise ValueError("Thread not found")
        proj = c.execute("SELECT * FROM chat_projects WHERE id = ?", (th["project_id"],)).fetchone()
        c.execute(
            "INSERT INTO chat_messages (thread_id, role, content, tokens, created_at) VALUES (?, 'user', ?, 0, ?)",
            (thread_id, prompt.strip(), ts),
        )
        if th["title"] == "New Chat":
            auto_title = prompt.strip().splitlines()[0][:44]
            c.execute("UPDATE chat_threads SET title = ?, model = ?, updated_at = ? WHERE id = ?", (auto_title, model, ts, thread_id))
        else:
            c.execute("UPDATE chat_threads SET model = ?, updated_at = ? WHERE id = ?", (model, ts, thread_id))
        recent = c.execute(
            "SELECT role, content FROM chat_messages WHERE thread_id = ? ORDER BY id DESC LIMIT 12",
            (thread_id,),
        ).fetchall()

    sys_parts = [proj["system_prompt"]] if proj and proj["system_prompt"] else []
    if proj and proj["memory_notes"]:
        sys_parts.append(f"Pinned Project Memory:\n{proj['memory_notes']}")
    messages = [{"role": "system", "content": "\n\n".join(sys_parts)}] if sys_parts else []
    messages.extend({"role": r["role"], "content": r["content"]} for r in reversed(recent))

    t0 = time.time()
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": "0" if unload_after else "5m",
    }
    with httpx.Client(timeout=180.0) as client:
        r = client.post(OLLAMA_CHAT_URL, json=payload)
        r.raise_for_status()
        data = r.json()

    reply = (data.get("message") or {}).get("content", "").strip()
    elapsed = round(time.time() - t0, 2)
    p_tok = int(data.get("prompt_eval_count") or 0)
    c_tok = int(data.get("prompt_eval_cached_count") or 0)
    o_tok = int(data.get("eval_count") or 0)
    eval_ns = int(data.get("eval_duration") or 0)
    tps = round(o_tok / (eval_ns / 1e9), 2) if (o_tok and eval_ns > 0) else 0.0

    with _conn() as c:
        c.execute(
            "INSERT INTO chat_messages (thread_id, role, content, tokens, created_at) VALUES (?, 'assistant', ?, ?, ?)",
            (thread_id, reply, o_tok, _now()),
        )
        c.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (_now(), thread_id))
    try:
        log_llm_usage(model=model, source="local_chat_deck", prompt_tokens=p_tok, cached_tokens=c_tok, completion_tokens=o_tok, elapsed_s=elapsed, tok_per_sec=tps)
    except Exception:
        pass

    return {
        "reply": reply,
        "model": model,
        "elapsed_s": elapsed,
        "tok_per_sec": tps,
        "prompt_tokens": p_tok,
        "completion_tokens": o_tok,
        "vram_used_mb": get_vram_used_mb(),
    }


def compress_thread_to_memory(thread_id: str, model: str = "") -> dict[str, Any]:
    init_chat_db()
    if not LLM_MODEL_PRESETS or not (model or "").strip():
        raise ValueError("Local LLM is currently idle (no models installed).")
    with _conn() as c:
        th = c.execute("SELECT * FROM chat_threads WHERE id = ?", (thread_id,)).fetchone()
        if not th:
            raise ValueError("Thread not found")
        proj = c.execute("SELECT * FROM chat_projects WHERE id = ?", (th["project_id"],)).fetchone()
        msgs = c.execute("SELECT role, content FROM chat_messages WHERE thread_id = ? ORDER BY id ASC", (thread_id,)).fetchall()
    if not msgs:
        return {"memory_notes": proj["memory_notes"] if proj else ""}

    transcript = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in msgs[-16:])
    prompt = (
        f"Existing Project Memory:\n{proj['memory_notes'] or '(none)'}\n\n"
        f"Recent Chat:\n{transcript}\n\n"
        "Merge key decisions, names, specs, and preferences into 5-8 concise bullet points (under 140 words)."
    )
    with httpx.Client(timeout=120.0) as client:
        r = client.post(
            OLLAMA_CHAT_URL,
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False, "keep_alive": "5m"},
        )
        r.raise_for_status()
        summary = (r.json().get("message") or {}).get("content", "").strip()
    if summary:
        update_project_memory(th["project_id"], proj["system_prompt"], summary)
    return {"project_id": th["project_id"], "memory_notes": summary}
