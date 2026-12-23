# Arquitetura

![Arquitetura Melinux Update Proxy](assets/architecture.jpg)

O **Melinux Update Proxy** opera como um container Docker multi-stage único na VPS da Otma, combinando API FastAPI, banco SQLite em modo WAL, cache local de binários e o painel administrativo React servido como arquivos estáticos.

---

## Componentes do Ecossistema

| Repositório | Papel | Artefatos Distribuídos |
| :--- | :--- | :--- |
| `otmasolucoes/melinux` | ERP multi-empresas em Harbour/xHarbour | `melinux-ubuntu18.tar.gz`, `melinux-ubuntu18.sha256` |
| `otmasolucoes/melinux-print` | Servidor/agente de impressão sem Samba/CUPS | `melinux-printd-linux-amd64`, `melinux-print-setup.exe` |
| `otmasolucoes/melinux-updates` | Tabelas fiscais e auxiliares | `.dbf`, `.fpt`, `manifest.json` |
| `melinux-update-proxy` | Proxy centralizado e painel web | Container Docker (`FastAPI + React + SQLite`) |

---

## Fluxo de 1º Download (`install.sh` + Bootstrap)

```mermaid
sequenceDiagram
    autonumber
    participant Tech as Servidor do Cliente
    participant Proxy as Melinux Update Proxy (VPS)
    participant Receita as BrasilAPI / ReceitaWS
    participant GitHub as GitHub Releases API (Privado)

    Tech->>Proxy: GET /install.sh
    Proxy-->>Tech: Script Bash + Python (streaming + SHA-256)
    Tech->>Proxy: POST /api/v1/bootstrap { cnpj }
    Proxy->>Receita: Consulta dados cadastrais do CNPJ (se novo)
    Receita-->>Proxy: Razão Social, Fantasia, Município/UF, Situação
    Proxy->>GitHub: GET /releases/latest (usando GITHUB_TOKEN da VPS)
    GitHub-->>Proxy: Metadados da release
    Proxy-->>Tech: api_key individual + links proxied da VPS
    Tech->>Proxy: GET /api/v1/repos/melinux/assets/{id} (Bearer api_key)
    Proxy->>GitHub: Baixa binário se não estiver em cache local
    Proxy-->>Tech: Stream do binário + validação SHA-256
```

---

## Fluxo de Atualizações Contínuas

Após a 1ª instalação, as credenciais ficam salvas em `/home/util/melinux/otma.env` (`chmod 600`) e `/home/util/melinux/github.token`.

```mermaid
flowchart LR
    A["Melinux ERP / melinux-printd"] -->|"GET /api/v1/repos/{repo}/releases/latest<br/>Authorization: Bearer otma_..."| B["Melinux Update Proxy"]
    B --> C{"Cliente ativo?"}
    C -- "Não" --> D["HTTP 403 Bloqueado"]
    C -- "Sim" --> E{"Cache de metadados<br/>válido (TTL)?"}
    E -- "Sim" --> F["Retorna JSON com URLs da VPS"]
    E -- "Não" --> G["Consulta GitHub Privado<br/>com GITHUB_TOKEN"]
    G --> F
    F --> H["Download de asset em<br/>/api/v1/repos/{repo}/assets/{id}"]
    H --> I["Cache local em /app/data/cache/<br/>com lock concorrente + prune"]
```

---

## Persistência e Cache

- **Banco de Dados (`/app/data/hub.db`):** SQLite configurado com `PRAGMA journal_mode=WAL` e `busy_timeout=10000` para suportar múltiplos clientes atualizando simultaneamente sem erros de lock.
- **Cache de Metadados:** Em memória com TTL configurável (`RELEASE_CACHE_TTL`, padrão `300s`), com opção de limpeza forçada no painel (`?force=true`).
- **Cache de Binários (`/app/data/cache/{repo}/{asset_id}/`):**
  - Protegido por `asyncio.Lock` por `(repo, asset_id)` e gravação em arquivo temporário único + `os.replace` atômico.
  - Limpeza automática mantendo apenas os `MAX_CACHED_ASSETS_PER_REPO` assets mais recentes por repositório (padrão `10`), também acionável via painel admin.
