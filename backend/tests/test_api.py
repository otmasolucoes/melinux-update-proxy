import asyncio
import os
import time
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth, db, github_proxy, main, receita
from app.config import settings


def setup_test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "ADMIN_USER", "admin")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "senha-forte-teste")
    monkeypatch.setattr(settings, "SESSION_SECRET", "segredo-super-seguro-para-testes-123456")
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "ghp_fake_token")
    monkeypatch.setattr(settings, "PUBLIC_URL", "http://testserver")
    monkeypatch.setattr(settings, "AUTO_APPROVE_NEW_CLIENTS", True)
    monkeypatch.setattr(settings, "ALLOW_CNPJ_ONLY_AUTH", False)
    monkeypatch.setattr(settings, "ALLOW_BOOTSTRAP_REISSUE", False)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_MAX", 10)
    monkeypatch.setattr(settings, "BOOTSTRAP_RATE_LIMIT_MAX", 20)
    db.init_db()
    github_proxy.clear_release_cache()
    auth.clear_rate_limits()


def _fake_receita_factory():
    async def fake_receita(cnpj: str):
        return {
            "razao_social": "OTMA SOLUCOES LTDA",
            "nome_fantasia": "OTMA",
            "municipio": "CARIACICA",
            "uf": "ES",
            "situacao_receita": "ATIVA",
            "fonte": "BrasilAPI",
        }

    return fake_receita


def _fake_release_factory():
    async def fake_release(repo: str, public_url: str | None = None, force: bool = False):
        return github_proxy.rewrite_release_urls(
            {
                "tag_name": "v8.1.0",
                "name": "v8.1.0",
                "published_at": "2026-12-23T12:00:00Z",
                "assets": [
                    {"id": 9001, "name": "melinux-ubuntu18.tar.gz", "size": 12345},
                    {"id": 9002, "name": "melinux-ubuntu18.sha256", "size": 90},
                ],
            },
            repo,
            public_url or settings.PUBLIC_URL,
        )

    return fake_release


def test_cnpj_validation():
    assert db.is_valid_cnpj("11.222.333/0001-81") is True
    assert db.is_valid_cnpj("11222333000181") is True
    assert db.is_valid_cnpj("11111111111111") is False
    assert db.is_valid_cnpj("11.222.333/0001-82") is False
    assert db.is_valid_cnpj("123") is False


def test_health_and_install_script(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    client = TestClient(main.app)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True
    assert r_health.json()["github_configured"] is True

    r_script = client.get("/install.sh")
    assert r_script.status_code == 200
    assert "text/x-shellscript" in r_script.headers["content-type"]
    body = r_script.text
    assert "sha256_file" in body
    assert "shutil.copyfileobj" in body
    assert "X-Otma-Key" in body


def test_bootstrap_and_proxy_release_flow(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "lookup_cnpj_receita", _fake_receita_factory())
    monkeypatch.setattr(main, "fetch_latest_release", _fake_release_factory())

    client = TestClient(main.app)

    # 1. CNPJ invalido retorna 400
    assert client.post("/api/v1/bootstrap", json={"cnpj": "00000000000000"}).status_code == 400

    # 2. Bootstrap com CNPJ valido cadastra na base e devolve links proxied
    res = client.post("/api/v1/bootstrap", json={"cnpj": "11.222.333/0001-81"})
    assert res.status_code == 200
    body = res.json()
    assert body["created"] is True
    assert body["client"]["razao_social"] == "OTMA SOLUCOES LTDA"
    api_key = body["client"]["api_key"]
    assert body["melinux"]["tag_name"] == "v8.1.0"
    assert "/api/v1/repos/melinux/assets/9001" in body["melinux"]["assets"][0]["browser_download_url"]

    # 3. Novo bootstrap sem api_key para CNPJ ja cadastrado eh bloqueado (409)
    res_dup = client.post("/api/v1/bootstrap", json={"cnpj": "11.222.333/0001-81"})
    assert res_dup.status_code == 409

    # 4. Reinstalacao informando X-Otma-Key valida funciona
    res_reinstall = client.post(
        "/api/v1/bootstrap",
        json={"cnpj": "11.222.333/0001-81"},
        headers={"X-Otma-Key": api_key},
    )
    assert res_reinstall.status_code == 200
    assert res_reinstall.json()["created"] is False

    # 5. Cliente consulta release usando api_key (Bearer ou X-Otma-Key)
    r_rel = client.get("/api/v1/repos/melinux/releases/latest", headers={"Authorization": f"Bearer {api_key}"})
    assert r_rel.status_code == 200
    assert r_rel.json()["tag_name"] == "v8.1.0"

    r_rel_header = client.get(
        "/api/v1/repos/melinux/releases/latest",
        headers={"X-Otma-Key": api_key, "X-Otma-Cnpj": "11.222.333/0001-81"},
    )
    assert r_rel_header.status_code == 200

    # 6. CNPJ puro sem api_key eh rejeitado por padrao (401)
    assert client.get("/api/v1/repos/melinux/releases/latest", headers={"X-Otma-Cnpj": "11222333000181"}).status_code == 401
    assert client.get("/api/v1/repos/melinux/releases/latest", headers={"Authorization": "Bearer 11222333000181"}).status_code == 401

    # 7. X-Otma-Cnpj divergente da api_key eh rejeitado (401)
    assert (
        client.get(
            "/api/v1/repos/melinux/releases/latest",
            headers={"X-Otma-Key": api_key, "X-Otma-Cnpj": "11444777000161"},
        ).status_code
        == 401
    )

    # 8. Admin faz login, bloqueia o cliente e valida 403
    assert client.post("/api/admin/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/api/admin/login", json={"username": "admin", "password": "senha-forte-teste"}).status_code == 200

    clients_list = client.get("/api/admin/clients").json()["clients"]
    assert len(clients_list) == 1
    cid = clients_list[0]["id"]

    assert client.patch(f"/api/admin/clients/{cid}/status", json={"ativo": False}).status_code == 200
    r_blocked = client.get("/api/v1/repos/melinux/releases/latest", headers={"Authorization": f"Bearer {api_key}"})
    assert r_blocked.status_code == 403

    # 9. Auditoria de logs registrada
    logs = client.get("/api/admin/logs").json()["logs"]
    assert len(logs) >= 3


def test_bootstrap_manual_approval(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "AUTO_APPROVE_NEW_CLIENTS", False)
    monkeypatch.setattr(main, "lookup_cnpj_receita", _fake_receita_factory())

    client = TestClient(main.app)
    res = client.post("/api/v1/bootstrap", json={"cnpj": "11.222.333/0001-81"})
    assert res.status_code == 403
    saved = db.get_client_by_cnpj("11222333000181")
    assert saved is not None
    assert saved["ativo"] is False


def test_admin_crud_rotate_key_and_logout(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "lookup_cnpj_receita", _fake_receita_factory())
    monkeypatch.setattr(main, "fetch_latest_release", _fake_release_factory())

    client = TestClient(main.app)
    assert client.get("/api/admin/me").status_code == 401

    assert client.post("/api/admin/login", json={"username": "admin", "password": "senha-forte-teste"}).status_code == 200
    assert client.get("/api/admin/me").json()["username"] == "admin"

    # Cria cliente via painel
    r_create = client.post(
        "/api/admin/clients",
        json={"cnpj": "11.222.333/0001-81", "notes": "Matriz"},
    )
    assert r_create.status_code == 200
    created = r_create.json()["client"]
    cid = created["id"]
    old_key = created["api_key"]
    assert created["razao_social"] == "OTMA SOLUCOES LTDA"
    assert created["notes"] == "Matriz"

    # Rotaciona chave: antiga para de funcionar e nova passa a funcionar
    r_rot = client.post(f"/api/admin/clients/{cid}/rotate-key")
    assert r_rot.status_code == 200
    new_key = r_rot.json()["client"]["api_key"]
    assert new_key != old_key

    assert client.get("/api/v1/repos/melinux/releases/latest", headers={"X-Otma-Key": old_key}).status_code == 401
    assert client.get("/api/v1/repos/melinux/releases/latest", headers={"X-Otma-Key": new_key}).status_code == 200

    # Consulta Receita pelo painel
    r_rec = client.get("/api/admin/receita/11222333000181")
    assert r_rec.status_code == 200
    assert r_rec.json()["razao_social"] == "OTMA SOLUCOES LTDA"

    # Releases e prune cache
    r_rels = client.get("/api/admin/releases?force=true")
    assert r_rels.status_code == 200
    assert len(r_rels.json()["releases"]) == len(settings.ALLOWED_REPOS)

    r_prune = client.post("/api/admin/cache/prune")
    assert r_prune.status_code == 200
    assert r_prune.json()["ok"] is True

    # Exclui cliente
    assert client.delete(f"/api/admin/clients/{cid}").status_code == 200
    assert client.delete(f"/api/admin/clients/{cid}").status_code == 404

    # Logout limpa sessao
    assert client.post("/api/admin/logout").status_code == 200
    assert client.get("/api/admin/me").status_code == 401


def test_login_rate_limit(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_MAX", 3)
    client = TestClient(main.app)

    for _ in range(3):
        r = client.post("/api/admin/login", json={"username": "admin", "password": "wrong"})
        assert r.status_code == 401
    r_limited = client.post("/api/admin/login", json={"username": "admin", "password": "wrong"})
    assert r_limited.status_code == 429


def test_asset_cache_download_and_prune(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "MAX_CACHED_ASSETS_PER_REPO", 2)

    calls = {"meta": 0, "download": 0}

    class FakeStreamResp:
        status_code = 200

        async def __aenter__(self):
            calls["download"] += 1
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size=65536):
            yield b"binary-content-"
            yield b"melinux"

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls["meta"] += 1
            return httpx.Response(200, json={"name": "melinux-ubuntu18.tar.gz"})

        def stream(self, method, url, headers=None):
            return FakeStreamResp()

    monkeypatch.setattr(github_proxy.httpx, "AsyncClient", FakeAsyncClient)

    async def run():
        # Baixa concorrentemente o mesmo asset -> deve baixar do GitHub apenas 1 vez
        (p1, n1), (p2, n2) = await asyncio.gather(
            github_proxy.ensure_asset_cached("melinux", 101),
            github_proxy.ensure_asset_cached("melinux", 101),
        )
        assert p1 == p2
        assert n1 == n2 == "melinux-ubuntu18.tar.gz"
        assert p1.read_bytes() == b"binary-content-melinux"
        assert calls["download"] == 1

        # Cria mais 2 assets e verifica que prune mantem apenas os 2 mais recentes
        os.utime(p1, (time.time() - 30, time.time() - 30))
        p_mid, _ = await github_proxy.ensure_asset_cached("melinux", 102)
        os.utime(p_mid, (time.time() - 10, time.time() - 10))
        await github_proxy.ensure_asset_cached("melinux", 103)

        remaining = sorted(d.name for d in (settings.cache_dir / "melinux").iterdir() if d.is_dir())
        assert remaining == ["102", "103"]

    asyncio.run(run())


def test_repo_validation_rejects_unknown_repo(tmp_path, monkeypatch):
    setup_test_env(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as exc:
        github_proxy.validate_repo("repo-secreto")
    assert exc.value.status_code == 404


def test_receita_fallback_to_receitaws(monkeypatch):
    class FakeReceitaClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            if "brasilapi.com.br" in url:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "nome": "EMPRESA FALLBACK LTDA",
                    "fantasia": "FALLBACK",
                    "municipio": "VITORIA",
                    "uf": "ES",
                    "situacao": "ATIVA",
                },
            )

    monkeypatch.setattr(receita.httpx, "AsyncClient", FakeReceitaClient)
    data = asyncio.run(receita.lookup_cnpj_receita("11.222.333/0001-81"))
    assert data["fonte"] == "ReceitaWS"
    assert data["razao_social"] == "EMPRESA FALLBACK LTDA"
    assert data["uf"] == "ES"


def test_spa_path_traversal_blocked(tmp_path):
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("top-secret", encoding="utf-8")

    # Caminho normal retorna index.html
    assert main.resolve_spa_file(static_dir, "dashboard").name == "index.html"

    # Tentativa de path traversal levanta 404
    with pytest.raises(HTTPException) as exc:
        main.resolve_spa_file(static_dir, "../secret.txt")
    assert exc.value.status_code == 404


def test_credentials_ftp_requires_active_client_and_returns_env(monkeypatch, tmp_path):
    monkeypatch.setattr(main.settings, "DATA_DIR", tmp_path)
    db.init_db()
    client_row = db.upsert_client(cnpj="11222333000181", razao_social="TESTE FTP LTDA", ativo=True)
    headers = {"X-Otma-Key": client_row["api_key"], "X-Melinux-CNPJ": client_row["cnpj"]}

    with TestClient(main.app) as tc:
        # 1. Sem credenciais de cliente -> 401
        r_unauth = tc.get("/api/v1/credentials/ftp")
        assert r_unauth.status_code == 401

        # 2. Cliente ativo, mas FTP nao configurado na VPS -> 503
        monkeypatch.setattr(main.settings, "MELINUX_FTP_USER", "")
        monkeypatch.setattr(main.settings, "MELINUX_FTP_PASS", "")
        r_503 = tc.get("/api/v1/credentials/ftp", headers=headers)
        assert r_503.status_code == 503

        # 3. Cliente ativo + FTP configurado na VPS -> 200 com credenciais
        monkeypatch.setattr(main.settings, "MELINUX_FTP_USER", "ftp_otma_user")
        monkeypatch.setattr(main.settings, "MELINUX_FTP_PASS", "ftp_otma_secret")
        r_ok = tc.get("/api/v1/credentials/ftp", headers=headers)
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["ok"] is True
        assert body["ftp_user"] == "ftp_otma_user"
        assert body["ftp_pass"] == "ftp_otma_secret"
