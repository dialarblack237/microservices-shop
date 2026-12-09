import pytest

from conftest import auth, product_payload


def test_health_ready_metrics(client):
    assert client.get("/health").json()["service"] == "catalog"
    assert client.get("/ready").status_code == 200
    assert "http_requests_total" in client.get("/metrics").text


def test_list_is_public_and_seeded(client):
    r = client.get("/products")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and len(body["items"]) == 3 and body["limit"] == 20


def test_list_pagination(client):
    body = client.get("/products", params={"limit": 2, "offset": 2}).json()
    assert body["total"] == 3 and len(body["items"]) == 1


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_list_pagination_bounds(client, params):
    assert client.get("/products", params=params).status_code == 422


def test_search_by_name_case_insensitive(client):
    items = client.get("/products", params={"q": "MUG"}).json()["items"]
    assert [i["sku"] for i in items] == ["MUG-001"]


def test_in_stock_filter(client, admin):
    pid = client.post("/products", json=product_payload(stock=0), headers=admin).json()["id"]
    ids = [i["id"] for i in client.get("/products", params={"in_stock": True}).json()["items"]]
    assert pid not in ids


def test_get_product_and_404(client):
    assert client.get("/products/1").json()["sku"] == "MUG-001"
    assert client.get("/products/999").status_code == 404


def test_admin_creates_product(client, admin):
    r = client.post("/products", json=product_payload(), headers=admin)
    assert r.status_code == 201
    assert r.json()["sku"] == "NEW-1" and r.json()["stock"] == 5
    assert client.get(f"/products/{r.json()['id']}").status_code == 200


def test_create_requires_auth(client):
    assert client.post("/products", json=product_payload()).status_code == 401


def test_create_forbidden_for_user_and_service(client):
    assert client.post("/products", json=product_payload(), headers=auth("user")).status_code == 403
    assert client.post("/products", json=product_payload(), headers=auth("service")).status_code == 403


def test_create_duplicate_sku_conflict(client, admin):
    assert client.post("/products", json=product_payload(sku="MUG-001"), headers=admin).status_code == 409


@pytest.mark.parametrize("over", [
    {"price_cents": -1}, {"stock": -1}, {"name": ""}, {"sku": "bad sku!"}, {"price_cents": "abc"},
])
def test_create_validation(client, admin, over):
    assert client.post("/products", json=product_payload(**over), headers=admin).status_code == 422


def test_patch_product(client, admin):
    r = client.patch("/products/1", json={"price_cents": 1500}, headers=admin)
    assert r.status_code == 200 and r.json()["price_cents"] == 1500 and r.json()["name"] == "Ceramic Mug"


def test_patch_forbidden_for_user_and_null_rejected(client, admin):
    assert client.patch("/products/1", json={"stock": 1}, headers=auth("user")).status_code == 403
    assert client.patch("/products/1", json={"name": None}, headers=admin).status_code == 422


def test_patch_unknown_404_and_sku_conflict(client, admin):
    assert client.patch("/products/999", json={"stock": 1}, headers=admin).status_code == 404
    assert client.patch("/products/1", json={"sku": "TSH-002"}, headers=admin).status_code == 409


def test_put_replaces_product(client, admin):
    r = client.put("/products/1", json=product_payload(sku="MUG-001"), headers=admin)
    assert r.status_code == 200 and r.json()["name"] == "Widget"
    assert client.put("/products/1", json=product_payload(), headers=auth("user")).status_code == 403
    assert client.put("/products/999", json=product_payload(), headers=admin).status_code == 404


def test_delete_product(client, admin):
    assert client.delete("/products/3", headers=auth("user")).status_code == 403
    assert client.delete("/products/3", headers=admin).status_code == 204
    assert client.get("/products/3").status_code == 404
    assert client.delete("/products/3", headers=admin).status_code == 404
