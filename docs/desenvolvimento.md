# Desenvolvimento & Testes

Este guia explica como rodar o backend, o frontend, a suíte de testes e a documentação localmente.

---

## Estrutura do Projeto

```text
melinux-update-proxy/
├── backend/
│   ├── app/
│   │   ├── auth.py          # Sessão HMAC, auth de clientes e rate limit
│   │   ├── config.py        # Variáveis de ambiente e settings
│   │   ├── db.py            # SQLite (WAL) + validação CNPJ
│   │   ├── github_proxy.py  # Espelho GitHub + cache concorrente + prune
│   │   ├── main.py          # Rotas FastAPI + /install.sh + SPA
│   │   └── receita.py       # Consulta BrasilAPI + fallback ReceitaWS
│   ├── tests/
│   │   └── test_api.py      # Suíte pytest (10 cenários)
│   ├── pytest.ini
│   └── requirements.txt
├── frontend/
│   ├── src/App.jsx          # Painel administrativo React + Tailwind
│   ├── package.json
│   └── vite.config.js
├── docs/                    # Documentação MkDocs Material
├── .github/workflows/       # CI (pytest/build/docker) e Deploy GitHub Pages
├── Dockerfile
├── docker-compose.yml
└── mkdocs.yml
```

---

## Rodando Localmente

### Backend (FastAPI)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

DATA_DIR=./tmp_data uvicorn app.main:app --reload --port 8090
```

### Frontend (React + Vite)

O `vite.config.js` já faz proxy automático de `/api`, `/health` e `/install.sh` para `http://127.0.0.1:8090`:

```bash
cd frontend
npm install
npm run dev
```

---

## Testes Automatizados

Execute toda a suíte no diretório `backend/`:

```bash
cd backend
pytest -v
```

Com relatório de cobertura:

```bash
cd backend
pytest -v --cov=app --cov-report=term-missing
```

---

## Documentação Local (MkDocs)

```bash
pip install -r requirements-docs.txt
mkdocs serve
```

Para validar o build estrito (mesmo comando usado no GitHub Actions):

```bash
mkdocs build --strict
```
