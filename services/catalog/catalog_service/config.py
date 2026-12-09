from __future__ import annotations

from dataclasses import dataclass

from common.settings import env_bool, env_str, load_jwt_secret


@dataclass
class Settings:
    database_url: str = "sqlite:///./catalog.db"
    jwt_secret: str = "dev-only-insecure-secret-change-me-0123456789"
    seed_demo_data: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=env_str("DATABASE_URL", "sqlite:///./catalog.db"),
            jwt_secret=load_jwt_secret(),
            seed_demo_data=env_bool("SEED_DEMO_DATA", False),
            log_level=env_str("LOG_LEVEL", "INFO"),
        )
