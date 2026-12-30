import asyncio
from contextlib import asynccontextmanager
import hashlib
import logging
import re
import secrets
from typing import Any

import httpx

from .config import settings
from .screen_render import sanitize_screen_rle
from .db import (
    create_incident,
    get_incident_by_fingerprint,
    get_incident_by_id,
    has_client_in_incident,
    list_incident_events,
    record_incident_event,
    update_incident_github,
    update_incident_occurrence,
    update_incident_status,
    utcnow_iso,
)

logger = logging.getLogger("melinux_update_proxy.telemetry")

_fingerprint_locks: dict[str, list[Any]] = {}


@asynccontextmanager
async def _fp_lock(fingerprint: str):
    entry = _fingerprint_locks.get(fingerprint)
    if entry is None:
        entry = [asyncio.Lock(), 0]
        _fingerprint_locks[fingerprint] = entry
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        if entry[1] <= 0 and _fingerprint_locks.get(fingerprint) is entry:
            _fingerprint_locks.pop(fingerprint, None)

_MODULE_MAP = {
    "nfe": "nfe",
    "ser": "nfse",
    "fis": "fiscal",
    "opr": "operacao",
    "cad": "cadastros",
    "fun": "core",
    "ini": "sistema",
    "log": "logistica",
    "rel": "relatorios",
    "edi": "edicao",
    "arq": "banco",
    "new": "pdv",
    "atu": "atualizacao",
    "tel": "telemetria",
}


def _issues_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "melinux-update-proxy/1.2",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    tok = settings.github_issues_token
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _fence_safe(text: str) -> str:
    return (text or "").replace("```", "` ` `")


def fix_mojibake(text: str) -> str:
    """Reverte double-encoding UTF-8 tipico de strings UTF-8 da SEFAZ re-encodadas como ISO-8859-1 (ex.: RejeiÃ§Ã£o -> Rejeição)."""
    if not text or not any(m in text for m in ("Ã", "Â")):
        return text
    try:
        fixed = text.encode("latin-1").decode("utf-8")
        return fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        # Fallback por token para strings mistas (parte UTF-8 limpa + parte double-encoded)
        def _fix_tok(match: re.Match[str]) -> str:
            tok = match.group(0)
            try:
                return tok.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                return tok
        return re.sub(r"\S*(?:Ã|Â)\S*", _fix_tok, text)


def sanitize_text(text: str | None) -> str:
    """Remove/mascara tokens, chaves de API e senhas (incluindo JSON/aspas) antes de persistir ou enviar ao GitHub."""
    if not text:
        return ""
    s = fix_mojibake(str(text))
    s = re.sub(r"otma_[A-Za-z0-9_\-]{8,}", "otma_***REDACTED***", s)
    s = re.sub(r"gh[opusr]_[A-Za-z0-9_]{8,}", "gh_***REDACTED***", s)
    s = re.sub(r"github_pat_[A-Za-z0-9_]{8,}", "github_pat_***REDACTED***", s)
    s = re.sub(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{6,}", r"\1 ***REDACTED***", s)
    s = re.sub(
        r"""(?i)(["']?(?:senha|password|passwd|pwd|token|api[_-]?key|client_?secret|secret|x-otma-key)["']?\s*\.*[:=]+\s*)(["']?)([^"',;\s}]+)\2?""",
        r"\1\2***REDACTED***\2",
        s,
    )
    return s


def normalize_message(msg: str | None) -> str:
    """Normaliza variaveis volateis preservando codigos explicitos de rejeicao SEFAZ/HTTP."""
    s = sanitize_text(msg).strip().lower()
    # Chaves de acesso NF-e/NFC-e/CT-e/MDF-e/NFS-e (44-50 digitos/alfa)
    s = re.sub(r"\b[a-z0-9]{44,50}\b", lambda m: "<chave>" if sum(c.isdigit() for c in m.group(0)) >= 20 else m.group(0), s)
    # Protege codigos de erro explicitos antes da regra generica de numeros
    s = re.sub(r"(rejei[cç][aã]o(?:\s+sefaz|\s+sefin)?\s*)(\d{3,4})", r"\1<ERRCODE_\2>", s)
    s = re.sub(r"(cstat\s*[:=]?\s*)(\d{3,4})", r"\1<ERRCODE_\2>", s)
    s = re.sub(r"(http\s*[:=]?\s*)(\d{3})", r"\1<ERRCODE_\2>", s)
    # CNPJ / CPF formatados
    s = re.sub(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", "<cnpj>", s)
    s = re.sub(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b", "<cpf>", s)
    # Datas e horas
    s = re.sub(r"\b\d{2}/\d{2}/\d{2,4}\b", "<data>", s)
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<data>", s)
    s = re.sub(r"\b\d{2}:\d{2}(:\d{2})?\b", "<hora>", s)
    # Valores monetarios
    s = re.sub(r"r\$\s*[\d.,]+", "<valor>", s)
    # Numeros inteiros (ex.: numeros de nota, PIDs, codigos de registro)
    s = re.sub(r"\b\d{2,}\b", "<n>", s)
    # Restaura codigos de erro protegidos
    s = re.sub(r"<errcode_(\d+)>", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    return s[:300]


def compute_fingerprint(
    event_type: str,
    subsystem: str,
    proc_name: str,
    proc_line: int,
    message: str,
) -> str:
    norm = normalize_message(message)
    raw = f"{(event_type or '').strip().lower()}|{(subsystem or '').strip().lower()}|{(proc_name or '').strip().upper()}|{int(proc_line or 0)}|{norm}"
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def infer_module(proc_file: str = "", proc_name: str = "", message: str = "") -> str:
    pf = (proc_file or "").strip().lower()
    if pf:
        base = pf.split("/")[-1].split(".")[0]
        if base in _MODULE_MAP:
            return _MODULE_MAP[base]
    txt = f"{proc_name} {message}".lower()
    if any(k in txt for k in ("nfse", "nfs-e", "danfse", "adn", "dps")):
        return "nfse"
    if any(k in txt for k in ("cte", "ct-e", "dacte")):
        return "cte"
    if any(k in txt for k in ("mdfe", "mdf-e")):
        return "mdfe"
    if any(k in txt for k in ("nfce", "nfc-e", "danfce")):
        return "nfce"
    if any(k in txt for k in ("nfe", "nf-e", "danfe", "sefaz", "schema", "xmlsec")):
        return "nfe"
    if any(k in txt for k in ("certificado", ".pfx", "openssl")):
        return "certificado"
    if any(k in txt for k in ("printd", "impress")):
        return "impressao"
    if any(k in txt for k in ("sped", "efd", "sintegra", "ibs", "cbs")):
        return "fiscal"
    if any(k in txt for k in ("dbf", "cdx", "indice", "fpt")):
        return "banco"
    return "core"


def parse_semver(ver: str | None) -> tuple[int, int, int]:
    if not ver:
        return (0, 0, 0)
    m = re.match(r"^\s*v?(\d+)\.(\d+)(?:\.(\d+))?", str(ver))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def compare_semver(v_a: str | None, v_b: str | None) -> int:
    ta, tb = parse_semver(v_a), parse_semver(v_b)
    if ta > tb:
        return 1
    if ta < tb:
        return -1
    return 0


def _iso_age_seconds(iso_ts: str | None) -> float:
    if not iso_ts:
        return 1e9
    from datetime import datetime, timezone

    try:
        dt = datetime.strptime(iso_ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds()
    except Exception:
        return 1e9


_KNOWN_ACRONYMS: dict[str, str] = {
    "nfe": "NF-e",
    "nf-e": "NF-e",
    "nfce": "NFC-e",
    "nfc-e": "NFC-e",
    "nfse": "NFS-e",
    "nfs-e": "NFS-e",
    "cte": "CT-e",
    "ct-e": "CT-e",
    "mdfe": "MDF-e",
    "mdf-e": "MDF-e",
    "dce": "DC-e",
    "dc-e": "DC-e",
    "sped": "SPED",
    "efd": "EFD",
    "sefaz": "SEFAZ",
    "sefin": "SEFIN",
    "xml": "XML",
    "xsd": "XSD",
    "pfx": "PFX",
    "cnpj": "CNPJ",
    "cpf": "CPF",
    "pix": "PIX",
    "cnab": "CNAB",
    "dbf": "DBF",
    "cdx": "CDX",
    "fpt": "FPT",
    "ncm": "NCM",
    "cfop": "CFOP",
    "cst": "CST",
    "ibs": "IBS",
    "cbs": "CBS",
    "http": "HTTP",
    "https": "HTTPS",
    "ssl": "SSL",
    "tls": "TLS",
    "api": "API",
    "pdf": "PDF",
    "sql": "SQL",
    "url": "URL",
    "ssh": "SSH",
    "putty": "PuTTY",
    "icms": "ICMS",
    "ipi": "IPI",
    "pis": "PIS",
    "cofins": "COFINS",
    "danfe": "DANFE",
    "danfce": "DANFC-e",
    "danfse": "DANFSe",
    "dacte": "DACTE",
    "openssl": "OpenSSL",
    "melinux": "Melinux",
}


def _humanize_caps(text: str) -> str:
    """Converte texto majoritariamente em CAIXA ALTA para Sentence case preservando siglas."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return text
    upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
    if upper_ratio < 0.65:
        return text

    lowered = text.lower()
    # Capitaliza primeira letra util
    out_chars = list(lowered)
    for idx, ch in enumerate(out_chars):
        if ch.isalpha():
            out_chars[idx] = ch.upper()
            break
    result = "".join(out_chars)

    def _repl_acronym(m: re.Match[str]) -> str:
        key = m.group(0).lower()
        return _KNOWN_ACRONYMS.get(key, m.group(0))

    return re.sub(r"\b[a-zA-Z0-9-]+\b", _repl_acronym, result)


def _summarize_message_for_title(message: str, max_len: int = 72) -> str:
    clean = sanitize_text(message or "")
    parts = [re.sub(r"\s+", " ", p).strip() for p in clean.split("|")]
    chosen = ""
    for part in parts:
        # Remove separadores decorativos tipo "------ MOTIVO ------"
        stripped = re.sub(r"[-=*_]{3,}", " ", part).strip(" :;-")
        if not stripped:
            continue
        if stripped.upper() in ("MOTIVO", "ATENCAO", "ERRO", "AVISO"):
            continue
        chosen = stripped
        break
    if not chosen:
        chosen = re.sub(r"\s+", " ", clean).strip() or "Ocorrência sem descrição"
    chosen = _humanize_caps(chosen)
    if len(chosen) > max_len:
        cut = chosen[: max_len - 3].rsplit(" ", 1)[0].rstrip(" ,;:-")
        chosen = (cut if len(cut) >= max_len // 2 else chosen[: max_len - 3].rstrip()) + "..."
    return chosen


def _format_multiline_message(message: str) -> str:
    clean = sanitize_text(message or "(sem mensagem)")
    if " | " in clean:
        lines = [p.strip() for p in clean.split(" | ") if p.strip()]
        return "\n".join(lines) if lines else clean
    return clean


def format_issue_title(
    event_type: str,
    proc_name: str,
    proc_line: int,
    message: str,
    module: str = "sistema",
) -> str:
    mod = re.sub(r"[^a-z0-9_-]", "", (module or "sistema").lower()) or "sistema"
    if event_type == "crash":
        prefix = f":boom: crash({mod})"
    elif event_type == "repeated_error":
        prefix = f":repeat: bug({mod})"
    elif event_type == "user_report":
        if mod == "sugestao":
            prefix = ":bulb: feat(sugestao)"
        elif mod == "tui":
            prefix = ":lipstick: report(tui)"
        else:
            prefix = f":speech_balloon: report({mod})"
    else:
        prefix = f":bug: fix({mod})"

    summary = _summarize_message_for_title(message, max_len=72)
    proc = (proc_name or "").strip()
    line_num = int(proc_line or 0)
    if event_type == "user_report" and (not proc or proc.upper().startswith("TELREPORTAR")):
        loc = ""
    else:
        loc = f" em {proc}({line_num})" if proc else ""
    return f"{prefix}: {summary}{loc}"


def format_issue_body(incident: dict[str, Any], event: dict[str, Any], client: dict[str, Any]) -> str:
    cnpj = client.get("cnpj", "")
    empresa = client.get("razao_social") or client.get("nome_fantasia") or cnpj
    cidade = f"{client.get('municipio', '')}/{client.get('uf', '')}".strip("/")
    ver = event.get("melinux_version") or "-"
    build = event.get("melinux_build") or "-"
    amb = "Produção" if event.get("ambiente") == "1" else ("Homologação" if event.get("ambiente") == "2" else (event.get("ambiente") or "-"))
    proc_name = incident.get("proc_name") or "?"
    proc_line = incident.get("proc_line") or 0
    loc = f"`{proc_name}({proc_line})`"
    if incident.get("proc_file"):
        loc += f" — `{incident['proc_file']}`"

    ev_type = incident.get("event_type") or "error"
    if ev_type == "crash":
        tipo_label = "Crash de execução (`ErrorBlock`)"
    elif ev_type == "repeated_error":
        tipo_label = "Erro recorrente (3+ vezes em 5 min)"
    elif ev_type == "user_report":
        tipo_label = f"Relato enviado pelo usuário `{event.get('usuario') or '-'}` (via PuTTY)"
    else:
        tipo_label = "Erro técnico/fiscal"
    ocorr = incident.get("occurrences", 1)
    cli_cnt = incident.get("clients_count", 1)
    resumo = (
        f"**{tipo_label}** no módulo `{incident['module']}` em {loc} "
        f"(versão `v{ver}`, ambiente **{amb}**). "
        f"Reportado por **{empresa}** (`{cnpj}`)"
        f"{f' — {cidade}' if cidade else ''}; "
        f"acumulado: **{ocorr}** ocorrência(s) em **{cli_cnt}** cliente(s)."
    )

    msg_fmt = _format_multiline_message(event.get("message") or incident.get("message") or "(sem mensagem)")
    msg_heading = "### Relato do usuário" if ev_type == "user_report" else "### Mensagem reportada"

    lines = [
        f"<!-- melinux-fingerprint: {incident['fingerprint']} -->",
        f"> {resumo}",
        "",
        msg_heading,
        "```text",
        _fence_safe(msg_fmt),
        "```",
        "",
        "### Contexto técnico",
        "",
        "| Campo | Valor |",
        "| :--- | :--- |",
        f"| **Localização** | {loc} |",
        f"| **Módulo / Tipo** | `{incident['module']}` / `{incident['severity']}` (`{ev_type}`) |",
        f"| **Cliente** | {empresa} (`{cnpj}`){f' — {cidade}' if cidade else ''} |",
        f"| **Filial / Usuário** | `{event.get('filial') or '-'}` / `{event.get('usuario') or '-'}` |",
        f"| **Versão / Build** | `v{ver}` / `{build}` |",
        f"| **Ambiente / Host** | {amb} / `{event.get('hostname') or '-'}` |",
        f"| **Alias ativo** | `{event.get('alias_ativo') or '-'}` |",
        f"| **Subsistema / Código** | `{event.get('subsystem') or '-'} / {event.get('subcode') or 0}` |",
        f"| **Fingerprint** | `{incident['fingerprint']}` |",
    ]

    screen = sanitize_text(event.get("screen") or "")
    screen_token = str(incident.get("screen_token") or "").strip()
    has_rle = bool(incident.get("last_screen_rle") or event.get("screen_rle"))
    if has_rle and screen_token and settings.is_https:
        img_url = f"{settings.PUBLIC_URL}/api/v1/telemetry/screenshots/{screen_token}.png"
        lines.extend(["", "### Tela no momento do incidente (PuTTY 80×25)", f"![Tela PuTTY 80×25]({img_url})"])
        if screen.strip():
            lines.extend([
                "",
                "<details><summary>Texto 80×25 (pesquisável/copiável)</summary>",
                "",
                "```text",
                _fence_safe(screen),
                "```",
                "</details>",
            ])
    elif screen.strip():
        lines.extend(["", "### Tela no momento do incidente (80×25)", "```text", _fence_safe(screen), "```"])

    breadcrumbs = event.get("breadcrumbs") or []
    if breadcrumbs:
        lines.extend(["", "### Trilha de navegação (últimas telas)"])
        for i, b in enumerate(breadcrumbs[-20:], 1):
            if isinstance(b, dict):
                ts = b.get("ts", "")
                tp = b.get("tipo", "tela")
                tx = sanitize_text(b.get("texto", ""))
                og = sanitize_text(b.get("origem", ""))
                lines.append(f"{i}. `{ts}` **[{tp}]** {tx} {f'(`{og}`)' if og else ''}".rstrip())
            else:
                lines.append(f"{i}. {sanitize_text(str(b))}")

    stack = event.get("stack") or []
    if stack:
        lines.extend([
            "",
            "<details><summary>Call Stack (pilha de execução)</summary>",
            "",
            "```text",
            _fence_safe("\n".join(sanitize_text(s) for s in stack[:30])),
            "```",
            "</details>",
        ])

    return "\n".join(lines) + "\n"


def format_comment_body(
    incident: dict[str, Any],
    event: dict[str, Any],
    client: dict[str, Any],
    reopened: bool = False,
) -> str:
    cnpj = client.get("cnpj", "")
    empresa = client.get("razao_social") or client.get("nome_fantasia") or cnpj
    ver = event.get("melinux_version") or "-"
    prefix = "### Regressão detectada em nova versão — Issue reaberta" if reopened else "### Nova ocorrência registrada"
    lines = [
        prefix,
        "",
        f"- **Cliente:** {empresa} (`{cnpj}`)",
        f"- **Versão:** `v{ver}` (Build: `{event.get('melinux_build') or '-'}`)",
        f"- **Filial / Usuário:** `{event.get('filial') or '-'}` / `{event.get('usuario') or '-'}`",
        f"- **Total acumulado:** `{incident.get('occurrences', 1)}` ocorrências em `{incident.get('clients_count', 1)}` cliente(s)",
        "",
        "```text",
        sanitize_text(event.get("message") or ""),
        "```",
    ]
    return "\n".join(lines) + "\n"


def _build_labels(incident: dict[str, Any], version: str) -> list[str]:
    ev_type = incident.get("event_type") or "error"
    mod = incident.get("module")
    if ev_type == "user_report":
        labels = ["user-report"]
        if mod == "sugestao":
            labels.append("enhancement")
        elif mod == "tui":
            labels.append("ui/tui")
        else:
            labels.append("bug")
    else:
        labels = ["auto-report"]
        if incident.get("severity") == "crash":
            labels.append("crash")
        else:
            labels.append("bug")
    if mod:
        labels.append(f"mod:{mod}")
    if version and re.match(r"^\d+\.\d+(\.\d+)?$", version.strip()):
        labels.append(f"v{version.strip()}")
    return labels


async def _github_create_issue(title: str, body: str, labels: list[str]) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{settings.GITHUB_ISSUES_REPO}/issues"
    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.post(url, headers=_issues_headers(), json={"title": title, "body": body, "labels": labels})
        resp.raise_for_status()
        return resp.json()


async def _github_get_issue(issue_number: int) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{settings.GITHUB_ISSUES_REPO}/issues/{issue_number}"
    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.get(url, headers=_issues_headers())
        resp.raise_for_status()
        return resp.json()


async def _github_comment_issue(issue_number: int, body: str) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{settings.GITHUB_ISSUES_REPO}/issues/{issue_number}/comments"
    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.post(url, headers=_issues_headers(), json={"body": body})
        resp.raise_for_status()
        return resp.json()


async def _github_reopen_issue(issue_number: int, current_labels: list[str]) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{settings.GITHUB_ISSUES_REPO}/issues/{issue_number}"
    labels = list(dict.fromkeys([*current_labels, "regression"]))
    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.patch(url, headers=_issues_headers(), json={"state": "open", "labels": labels})
        resp.raise_for_status()
        return resp.json()


async def _process_github_sync(
    incident: dict[str, Any],
    event: dict[str, Any],
    client: dict[str, Any],
    is_new_client: bool,
    force_create: bool = False,
    prev_last_version: str = "",
) -> tuple[str, int | None, str | None]:
    if not settings.github_issues_token:
        return "stored_only", incident.get("github_issue_number"), incident.get("github_issue_url")

    issue_num = incident.get("github_issue_number")
    issue_url = incident.get("github_issue_url") or ""
    ver = str(event.get("melinux_version") or "").strip()

    try:
        # 1. Ainda nao tem Issue no GitHub -> cria nova
        if not issue_num:
            if not force_create and not settings.TELEMETRY_AUTO_ISSUE:
                return "stored_only", None, None
            title = format_issue_title(
                incident["event_type"],
                incident.get("proc_name", ""),
                int(incident.get("proc_line") or 0),
                incident.get("message", ""),
                module=incident.get("module", "sistema"),
            )
            body = format_issue_body(incident, event, client)
            labels = _build_labels(incident, ver)
            created = await _github_create_issue(title, body, labels)
            issue_num = int(created["number"])
            issue_url = created.get("html_url", "")
            update_incident_github(
                incident["id"],
                issue_num,
                issue_url,
                github_state=created.get("state", "open"),
                commented_at=utcnow_iso(),
            )
            return "created", issue_num, issue_url

        # 2. Ja tem Issue no GitHub -> consulta estado remoto
        remote = await _github_get_issue(int(issue_num))
        remote_state = (remote.get("state") or "open").lower()
        remote_labels = [lbl.get("name", "") for lbl in remote.get("labels", []) if isinstance(lbl, dict) and lbl.get("name")]

        if remote_state == "closed":
            ref_ver = incident.get("fixed_in_version") or prev_last_version or incident.get("last_version") or ""
            if parse_semver(ref_ver) != (0, 0, 0) and compare_semver(ver, ref_ver) > 0:
                await _github_reopen_issue(int(issue_num), remote_labels)
                update_incident_github(
                    incident["id"],
                    int(issue_num),
                    issue_url or remote.get("html_url", ""),
                    github_state="open",
                    commented_at=utcnow_iso(),
                )
                update_incident_status(incident["id"], "open", clear_fixed=True)
                comment = format_comment_body(incident, event, client, reopened=True)
                await _github_comment_issue(int(issue_num), comment)
                return "reopened", int(issue_num), issue_url or remote.get("html_url", "")
            # Versao antiga ou igual -> sincroniza status fechado e nao reabre
            update_incident_github(
                incident["id"],
                int(issue_num),
                issue_url or remote.get("html_url", ""),
                github_state="closed",
            )
            if incident.get("status") == "open":
                update_incident_status(incident["id"], "closed")
            return "deduped", int(issue_num), issue_url or remote.get("html_url", "")

        # 3. Issue aberta -> comenta apenas se novo cliente ou apos cooldown
        age = _iso_age_seconds(incident.get("last_github_comment_at"))
        if is_new_client or age >= settings.TELEMETRY_COMMENT_COOLDOWN_SEC:
            comment = format_comment_body(incident, event, client, reopened=False)
            await _github_comment_issue(int(issue_num), comment)
            update_incident_github(
                incident["id"],
                int(issue_num),
                issue_url or remote.get("html_url", ""),
                github_state="open",
                commented_at=utcnow_iso(),
            )
            return "commented", int(issue_num), issue_url or remote.get("html_url", "")

        return "deduped", int(issue_num), issue_url
    except Exception as exc:
        logger.warning("Falha ao sincronizar incidente %s com GitHub: %s", incident.get("fingerprint"), exc)
        return "stored_only", issue_num, issue_url or None


async def ingest_telemetry_event(
    client: dict[str, Any],
    payload: dict[str, Any],
    ip: str = "",
) -> dict[str, Any]:
    event_type = str(payload.get("event_type") or "error").strip().lower()
    severity = str(payload.get("severity") or ("crash" if event_type == "crash" else "error")).strip().lower()
    proc_name = str(payload.get("proc_name") or "").strip()[:80]
    proc_line = int(payload.get("proc_line") or 0)
    proc_file = str(payload.get("proc_file") or "").strip()[:80]
    subsystem = str(payload.get("subsystem") or "").strip()[:40]
    subcode = int(payload.get("subcode") or 0)
    operation = sanitize_text(str(payload.get("operation") or ""))[:120]
    message = sanitize_text(str(payload.get("message") or ""))[:1000]
    version = str(payload.get("melinux_version") or "").strip()[:30]
    build = str(payload.get("melinux_build") or "").strip()[:40]
    filial = str(payload.get("filial") or "").strip()[:10]
    usuario = sanitize_text(str(payload.get("usuario") or ""))[:40]
    ambiente = str(payload.get("ambiente") or "").strip()[:15]
    hostname = str(payload.get("hostname") or "").strip()[:80]
    alias_ativo = str(payload.get("alias_ativo") or "").strip()[:20]
    screen = sanitize_text(str(payload.get("screen") or ""))[:4096]
    screen_rle = sanitize_screen_rle(payload.get("screen_rle"), sanitize_text)
    screen_token = secrets.token_urlsafe(24) if screen_rle else ""

    raw_crumbs = payload.get("breadcrumbs") or []
    breadcrumbs: list[dict[str, str]] = []
    for item in raw_crumbs[-25:]:
        if isinstance(item, dict):
            breadcrumbs.append(
                {
                    "ts": str(item.get("ts") or "")[:20],
                    "tipo": str(item.get("tipo") or "tela")[:20],
                    "texto": sanitize_text(str(item.get("texto") or ""))[:120],
                    "origem": sanitize_text(str(item.get("origem") or ""))[:60],
                }
            )
        elif isinstance(item, str):
            breadcrumbs.append({"ts": "", "tipo": "tela", "texto": sanitize_text(item)[:120], "origem": ""})

    raw_stack = payload.get("stack") or []
    stack = [sanitize_text(str(s))[:160] for s in raw_stack[:30]]

    fingerprint = compute_fingerprint(event_type, subsystem, proc_name, proc_line, message)
    if event_type == "user_report" and subsystem.lower() in ("tui", "sugestao", "erro"):
        module = "tui" if subsystem.lower() == "tui" else ("sugestao" if subsystem.lower() == "sugestao" else infer_module(proc_file, proc_name, message))
    else:
        module = infer_module(proc_file, proc_name, message)

    event_clean = {
        "melinux_version": version,
        "melinux_build": build,
        "filial": filial,
        "usuario": usuario,
        "ambiente": ambiente,
        "hostname": hostname,
        "alias_ativo": alias_ativo,
        "subsystem": subsystem,
        "subcode": subcode,
        "operation": operation,
        "message": message,
        "screen": screen,
        "screen_rle": screen_rle,
        "breadcrumbs": breadcrumbs,
        "stack": stack,
        "ip": ip,
    }

    async with _fp_lock(fingerprint):
        existing = get_incident_by_fingerprint(fingerprint)
        cnpj = client["cnpj"]
        prev_last_version = ""
        if existing is None:
            incident = create_incident(
                fingerprint=fingerprint,
                event_type=event_type,
                severity=severity,
                module=module,
                proc_name=proc_name,
                proc_line=proc_line,
                proc_file=proc_file,
                subsystem=subsystem,
                subcode=subcode,
                title=format_issue_title(event_type, proc_name, proc_line, message, module=module),
                message=message,
                version=version,
                cnpj=cnpj,
                screen=screen,
                screen_rle=screen_rle,
                screen_token=screen_token,
                breadcrumbs=breadcrumbs,
                stack=stack,
            )
            is_new_client = True
        else:
            prev_last_version = existing.get("last_version") or ""
            is_new_client = not has_client_in_incident(existing["id"], cnpj)
            # Nao deixa cliente desatualizado regredir last_version
            next_version = version if (not prev_last_version or compare_semver(version, prev_last_version) >= 0) else prev_last_version
            incident = update_incident_occurrence(
                incident_id=existing["id"],
                version=next_version,
                message=message,
                screen=screen,
                screen_rle=screen_rle,
                screen_token=screen_token,
                breadcrumbs=breadcrumbs,
                stack=stack,
                is_new_client=is_new_client,
                cnpj=cnpj,
            )

        record_incident_event(incident["id"], cnpj, event_clean)

        if incident.get("status") == "ignored":
            return {
                "ok": True,
                "action": "ignored",
                "fingerprint": fingerprint,
                "incident_id": incident["id"],
                "github_issue_number": incident.get("github_issue_number"),
                "github_issue_url": incident.get("github_issue_url"),
            }

        action = "stored_only"
        issue_num = incident.get("github_issue_number")
        issue_url = incident.get("github_issue_url")
        if severity in ("crash", "error") or event_type == "user_report":
            action, issue_num, issue_url = await _process_github_sync(
                incident,
                event_clean,
                client,
                is_new_client,
                prev_last_version=prev_last_version,
            )

        return {
            "ok": True,
            "action": action,
            "fingerprint": fingerprint,
            "incident_id": incident["id"],
            "github_issue_number": issue_num,
            "github_issue_url": issue_url,
        }


async def sync_incident_to_github(incident_id: int) -> dict[str, Any]:
    incident = get_incident_by_id(incident_id)
    if not incident:
        raise ValueError("Incidente nao encontrado.")
    if not settings.github_issues_token:
        raise RuntimeError("GITHUB_ISSUES_TOKEN/GITHUB_TOKEN nao configurado no servidor.")

    events = list_incident_events(incident_id, limit=1)
    ev = events[0] if events else {}
    client = {
        "cnpj": ev.get("cnpj") or incident.get("last_cnpj", ""),
        "razao_social": ev.get("razao_social", ""),
        "nome_fantasia": ev.get("nome_fantasia", ""),
        "municipio": ev.get("municipio", ""),
        "uf": ev.get("uf", ""),
    }
    async with _fp_lock(incident["fingerprint"]):
        incident = get_incident_by_id(incident_id) or incident
        action, issue_num, issue_url = await _process_github_sync(
            incident,
            {
                "melinux_version": ev.get("melinux_version") or incident.get("last_version", ""),
                "melinux_build": ev.get("melinux_build", ""),
                "filial": ev.get("filial", ""),
                "usuario": ev.get("usuario", ""),
                "ambiente": ev.get("ambiente", ""),
                "hostname": ev.get("hostname", ""),
                "alias_ativo": ev.get("alias_ativo", ""),
                "subsystem": incident.get("subsystem", ""),
                "subcode": incident.get("subcode", 0),
                "message": ev.get("message") or incident.get("message", ""),
                "screen": ev.get("screen") or incident.get("last_screen", ""),
                "breadcrumbs": ev.get("breadcrumbs") or incident.get("last_breadcrumbs", []),
                "stack": ev.get("stack") or incident.get("last_stack", []),
            },
            client,
            is_new_client=False,
            force_create=True,
        )
    return {"ok": True, "action": action, "github_issue_number": issue_num, "github_issue_url": issue_url}
