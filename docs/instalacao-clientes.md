# Instalação nos Clientes

O processo de 1ª instalação nos servidores Linux dos clientes é reduzido a **um único comando**, sem precisar copiar tokens do GitHub.

---

## 1ª Instalação (Servidor Novo)

Execute no servidor Linux do cliente:

```bash
curl -fsSL https://updates.otmasolucoes.com.br/install.sh | sudo bash
```

### O que o script faz automaticamente

1. Solicita o **CNPJ** (14 dígitos) da empresa — ou usa `MELINUX_CNPJ` se já estiver exportado.
2. Chama `POST /api/v1/bootstrap` na VPS da Otma.
3. Cadastra o cliente no banco SQLite consultando os dados cadastrais na **Receita** (BrasilAPI com fallback ReceitaWS).
4. Grava as credenciais exclusivas do cliente com permissão restrita (`chmod 600`):
   - `/home/util/melinux/otma.env`
   - `/home/util/melinux/github.token` *(contém a `api_key` da Otma, nunca o token do GitHub)*
5. Baixa em **streaming** a última release do `melinux-ubuntu18.tar.gz` e **valida automaticamente o hash `SHA-256`** com `melinux-ubuntu18.sha256` (quando disponível na release).
6. Baixa e instala o binário `/usr/local/bin/melinux-printd` (`chmod 755`).

---

## Instalação Não-Interativa (Automação)

Você pode passar o CNPJ (e o diretório de destino, se desejar) via variáveis de ambiente:

```bash
curl -fsSL https://updates.otmasolucoes.com.br/install.sh \
  | sudo MELINUX_CNPJ=11222333000181 MELINUX_DEST_DIR=/home/util/melinux bash
```

---

## Reinstalação em Cliente Já Cadastrado

Por segurança (`ALLOW_BOOTSTRAP_REISSUE=false`), o endpoint `/api/v1/bootstrap` não devolve a `api_key` para um CNPJ já existente sem comprovação da chave.

- **No mesmo servidor:** o `install.sh` lê automaticamente `MELINUX_OTMA_KEY` de `/home/util/melinux/otma.env` e envia no header `X-Otma-Key`.
- **Em um servidor novo do mesmo cliente:** copie a chave do cliente no painel administrativo e execute:

```bash
curl -fsSL https://updates.otmasolucoes.com.br/install.sh \
  | sudo MELINUX_CNPJ=11222333000181 MELINUX_OTMA_KEY=otma_sua_chave_aqui bash
```

!!! info "Rotação de Chave"
    Caso suspeite de vazamento da chave de um cliente, clique em **Girar** no painel administrativo. A chave antiga deixa de funcionar imediatamente.
