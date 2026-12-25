import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path("/mnt/ai_data/agents/ubuntu-assistant/jobs.sqlite")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, col_type: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                workflow TEXT NOT NULL,
                project_slug TEXT NOT NULL,
                project_dir TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                approved_by TEXT,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_stages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                stage_name TEXT NOT NULL,
                status TEXT NOT NULL,
                vram_before_mb INTEGER,
                vram_after_mb INTEGER,
                artifact_path TEXT,
                notes TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(job_id, stage_name),
                FOREIGN KEY(job_id) REFERENCES jobs(id)
            );

            CREATE TABLE IF NOT EXISTS llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                source TEXT NOT NULL,
                prompt_tokens INTEGER DEFAULT 0,
                cached_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                elapsed_s REAL DEFAULT 0.0,
                tok_per_sec REAL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            """
        )
        _ensure_column(conn, "jobs", "started_at", "TEXT")
        _ensure_column(conn, "jobs", "finished_at", "TEXT")
        _ensure_column(conn, "jobs", "elapsed_s", "REAL")
        _ensure_column(conn, "job_stages", "started_at", "TEXT")
        _ensure_column(conn, "job_stages", "elapsed_s", "REAL")


def create_job(
    workflow: str,
    project_slug: str,
    project_dir: str,
    payload: dict[str, Any],
    require_approval: bool = True,
) -> dict[str, Any]:
    init_db()
    job_id = f"job_{uuid.uuid4().hex[:10]}"
    ts = _now()
    status = "pending_approval" if require_approval else "queued"
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, workflow, project_slug, project_dir, payload_json, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, workflow, project_slug, project_dir, json.dumps(payload), status, ts, ts),
        )
    return get_job(job_id)


def set_job_approval(job_id: str, approved: bool, actor: str = "user") -> dict[str, Any] | None:
    init_db()
    new_status = "queued" if approved else "rejected"
    with _connect() as conn:
        cur = conn.execute(
            """
            UPDATE jobs
            SET status = ?, approved_by = ?, updated_at = ?
            WHERE id = ? AND status = 'pending_approval'
            """,
            (new_status, actor, _now(), job_id),
        )
        if cur.rowcount == 0:
            return None
    return get_job(job_id)


def claim_next_queued_job(exclude_workflows: tuple[str, ...] = ()) -> dict[str, Any] | None:
    init_db()
    ts = _now()
    with _connect() as conn:
        if exclude_workflows:
            placeholders = ",".join("?" for _ in exclude_workflows)
            row = conn.execute(
                f"SELECT id FROM jobs WHERE status = 'queued' AND workflow NOT IN ({placeholders}) ORDER BY created_at ASC LIMIT 1",
                tuple(exclude_workflows),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        job_id = row["id"]
        cur = conn.execute(
            """
            UPDATE jobs
            SET status = 'running', started_at = ?, finished_at = NULL, updated_at = ?
            WHERE id = ? AND status = 'queued'
            """,
            (ts, ts, job_id),
        )
        if cur.rowcount == 0:
            return None
    return get_job(job_id)


def has_active_jobs_for_workflows(workflows: tuple[str, ...]) -> bool:
    """Return True if any queued or running job exists for the given workflows."""
    if not workflows:
        return False
    init_db()
    placeholders = ",".join("?" for _ in workflows)
    with _connect() as conn:
        row = conn.execute(
            f"SELECT 1 FROM jobs WHERE status IN ('queued', 'running') AND workflow IN ({placeholders}) LIMIT 1",
            tuple(workflows),
        ).fetchone()
    return row is not None


def finish_job(
    job_id: str,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    elapsed_s: float | None = None,
) -> None:
    init_db()
    ts = _now()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET status = ?,
                result_json = ?,
                error = ?,
                finished_at = CASE WHEN ? IN ('completed', 'failed') THEN ? ELSE finished_at END,
                elapsed_s = COALESCE(?, elapsed_s),
                updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                json.dumps(result) if result is not None else None,
                error,
                status,
                ts,
                round(float(elapsed_s), 2) if elapsed_s is not None else None,
                ts,
                job_id,
            ),
        )


def record_stage(
    job_id: str,
    stage_name: str,
    status: str,
    vram_before_mb: int | None = None,
    vram_after_mb: int | None = None,
    artifact_path: str | None = None,
    notes: str | None = None,
    started_at: str | None = None,
    elapsed_s: float | None = None,
) -> None:
    init_db()
    ts = _now()
    st_time = started_at or (ts if status == "running" else None)
    el = round(float(elapsed_s), 2) if elapsed_s is not None else None
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO job_stages (
                job_id, stage_name, status, vram_before_mb, vram_after_mb,
                artifact_path, notes, started_at, elapsed_s, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id, stage_name) DO UPDATE SET
                status = excluded.status,
                vram_before_mb = COALESCE(excluded.vram_before_mb, job_stages.vram_before_mb),
                vram_after_mb = COALESCE(excluded.vram_after_mb, job_stages.vram_after_mb),
                artifact_path = COALESCE(excluded.artifact_path, job_stages.artifact_path),
                notes = COALESCE(excluded.notes, job_stages.notes),
                started_at = COALESCE(excluded.started_at, job_stages.started_at),
                elapsed_s = COALESCE(excluded.elapsed_s, job_stages.elapsed_s),
                updated_at = excluded.updated_at
            """,
            (job_id, stage_name, status, vram_before_mb, vram_after_mb, artifact_path, notes, st_time, el, ts),
        )


def recover_stale_jobs() -> int:
    init_db()
    ts = _now()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE jobs SET status = 'failed', error = 'Interrupted by service restart', updated_at = ? WHERE status = 'running'",
            (ts,),
        )
        conn.execute(
            "UPDATE job_stages SET status = 'failed', notes = 'Interrupted by service restart', updated_at = ? WHERE status = 'running'",
            (ts,),
        )
        return cur.rowcount


def log_llm_usage(
    model: str,
    source: str,
    prompt_tokens: int = 0,
    cached_tokens: int = 0,
    completion_tokens: int = 0,
    elapsed_s: float = 0.0,
    tok_per_sec: float = 0.0,
    provider: str = "ollama",
) -> None:
    init_db()
    p_tok = max(0, int(prompt_tokens or 0))
    c_tok = max(0, int(cached_tokens or 0))
    o_tok = max(0, int(completion_tokens or 0))
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_usage (
                provider, model, source, prompt_tokens, cached_tokens,
                completion_tokens, total_tokens, elapsed_s, tok_per_sec, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                provider,
                model,
                source,
                p_tok,
                c_tok,
                o_tok,
                p_tok + o_tok,
                round(float(elapsed_s or 0.0), 2),
                round(float(tok_per_sec or 0.0), 2),
                _now(),
            ),
        )


def get_llm_usage_summary() -> dict[str, Any]:
    init_db()
    cutoff_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    cutoff_7d = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    with _connect() as conn:
        by_model = [
            dict(r)
            for r in conn.execute(
                """
                SELECT model,
                       COUNT(*) AS calls,
                       SUM(prompt_tokens) AS prompt_tokens,
                       SUM(cached_tokens) AS cached_tokens,
                       SUM(completion_tokens) AS completion_tokens,
                       SUM(total_tokens) AS total_tokens,
                       ROUND(AVG(NULLIF(tok_per_sec, 0)), 1) AS avg_tok_per_sec,
                       MAX(created_at) AS last_used
                FROM llm_usage
                WHERE provider = 'ollama'
                GROUP BY model
                ORDER BY total_tokens DESC
                """
            ).fetchall()
        ]
        last_24h = dict(
            conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(total_tokens), 0) AS total_tokens FROM llm_usage WHERE provider = 'ollama' AND created_at >= ?",
                (cutoff_24h,),
            ).fetchone()
        )
        last_7d = dict(
            conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(total_tokens), 0) AS total_tokens FROM llm_usage WHERE provider = 'ollama' AND created_at >= ?",
                (cutoff_7d,),
            ).fetchone()
        )
    return {"by_model": by_model, "last_24h": last_24h, "last_7d": last_7d}


def _hydrate(row: sqlite3.Row, stages: list[sqlite3.Row]) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "workflow": row["workflow"],
        "project_slug": row["project_slug"],
        "project_dir": row["project_dir"],
        "payload": json.loads(row["payload_json"]),
        "status": row["status"],
        "approved_by": row["approved_by"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "error": row["error"],
        "started_at": row["started_at"] if "started_at" in keys else None,
        "finished_at": row["finished_at"] if "finished_at" in keys else None,
        "elapsed_s": row["elapsed_s"] if "elapsed_s" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "stages": [dict(s) for s in stages],
    }


def get_job(job_id: str) -> dict[str, Any] | None:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        stages = conn.execute(
            "SELECT stage_name, status, vram_before_mb, vram_after_mb, artifact_path, notes, started_at, elapsed_s, updated_at "
            "FROM job_stages WHERE job_id = ? ORDER BY id ASC",
            (job_id,),
        ).fetchall()
    return _hydrate(row, stages)


def list_jobs(limit: int = 25) -> list[dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 100)),)
        ).fetchall()
        out = []
        for row in rows:
            stages = conn.execute(
                "SELECT stage_name, status, vram_before_mb, vram_after_mb, artifact_path, notes, started_at, elapsed_s, updated_at "
                "FROM job_stages WHERE job_id = ? ORDER BY id ASC",
                (row["id"],),
            ).fetchall()
            out.append(_hydrate(row, stages))
    return out
