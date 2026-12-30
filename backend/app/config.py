import os
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "s", "on")


class Settings:
    PUBLIC_URL: str = os.getenv("PUBLIC_URL", "http://localhost:8090").rstrip("/")
    ADMIN_USER: str = os.getenv("ADMIN_USER", "admin")
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "admin123")
    SESSION_SECRET: str = os.getenv("SESSION_SECRET", "dev-secret-change-in-production")
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "").strip()
    GITHUB_ISSUES_TOKEN: str = os.getenv("GITHUB_ISSUES_TOKEN", "").strip()
    GITHUB_ISSUES_REPO: str = os.getenv("GITHUB_ISSUES_REPO", "melinux").strip()
    GITHUB_ORG: str = os.getenv("GITHUB_ORG", "otmasolucoes").strip()
    MELINUX_FTP_USER: str = os.getenv("MELINUX_FTP_USER", "").strip()
    MELINUX_FTP_PASS: str = os.getenv("MELINUX_FTP_PASS", "").strip()
    ALLOWED_REPOS: set[str] = {
        r.strip()
        for r in os.getenv("ALLOWED_REPOS", "melinux,melinux-print,melinux-updates").split(",")
        if r.strip()
    }
    TELEMETRY_ENABLED: bool = _env_bool("TELEMETRY_ENABLED", True)
    TELEMETRY_AUTO_ISSUE: bool = _env_bool("TELEMETRY_AUTO_ISSUE", True)
    TELEMETRY_RATE_LIMIT_MAX: int = int(os.getenv("TELEMETRY_RATE_LIMIT_MAX", "60"))
    TELEMETRY_RATE_LIMIT_WINDOW_SEC: int = int(os.getenv("TELEMETRY_RATE_LIMIT_WINDOW_SEC", "300"))
    TELEMETRY_COMMENT_COOLDOWN_SEC: int = int(os.getenv("TELEMETRY_COMMENT_COOLDOWN_SEC", "3600"))
    AUTO_APPROVE_NEW_CLIENTS: bool = _env_bool("AUTO_APPROVE_NEW_CLIENTS", True)
    ALLOW_CNPJ_ONLY_AUTH: bool = _env_bool("ALLOW_CNPJ_ONLY_AUTH", False)
    ALLOW_BOOTSTRAP_REISSUE: bool = _env_bool("ALLOW_BOOTSTRAP_REISSUE", False)
    RELEASE_CACHE_TTL: int = int(os.getenv("RELEASE_CACHE_TTL", "300"))
    MAX_CACHED_ASSETS_PER_REPO: int = int(os.getenv("MAX_CACHED_ASSETS_PER_REPO", "10"))
    LOGIN_RATE_LIMIT_MAX: int = int(os.getenv("LOGIN_RATE_LIMIT_MAX", "10"))
    LOGIN_RATE_LIMIT_WINDOW_SEC: int = int(os.getenv("LOGIN_RATE_LIMIT_WINDOW_SEC", "300"))
    BOOTSTRAP_RATE_LIMIT_MAX: int = int(os.getenv("BOOTSTRAP_RATE_LIMIT_MAX", "20"))
    BOOTSTRAP_RATE_LIMIT_WINDOW_SEC: int = int(os.getenv("BOOTSTRAP_RATE_LIMIT_WINDOW_SEC", "60"))
    DATA_DIR: Path = Path(os.getenv("DATA_DIR", "/app/data"))
    STATIC_DIR: Path = Path(os.getenv("STATIC_DIR", "/app/static"))

    @property
    def db_path(self) -> Path:
        return self.DATA_DIR / "hub.db"

    @property
    def cache_dir(self) -> Path:
        return self.DATA_DIR / "cache"

    @property
    def is_https(self) -> bool:
        return self.PUBLIC_URL.lower().startswith("https://")

    @property
    def github_issues_token(self) -> str:
        return (self.GITHUB_ISSUES_TOKEN or self.GITHUB_TOKEN).strip()


settings = Settings()
