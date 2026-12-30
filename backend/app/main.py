from contextlib import asynccontextmanager
import hmac
import logging
from pathlib import Path
import re
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal

from .auth import (
    COOKIE_NAME,
    check_rate_limit,
    create_session_token,
    extract_bearer_or_key,
    require_active_client,
    require_admin,
)
from .config import settings
from .db import (
    clean_cnpj,
    delete_client,
    get_client_by_cnpj,
    get_incident_by_id,
    get_incident_by_screen_token,
    get_incident_stats,
    init_db,
    is_valid_cnpj,
    list_clients,
    list_incident_events,
    list_incidents,
    list_logs,
    record_access,
    rotate_client_key,
    set_client_status,
    update_incident_status,
    upsert_client,
)
from .github_proxy import clear_release_cache, ensure_asset_cached, fetch_latest_release, fetch_repo_content, prune_asset_cache
from .receita import lookup_cnpj_receita
from .screen_render import render_putty_png
from .telemetry import ingest_telemetry_event, sync_incident_to_github

logger = logging.getLogger("melinux_update_proxy")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    if settings.ADMIN_PASSWORD in ("admin123", "troque-esta-senha-forte", ""):
        logger.warning("SECURITY WARNING: ADMIN_PASSWORD esta usando um valor padrao/fraco. Altere no .env!")
    if settings.SESSION_SECRET in ("dev-secret-change-in-production", "troque-por-uma-chave-aleatoria-longa-64-chars", ""):
        logger.warning("SECURITY WARNING: SESSION_SECRET esta usando um valor padrao. Altere no .env!")
    yield


app = FastAPI(title="Melinux Update Proxy", version="1.2.0", lifespan=lifespan)


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


def _public_base_url(request: Request) -> str:
    if settings.PUBLIC_URL and not settings.PUBLIC_URL.startswith("http://localhost"):
        return settings.PUBLIC_URL
    return str(request.base_url).rstrip("/")


def resolve_spa_file(static_dir: Path, full_path: str) -> Path:
    """Resolve arquivo estatico da SPA protegendo contra Path Traversal."""
    static_root = static_dir.resolve()
    index_file = static_root / "index.html"
    if not full_path:
        return index_file
    candidate = (static_root / full_path).resolve()
    if not candidate.is_relative_to(static_root):
        raise HTTPException(status_code=404, detail="Not found")
    if candidate.is_file():
        return candidate
    return index_file


# ── Models ───────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str


class BootstrapRequest(BaseModel):
    cnpj: str
    include_print: bool = True


class CreateClientRequest(BaseModel):
    cnpj: str
    razao_social: str = ""
    nome_fantasia: str = ""
    municipio: str = ""
    uf: str = ""
    situacao_receita: str = ""
    ativo: bool = True
    notes: str = ""
    consultar_receita: bool = True


class ToggleStatusRequest(BaseModel):
    ativo: bool


class TelemetryEventRequest(BaseModel):
    event_type: Literal["crash", "error", "repeated_error", "user_report", "warning", "info"] = "error"
    severity: Literal["crash", "error", "warning", "info"] = "error"
    proc_name: str = Field(default="", max_length=100)
    proc_line: int = Field(default=0, ge=0, le=999999)
    proc_file: str = Field(default="", max_length=120)
    subsystem: str = Field(default="", max_length=60)
    subcode: int = Field(default=0, ge=-999999, le=999999)
    operation: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=2000)
    melinux_version: str = Field(default="", max_length=40)
    melinux_build: str = Field(default="", max_length=60)
    filial: str = Field(default="", max_length=20)
    usuario: str = Field(default="", max_length=60)
    ambiente: str = Field(default="", max_length=20)
    hostname: str = Field(default="", max_length=120)
    alias_ativo: str = Field(default="", max_length=40)
    screen: str = Field(default="", max_length=8192)
    screen_rle: dict[str, Any] | None = None
    breadcrumbs: list[Any] = Field(default_factory=list, max_length=30)
    stack: list[str] = Field(default_factory=list, max_length=40)


class UpdateIncidentRequest(BaseModel):
    status: str
    fixed_in_version: str = ""


# ── Health & Bootstrap 1-Comando ─────────────────────────────────────────────

@app.get("/health")
def health():
    return {
        "ok": True,
        "version": app.version,
        "github_configured": bool(settings.GITHUB_TOKEN),
        "github_issues_configured": bool(settings.github_issues_token),
        "telemetry_enabled": settings.TELEMETRY_ENABLED,
        "allowed_repos": sorted(settings.ALLOWED_REPOS),
    }


@app.get("/install.sh", response_class=PlainTextResponse)
def install_script(request: Request):
    base = _public_base_url(request)
    script = f"""#!/usr/bin/env bash
set -euo pipefail

PROXY_URL="{base}"
echo "=============================================="
echo "  Instalador Melinux ERP + Melinux Print"
echo "  Servidor Proxy: $PROXY_URL"
echo "=============================================="

# Carrega credenciais existentes em reinstalacoes no mesmo servidor
if [ -f "/home/util/melinux/otma.env" ]; then
  # shellcheck disable=SC1091
  source "/home/util/melinux/otma.env" || true
fi

CNPJ="${{MELINUX_CNPJ:-}}"
if [ -z "$CNPJ" ]; then
  read -rp "Informe o CNPJ da empresa (apenas numeros): " CNPJ </dev/tty
fi
CNPJ="$(echo "$CNPJ" | tr -cd '0-9')"
if [ "${{#CNPJ}}" -ne 14 ]; then
  echo "ERRO: CNPJ invalido (esperado 14 digitos)."
  exit 1
fi

AUTH_ARGS=()
if [ -n "${{MELINUX_OTMA_KEY:-}}" ]; then
  AUTH_ARGS=(-H "X-Otma-Key: $MELINUX_OTMA_KEY")
fi

echo "Validando CNPJ e consultando ultima versao na VPS da Otma..."
RESP="$(curl -fsSL -X POST "$PROXY_URL/api/v1/bootstrap" \\
  -H "Content-Type: application/json" \\
  "${{AUTH_ARGS[@]}}" \\
  -d "{{\\"cnpj\\": \\"$CNPJ\\", \\"include_print\\": true}}")"

python3 - "$RESP" "$PROXY_URL" <<'PY'
import hashlib, json, os, shutil, sys, urllib.request

data = json.loads(sys.argv[1])
proxy_url = sys.argv[2]
client = data["client"]
api_key = client["api_key"]
cnpj = client["cnpj"]
print(f"Empresa: {{client.get('razao_social') or cnpj}} ({{client.get('municipio', '')}}/{{client.get('uf', '')}})")

# Salva credenciais do cliente (ZERO token do GitHub!)
os.makedirs("/home/util/melinux", exist_ok=True)
env_path = "/home/util/melinux/otma.env"
with open(env_path, "w", encoding="utf-8") as f:
    f.write(f"MELINUX_UPDATE_URL={{proxy_url}}\\n")
    f.write(f"MELINUX_CNPJ={{cnpj}}\\n")
    f.write(f"MELINUX_OTMA_KEY={{api_key}}\\n")
os.chmod(env_path, 0o600)

# Tambem grava a chave individual no caminho lido pelo Melinux para updates via proxy
tok_path = "/home/util/melinux/github.token"
with open(tok_path, "w", encoding="utf-8") as f:
    f.write(api_key + "\\n")
os.chmod(tok_path, 0o600)

headers = {{"Authorization": f"Bearer {{api_key}}", "X-Otma-Cnpj": cnpj, "User-Agent": "melinux-installer/1.1"}}


def download_stream(url: str, dest: str) -> None:
    req = urllib.request.Request(url, headers=headers)
    tmp_dest = dest + ".part"
    with urllib.request.urlopen(req, timeout=180) as r, open(tmp_dest, "wb") as out:
        shutil.copyfileobj(r, out, length=65536)
    os.replace(tmp_dest, dest)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


melinux_rel = data.get("melinux")
if melinux_rel:
    tag = melinux_rel.get("tag_name", "")
    assets = {{a["name"]: a["browser_download_url"] for a in melinux_rel.get("assets", [])}}
    tar_url = assets.get("melinux-ubuntu18.tar.gz")
    sha_url = assets.get("melinux-ubuntu18.sha256")
    if tar_url:
        dest_dir = os.environ.get("MELINUX_DEST_DIR", "/home/util/melinux")
        os.makedirs(dest_dir, exist_ok=True)
        tar_path = os.path.join(dest_dir, f"melinux-{{tag}}.tar.gz")
        print(f"Baixando Melinux {{tag}} -> {{tar_path}} ...")
        download_stream(tar_url, tar_path)

        if sha_url:
            sha_path = tar_path + ".sha256"
            download_stream(sha_url, sha_path)
            expected = open(sha_path, "r", encoding="utf-8").read().strip().split()[0].lower()
            actual = sha256_file(tar_path).lower()
            if expected != actual:
                os.remove(tar_path)
                print(f"ERRO: Falha na verificacao SHA-256! Esperado={{expected}} Obtido={{actual}}", file=sys.stderr)
                sys.exit(1)
            print(f"OK: SHA-256 verificado ({{actual[:12]}}...)")

        print(f"OK: Melinux {{tag}} baixado em {{tar_path}}")

print_rel = data.get("melinux_print")
if print_rel:
    tag = print_rel.get("tag_name", "")
    assets = {{a["name"]: a["browser_download_url"] for a in print_rel.get("assets", [])}}
    bin_url = assets.get("melinux-printd-linux-amd64")
    if bin_url:
        tmp_bin = "/usr/local/bin/melinux-printd.new"
        print(f"Baixando melinux-printd {{tag}} -> /usr/local/bin/melinux-printd ...")
        download_stream(bin_url, tmp_bin)
        os.chmod(tmp_bin, 0o755)
        os.replace(tmp_bin, "/usr/local/bin/melinux-printd")
        print("OK: melinux-printd instalado em /usr/local/bin/melinux-printd")

print("Instalacao concluida com sucesso!")
PY
"""
    return PlainTextResponse(script, media_type="text/x-shellscript")


@app.post("/api/v1/bootstrap")
async def bootstrap_client(
    body: BootstrapRequest,
    request: Request,
    authorization: str | None = Header(default=None),
    x_otma_key: str | None = Header(default=None),
):
    ip = _client_ip(request)
    check_rate_limit(
        "bootstrap",
        ip,
        settings.BOOTSTRAP_RATE_LIMIT_MAX,
        settings.BOOTSTRAP_RATE_LIMIT_WINDOW_SEC,
    )

    cnpj = clean_cnpj(body.cnpj)
    if not is_valid_cnpj(cnpj):
        raise HTTPException(status_code=400, detail="CNPJ invalido. Informe os 14 digitos validos.")

    client = get_client_by_cnpj(cnpj)
    is_new = client is None
    if is_new:
        receita = await lookup_cnpj_receita(cnpj)
        client = upsert_client(
            cnpj=cnpj,
            razao_social=receita.get("razao_social", ""),
            nome_fantasia=receita.get("nome_fantasia", ""),
            municipio=receita.get("municipio", ""),
            uf=receita.get("uf", ""),
            situacao_receita=receita.get("situacao_receita", ""),
            ativo=settings.AUTO_APPROVE_NEW_CLIENTS,
        )
    else:
        if not client["ativo"]:
            raise HTTPException(
                status_code=403,
                detail="Empresa cadastrada mas pendente de liberacao ou bloqueada no painel da Otma.",
            )
        # Permite entrega automatica 1x quando o admin acabou de liberar (ou pre-cadastrou) e o cliente nunca acessou.
        # Apos o primeiro bootstrap concluido (last_seen_at preenchido), exige X-Otma-Key para evitar vazamento da chave.
        supplied_key = extract_bearer_or_key(authorization, x_otma_key)
        key_matches = bool(supplied_key) and hmac.compare_digest(supplied_key, client["api_key"])
        first_claim_allowed = not (client.get("last_seen_at") or "").strip()
        if not key_matches and not settings.ALLOW_BOOTSTRAP_REISSUE and not first_claim_allowed:
            raise HTTPException(
                status_code=409,
                detail=(
                    "CNPJ ja cadastrado. Para reinstalar, informe MELINUX_OTMA_KEY "
                    "(ou X-Otma-Key) com a chave do painel da Otma."
                ),
            )

    assert client is not None
    if not client["ativo"]:
        raise HTTPException(
            status_code=403,
            detail="Empresa cadastrada mas pendente de liberacao ou bloqueada no painel da Otma.",
        )

    base = _public_base_url(request)
    melinux_rel = None
    print_rel = None

    if settings.GITHUB_TOKEN:
        melinux_rel = await fetch_latest_release("melinux", public_url=base)
        record_access(cnpj, "melinux", "bootstrap", tag=melinux_rel.get("tag_name", ""), ip=ip)
        if body.include_print and "melinux-print" in settings.ALLOWED_REPOS:
            try:
                print_rel = await fetch_latest_release("melinux-print", public_url=base)
                record_access(cnpj, "melinux-print", "bootstrap", tag=print_rel.get("tag_name", ""), ip=ip)
            except HTTPException:
                print_rel = None
    else:
        record_access(cnpj, "melinux", "bootstrap", ip=ip)

    return {
        "ok": True,
        "created": is_new,
        "client": {
            "cnpj": client["cnpj"],
            "api_key": client["api_key"],
            "razao_social": client["razao_social"],
            "nome_fantasia": client["nome_fantasia"],
            "municipio": client["municipio"],
            "uf": client["uf"],
            "situacao_receita": client["situacao_receita"],
        },
        "melinux": melinux_rel,
        "melinux_print": print_rel,
    }


# ── Espelho Proxy Compativel com a GitHub Releases API ───────────────────────

@app.get("/api/v1/repos/{repo}/releases/latest")
async def proxy_latest_release(
    repo: str,
    request: Request,
    client: dict[str, Any] = Depends(require_active_client),
):
    base = _public_base_url(request)
    rel = await fetch_latest_release(repo, public_url=base)
    record_access(client["cnpj"], repo, "check_latest", tag=rel.get("tag_name", ""), ip=_client_ip(request))
    return rel


@app.get("/api/v1/repos/{repo}/assets/{asset_id}")
async def proxy_download_asset(
    repo: str,
    asset_id: int,
    request: Request,
    client: dict[str, Any] = Depends(require_active_client),
):
    bin_path, filename = await ensure_asset_cached(repo, asset_id)
    record_access(client["cnpj"], repo, "download_asset", asset=filename, ip=_client_ip(request))
    return FileResponse(path=bin_path, filename=filename, media_type="application/octet-stream")


@app.get("/api/v1/repos/{repo}/contents/{file_path:path}")
async def proxy_repo_contents(
    repo: str,
    file_path: str,
    request: Request,
    client: dict[str, Any] = Depends(require_active_client),
):
    content, ctype = await fetch_repo_content(repo, file_path)
    record_access(client["cnpj"], repo, "download_content", asset=file_path, ip=_client_ip(request))
    return Response(content=content, media_type=ctype)


# ── Provisionamento Seguro de Credenciais FTP (Clientes Ativos) ─────────────

@app.get("/api/v1/credentials/ftp")
async def get_ftp_credentials(
    request: Request,
    client: dict[str, Any] = Depends(require_active_client),
):
    if not settings.MELINUX_FTP_USER or not settings.MELINUX_FTP_PASS:
        raise HTTPException(
            status_code=503,
            detail="Credenciais FTP nao configuradas no servidor Proxy Otma.",
        )
    record_access(client["cnpj"], "melinux", "credentials_ftp", ip=_client_ip(request))
    return {
        "ok": True,
        "ftp_user": settings.MELINUX_FTP_USER,
        "ftp_pass": settings.MELINUX_FTP_PASS,
    }


# ── Telemetria Proativa & GitHub Issues ──────────────────────────────────────

@app.post("/api/v1/telemetry/events")
async def receive_telemetry_event(
    body: TelemetryEventRequest,
    request: Request,
    client: dict[str, Any] = Depends(require_active_client),
):
    if not settings.TELEMETRY_ENABLED:
        return {"ok": True, "action": "disabled"}
    check_rate_limit(
        "telemetry",
        client["cnpj"],
        settings.TELEMETRY_RATE_LIMIT_MAX,
        settings.TELEMETRY_RATE_LIMIT_WINDOW_SEC,
    )
    return await ingest_telemetry_event(client, body.model_dump(), ip=_client_ip(request))


@app.get("/api/v1/telemetry/screenshots/{screen_token}.png")
def get_public_screenshot_png(screen_token: str, request: Request):
    """Serve PNG colorido da tela PuTTY por token opaco de 192 bits (usado pelo proxy camo do GitHub)."""
    check_rate_limit("screenshot_public", _client_ip(request), 60, 60)
    if not re.fullmatch(r"[A-Za-z0-9_\-]{16,64}", screen_token):
        raise HTTPException(status_code=404, detail="Not found")
    inc = get_incident_by_screen_token(screen_token)
    if (
        not inc
        or inc.get("status") == "ignored"
        or inc.get("last_screen") == "[tela sensivel omitida]"
        or not inc.get("last_screen_rle")
    ):
        raise HTTPException(status_code=404, detail="Not found")
    title = f"MeLinux - {inc.get('proc_name') or 'Terminal'} ({inc.get('module') or 'core'})"
    png_bytes = render_putty_png(inc["last_screen_rle"], title=title)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Content-Disposition": 'inline; filename="screenshot.png"',
        },
    )


# ── Painel Admin API ─────────────────────────────────────────────────────────

@app.post("/api/admin/login")
def admin_login(body: LoginRequest, request: Request, response: Response):
    check_rate_limit(
        "admin_login",
        _client_ip(request),
        settings.LOGIN_RATE_LIMIT_MAX,
        settings.LOGIN_RATE_LIMIT_WINDOW_SEC,
    )
    ok_user = hmac.compare_digest(body.username.strip(), settings.ADMIN_USER)
    ok_pass = hmac.compare_digest(body.password, settings.ADMIN_PASSWORD)
    if not (ok_user and ok_pass):
        raise HTTPException(status_code=401, detail="Usuario ou senha invalidos.")
    token = create_session_token(settings.ADMIN_USER)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.is_https,
        samesite="lax",
        max_age=12 * 3600,
    )
    return {"ok": True, "username": settings.ADMIN_USER}


@app.post("/api/admin/logout")
def admin_logout(response: Response):
    response.delete_cookie(COOKIE_NAME, secure=settings.is_https, samesite="lax")
    return {"ok": True}


@app.get("/api/admin/me")
def admin_me(user: str = Depends(require_admin)):
    return {
        "ok": True,
        "username": user,
        "github_configured": bool(settings.GITHUB_TOKEN),
        "github_issues_configured": bool(settings.github_issues_token),
        "telemetry_enabled": settings.TELEMETRY_ENABLED,
    }


@app.get("/api/admin/clients")
def admin_list_clients(_user: str = Depends(require_admin)):
    return {"ok": True, "clients": list_clients()}


@app.get("/api/admin/receita/{cnpj}")
async def admin_lookup_receita(cnpj: str, _user: str = Depends(require_admin)):
    c = clean_cnpj(cnpj)
    if not is_valid_cnpj(c):
        raise HTTPException(status_code=400, detail="CNPJ invalido.")
    data = await lookup_cnpj_receita(c)
    if not data:
        raise HTTPException(status_code=404, detail="Nao foi possivel consultar este CNPJ na Receita agora.")
    return {"ok": True, "cnpj": c, **data}


@app.post("/api/admin/clients")
async def admin_create_client(body: CreateClientRequest, _user: str = Depends(require_admin)):
    c = clean_cnpj(body.cnpj)
    if not is_valid_cnpj(c):
        raise HTTPException(status_code=400, detail="CNPJ invalido.")
    razao = body.razao_social
    fantasia = body.nome_fantasia
    municipio = body.municipio
    uf = body.uf
    situacao = body.situacao_receita
    if body.consultar_receita and not razao:
        rec = await lookup_cnpj_receita(c)
        razao = rec.get("razao_social", "")
        fantasia = fantasia or rec.get("nome_fantasia", "")
        municipio = municipio or rec.get("municipio", "")
        uf = uf or rec.get("uf", "")
        situacao = situacao or rec.get("situacao_receita", "")

    client = upsert_client(
        cnpj=c,
        razao_social=razao,
        nome_fantasia=fantasia,
        municipio=municipio,
        uf=uf,
        situacao_receita=situacao,
        ativo=body.ativo,
        notes=body.notes,
    )
    return {"ok": True, "client": client}


@app.patch("/api/admin/clients/{client_id}/status")
def admin_toggle_client(client_id: int, body: ToggleStatusRequest, _user: str = Depends(require_admin)):
    updated = set_client_status(client_id, body.ativo)
    if not updated:
        raise HTTPException(status_code=404, detail="Cliente nao encontrado.")
    return {"ok": True, "client": updated}


@app.post("/api/admin/clients/{client_id}/rotate-key")
def admin_rotate_key(client_id: int, _user: str = Depends(require_admin)):
    updated = rotate_client_key(client_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Cliente nao encontrado.")
    return {"ok": True, "client": updated}


@app.delete("/api/admin/clients/{client_id}")
def admin_delete_client(client_id: int, _user: str = Depends(require_admin)):
    if not delete_client(client_id):
        raise HTTPException(status_code=404, detail="Cliente nao encontrado.")
    return {"ok": True}


@app.get("/api/admin/logs")
def admin_logs(limit: int = 100, _user: str = Depends(require_admin)):
    return {"ok": True, "logs": list_logs(limit=limit)}


@app.get("/api/admin/releases")
async def admin_releases(request: Request, force: bool = False, _user: str = Depends(require_admin)):
    if force:
        clear_release_cache()
    base = _public_base_url(request)
    items = []
    for repo in sorted(settings.ALLOWED_REPOS):
        try:
            rel = await fetch_latest_release(repo, public_url=base, force=force)
            items.append({"repo": repo, "ok": True, "release": rel})
        except HTTPException as exc:
            items.append({"repo": repo, "ok": False, "error": exc.detail})
    return {"ok": True, "releases": items}


@app.post("/api/admin/cache/prune")
def admin_prune_cache(_user: str = Depends(require_admin)):
    removed = prune_asset_cache()
    return {"ok": True, "removed": removed}


@app.get("/api/admin/incidents")
def admin_list_incidents(
    status: str = "all",
    severity: str = "all",
    limit: int = 100,
    _user: str = Depends(require_admin),
):
    return {
        "ok": True,
        "incidents": list_incidents(status=status, severity=severity, limit=limit),
        "stats": get_incident_stats(),
    }


@app.get("/api/admin/incidents/{incident_id}")
def admin_get_incident(incident_id: int, _user: str = Depends(require_admin)):
    inc = get_incident_by_id(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="Incidente nao encontrado.")
    return {"ok": True, "incident": inc, "events": list_incident_events(incident_id, limit=25)}


@app.patch("/api/admin/incidents/{incident_id}")
def admin_update_incident(incident_id: int, body: UpdateIncidentRequest, _user: str = Depends(require_admin)):
    st = body.status.strip().lower()
    if st not in ("open", "closed", "ignored"):
        raise HTTPException(status_code=400, detail="Status invalido. Use open, closed ou ignored.")
    updated = update_incident_status(incident_id, st, fixed_in_version=body.fixed_in_version.strip())
    if not updated:
        raise HTTPException(status_code=404, detail="Incidente nao encontrado.")
    return {"ok": True, "incident": updated}


@app.post("/api/admin/incidents/{incident_id}/github-issue")
async def admin_sync_incident_issue(incident_id: int, _user: str = Depends(require_admin)):
    try:
        return await sync_incident_to_github(incident_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/admin/incidents/{incident_id}/screenshot.png")
def admin_incident_screenshot_png(incident_id: int, download: bool = False, _user: str = Depends(require_admin)):
    inc = get_incident_by_id(incident_id)
    if not inc or inc.get("last_screen") == "[tela sensivel omitida]" or not inc.get("last_screen_rle"):
        raise HTTPException(status_code=404, detail="Captura colorida nao disponivel para este incidente.")
    title = f"MeLinux - {inc.get('proc_name') or 'Terminal'} ({inc.get('module') or 'core'})"
    png_bytes = render_putty_png(inc["last_screen_rle"], title=title)
    disp = "attachment" if download else "inline"
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Content-Disposition": f'{disp}; filename="incidente_{incident_id}_putty.png"',
            "Cache-Control": "private, max-age=300",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


# ── Frontend SPA React (build estatico em /app/static) ───────────────────────

if settings.STATIC_DIR.exists() and (settings.STATIC_DIR / "index.html").exists():
    assets_dir = settings.STATIC_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(resolve_spa_file(settings.STATIC_DIR, full_path))
else:
    @app.get("/", response_class=HTMLResponse)
    def dev_landing():
        return "<h2>Melinux Update Proxy API</h2><p>Frontend React nao compilado em /app/static. Rode via Docker Compose.</p>"
