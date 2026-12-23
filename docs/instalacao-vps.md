# Guia de Deploy (VPS)

Este guia descreve como colocar o **Melinux Update Proxy** em produção na VPS da Otma com Docker Compose e proxy reverso HTTPS.

---

## Pré-requisitos

- VPS Linux com **Docker** e **Docker Compose v2**.
- Um domínio/subdomínio apontando para a VPS (ex.: `updates.otmasolucoes.com.br`).
- Um **Fine-Grained Personal Access Token** do GitHub com permissão mínima:
  - **Repository access:** `otmasolucoes/melinux`, `otmasolucoes/melinux-print`, `otmasolucoes/melinux-updates`
  - **Permissions:** `Contents: Read-only`

---

## 1. Clonar e Configurar Variáveis

```bash
git clone https://github.com/otmasolucoes/melinux-update-proxy.git
cd melinux-update-proxy
cp .env.example .env
```

Edite o `.env` com credenciais fortes:

```bash
# Gere uma SESSION_SECRET segura (64 chars hex)
openssl rand -hex 32
```

### Tabela de Variáveis de Ambiente

| Variável | Padrão | Descrição |
| :--- | :--- | :--- |
| `PUBLIC_URL` | `http://localhost:8090` | URL pública HTTPS usada nos links de download e cookie `Secure`. |
| `PORT` | `8090` | Porta vinculada em `127.0.0.1` no host. |
| `ADMIN_USER` | `admin` | Usuário do painel administrativo. |
| `ADMIN_PASSWORD` | `admin123` | **Altere obrigatoriamente** em produção. |
| `SESSION_SECRET` | *(dev)* | Chave HMAC-SHA256 para assinar cookies de sessão. |
| `GITHUB_TOKEN` | *(vazio)* | Fine-Grained PAT do GitHub (`Contents: Read-only`). |
| `GITHUB_ORG` | `otmasolucoes` | Organização dona dos repositórios privados. |
| `ALLOWED_REPOS` | `melinux,melinux-print,melinux-updates` | Lista branca de repositórios permitidos no proxy. |
| `AUTO_APPROVE_NEW_CLIENTS` | `true` | Se `false`, novos CNPJs nascem bloqueados até aprovação manual no painel. |
| `ALLOW_CNPJ_ONLY_AUTH` | `false` | Mantém autenticação estrita por `api_key` (recomendado `false`). |
| `ALLOW_BOOTSTRAP_REISSUE` | `false` | Impede re-emissão da `api_key` via bootstrap sem informar a chave atual. |
| `RELEASE_CACHE_TTL` | `300` | TTL (segundos) do cache de metadados de releases. |
| `MAX_CACHED_ASSETS_PER_REPO` | `10` | Quantidade máxima de assets mantidos em disco por repositório. |
| `LOGIN_RATE_LIMIT_MAX` | `10` | Tentativas de login por IP na janela (`LOGIN_RATE_LIMIT_WINDOW_SEC=300`). |
| `BOOTSTRAP_RATE_LIMIT_MAX` | `20` | Requisições de bootstrap por IP na janela (`BOOTSTRAP_RATE_LIMIT_WINDOW_SEC=60`). |

---

## 2. Subir o Container

```bash
docker compose up -d --build
```

Verifique a saúde do serviço:

```bash
curl -s http://127.0.0.1:8090/health
```

---

## 3. Configurar Proxy Reverso HTTPS

O `docker-compose.yml` expõe a porta exclusivamente em `127.0.0.1:${PORT:-8090}` para que todo o tráfego externo passe pelo proxy HTTPS.

=== "Caddy (Automático)"

    ```caddyfile
    updates.otmasolucoes.com.br {
        reverse_proxy 127.0.0.1:8090
    }
    ```

=== "Nginx + Certbot"

    ```nginx
    server {
        listen 443 ssl http2;
        server_name updates.otmasolucoes.com.br;

        ssl_certificate /etc/letsencrypt/live/updates.otmasolucoes.com.br/fullchain.pem;
        ssl_certificate_key /etc/letsencrypt/live/updates.otmasolucoes.com.br/privkey.pem;

        client_max_body_size 500M;

        location / {
            proxy_pass http://127.0.0.1:8090;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_read_timeout 300s;
        }
    }
    ```

---

## 4. Backup e Manutenção

Todos os dados persistentes ficam no volume `./data`:

- `./data/hub.db` — banco SQLite (clientes, chaves e auditoria).
- `./data/cache/` — cache local de binários (pode ser regenerado automaticamente).

Para backup seguro a quente do SQLite:

```bash
sqlite3 ./data/hub.db ".backup './backup-hub-$(date +%F).db'"
```
