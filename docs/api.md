# Referência da API

A API está dividida em três grupos: **Públicos / Bootstrap**, **Espelho GitHub (Clientes)** e **Painel Administrativo**.

---

## 1. Endpoints Públicos & Bootstrap

### `GET /health`
Retorna o status do serviço, versão e repositórios liberados.

```bash
curl -s https://updates.otmasolucoes.com.br/health
```

```json
{
  "ok": true,
  "version": "1.1.0",
  "github_configured": true,
  "allowed_repos": ["melinux", "melinux-print", "melinux-updates"]
}
```

### `GET /install.sh`
Retorna o script de instalação (`text/x-shellscript`) já configurado com a `PUBLIC_URL` da VPS.

### `POST /api/v1/bootstrap`
Registra um novo CNPJ (consultando a Receita) ou valida um cliente existente (quando enviada a `X-Otma-Key` correspondente) e retorna a última release de `melinux` e `melinux-print`.

```bash
curl -X POST https://updates.otmasolucoes.com.br/api/v1/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"cnpj": "11.222.333/0001-81", "include_print": true}'
```

**Códigos de resposta:**
- `200 OK`: cliente ativo e metadados da release retornados.
- `400 Bad Request`: CNPJ inválido.
- `403 Forbidden`: empresa cadastrada, porém bloqueada ou aguardando aprovação manual.
- `409 Conflict`: CNPJ já cadastrado e chave não informada (`ALLOW_BOOTSTRAP_REISSUE=false`).
- `429 Too Many Requests`: limite de taxa atingido.

---

## 2. Espelho GitHub Releases API (Clientes)

Exigem autenticação via `Authorization: Bearer <api_key>` ou `X-Otma-Key: <api_key>`. Se `X-Otma-Cnpj` também for enviado, o proxy valida que pertence à mesma empresa da chave.

### `GET /api/v1/repos/{repo}/releases/latest`
Retorna o JSON no mesmo formato da GitHub Releases API, com `url` e `browser_download_url` reescritos para a VPS.

```bash
curl -s https://updates.otmasolucoes.com.br/api/v1/repos/melinux/releases/latest \
  -H "Authorization: Bearer otma_xxxxxxxx"
```

### `GET /api/v1/repos/{repo}/assets/{asset_id}`
Faz o download do binário a partir do cache local da VPS (baixando do GitHub privado na 1ª requisição).

```bash
curl -L -O https://updates.otmasolucoes.com.br/api/v1/repos/melinux/assets/9001 \
  -H "Authorization: Bearer otma_xxxxxxxx"
```

---

## 3. Endpoints Administrativos

Protegidos por cookie de sessão assinado (`melinux_hub_session`, `HttpOnly`, `SameSite=Lax`, `Secure` em HTTPS).

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/api/admin/login` | Autentica admin e emite cookie de sessão (com rate limit). |
| `POST` | `/api/admin/logout` | Remove cookie de sessão. |
| `GET` | `/api/admin/me` | Verifica sessão atual e status do `GITHUB_TOKEN`. |
| `GET` | `/api/admin/clients` | Lista todos os clientes cadastrados. |
| `POST` | `/api/admin/clients` | Cadastra ou atualiza um cliente por CNPJ (com consulta opcional na Receita). |
| `PATCH` | `/api/admin/clients/{id}/status` | Ativa (`ativo: true`) ou bloqueia (`ativo: false`) um cliente. |
| `POST` | `/api/admin/clients/{id}/rotate-key` | Gera nova `api_key` e invalida imediatamente a anterior. |
| `DELETE` | `/api/admin/clients/{id}` | Remove um cliente do banco. |
| `GET` | `/api/admin/receita/{cnpj}` | Consulta dados cadastrais na BrasilAPI / ReceitaWS. |
| `GET` | `/api/admin/logs?limit=100` | Retorna o histórico de auditoria de acessos e downloads. |
| `GET` | `/api/admin/releases?force=false` | Exibe o status das últimas releases dos repositórios permitidos. |
| `POST` | `/api/admin/cache/prune` | Remove assets antigos em disco excedendo `MAX_CACHED_ASSETS_PER_REPO`. |
