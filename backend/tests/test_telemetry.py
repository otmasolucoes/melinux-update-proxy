import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, db, main, telemetry
from app.config import settings


def setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "ADMIN_USER", "admin")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "senha-forte-teste")
    monkeypatch.setattr(settings, "SESSION_SECRET", "segredo-super-seguro-para-testes-123456")
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "ghp_fake_token")
    monkeypatch.setattr(settings, "GITHUB_ISSUES_TOKEN", "github_pat_fake_issues")
    monkeypatch.setattr(settings, "GITHUB_ISSUES_REPO", "melinux")
    monkeypatch.setattr(settings, "GITHUB_ORG", "otmasolucoes")
    monkeypatch.setattr(settings, "TELEMETRY_ENABLED", True)
    monkeypatch.setattr(settings, "TELEMETRY_AUTO_ISSUE", True)
    monkeypatch.setattr(settings, "TELEMETRY_RATE_LIMIT_MAX", 60)
    monkeypatch.setattr(settings, "TELEMETRY_COMMENT_COOLDOWN_SEC", 3600)
    db.init_db()
    auth.clear_rate_limits()
    telemetry._fingerprint_locks.clear()

    c1 = db.upsert_client("11222333000181", razao_social="CLIENTE UM LTDA", municipio="VITORIA", uf="ES", ativo=True)
    c2 = db.upsert_client("11444777000161", razao_social="CLIENTE DOIS SA", municipio="VILA VELHA", uf="ES", ativo=True)
    return c1["api_key"], c2["api_key"]


def _make_payload(**overrides):
    base = {
        "event_type": "crash",
        "severity": "crash",
        "proc_name": "GRAVANFE",
        "proc_line": 1240,
        "proc_file": "nfe.prg",
        "subsystem": "BASE",
        "subcode": 1003,
        "operation": "DOCCCHAVE",
        "message": "Variable does not exist: cNumCrg na nota 32261211222333000181550010000012341000012345 dia 27/12/2026",
        "melinux_version": "8.1.1",
        "melinux_build": "27/12/2026-08:30:00",
        "filial": "01",
        "usuario": "JOAO",
        "ambiente": "1",
        "hostname": "srvlinux-cli1",
        "alias_ativo": "Doc",
        "screen": "+-----+\n|ERRO |\n+-----+",
        "breadcrumbs": [
            {"ts": "08:29:10", "tipo": "menu", "texto": "Notas Emitidas", "origem": "MENU_PRINC"},
            {"ts": "08:29:45", "tipo": "tela", "texto": "TRANSMISSAO NFE", "origem": "ENVIALOTE"},
        ],
        "stack": ["GRAVANFE(1240)", "FATCARGA(10075)", "MAIN(150)"],
    }
    base.update(overrides)
    return base


def _install_github_mock(monkeypatch: pytest.MonkeyPatch, state: dict):
    async def fake_create(title, body, labels):
        state["created"].append({"title": title, "body": body, "labels": labels})
        num = 100 + len(state["created"])
        state["issues"][num] = {"number": num, "state": "open", "html_url": f"https://github.com/otmasolucoes/melinux/issues/{num}", "labels": [{"name": l} for l in labels]}
        return state["issues"][num]

    async def fake_get(num):
        return state["issues"][num]

    async def fake_comment(num, body):
        state["comments"].append({"number": num, "body": body})
        return {"id": len(state["comments"])}

    async def fake_reopen(num, current_labels):
        state["reopened"].append({"number": num, "labels": current_labels})
        state["issues"][num]["state"] = "open"
        state["issues"][num]["labels"] = [{"name": l} for l in list(dict.fromkeys([*current_labels, "regression"]))]
        return state["issues"][num]

    monkeypatch.setattr(telemetry, "_github_create_issue", fake_create)
    monkeypatch.setattr(telemetry, "_github_get_issue", fake_get)
    monkeypatch.setattr(telemetry, "_github_comment_issue", fake_comment)
    monkeypatch.setattr(telemetry, "_github_reopen_issue", fake_reopen)


def test_sanitize_and_fingerprint():
    raw = (
        'Chave otma_abcdef1234567890 otma_nonhexkey999 e ghp_1234567890abcd e github_pat_9876543210 '
        'Bearer tok123456 Basic dXNlcjpwYXNz Senha: MinhaSenhaForte! {"token":"jsonTok99","password":"pw1"}'
    )
    clean = telemetry.sanitize_text(raw)
    assert "abcdef1234567890" not in clean
    assert "nonhexkey999" not in clean
    assert "1234567890abcd" not in clean
    assert "9876543210" not in clean
    assert "tok123456" not in clean
    assert "dXNlcjpwYXNz" not in clean
    assert "MinhaSenhaForte" not in clean
    assert "jsonTok99" not in clean
    assert "pw1" not in clean

    # Preserva codigos de rejeicao SEFAZ distintos no fingerprint
    fp_r204 = telemetry.compute_fingerprint("error", "erro", "ENVIALOTE", 10, "Rejeicao SEFAZ 204 na NF-e 100")
    fp_r539 = telemetry.compute_fingerprint("error", "erro", "ENVIALOTE", 10, "Rejeicao SEFAZ 539 na NF-e 200")
    assert fp_r204 != fp_r539

    fp1 = telemetry.compute_fingerprint(
        "crash", "BASE", "GRAVANFE", 1240,
        "Erro chave 32261211222333000181550010000012341000012345 data 27/12/2026 R$ 150,00"
    )
    fp2 = telemetry.compute_fingerprint(
        "crash", "BASE", "GRAVANFE", 1240,
        "Erro chave 32261299888777000166550010000099991000099999 data 28/12/2026 R$ 890,50"
    )
    assert fp1 == fp2
    assert len(fp1) == 16
    assert telemetry.parse_semver("build-2026.12.27") == (0, 0, 0)
    assert telemetry.compare_semver("8.1.2", "8.1.1") == 1
    assert telemetry.compare_semver("v8.1.10", "8.1.2") == 1
    assert telemetry.compare_semver("8.1.1", "8.1.1") == 0
    assert telemetry.compare_semver("8.1.0", "8.1.1") == -1


def test_is_new_client_beyond_200_events(tmp_path, monkeypatch):
    setup_env(tmp_path, monkeypatch)
    inc = db.create_incident(
        fingerprint="fp_200plus_test1", event_type="error", severity="error", module="nfe",
        proc_name="ENVIALOTE", proc_line=10, proc_file="nfe.prg", subsystem="erro", subcode=0,
        title="Teste >200", message="Msg", version="8.1.1", cnpj="11222333000181",
        screen="", breadcrumbs=[], stack=[],
    )
    db.record_incident_event(inc["id"], "11222333000181", {"message": "primeiro"})
    for _ in range(210):
        db.record_incident_event(inc["id"], "11444777000161", {"message": "spam"})
    assert db.has_client_in_incident(inc["id"], "11222333000181") is True
    assert db.has_client_in_incident(inc["id"], "99999999000199") is False


def test_github_failure_returns_stored_only_and_lock_cleanup(tmp_path, monkeypatch):
    key1, _ = setup_env(tmp_path, monkeypatch)

    async def boom_create(title, body, labels):
        raise RuntimeError("GitHub 502 Bad Gateway")

    monkeypatch.setattr(telemetry, "_github_create_issue", boom_create)
    client = TestClient(main.app)
    r = client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1})
    assert r.status_code == 200
    assert r.json()["action"] == "stored_only"
    assert len(telemetry._fingerprint_locks) == 0


def test_telemetry_lifecycle_create_dedup_comment_reopen(tmp_path, monkeypatch):
    key1, key2 = setup_env(tmp_path, monkeypatch)
    gh = {"created": [], "comments": [], "reopened": [], "issues": {}}
    _install_github_mock(monkeypatch, gh)
    client = TestClient(main.app)

    # 1. Sem autenticacao -> 401
    assert client.post("/api/v1/telemetry/events", json=_make_payload()).status_code == 401

    # 2. Cliente bloqueado -> 403
    c1_row = db.get_client_by_cnpj("11222333000181")
    db.set_client_status(c1_row["id"], False)
    assert client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1}).status_code == 403
    db.set_client_status(c1_row["id"], True)

    # 3. 1o crash -> cria Issue no GitHub
    r1 = client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["action"] == "created"
    assert d1["github_issue_number"] == 101
    assert len(gh["created"]) == 1
    assert "auto-report" in gh["created"][0]["labels"]
    assert "crash" in gh["created"][0]["labels"]
    assert "mod:nfe" in gh["created"][0]["labels"]
    assert "v8.1.1" in gh["created"][0]["labels"]
    assert "Tela no momento do incidente" in gh["created"][0]["body"]

    # 4. Repeticao do mesmo cliente dentro do cooldown -> deduped (zero spam)
    r2 = client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1})
    assert r2.status_code == 200
    assert r2.json()["action"] == "deduped"
    assert len(gh["created"]) == 1
    assert len(gh["comments"]) == 0

    # 5. 2o cliente com mesmo bug -> comenta na Issue existente
    r3 = client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key2})
    assert r3.status_code == 200
    assert r3.json()["action"] == "commented"
    assert len(gh["created"]) == 1
    assert len(gh["comments"]) == 1
    assert "CLIENTE DOIS SA" in gh["comments"][0]["body"]

    # 6. Issue fechada + mesma versao (8.1.1) -> NAO reabre
    gh["issues"][101]["state"] = "closed"
    r4 = client.post("/api/v1/telemetry/events", json=_make_payload(melinux_version="8.1.1"), headers={"X-Otma-Key": key1})
    assert r4.status_code == 200
    assert r4.json()["action"] == "deduped"
    assert len(gh["reopened"]) == 0

    # 7. Issue fechada + versao mais nova (8.1.2) -> reabre com regression
    r5 = client.post("/api/v1/telemetry/events", json=_make_payload(melinux_version="8.1.2"), headers={"X-Otma-Key": key1})
    assert r5.status_code == 200
    assert r5.json()["action"] == "reopened"
    assert len(gh["reopened"]) == 1
    assert any(lbl["name"] == "regression" for lbl in gh["issues"][101]["labels"])

    # 8. Endpoints admin
    assert client.post("/api/admin/login", json={"username": "admin", "password": "senha-forte-teste"}).status_code == 200
    r_list = client.get("/api/admin/incidents")
    assert r_list.status_code == 200
    assert r_list.json()["stats"]["total"] == 1
    assert r_list.json()["stats"]["total_occurrences"] == 5
    inc_id = r_list.json()["incidents"][0]["id"]

    r_det = client.get(f"/api/admin/incidents/{inc_id}")
    assert r_det.status_code == 200
    assert len(r_det.json()["events"]) == 5

    r_patch = client.patch(f"/api/admin/incidents/{inc_id}", json={"status": "ignored"})
    assert r_patch.status_code == 200
    assert r_patch.json()["incident"]["status"] == "ignored"

    # Ignorado nao dispara comentario/issue
    r6 = client.post("/api/v1/telemetry/events", json=_make_payload(melinux_version="8.2.0"), headers={"X-Otma-Key": key2})
    assert r6.json()["action"] == "ignored"


def test_telemetry_concurrent_same_fingerprint_single_issue(tmp_path, monkeypatch):
    setup_env(tmp_path, monkeypatch)
    gh = {"created": [], "comments": [], "reopened": [], "issues": {}}

    async def slow_create(title, body, labels):
        await asyncio.sleep(0.05)
        gh["created"].append({"title": title, "body": body, "labels": labels})
        num = 200 + len(gh["created"])
        gh["issues"][num] = {"number": num, "state": "open", "html_url": f"https://github.com/otmasolucoes/melinux/issues/{num}", "labels": []}
        return gh["issues"][num]

    async def fake_get(num):
        return gh["issues"][num]

    async def fake_comment(num, body):
        gh["comments"].append({"number": num, "body": body})
        return {"id": 1}

    monkeypatch.setattr(telemetry, "_github_create_issue", slow_create)
    monkeypatch.setattr(telemetry, "_github_get_issue", fake_get)
    monkeypatch.setattr(telemetry, "_github_comment_issue", fake_comment)

    c1 = db.get_client_by_cnpj("11222333000181")

    async def run():
        return await asyncio.gather(
            telemetry.ingest_telemetry_event(c1, _make_payload(), "1.1.1.1"),
            telemetry.ingest_telemetry_event(c1, _make_payload(), "1.1.1.1"),
            telemetry.ingest_telemetry_event(c1, _make_payload(), "1.1.1.1"),
        )

    results = asyncio.run(run())
    assert len(gh["created"]) == 1
    assert sorted(r["action"] for r in results) == ["created", "deduped", "deduped"]


def test_telemetry_rate_limit(tmp_path, monkeypatch):
    key1, _ = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "TELEMETRY_RATE_LIMIT_MAX", 2)
    monkeypatch.setattr(settings, "GITHUB_ISSUES_TOKEN", "")
    monkeypatch.setattr(settings, "GITHUB_TOKEN", "")
    client = TestClient(main.app)

    assert client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1}).status_code == 200
    assert client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1}).status_code == 200
    assert client.post("/api/v1/telemetry/events", json=_make_payload(), headers={"X-Otma-Key": key1}).status_code == 429


def test_putty_screen_sanitize_render_and_endpoints(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from app import screen_render

    key1, _ = setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "PUBLIC_URL", "https://updates.otma.example")
    gh = {"created": [], "comments": [], "reopened": [], "issues": {}}
    _install_github_mock(monkeypatch, gh)

    # 1. Redacao cross-run, zero-width, falso-positivo ponto ('.'), run[1]=None e corte Anti-DoS em cols
    raw_rle = {
        "rows": 5,
        "cols": 40,
        "lines": [
            [[31, "MeLinux 8.1.1 - FILIAL TESTE".ljust(40)]],
            [[48, "Senha: "], [31, "Segredo99".ljust(33)]],
            [[79, "ERRO: Rejeicao SEFAZ 539".ljust(40)]],
            [[31, "Senha. Digite novamente".ljust(40)]],
            [[31, "to\u200bken: abc123".ljust(40)], [31, None], [31, "X" * 500]],
        ],
    }
    clean_rle = screen_render.sanitize_screen_rle(raw_rle, telemetry.sanitize_text)
    assert clean_rle is not None
    assert "Segredo99" not in str(clean_rle)
    assert "abc123" not in str(clean_rle)
    assert "None" not in str(clean_rle)
    assert "Senha. Digite novamente" in str(clean_rle)
    assert sum(len(t) for _, t in clean_rle["lines"][4]) <= 40

    # 2. Render PNG valido com verificacao real de pixels VGA (azul #0000BB e vermelho #BB0000)
    png_bytes = screen_render.render_putty_png(clean_rle, title="MeLinux - Teste")
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    img = Image.open(BytesIO(png_bytes))
    pixels = list(img.getdata())
    assert (0, 0, 187) in pixels, "Fundo azul PuTTY (#0000BB) ausente no PNG"
    assert (187, 0, 0) in pixels, "Fundo vermelho PuTTY (#BB0000) ausente no PNG"

    # 3. Fluxo ponta a ponta: payload com screen_rle -> Issue com imagem PNG HTTPS + <details> texto
    client = TestClient(main.app, base_url="https://testserver")
    r = client.post("/api/v1/telemetry/events", json=_make_payload(screen_rle=raw_rle), headers={"X-Otma-Key": key1})
    assert r.status_code == 200
    assert r.json()["action"] == "created"
    inc_id = r.json()["incident_id"]
    issue_body = gh["created"][0]["body"]
    assert "![Tela PuTTY 80×25](https://updates.otma.example/api/v1/telemetry/screenshots/" in issue_body
    assert "<details><summary>Texto 80×25" in issue_body

    # 4. Endpoint publico por token opaco + headers de seguranca + 404 para invalido
    inc = db.get_incident_by_id(inc_id)
    tok = inc["screen_token"]
    assert len(tok) >= 24
    r_pub = client.get(f"/api/v1/telemetry/screenshots/{tok}.png")
    assert r_pub.status_code == 200
    assert r_pub.headers["content-type"] == "image/png"
    assert "noindex" in r_pub.headers.get("x-robots-tag", "")
    assert r_pub.headers.get("x-content-type-options") == "nosniff"
    assert r_pub.headers.get("referrer-policy") == "no-referrer"
    assert r_pub.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get("/api/v1/telemetry/screenshots/token_invalido_123456.png").status_code == 404

    # 5. Endpoint admin exige autenticacao (401 sem login, 200 logado, download=1 -> attachment)
    assert client.get(f"/api/admin/incidents/{inc_id}/screenshot.png").status_code == 401
    assert client.post("/api/admin/login", json={"username": "admin", "password": "senha-forte-teste"}).status_code == 200
    r_adm = client.get(f"/api/admin/incidents/{inc_id}/screenshot.png?download=1")
    assert r_adm.status_code == 200
    assert r_adm.headers["content-type"] == "image/png"
    assert "attachment" in r_adm.headers.get("content-disposition", "")

    # 6. Quando chega ocorrencia sensivel, limpa last_screen_rle/screen_token e bloqueia PNG
    r_sens = client.post(
        "/api/v1/telemetry/events",
        json=_make_payload(screen="[tela sensivel omitida]", screen_rle=None),
        headers={"X-Otma-Key": key1},
    )
    assert r_sens.status_code == 200
    assert client.get(f"/api/v1/telemetry/screenshots/{tok}.png").status_code == 404
    assert client.get(f"/api/admin/incidents/{inc_id}/screenshot.png").status_code == 404


def test_semantic_issue_title_and_markdown_body():
    # Titulo semantico para erro fiscal em CAIXA ALTA -> humanizado preservando siglas
    t_err = telemetry.format_issue_title(
        "error",
        "NFE_ENVIA",
        412,
        "REJEICAO SEFAZ 539 NO XML DA NF-E | DUPLICIDADE DE CHAVE",
        module="fiscal",
    )
    assert t_err.startswith(":bug: fix(fiscal): ")
    assert "SEFAZ" in t_err and "XML" in t_err and "NF-e" in t_err
    assert "em NFE_ENVIA(412)" in t_err
    assert "REJEICAO" not in t_err  # nao grita em caixa alta

    # Titulo semantico para crash e repeated_error
    t_crash = telemetry.format_issue_title("crash", "GRAVAR", 88, "BASE/1081 Argument error: +", module="vendas")
    assert t_crash.startswith(":boom: crash(vendas): ")
    assert "em GRAVAR(88)" in t_crash

    t_rep = telemetry.format_issue_title("repeated_error", "CAIXA", 12, "------ MOTIVO ------ | Saldo negativo no SPED", module="financeiro")
    assert t_rep.startswith(":repeat: bug(financeiro): ")
    assert "MOTIVO" not in t_rep
    assert "SPED" in t_rep

    # Markdown body com resumo claro, mensagem quebrada em linhas e Call Stack em <details>
    inc = {
        "fingerprint": "abcdef0123456789",
        "severity": "error",
        "event_type": "error",
        "module": "fiscal",
        "proc_name": "NFE_ENVIA",
        "proc_line": 412,
        "proc_file": "nfe.prg",
        "occurrences": 3,
        "clients_count": 2,
        "message": "Linha 1 | Linha 2 | Linha 3",
    }
    ev = _make_payload(message="Linha 1 | Linha 2 | Linha 3", stack=["NFE_ENVIA(412)", "MAIN(10)"])
    cli = {"cnpj": "33865985000177", "razao_social": "EMPRESA TESTE LTDA", "municipio": "VIANA", "uf": "ES"}
    body = telemetry.format_issue_body(inc, ev, cli)
    assert "> **Erro técnico/fiscal** no módulo `fiscal`" in body
    assert "### Mensagem reportada\n```text\nLinha 1\nLinha 2\nLinha 3\n```" in body
    assert "<details><summary>Call Stack (pilha de execução)</summary>" in body


def test_user_report_flow_and_labels(tmp_path, monkeypatch):
    key1, _ = setup_env(tmp_path, monkeypatch)
    gh = {"created": [], "comments": [], "reopened": [], "issues": {}}
    _install_github_mock(monkeypatch, gh)
    client = TestClient(main.app)

    r1 = client.post(
        "/api/v1/telemetry/events",
        json=_make_payload(
            event_type="user_report",
            severity="info",
            subsystem="tui",
            proc_name="MENUPRINC",
            proc_line=120,
            message="Borda superior da tela esta cortada no PuTTY",
            screen_rle={"rows": 1, "cols": 10, "lines": [[[31, "TELA TESTE"]]]},
        ),
        headers={"X-Otma-Key": key1},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["action"] == "created"
    assert d1["github_issue_number"] == 101
    created = gh["created"][0]
    assert created["title"].startswith(":lipstick: report(tui): ")
    assert "user-report" in created["labels"]
    assert "ui/tui" in created["labels"]
    assert "auto-report" not in created["labels"]
    assert "### Relato do usuário" in created["body"]

    # Sugestao -> :bulb: feat(sugestao) + label enhancement
    r2 = client.post(
        "/api/v1/telemetry/events",
        json=_make_payload(
            event_type="user_report",
            severity="info",
            subsystem="sugestao",
            proc_name="TELREPORTARPROBLEMA",
            proc_line=0,
            message="Adicionar filtro por vendedor no relatorio de vendas",
        ),
        headers={"X-Otma-Key": key1},
    )
    assert r2.status_code == 200
    c2 = gh["created"][1]
    assert c2["title"].startswith(":bulb: feat(sugestao): ")
    assert "TELREPORTARPROBLEMA" not in c2["title"]
    assert "enhancement" in c2["labels"]
    assert "user-report" in c2["labels"]


def test_fix_mojibake_double_utf8_sefaz():
    bad = "Status: 519: RejeiÃ§Ã£o: CFOP invÃ¡lido para operaÃ§Ã£o"
    assert telemetry.sanitize_text(bad) == "Status: 519: Rejeição: CFOP inválido para operação"
    mixed = "Operação OK + RejeiÃ§Ã£o: CFOP invÃ¡lido"
    assert telemetry.sanitize_text(mixed) == "Operação OK + Rejeição: CFOP inválido"
    clean = "Rejeição: CFOP inválido para operação"
    assert telemetry.sanitize_text(clean) == clean



