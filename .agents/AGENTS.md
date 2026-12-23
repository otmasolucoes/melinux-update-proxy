# Melinux Update Proxy — Contexto & Diretrizes do Projeto

## Visão Geral do Ecossistema Melinux
Este repositório (`melinux-update-proxy`) faz parte do ecossistema **Otma Soluções / Melinux ERP**:
- **`otmasolucoes/melinux`** (privado): ERP multi-empresas em Harbour/xHarbour (`*.prg`), compilado para Ubuntu 18.04 (`melinux-ubuntu18.tar.gz` + `melinux-ubuntu18.sha256`).
- **`otmasolucoes/melinux-print`** (privado): Servidor de impressão (`melinux-printd-linux-amd64`) + agente Windows/Linux (`melinux-print-windows-amd64.exe`, `melinux-print-setup.exe`) que elimina Samba/CUPS.
- **`otmasolucoes/melinux-updates`** (privado): Tabelas fiscais/auxiliares (`.dbf`/`.fpt` + `manifest.json`).
- **`melinux-update-proxy`** (este projeto): Proxy/espelho centralizado hospedado na **VPS da Otma** (com HTTPS e Docker) para distribuir o 1º download e as atualizações dos repositórios privados **sem nunca colocar o token do GitHub nos servidores dos clientes**.

## Arquitetura & Decisões
- **Container único Docker multi-stage** (`Dockerfile` + `docker-compose.yml`):
  - **Backend:** Python 3.12 + FastAPI + SQLite (`/app/data/hub.db`) + cache de assets em `/app/data/cache/`.
  - **Frontend:** React + Vite + Tailwind CSS (responsivo, compilado e servido como estático pelo próprio FastAPI).
- **Segurança:**
  - `GITHUB_TOKEN` (Fine-grained PAT `Contents: Read-only`) existe **exclusivamente** no `.env` da VPS.
  - Painel administrativo protegido por `ADMIN_USER` / `ADMIN_PASSWORD` com sessão assinada (HMAC-SHA256 / cookie HttpOnly).
  - Clientes autenticados por **CNPJ (14 dígitos)** + **chave individual (`api_key`)**, com bloqueio/revogação imediata por cliente.
- **Fluxo de 1º Download (`GET /install.sh` + `POST /api/v1/bootstrap`):**
  1. No servidor Linux do cliente, o técnico executa `curl -fsSL https://<PUBLIC_URL>/install.sh | sudo bash`.
  2. O script solicita apenas o **CNPJ** da empresa.
  3. O proxy verifica na base SQLite; se novo, cadastra automaticamente consultando os dados cadastrais na **Receita** (BrasilAPI com fallback ReceitaWS), gera a `api_key` individual e retorna os links proxied da última release de `melinux` e `melinux-print`.
  4. Grava `/home/util/melinux/otma.env` (`chmod 600`) para as atualizações futuras.
- **Fluxo de Atualizações (Espelho compatível com a API do GitHub):**
  - `GET /api/v1/repos/{repo}/releases/latest` devolve o **mesmo formato JSON da GitHub Releases API**, com `browser_download_url` e `url` apontando para o próprio proxy (`/api/v1/repos/{repo}/assets/{asset_id}`), permitindo que o Melinux (`ini.prg`) e o `melinux-printd` mantenham a mesma tela e fluxo atuais sem token do GitHub no cliente.

## Portabilidade & Boas Práticas
- Proibido gravar caminhos locais de máquina de desenvolvedor em arquivos versionados.
- Nunca commitar `.env`, tokens reais ou bancos `.db`.
- Sempre validar testes automatizados (`pytest`) e build Docker antes de promover mudanças.
