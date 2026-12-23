import pytest
import os
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app import app
from backend.commerce import advance_order, haversine_km, travel_minutes
from backend.db import Base, get_session
from backend.models import Dish, Order, Restaurant, User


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
    order = api.post("/api/orders")
    assert order.status_code == 200
    assert order.json()["total"] == 360
    foreign_order = api.get(f"/api/orders/{order.json()['order_id']}", headers={"Authorization": f"Bearer {other_token}"})
    assert foreign_order.status_code == 404


def test_lifecycle_advances_once_through_terminal_state():
    order = Order(user_id=1, status="PLACED", total=1, delivery_address="test")
    assert [advance_order(order) or order.status for _ in range(5)] == [True, True, True, True, False]
    assert order.status == "DELIVERED"
