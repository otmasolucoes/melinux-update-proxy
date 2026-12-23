# Melinux Update Proxy

![Melinux Update Proxy Banner](assets/hero-banner.jpg)

**Espelho/proxy centralizado e painel administrativo responsivo** desenvolvido pela **Otma Soluções** para distribuir o **1º download** e as **atualizações** dos repositórios privados do ecossistema **Melinux ERP** (`melinux`, `melinux-print` e `melinux-updates`) diretamente a partir da VPS da Otma.

!!! tip "Objetivo Principal"
    Eliminar completamente a presença do `GITHUB_TOKEN` nos servidores dos clientes, centralizando a autenticação por **CNPJ + chave individual (`api_key`)** com bloqueio, rotação de chave e auditoria em tempo real.

---

## Principais Recursos

| Recurso | Descrição |
| :--- | :--- |
| **Zero token do GitHub nos clientes** | O Fine-Grained PAT (`Contents: Read-only`) existe apenas no `.env` da VPS. |
| **Controle por CNPJ + Chave Individual** | Cada cliente recebe uma `api_key` exclusiva (`otma_...`), com bloqueio ou rotação imediata em 1 clique. |
| **Cadastro Automático via Receita** | No 1º download, basta informar o CNPJ — o proxy consulta razão social, fantasia, município/UF e situação cadastral (BrasilAPI + fallback ReceitaWS). |
| **Espelho GitHub Releases API** | Devolve o mesmo JSON (`tag_name`, `assets`, `browser_download_url`) apontando os downloads para a VPS, com cache local em disco. |
| **Instalação 1-Comando com SHA-256** | O script `/install.sh` baixa o Melinux e o `melinux-printd` em streaming e valida o checksum `SHA-256` automaticamente. |
| **Painel Web Responsivo** | Interface React + Tailwind com KPIs, gestão de clientes, consulta rápida na Receita, status das releases, limpeza de cache e auditoria de acessos. |

---

## Painel Administrativo

![Painel Administrativo Melinux Update Proxy](assets/dashboard-preview.jpg)

---

## Próximos Passos

- Entenda como os componentes conversam em [Arquitetura](arquitetura.md).
- Suba o serviço em produção seguindo o [Guia de Deploy (VPS)](instalacao-vps.md).
- Configure servidores de clientes com [Instalação nos Clientes](instalacao-clientes.md).
- Consulte todos os endpoints em [Referência da API](api.md).
