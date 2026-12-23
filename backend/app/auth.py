import hashlib
import hmac
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import Cookie, Header, HTTPException

from .config import settings
from .db import clean_cnpj, get_client_by_cnpj, get_client_by_key

COOKIE_NAME = "melinux_hub_session"
SESSION_TTL_SEC = 12 * 3600

# Rate limiter em memoria por (escopo, ip)
_rate_buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def clear_rate_limits() -> None:
    _rate_buckets.clear()


def check_rate_limit(scope: str, key: str, max_requests: int, window_sec: int) -> None:
    """Limita requisicoes por chave dentro de uma janela deslizante."""
    if max_requests <= 0 or window_sec <= 0:
        return
    now = time.monotonic()
    bucket = _rate_buckets[(scope, key or "unknown")]
    cutoff = now - window_sec
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= max_requests:
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas em sequencia. Aguarde alguns instantes e tente novamente.",
        )
    bucket.append(now)


def create_session_token(username: str) -> str:
    exp = int(time.time()) + SESSION_TTL_SEC
    payload = f"{username}:{exp}"
    sig = hmac.new(settings.SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_session_token(token: str | None) -> str | None:
    if not token:
        return None
    parts = token.split(":")
    if len(parts) != 3:
        return None
    username, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return None
    if exp < int(time.time()):
        return None
    expected = hmac.new(settings.SESSION_SECRET.encode(), f"{username}:{exp_str}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return username


def require_admin(session_cookie: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> str:
    user = verify_session_token(session_cookie)
    if not user:
        raise HTTPException(status_code=401, detail="Sessao administrativa invalida ou expirada.")
    return user


def extract_bearer_or_key(authorization: str | None, x_otma_key: str | None) -> str:
    if x_otma_key:
        return x_otma_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def require_active_client(
    authorization: str | None = Header(default=None),
    x_otma_key: str | None = Header(default=None),
    x_otma_cnpj: str | None = Header(default=None),
) -> dict[str, Any]:
    """Autentica o servidor do cliente por api_key individual (Bearer ou X-Otma-Key).

    Por seguranca, autenticacao apenas por CNPJ fica desabilitada por padrao
    (controlada por settings.ALLOW_CNPJ_ONLY_AUTH). Se X-Otma-Cnpj for enviado
    junto com a api_key, valida que ambos pertencem ao mesmo cliente.
    """
    token = extract_bearer_or_key(authorization, x_otma_key)

    client = None
    if token:
        client = get_client_by_key(token)
        if not client and settings.ALLOW_CNPJ_ONLY_AUTH and len(clean_cnpj(token)) == 14:
            client = get_client_by_cnpj(token)
    elif x_otma_cnpj and settings.ALLOW_CNPJ_ONLY_AUTH:
        client = get_client_by_cnpj(x_otma_cnpj)

    if not client:
        raise HTTPException(status_code=401, detail="Cliente nao autenticado. Informe uma chave valida.")

    if x_otma_cnpj:
        cnpj_header = clean_cnpj(x_otma_cnpj)
        if cnpj_header and cnpj_header != client["cnpj"]:
            raise HTTPException(status_code=401, detail="CNPJ informado nao corresponde a chave autenticada.")

    if not client.get("ativo"):
        raise HTTPException(status_code=403, detail="Acesso bloqueado pela Otma Solucoes. Contate o suporte.")
    return client
