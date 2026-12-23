from typing import Any
import httpx

from .db import clean_cnpj


async def lookup_cnpj_receita(cnpj: str) -> dict[str, Any]:
    """Consulta dados cadastrais do CNPJ na Receita (BrasilAPI com fallback ReceitaWS)."""
    c = clean_cnpj(cnpj)
    if len(c) != 14:
        return {}

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        # 1) BrasilAPI (rapida e sem limite agressivo)
        try:
            r = await client.get(f"https://brasilapi.com.br/api/cnpj/v1/{c}")
            if r.status_code == 200:
                d = r.json()
                return {
                    "razao_social": (d.get("razao_social") or "").strip(),
                    "nome_fantasia": (d.get("nome_fantasia") or "").strip(),
                    "municipio": (d.get("municipio") or "").strip(),
                    "uf": (d.get("uf") or "").strip(),
                    "situacao_receita": (d.get("descricao_situacao_cadastral") or "").strip(),
                    "fonte": "BrasilAPI",
                }
        except Exception:
            pass

        # 2) Fallback: ReceitaWS
        try:
            r = await client.get(f"https://www.receitaws.com.br/v1/cnpj/{c}")
            if r.status_code == 200:
                d = r.json()
                if d.get("status") != "ERROR":
                    return {
                        "razao_social": (d.get("nome") or "").strip(),
                        "nome_fantasia": (d.get("fantasia") or "").strip(),
                        "municipio": (d.get("municipio") or "").strip(),
                        "uf": (d.get("uf") or "").strip(),
                        "situacao_receita": (d.get("situacao") or "").strip(),
                        "fonte": "ReceitaWS",
                    }
        except Exception:
            pass

    return {}
