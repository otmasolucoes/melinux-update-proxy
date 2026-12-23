<p align="center">
  <img src="docs/assets/hero-banner.jpg" alt="Melinux Update Proxy" width="100%" />
</p>

<h1 align="center">Melinux Update Proxy</h1>

<p align="center">
  <strong>Espelho/proxy centralizado e painel administrativo responsivo para distribuir releases privadas do ecossistema Melinux ERP com controle por CNPJ e zero token do GitHub nos clientes.</strong>
</p>

<p align="center">
  <a href="https://github.com/otmasolucoes/melinux-update-proxy/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/otmasolucoes/melinux-update-proxy/ci.yml?label=CI&style=flat-square" alt="CI Status" /></a>
  <a href="https://github.com/otmasolucoes/melinux-update-proxy/actions/workflows/docs.yml"><img src="https://img.shields.io/github/actions/workflow/status/otmasolucoes/melinux-update-proxy/docs.yml?label=Docs&style=flat-square" alt="Docs Status" /></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-18%20%2B%20Tailwind-38BDF8?style=flat-square&logo=react&logoColor=white" alt="React + Tailwind" />
  <img src="https://img.shields.io/badge/Docker-Multi--Stage-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" />
</p>

---

## Visão Geral

O **Melinux Update Proxy** é hospedado na **VPS da Otma Soluções** e atua como intermediário seguro entre os repositórios privados do GitHub (`melinux`, `melinux-print`, `melinux-updates`) e os servidores Linux dos clientes.

- **Documentação Completa (MkDocs):** [`docs/`](docs/index.md) — pronta para publicação automática no **GitHub Pages**.

### Por que usar?

| Recurso | Benefício |
| :--- | :--- |
| **Zero `GITHUB_TOKEN` nos clientes** | O Fine-Grained PAT (`Contents: Read-only`) fica exclusivamente no `.env` da VPS. |
| **CNPJ + Chave Individual (`api_key`)** | Cada cliente recebe uma chave única (`otma_...`) com bloqueio ou rotação imediata em 1 clique. |
| **Cadastro Automático na Receita** | No 1º download, consulta razão social, fantasia, município/UF e situação cadastral (BrasilAPI + fallback ReceitaWS). |
| **Compatível com a GitHub Releases API** | Mantém o mesmo JSON (`tag_name`, `assets`, `browser_download_url`) reescrito para a VPS, preservando o fluxo atual do Melinux e do `melinux-printd`. |
| **Cache Local Concorrente + Prune** | Baixa cada asset do GitHub apenas uma vez (com lock por asset e escrita atômica) e limpa versões antigas automaticamente. |
| **Instalação 1-Comando com SHA-256** | `curl -fsSL .../install.sh \| sudo bash` faz download em streaming e valida o checksum `SHA-256`. |
| **Hardening Integrado** | SQLite em WAL mode, rate limiting, cookie `HttpOnly` + `Secure`, proteção contra Path Traversal e porta vinculada a `127.0.0.1`. |

---

## Arquitetura

<p align="center">
  <img src="docs/assets/architecture.jpg" alt="Arquitetura do Melinux Update Proxy" width="100%" />
</p>

```mermaid
flowchart LR
    GH["GitHub Privado<br/>melinux / melinux-print / melinux-updates"] <-->|"GITHUB_TOKEN (somente na VPS)"| VPS["Melinux Update Proxy<br/>FastAPI + SQLite WAL + Cache"]
    REC["BrasilAPI / ReceitaWS"] -.->|"Dados cadastrais"| VPS
    VPS <-->|"HTTPS + CNPJ + api_key"| CLI["Servidores Linux dos Clientes<br/>(Zero token do GitHub)"]
```

---

## Painel Administrativo

Interface responsiva em **React + Tailwind CSS** servida pelo próprio container, com cards de resumo, gestão de clientes, consulta rápida na Receita, status das releases, limpeza de cache e auditoria de downloads.

<p align="center">
  <img src="docs/assets/dashboard-preview.jpg" alt="Preview do Painel Administrativo" width="100%" />
</p>

---

## Deploy Rápido na VPS (Docker Compose)

1. **Configure as variáveis de ambiente:**
   ```bash
   cp .env.example .env
   nano .env
   ```
   > Gere uma `SESSION_SECRET` forte com `openssl rand -hex 32` e preencha `ADMIN_PASSWORD` e `GITHUB_TOKEN` (Fine-Grained PAT com `Contents: Read-only`).

2. **Suba o container:**
   ```bash
   docker compose up -d --build
   ```

3. **Aponte seu proxy reverso HTTPS** (Caddy, Nginx ou Traefik) para `http://127.0.0.1:8090`:
   ```caddyfile
   updates.otmasolucoes.com.br {
       reverse_proxy 127.0.0.1:8090
   }
   ```

4. **Valide o healthcheck:**
   ```bash
   curl -s http://127.0.0.1:8090/health
   ```

---

## 1ª Instalação no Servidor Linux do Cliente

```bash
curl -fsSL https://updates.otmasolucoes.com.br/install.sh | sudo bash
```

O instalador:
1. Solicita o **CNPJ** (14 dígitos) ou utiliza `MELINUX_CNPJ` se informado via ambiente.
2. Registra/valida a empresa na VPS (consultando a Receita se for nova).
3. Salva as credenciais do cliente em `/home/util/melinux/otma.env` e `/home/util/melinux/github.token` (`chmod 600`).
4. Baixa a última release do **Melinux** em streaming, valida o `SHA-256` automaticamente e instala o **`melinux-printd`** em `/usr/local/bin/melinux-printd`.

> Para reinstalar em um servidor novo de um cliente já cadastrado, informe a chave exibida no painel:
> ```bash
> curl -fsSL https://updates.otmasolucoes.com.br/install.sh \
>   | sudo MELINUX_CNPJ=11222333000181 MELINUX_OTMA_KEY=otma_... bash
> ```

---

## Endpoints Principais

| Método | Endpoint | Autenticação | Descrição |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Pública | Healthcheck, versão e repos liberados |
| `GET` | `/install.sh` | Pública | Script de instalação 1-comando (Bash + Python) |
| `POST` | `/api/v1/bootstrap` | CNPJ (+ `X-Otma-Key` se já existe) | Cadastro/validação inicial e links da última release |
| `GET` | `/api/v1/repos/{repo}/releases/latest` | `Bearer <api_key>` / `X-Otma-Key` | Espelho compatível com a GitHub Releases API |
| `GET` | `/api/v1/repos/{repo}/assets/{asset_id}` | `Bearer <api_key>` / `X-Otma-Key` | Download de binário com cache local na VPS |
| `GET` | `/` | Cookie de sessão admin | Painel administrativo web responsivo |

Veja a documentação completa de todos os endpoints (incluindo `/api/admin/*`) em [`docs/api.md`](docs/api.md).

---

## Variáveis de Ambiente

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `PUBLIC_URL` | `http://localhost:8090` | URL HTTPS pública da VPS |
| `PORT` | `8090` | Porta local (`127.0.0.1`) no host |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / `admin123` | Credenciais do painel administrativo |
| `SESSION_SECRET` | *(dev)* | Chave HMAC-SHA256 dos cookies de sessão |
| `GITHUB_TOKEN` | *(vazio)* | Fine-Grained PAT (`Contents: Read-only`) |
| `GITHUB_ORG` | `otmasolucoes` | Organização GitHub dos repositórios privados |
| `ALLOWED_REPOS` | `melinux,melinux-print,melinux-updates` | Repositórios liberados pelo proxy |
| `AUTO_APPROVE_NEW_CLIENTS` | `true` | Aprovação automática vs manual para novos CNPJs |
| `ALLOW_CNPJ_ONLY_AUTH` | `false` | Mantém exigência de `api_key` individual |
| `ALLOW_BOOTSTRAP_REISSUE` | `false` | Bloqueia re-emissão de chave sem `X-Otma-Key` |
| `RELEASE_CACHE_TTL` | `300` | TTL (segundos) do cache de metadados |
| `MAX_CACHED_ASSETS_PER_REPO` | `10` | Limite de assets mantidos em disco por repo |

---

## Desenvolvimento, Testes e Documentação

```bash
# 1. Testes automatizados (backend)
cd backend && pytest -v

# 2. Frontend em modo dev (com proxy para 127.0.0.1:8090)
cd frontend && npm install && npm run dev

# 3. Documentação MkDocs local
pip install -r requirements-docs.txt
mkdocs serve
```

---

## Workflows CI/CD (GitHub Actions)

- **[`.github/workflows/ci.yml`](.github/workflows/ci.yml):** Executa `pytest` com cobertura, build do frontend React/Vite e validação do `docker build` em pushes e PRs.
- **[`.github/workflows/docs.yml`](.github/workflows/docs.yml):** Valida a documentação com `mkdocs build --strict` e publica automaticamente no **GitHub Pages** (`actions/deploy-pages@v4`).
