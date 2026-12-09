"""Gateway route table: public prefix -> upstream service."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    prefix: str                       # public path prefix, e.g. /api/products
    upstream: str                     # key in Settings.upstream_urls()
    upstream_prefix: str              # path prefix on the upstream, e.g. /products
    public_methods: frozenset[str] = frozenset()                       # no token needed for these methods
    public_endpoints: frozenset[tuple[str, str]] = frozenset()         # (method, exact public path)

    def matches(self, path: str) -> bool:
        return path == self.prefix or path.startswith(self.prefix + "/")

    def upstream_path(self, path: str) -> str:
        return (self.upstream_prefix + path[len(self.prefix):]) or "/"

    def is_public(self, method: str, path: str) -> bool:
        return method in self.public_methods or (method, path.rstrip("/")) in self.public_endpoints


ROUTES: tuple[Route, ...] = (
    Route("/api/auth", "auth", "",
          public_endpoints=frozenset({("POST", "/api/auth/register"), ("POST", "/api/auth/login")})),
    Route("/api/products", "catalog", "/products", public_methods=frozenset({"GET", "HEAD", "OPTIONS"})),
    Route("/api/orders", "orders", "/orders"),
)


def match_route(path: str, routes: tuple[Route, ...] = ROUTES) -> Route | None:
    best: Route | None = None
    for route in routes:
        if route.matches(path) and (best is None or len(route.prefix) > len(best.prefix)):
            best = route
    return best


def has_dot_segments(path: str) -> bool:
    return any(seg in (".", "..") for seg in path.split("/"))
