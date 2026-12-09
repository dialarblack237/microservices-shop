"""HTTP client for the catalog service's internal stock API."""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from common.context import get_request_id
from common.security import ROLE_SERVICE, create_token


class CatalogError(Exception):
    """Base class for catalog call failures."""


class CatalogRejected(CatalogError):
    """Catalog answered with a business error (unknown product, insufficient stock)."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class CatalogUnavailable(CatalogError):
    """Network error, timeout or 5xx from catalog."""


@dataclass(frozen=True)
class ReservedLine:
    reservation_id: str
    product_id: int
    product_name: str
    unit_price_cents: int
    quantity: int


class CatalogClient:
    def __init__(self, base_url: str, secret: str, timeout: float = 3.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._secret = secret
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)

    def _headers(self) -> dict[str, str]:
        token = create_token(self._secret, "orders-service", "orders@internal", ROLE_SERVICE, ttl_seconds=60)
        return {"Authorization": f"Bearer {token}", "X-Request-ID": get_request_id()}

    async def _post(self, url: str, json: dict | None = None) -> httpx.Response:
        try:
            resp = await self._client.post(url, json=json, headers=self._headers())
        except httpx.HTTPError as exc:
            raise CatalogUnavailable(f"catalog unreachable: {type(exc).__name__}") from exc
        if resp.status_code >= 500:
            raise CatalogUnavailable(f"catalog returned {resp.status_code}")
        return resp

    @staticmethod
    def _detail(resp: httpx.Response) -> str:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        return str(detail) if detail else f"catalog returned {resp.status_code}"

    async def reserve(self, reservation_id: str, product_id: int, quantity: int) -> ReservedLine:
        resp = await self._post("/internal/reservations", {
            "reservation_id": reservation_id, "product_id": product_id, "quantity": quantity})
        if resp.status_code == 200:
            data = resp.json()
            return ReservedLine(reservation_id, data["product_id"], data["product_name"],
                                data["unit_price_cents"], data["quantity"])
        if resp.status_code in (404, 409, 422):
            raise CatalogRejected(resp.status_code, self._detail(resp))
        raise CatalogUnavailable(f"unexpected catalog status {resp.status_code}")

    async def release(self, reservation_id: str) -> None:
        """Release a reservation. A 404 means nothing was held, which is fine for compensation."""
        resp = await self._post(f"/internal/reservations/{reservation_id}/release")
        if resp.status_code not in (200, 404):
            raise CatalogUnavailable(f"unexpected catalog status {resp.status_code}")

    async def aclose(self) -> None:
        await self._client.aclose()
