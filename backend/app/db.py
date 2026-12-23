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
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db(db_path: Path | None = None) -> None:
    conn = get_conn(db_path)
    try:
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
            """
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
