import pytest
import os
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app import app
from backend.commerce import advance_order, haversine_km, travel_minutes
from backend.db import Base, get_session
from backend.models import Confirmation, Dish, Order, Restaurant, User
from datetime import datetime, timedelta, timezone
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage


@pytest.fixture
def client():
    os.environ["TWIGGY_DISABLE_SIMULATOR"] = "1"
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = override_session
    session = factory()
    session.add_all([
        Restaurant(id="R001", name="Open Kitchen", city="Pune", cuisine="Indian", description="", latitude=18.52,
                   longitude=73.85, rating=4.5, open_hours="10:00-23:00", is_open=True, price_band=2),
        Restaurant(id="R002", name="Closed Kitchen", city="Pune", cuisine="Indian", description="", latitude=18.53,
                   longitude=73.86, rating=4.0, open_hours="10:00-23:00", is_open=False, price_band=2),
        Restaurant(id="R003", name="Other City", city="Mumbai", cuisine="Indian", description="", latitude=19.07,
                   longitude=72.87, rating=4.0, open_hours="10:00-23:00", is_open=True, price_band=2),
        Dish(id="D0001", restaurant_id="R001", name="Dosa", veg_type="veg", jain_friendly=True,
             spice_level=2, allergens=[], price=180, prep_minutes=10, rating=4.5),
        Dish(id="D0002", restaurant_id="R002", name="Rice", veg_type="veg", jain_friendly=True,
             spice_level=1, allergens=[], price=100, prep_minutes=5, rating=4.2),
    ])
    one = User(diet="veg", allergens=[], city="Pune", address="Pune home", latitude=18.5204, longitude=73.8567)
    two = User(diet="veg", allergens=[], city="Pune", address="Other home")
    session.add_all([one, two])
    session.flush()
    from backend.auth import issue_token
    token_one, token_two = issue_token(session, one), issue_token(session, two)
    session.commit()
    session.close()
    with TestClient(app) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {token_one}"})
        yield test_client, token_one, token_two
    app.dependency_overrides.clear()
    os.environ.pop("TWIGGY_DISABLE_SIMULATOR", None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_eta_haversine_and_city_default():
    assert haversine_km(0, 0, 0, 1) == pytest.approx(111.19, abs=0.2)
    user = User(diet="veg", allergens=[], city="Pune")
    restaurant = Restaurant(id="R001", name="test", city="Pune", cuisine="test", latitude=18.52,
                            longitude=73.85, rating=4, open_hours="", is_open=True, price_band=1)
    assert travel_minutes(user, restaurant) > 0


def test_search_filters_and_closed_restaurant_rejection(client):
    api, token, _ = client
    result = api.get("/api/restaurants?cuisine=Indian&max_price=200&max_eta=30").json()["restaurants"]
    assert [r["id"] for r in result] == ["R001"]
    closed = api.post("/api/cart/items", json={"dish_id": "D0002", "quantity": 1})
    assert closed.status_code == 409


def test_cart_and_order_are_isolated_by_user(client):
    api, _, other_token = client
    assert api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2}).status_code == 200
    other = api.get("/api/cart", headers={"Authorization": f"Bearer {other_token}"})
    assert other.json()["items"] == []
    preview = api.post("/api/orders/preview")
    assert preview.status_code == 200
    order = api.post("/api/orders", json={"confirmation_id": preview.json()["confirmation_id"]})
    assert order.status_code == 200
    assert order.json()["total"] == 360
    foreign_order = api.get(f"/api/orders/{order.json()['order_id']}", headers={"Authorization": f"Bearer {other_token}"})
    assert foreign_order.status_code == 404


def test_lifecycle_advances_once_through_terminal_state():
    order = Order(user_id=1, status="PLACED", total=1, delivery_address="test")
    assert [advance_order(order) for _ in range(5)] == [True, True, True, True, False]
    assert order.status == "DELIVERED"


def test_confirmation_required_expiry_reuse_user_and_cart_binding(client):
    api, token, other_token = client
    api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1})
    assert api.post("/api/orders", json={"confirmation_id": "missing"}).status_code == 409
    preview = api.post("/api/orders/preview").json()
    confirmation_id = preview["confirmation_id"]
    other = api.post("/api/orders", headers={"Authorization": f"Bearer {other_token}"},
                     json={"confirmation_id": confirmation_id})
    assert other.json()["detail"]["code"] == "wrong_user"
    preview2 = api.post("/api/orders/preview").json()
    api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1})
    changed = api.post("/api/orders", json={"confirmation_id": preview2["confirmation_id"]})
    assert changed.json()["detail"]["code"] == "cart_changed"
    expired_preview = api.post("/api/orders/preview").json()
    from backend.db import get_session
    override = app.dependency_overrides[get_session]
    session = next(override())
    row = session.get(Confirmation, expired_preview["confirmation_id"])
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    session.commit()
    session.close()
    expired = api.post("/api/orders", json={"confirmation_id": expired_preview["confirmation_id"]})
    assert expired.json()["detail"]["code"] == "confirmation_expired"


def test_confirmation_consumed_atomically_and_cannot_be_reused(client):
    api, _, _ = client
    api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1})
    confirmation_id = api.post("/api/orders/preview").json()["confirmation_id"]
    placed = api.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert placed.status_code == 200
    reused = api.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert reused.json()["detail"]["code"] == "confirmation_used"


def test_chat_sse_forwards_model_chunks_as_they_arrive(client, monkeypatch):
    api_client, token, _ = client
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeGraph:
        async def astream(self, *_args, **_kwargs):
            yield "messages", (AIMessageChunk(content="First "), {"langgraph_node": "assistant"})
            yield "updates", {"assistant": {"messages": [AIMessage(content="", tool_calls=[{
                "id": "call-1", "name": "get_menu", "args": {"restaurant_id": "R001"}, "type": "tool_call",
            }])]}}
            yield "messages", (AIMessageChunk(content="chunk"), {"langgraph_node": "assistant"})
            yield "values", {"messages": [HumanMessage(content="menu"), AIMessage(content="First chunk")]}

    async def fake_build(_token):
        return FakeGraph(), []

    monkeypatch.setattr("backend.app.build_genie", fake_build)
    response = api_client.post("/api/chat/stream", headers={"Authorization": f"Bearer {token}"},
                               json={"message": "show menu"})
    assert response.status_code == 200
    assert "event: token\ndata: {\"text\": \"First \"}" in response.text
    assert "event: tool\ndata:" in response.text and "get_menu" in response.text
    assert "event: token\ndata: {\"text\": \"chunk\"}" in response.text
    assert "event: done\ndata:" in response.text


def test_end_to_end_signup_address_cart_preview_confirm_track(client):
    api_client, _, _ = client
    signup = api_client.post("/api/auth/signup", json={
        "email": "flow@example.com", "password": "flow-password-123", "diet": "veg",
        "allergens": [], "city": "Pune", "budget": 500,
    })
    assert signup.status_code == 200
    headers = {"Authorization": f"Bearer {signup.json()['token']}"}
    address = api_client.put("/api/profile/address", headers=headers,
                             json={"address": "12 Test Road, Pune", "latitude": None, "longitude": None})
    assert address.status_code == 200 and address.json()["address"] == "12 Test Road, Pune"
    added = api_client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 2})
    assert added.status_code == 200 and added.json()["total"] == 360
    preview = api_client.post("/api/orders/preview", headers=headers)
    assert preview.status_code == 200 and preview.json()["cart"]["total"] == 360
    placed = api_client.post("/api/orders", headers=headers,
                             json={"confirmation_id": preview.json()["confirmation_id"]})
    assert placed.status_code == 200 and placed.json()["status"] == "PLACED"
    tracked = api_client.get(f"/api/orders/{placed.json()['order_id']}", headers=headers)
    assert tracked.status_code == 200 and tracked.json()["status"] == "PLACED"
