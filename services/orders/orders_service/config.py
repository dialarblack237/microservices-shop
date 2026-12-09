from __future__ import annotations

from dataclasses import dataclass

from common.settings import env_float, env_str, load_jwt_secret


@dataclass
class Settings:
    database_url: str = "sqlite:///./orders.db"
    jwt_secret: str = "dev-only-insecure-secret-change-me-0123456789"
    catalog_url: str = "http://catalog:8000"
    catalog_timeout: float = 3.0
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=env_str("DATABASE_URL", "sqlite:///./orders.db"),
            jwt_secret=load_jwt_secret(),
            catalog_url=env_str("CATALOG_URL", "http://catalog:8000"),
            catalog_timeout=env_float("CATALOG_TIMEOUT", 3.0),
            log_level=env_str("LOG_LEVEL", "INFO"),
        )
