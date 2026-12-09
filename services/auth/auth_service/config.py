from __future__ import annotations

from dataclasses import dataclass

from common.settings import env_int, env_str, load_jwt_secret


@dataclass
class Settings:
    database_url: str = "sqlite:///./auth.db"
    jwt_secret: str = "dev-only-insecure-secret-change-me-0123456789"
    token_ttl_seconds: int = 3600
    password_iterations: int = 310_000
    admin_email: str = ""
    admin_password: str = ""
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=env_str("DATABASE_URL", "sqlite:///./auth.db"),
            jwt_secret=load_jwt_secret(),
            token_ttl_seconds=env_int("TOKEN_TTL_SECONDS", 3600),
            password_iterations=env_int("PASSWORD_ITERATIONS", 310_000),
            admin_email=env_str("ADMIN_EMAIL", ""),
            admin_password=env_str("ADMIN_PASSWORD", ""),
            log_level=env_str("LOG_LEVEL", "INFO"),
        )
