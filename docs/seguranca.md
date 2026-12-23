# Segurança

O **Melinux Update Proxy** foi projetado com defesa em profundidade para proteger os binários privados da Otma e evitar vazamento de credenciais.

---

## Modelo de Proteção

| Camada | Mecanismo Implementado |
| :--- | :--- |
| **Segredo do GitHub** | `GITHUB_TOKEN` (Fine-Grained PAT `Contents: Read-only`) fica isolado no `.env` da VPS e nunca trafega para os clientes. |
| **Autenticação de Clientes** | Chave individual de 192 bits (`otma_` + 48 hex chars via `secrets.token_hex(24)`). Autenticação apenas por CNPJ fica desativada por padrão (`ALLOW_CNPJ_ONLY_AUTH=false`). |
| **Proteção de Bootstrap** | Clientes já existentes exigem a `api_key` atual no header `X-Otma-Key` para re-bootstrap (`ALLOW_BOOTSTRAP_REISSUE=false`), impedindo que terceiros recuperem chaves apenas conhecendo um CNPJ. |
| **Sessão Administrativa** | Cookie `HttpOnly`, `SameSite=Lax` e `Secure` automático quando `PUBLIC_URL` usa HTTPS, assinado com HMAC-SHA256 e validado com `hmac.compare_digest`. |
| **Rate Limiting** | Janela deslizante por IP em `/api/admin/login` e `/api/v1/bootstrap` para mitigar força bruta e abuso de consultas. |
| **Integridade de Downloads** | O `/install.sh` valida o hash `SHA-256` do pacote `melinux-ubuntu18.tar.gz` contra `melinux-ubuntu18.sha256` antes de concluir. |
| **Isolamento de Rede** | Container publica a porta apenas em `127.0.0.1:${PORT:-8090}`, exigindo proxy reverso HTTPS na frente. |
| **Proteção de Arquivos Estáticos** | `resolve_spa_file` valida `is_relative_to(static_root)` bloqueando qualquer tentativa de Path Traversal. |

---

## Checklist de Produção

- [ ] Definir `ADMIN_PASSWORD` forte no `.env` (o startup registra um `SECURITY WARNING` caso detecte valores padrão).
- [ ] Gerar `SESSION_SECRET` aleatória com `openssl rand -hex 32`.
- [ ] Configurar `PUBLIC_URL` com `https://` para ativar a flag `Secure` no cookie de sessão.
- [ ] Avaliar `AUTO_APPROVE_NEW_CLIENTS=false` caso deseje aprovar manualmente cada CNPJ antes do 1º download.
- [ ] Manter `ALLOW_CNPJ_ONLY_AUTH=false` e `ALLOW_BOOTSTRAP_REISSUE=false`.
- [ ] Limitar o `GITHUB_TOKEN` apenas aos repositórios listados em `ALLOWED_REPOS` com escopo somente leitura (`Contents: Read-only`).
