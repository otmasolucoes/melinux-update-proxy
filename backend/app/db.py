import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_cnpj(raw: str) -> str:
    return re.sub(r"\D", "", raw or "")


def is_valid_cnpj(raw: str) -> bool:
    cnpj = clean_cnpj(raw)
    if len(cnpj) != 14 or len(set(cnpj)) == 1:
        return False
    weights1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    weights2 = [6] + weights1
    s1 = sum(int(d) * w for d, w in zip(cnpj[:12], weights1))
    d1 = 0 if (s1 % 11) < 2 else 11 - (s1 % 11)
    s2 = sum(int(d) * w for d, w in zip(cnpj[:13], weights2))
    d2 = 0 if (s2 % 11) < 2 else 11 - (s2 % 11)
    return cnpj[-2:] == f"{d1}{d2}"


def generate_api_key() -> str:
    return "otma_" + secrets.token_hex(24)


def get_conn(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column):
        raise ValueError("Identificador SQL invalido.")
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise


def init_db(db_path: Path | None = None) -> None:
    conn = get_conn(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cnpj TEXT NOT NULL UNIQUE,
                api_key TEXT NOT NULL UNIQUE,
                razao_social TEXT DEFAULT '',
                nome_fantasia TEXT DEFAULT '',
                municipio TEXT DEFAULT '',
                uf TEXT DEFAULT '',
                situacao_receita TEXT DEFAULT '',
                ativo INTEGER NOT NULL DEFAULT 1,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_seen_at TEXT DEFAULT '',
                last_version TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS download_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cnpj TEXT NOT NULL,
                repo TEXT NOT NULL,
                tag TEXT DEFAULT '',
                asset TEXT DEFAULT '',
                action TEXT NOT NULL,
                ip TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_logs_created ON download_logs(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_logs_cnpj ON download_logs(cnpj);

            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                module TEXT DEFAULT 'core',
                proc_name TEXT DEFAULT '',
                proc_line INTEGER DEFAULT 0,
                proc_file TEXT DEFAULT '',
                subsystem TEXT DEFAULT '',
                subcode INTEGER DEFAULT 0,
                title TEXT NOT NULL,
                message TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open',
                first_version TEXT DEFAULT '',
                last_version TEXT DEFAULT '',
                fixed_in_version TEXT DEFAULT '',
                occurrences INTEGER NOT NULL DEFAULT 1,
                clients_count INTEGER NOT NULL DEFAULT 1,
                last_cnpj TEXT DEFAULT '',
                last_screen TEXT DEFAULT '',
                last_screen_rle TEXT DEFAULT '',
                screen_token TEXT DEFAULT '',
                last_breadcrumbs TEXT DEFAULT '[]',
                last_stack TEXT DEFAULT '[]',
                github_issue_number INTEGER,
                github_issue_url TEXT DEFAULT '',
                github_state TEXT DEFAULT '',
                last_github_comment_at TEXT DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS incident_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id INTEGER NOT NULL,
                cnpj TEXT NOT NULL,
                melinux_version TEXT DEFAULT '',
                melinux_build TEXT DEFAULT '',
                filial TEXT DEFAULT '',
                usuario TEXT DEFAULT '',
                ambiente TEXT DEFAULT '',
                hostname TEXT DEFAULT '',
                alias_ativo TEXT DEFAULT '',
                operation TEXT DEFAULT '',
                message TEXT DEFAULT '',
                screen TEXT DEFAULT '',
                screen_rle TEXT DEFAULT '',
                breadcrumbs TEXT DEFAULT '[]',
                stack TEXT DEFAULT '[]',
                ip TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (incident_id) REFERENCES incidents(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_incidents_last_seen ON incidents(last_seen_at DESC);
            CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status);
            CREATE INDEX IF NOT EXISTS idx_incident_events_inc ON incident_events(incident_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_incident_events_cnpj ON incident_events(cnpj);
            CREATE INDEX IF NOT EXISTS idx_incident_events_inc_cnpj ON incident_events(incident_id, cnpj);
            """
        )
        # Migracoes idempotentes para bancos existentes
        _ensure_column(conn, "incidents", "last_screen_rle", "TEXT DEFAULT ''")
        _ensure_column(conn, "incidents", "screen_token", "TEXT DEFAULT ''")
        _ensure_column(conn, "incident_events", "screen_rle", "TEXT DEFAULT ''")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_screen_token ON incidents(screen_token) WHERE screen_token != ''"
        )
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    if "ativo" in d:
        d["ativo"] = bool(d["ativo"])
    return d


def get_client_by_cnpj(cnpj: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT * FROM clients WHERE cnpj = ?", (clean_cnpj(cnpj),)).fetchone()
        return row_to_dict(row)
    finally:
        conn.close()


def get_client_by_key(api_key: str, db_path: Path | None = None) -> dict[str, Any] | None:
    if not api_key:
        return None
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT * FROM clients WHERE api_key = ?", (api_key.strip(),)).fetchone()
        return row_to_dict(row)
    finally:
        conn.close()


def list_clients(db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT * FROM clients ORDER BY id DESC").fetchall()
        return [row_to_dict(r) for r in rows]  # type: ignore[misc]
    finally:
        conn.close()


def upsert_client(
    cnpj: str,
    razao_social: str = "",
    nome_fantasia: str = "",
    municipio: str = "",
    uf: str = "",
    situacao_receita: str = "",
    ativo: bool = True,
    notes: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    cnpj_clean = clean_cnpj(cnpj)
    conn = get_conn(db_path)
    try:
        existing = conn.execute("SELECT * FROM clients WHERE cnpj = ?", (cnpj_clean,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE clients
                SET razao_social = COALESCE(NULLIF(?, ''), razao_social),
                    nome_fantasia = COALESCE(NULLIF(?, ''), nome_fantasia),
                    municipio = COALESCE(NULLIF(?, ''), municipio),
                    uf = COALESCE(NULLIF(?, ''), uf),
                    situacao_receita = COALESCE(NULLIF(?, ''), situacao_receita),
                    notes = CASE WHEN ? != '' THEN ? ELSE notes END
                WHERE cnpj = ?
                """,
                (razao_social, nome_fantasia, municipio, uf, situacao_receita, notes, notes, cnpj_clean),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM clients WHERE cnpj = ?", (cnpj_clean,)).fetchone()
            return row_to_dict(row)  # type: ignore[return-value]

        api_key = generate_api_key()
        now = utcnow_iso()
        conn.execute(
            """
            INSERT INTO clients (cnpj, api_key, razao_social, nome_fantasia, municipio, uf, situacao_receita, ativo, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cnpj_clean, api_key, razao_social, nome_fantasia, municipio, uf, situacao_receita, 1 if ativo else 0, notes, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM clients WHERE cnpj = ?", (cnpj_clean,)).fetchone()
        return row_to_dict(row)  # type: ignore[return-value]
    finally:
        conn.close()


def set_client_status(client_id: int, ativo: bool, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        conn.execute("UPDATE clients SET ativo = ? WHERE id = ?", (1 if ativo else 0, client_id))
        conn.commit()
        row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
        return row_to_dict(row)
    finally:
        conn.close()


def rotate_client_key(client_id: int, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        new_key = generate_api_key()
        conn.execute("UPDATE clients SET api_key = ? WHERE id = ?", (new_key, client_id))
        conn.commit()
        row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
        return row_to_dict(row)
    finally:
        conn.close()


def delete_client(client_id: int, db_path: Path | None = None) -> bool:
    conn = get_conn(db_path)
    try:
        cur = conn.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def record_access(
    cnpj: str,
    repo: str,
    action: str,
    tag: str = "",
    asset: str = "",
    ip: str = "",
    db_path: Path | None = None,
) -> None:
    now = utcnow_iso()
    cnpj_clean = clean_cnpj(cnpj)
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO download_logs (cnpj, repo, tag, asset, action, ip, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (cnpj_clean, repo, tag, asset, action, ip, now),
        )
        if tag:
            conn.execute(
                "UPDATE clients SET last_seen_at = ?, last_version = ? WHERE cnpj = ?",
                (now, f"{repo}:{tag}", cnpj_clean),
            )
        else:
            conn.execute("UPDATE clients SET last_seen_at = ? WHERE cnpj = ?", (now, cnpj_clean))
        conn.commit()
    finally:
        conn.close()


def list_logs(limit: int = 100, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM download_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _decode_incident_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for col in ("last_breadcrumbs", "last_stack", "breadcrumbs", "stack"):
        if col in d and isinstance(d[col], str):
            try:
                d[col] = json.loads(d[col] or "[]")
            except Exception:
                d[col] = []
    for col in ("last_screen_rle", "screen_rle"):
        if col in d and isinstance(d[col], str):
            raw = d[col].strip()
            if raw:
                try:
                    d[col] = json.loads(raw)
                except Exception:
                    d[col] = None
            else:
                d[col] = None
    return d


def get_incident_by_screen_token(token: str, db_path: Path | None = None) -> dict[str, Any] | None:
    if not token:
        return None
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT id, status, proc_name, module, last_screen, last_screen_rle FROM incidents WHERE screen_token = ?",
            (token,),
        ).fetchone()
        return _decode_incident_row(row)
    finally:
        conn.close()


def get_incident_by_fingerprint(fingerprint: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT * FROM incidents WHERE fingerprint = ?", (fingerprint,)).fetchone()
        return _decode_incident_row(row)
    finally:
        conn.close()


def get_incident_by_id(incident_id: int, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT i.*, c.razao_social AS last_razao_social, c.nome_fantasia AS last_nome_fantasia
            FROM incidents i
            LEFT JOIN clients c ON c.cnpj = i.last_cnpj
            WHERE i.id = ?
            """,
            (incident_id,),
        ).fetchone()
        return _decode_incident_row(row)
    finally:
        conn.close()


def create_incident(
    fingerprint: str,
    event_type: str,
    severity: str,
    module: str,
    proc_name: str,
    proc_line: int,
    proc_file: str,
    subsystem: str,
    subcode: int,
    title: str,
    message: str,
    version: str,
    cnpj: str,
    screen: str,
    breadcrumbs: list[Any],
    stack: list[str],
    screen_rle: dict[str, Any] | None = None,
    screen_token: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = utcnow_iso()
    rle_json = json.dumps(screen_rle, ensure_ascii=False) if screen_rle else ""
    conn = get_conn(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO incidents (
                fingerprint, event_type, severity, module, proc_name, proc_line, proc_file,
                subsystem, subcode, title, message, status, first_version, last_version,
                occurrences, clients_count, last_cnpj, last_screen, last_screen_rle, screen_token,
                last_breadcrumbs, last_stack, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fingerprint,
                event_type,
                severity,
                module,
                proc_name,
                proc_line,
                proc_file,
                subsystem,
                subcode,
                title,
                message,
                version,
                version,
                clean_cnpj(cnpj),
                screen,
                rle_json,
                screen_token,
                json.dumps(breadcrumbs, ensure_ascii=False),
                json.dumps(stack, ensure_ascii=False),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _decode_incident_row(row)  # type: ignore[return-value]
    finally:
        conn.close()


def update_incident_occurrence(
    incident_id: int,
    version: str,
    message: str,
    screen: str,
    breadcrumbs: list[Any],
    stack: list[str],
    is_new_client: bool,
    cnpj: str = "",
    screen_rle: dict[str, Any] | None = None,
    screen_token: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = utcnow_iso()
    rle_json = json.dumps(screen_rle, ensure_ascii=False) if screen_rle else ""
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            UPDATE incidents
            SET occurrences = occurrences + 1,
                clients_count = clients_count + ?,
                last_version = COALESCE(NULLIF(?, ''), last_version),
                message = COALESCE(NULLIF(?, ''), message),
                last_cnpj = COALESCE(NULLIF(?, ''), last_cnpj),
                last_screen = CASE WHEN ? != '' THEN ? ELSE last_screen END,
                last_screen_rle = CASE WHEN ? = '[tela sensivel omitida]' THEN '' WHEN ? != '' THEN ? ELSE last_screen_rle END,
                screen_token = CASE WHEN ? = '[tela sensivel omitida]' THEN '' WHEN screen_token = '' AND ? != '' THEN ? ELSE screen_token END,
                last_breadcrumbs = ?,
                last_stack = ?,
                last_seen_at = ?
            WHERE id = ?
            """,
            (
                1 if is_new_client else 0,
                version,
                message,
                clean_cnpj(cnpj) if cnpj else "",
                screen,
                screen,
                screen,
                rle_json,
                rle_json,
                screen,
                screen_token,
                screen_token,
                json.dumps(breadcrumbs, ensure_ascii=False),
                json.dumps(stack, ensure_ascii=False),
                now,
                incident_id,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return _decode_incident_row(row)  # type: ignore[return-value]
    finally:
        conn.close()


def update_incident_github(
    incident_id: int,
    issue_number: int,
    issue_url: str,
    github_state: str = "open",
    commented_at: str = "",
    db_path: Path | None = None,
) -> None:
    conn = get_conn(db_path)
    try:
        if commented_at:
            conn.execute(
                """
                UPDATE incidents
                SET github_issue_number = ?, github_issue_url = ?, github_state = ?, last_github_comment_at = ?
                WHERE id = ?
                """,
                (issue_number, issue_url, github_state, commented_at, incident_id),
            )
        else:
            conn.execute(
                """
                UPDATE incidents
                SET github_issue_number = ?, github_issue_url = ?, github_state = ?
                WHERE id = ?
                """,
                (issue_number, issue_url, github_state, incident_id),
            )
        conn.commit()
    finally:
        conn.close()


def update_incident_status(
    incident_id: int,
    status: str,
    fixed_in_version: str = "",
    clear_fixed: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    conn = get_conn(db_path)
    try:
        if clear_fixed:
            conn.execute(
                "UPDATE incidents SET status = ?, fixed_in_version = '' WHERE id = ?",
                (status, incident_id),
            )
        elif fixed_in_version:
            conn.execute(
                "UPDATE incidents SET status = ?, fixed_in_version = ? WHERE id = ?",
                (status, fixed_in_version, incident_id),
            )
        else:
            conn.execute("UPDATE incidents SET status = ? WHERE id = ?", (status, incident_id))
        conn.commit()
        row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return _decode_incident_row(row)
    finally:
        conn.close()


def record_incident_event(
    incident_id: int,
    cnpj: str,
    event: dict[str, Any],
    db_path: Path | None = None,
) -> None:
    now = utcnow_iso()
    cnpj_clean = clean_cnpj(cnpj)
    rle_obj = event.get("screen_rle")
    rle_json = json.dumps(rle_obj, ensure_ascii=False) if rle_obj else ""
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO incident_events (
                incident_id, cnpj, melinux_version, melinux_build, filial, usuario,
                ambiente, hostname, alias_ativo, operation, message, screen, screen_rle,
                breadcrumbs, stack, ip, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident_id,
                cnpj_clean,
                event.get("melinux_version", ""),
                event.get("melinux_build", ""),
                event.get("filial", ""),
                event.get("usuario", ""),
                event.get("ambiente", ""),
                event.get("hostname", ""),
                event.get("alias_ativo", ""),
                event.get("operation", ""),
                event.get("message", ""),
                event.get("screen", ""),
                rle_json,
                json.dumps(event.get("breadcrumbs") or [], ensure_ascii=False),
                json.dumps(event.get("stack") or [], ensure_ascii=False),
                event.get("ip", ""),
                now,
            ),
        )
        ver = (event.get("melinux_version") or "").strip()
        if ver:
            conn.execute(
                "UPDATE clients SET last_seen_at = ?, last_version = ? WHERE cnpj = ?",
                (now, f"melinux:v{ver.lstrip('v')}", cnpj_clean),
            )
        else:
            conn.execute("UPDATE clients SET last_seen_at = ? WHERE cnpj = ?", (now, cnpj_clean))
        conn.commit()
    finally:
        conn.close()


def list_incidents(
    status: str = "",
    severity: str = "",
    limit: int = 100,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("i.status = ?")
            params.append(status)
        if severity and severity != "all":
            clauses.append("i.severity = ?")
            params.append(severity)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        rows = conn.execute(
            f"""
            SELECT i.*, c.razao_social AS last_razao_social, c.nome_fantasia AS last_nome_fantasia
            FROM incidents i
            LEFT JOIN clients c ON c.cnpj = i.last_cnpj
            {where}
            ORDER BY i.last_seen_at DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
        return [_decode_incident_row(r) for r in rows]  # type: ignore[misc]
    finally:
        conn.close()


def has_client_in_incident(incident_id: int, cnpj: str, db_path: Path | None = None) -> bool:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM incident_events WHERE incident_id = ? AND cnpj = ? LIMIT 1",
            (incident_id, clean_cnpj(cnpj)),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def list_incident_events(incident_id: int, limit: int = 20, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT e.*, c.razao_social, c.nome_fantasia, c.municipio, c.uf
            FROM incident_events e
            LEFT JOIN clients c ON c.cnpj = e.cnpj
            WHERE e.incident_id = ?
            ORDER BY e.id DESC
            LIMIT ?
            """,
            (incident_id, max(1, min(limit, 200))),
        ).fetchall()
        return [_decode_incident_row(r) for r in rows]  # type: ignore[misc]
    finally:
        conn.close()


def get_incident_stats(db_path: Path | None = None) -> dict[str, int]:
    conn = get_conn(db_path)
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_count,
                SUM(CASE WHEN status = 'open' AND severity = 'crash' THEN 1 ELSE 0 END) AS open_crashes,
                SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed_count,
                SUM(CASE WHEN status = 'ignored' THEN 1 ELSE 0 END) AS ignored_count,
                COALESCE(SUM(occurrences), 0) AS total_occurrences
            FROM incidents
            """
        ).fetchone()
        if not row:
            return {"total": 0, "open_count": 0, "open_crashes": 0, "closed_count": 0, "ignored_count": 0, "total_occurrences": 0}
        return {k: int(row[k] or 0) for k in ("total", "open_count", "open_crashes", "closed_count", "ignored_count", "total_occurrences")}
    finally:
        conn.close()
