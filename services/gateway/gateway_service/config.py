from __future__ import annotations

from dataclasses import dataclass

from common.settings import env_bool, env_float, env_int, env_str, load_jwt_secret


@dataclass
class Settings:
    jwt_secret: str = "dev-only-insecure-secret-change-me-0123456789"
    auth_url: str = "http://auth:8000"
    catalog_url: str = "http://catalog:8000"
    orders_url: str = "http://orders:8000"
    upstream_timeout: float = 5.0
    health_timeout: float = 1.5
    rate_limit_capacity: int = 100          # burst size per client
    rate_limit_per_second: float = 20.0     # sustained refill rate per client
    breaker_failure_threshold: int = 5
    breaker_reset_seconds: float = 30.0
    max_body_bytes: int = 1_000_000
    trust_proxy: bool = False               # honour X-Forwarded-For for client identity
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            jwt_secret=load_jwt_secret(),
            auth_url=env_str("AUTH_URL", "http://auth:8000"),
            catalog_url=env_str("CATALOG_URL", "http://catalog:8000"),
            orders_url=env_str("ORDERS_URL", "http://orders:8000"),
            upstream_timeout=env_float("UPSTREAM_TIMEOUT", 5.0),
            health_timeout=env_float("HEALTH_TIMEOUT", 1.5),
            rate_limit_capacity=env_int("RATE_LIMIT_CAPACITY", 100),
            rate_limit_per_second=env_float("RATE_LIMIT_PER_SECOND", 20.0),
            breaker_failure_threshold=env_int("BREAKER_FAILURE_THRESHOLD", 5),
            breaker_reset_seconds=env_float("BREAKER_RESET_SECONDS", 30.0),
            max_body_bytes=env_int("MAX_BODY_BYTES", 1_000_000),
            trust_proxy=env_bool("TRUST_PROXY", False),
            log_level=env_str("LOG_LEVEL", "INFO"),
        )

    def upstream_urls(self) -> dict[str, str]:
        return {"auth": self.auth_url, "catalog": self.catalog_url, "orders": self.orders_url}
