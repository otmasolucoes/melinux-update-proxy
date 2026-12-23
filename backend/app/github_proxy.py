import asyncio
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException

from .config import settings


class ReleaseCacheEntry:
    def __init__(self, data: dict[str, Any], expires_at: float):
        self.data = data
        self.expires_at = expires_at


_release_cache: dict[str, ReleaseCacheEntry] = {}
_asset_locks: dict[tuple[str, int], asyncio.Lock] = {}


def clear_release_cache() -> None:
    _release_cache.clear()


def _get_asset_lock(repo: str, asset_id: int) -> asyncio.Lock:
    key = (repo, asset_id)
    lock = _asset_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _asset_locks[key] = lock
    return lock


def _github_headers(accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "Accept": accept,
        "User-Agent": "melinux-update-proxy/1.0",
    }
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
    return headers


def validate_repo(repo: str) -> str:
    r = (repo or "").strip().lower()
    if r not in settings.ALLOWED_REPOS:
        raise HTTPException(status_code=404, detail=f"Repositorio '{repo}' nao permitido neste proxy.")
    return r


def rewrite_release_urls(raw_release: dict[str, Any], repo: str, public_url: str) -> dict[str, Any]:
    """Devolve o mesmo formato JSON da GitHub Releases API apontando os downloads para a VPS."""
    base = public_url.rstrip("/")
    assets_out = []
    for a in raw_release.get("assets", []):
        asset_id = a.get("id")
        proxied_url = f"{base}/api/v1/repos/{repo}/assets/{asset_id}"
        assets_out.append(
            {
                "id": asset_id,
                "name": a.get("name", ""),
                "size": a.get("size", 0),
                "content_type": a.get("content_type", "application/octet-stream"),
                "url": proxied_url,
                "browser_download_url": proxied_url,
                "updated_at": a.get("updated_at", ""),
            }
        )
    return {
        "tag_name": raw_release.get("tag_name", ""),
        "name": raw_release.get("name", ""),
        "body": raw_release.get("body", ""),
        "published_at": raw_release.get("published_at", ""),
        "repo": f"{settings.GITHUB_ORG}/{repo}",
        "assets": assets_out,
    }


async def fetch_latest_release(repo: str, public_url: str | None = None, force: bool = False) -> dict[str, Any]:
    repo_clean = validate_repo(repo)
    now = time.time()
    cached = _release_cache.get(repo_clean)
    if not force and cached and cached.expires_at > now:
        return rewrite_release_urls(cached.data, repo_clean, public_url or settings.PUBLIC_URL)

    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{repo_clean}/releases/latest"
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url, headers=_github_headers())
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Nenhuma release encontrada em {settings.GITHUB_ORG}/{repo_clean}")
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"GitHub retornou HTTP {resp.status_code} ao consultar {settings.GITHUB_ORG}/{repo_clean}",
            )
        data = resp.json()

    _release_cache[repo_clean] = ReleaseCacheEntry(data=data, expires_at=now + settings.RELEASE_CACHE_TTL)
    return rewrite_release_urls(data, repo_clean, public_url or settings.PUBLIC_URL)


def prune_asset_cache(max_per_repo: int | None = None) -> int:
    """Remove diretorios de assets mais antigos mantendo apenas os N mais recentes por repo."""
    limit = settings.MAX_CACHED_ASSETS_PER_REPO if max_per_repo is None else max_per_repo
    if limit < 0 or not settings.cache_dir.exists():
        return 0

    removed = 0
    for repo_dir in settings.cache_dir.iterdir():
        if not repo_dir.is_dir():
            continue
        entries: list[tuple[float, Path]] = []
        for asset_dir in repo_dir.iterdir():
            if not asset_dir.is_dir():
                continue
            bin_file = asset_dir / "asset.bin"
            mtime = bin_file.stat().st_mtime if bin_file.exists() else asset_dir.stat().st_mtime
            entries.append((mtime, asset_dir))
        entries.sort(key=lambda item: item[0], reverse=True)
        for _, stale_dir in entries[limit:]:
            shutil.rmtree(stale_dir, ignore_errors=True)
            removed += 1
    return removed


async def ensure_asset_cached(repo: str, asset_id: int) -> tuple[Path, str]:
    """Baixa o asset privado do GitHub usando o token da VPS e armazena em cache local."""
    repo_clean = validate_repo(repo)
    meta_url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{repo_clean}/releases/assets/{asset_id}"

    cache_dir = settings.cache_dir / repo_clean / str(asset_id)
    name_file = cache_dir / ".filename"
    bin_file = cache_dir / "asset.bin"

    if bin_file.exists() and name_file.exists() and bin_file.stat().st_size > 0:
        return bin_file, name_file.read_text(encoding="utf-8").strip()

    lock = _get_asset_lock(repo_clean, asset_id)
    async with lock:
        if bin_file.exists() and name_file.exists() and bin_file.stat().st_size > 0:
            return bin_file, name_file.read_text(encoding="utf-8").strip()

        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_file = cache_dir / f"asset.{uuid.uuid4().hex}.tmp"
        try:
            async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
                meta_resp = await client.get(meta_url, headers=_github_headers())
                if meta_resp.status_code != 200:
                    raise HTTPException(status_code=meta_resp.status_code, detail="Asset nao encontrado no GitHub")
                meta = meta_resp.json()
                filename = Path(meta.get("name") or f"asset_{asset_id}.bin").name

                async with client.stream("GET", meta_url, headers=_github_headers("application/octet-stream")) as dl:
                    if dl.status_code != 200:
                        raise HTTPException(status_code=502, detail=f"Erro baixando asset do GitHub (HTTP {dl.status_code})")
                    with tmp_file.open("wb") as f:
                        async for chunk in dl.aiter_bytes(chunk_size=65536):
                            f.write(chunk)
                tmp_file.replace(bin_file)
                name_file.write_text(filename, encoding="utf-8")
        except Exception:
            if tmp_file.exists():
                tmp_file.unlink(missing_ok=True)
            raise

    prune_asset_cache()
    return bin_file, filename


async def fetch_repo_content(repo: str, file_path: str) -> tuple[bytes, str]:
    """Espelho de GET /repos/{org}/{repo}/contents/{path} (raw) para manifest.json e tabelas .tar.gz."""
    repo_clean = validate_repo(repo)
    clean_path = (file_path or "").lstrip("/")
    if not clean_path or ".." in clean_path.split("/"):
        raise HTTPException(status_code=400, detail="Caminho de arquivo invalido.")

    url = f"https://api.github.com/repos/{settings.GITHUB_ORG}/{repo_clean}/contents/{clean_path}"
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        resp = await client.get(url, headers=_github_headers("application/vnd.github.raw+json"))
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail=f"Arquivo '{clean_path}' nao encontrado em {repo_clean}")
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"GitHub retornou HTTP {resp.status_code} para {clean_path}")
        ctype = resp.headers.get("content-type", "application/octet-stream")
        return resp.content, ctype
