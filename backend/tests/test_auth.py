import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app import app
from backend.db import Base, get_session


@pytest.fixture
def client():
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
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_eval_token_creates_fresh_user_and_token_reads_profile(client):
    request = {"diet": "veg", "allergens": ["Peanut"], "city": "Pune", "budget": 500}
    first = client.post("/api/eval/token", json=request)
    second = client.post("/api/eval/token", json=request)
    assert first.status_code == second.status_code == 200
    assert first.json()["token"] != second.json()["token"]
    profile = client.get("/api/profile", headers={"Authorization": f"Bearer {first.json()['token']}"})
    assert profile.status_code == 200
    assert profile.json()["allergens"] == ["peanut"]
    assert profile.json()["city"] == "Pune"


def test_signup_login_and_profile_isolation(client):
    one = client.post("/api/auth/signup", json={"email": "a@example.com", "password": "a-long-password",
                    "diet": "veg", "allergens": [], "city": "Delhi", "budget": 400})
    two = client.post("/api/auth/signup", json={"email": "b@example.com", "password": "another-password",
                    "diet": "jain", "allergens": ["dairy"], "city": "Mumbai", "budget": 600})
    assert one.status_code == two.status_code == 200
    assert client.post("/api/auth/login", json={"email": "a@example.com", "password": "a-long-password"}).status_code == 200
    assert client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong-password"}).status_code == 401
    first_profile = client.get("/api/profile", headers={"Authorization": f"Bearer {one.json()['token']}"}).json()
    second_profile = client.get("/api/profile", headers={"Authorization": f"Bearer {two.json()['token']}"}).json()
    assert first_profile["city"] == "Delhi" and second_profile["city"] == "Mumbai"
    updated = client.patch("/api/profile", headers={"Authorization": f"Bearer {one.json()['token']}"},
                           json={"diet": "nonveg", "allergens": [], "city": "Chennai", "budget": 300})
    assert updated.status_code == 200
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {two.json()['token']}"}).json()["city"] == "Mumbai"


def test_missing_and_invalid_tokens_are_rejected(client):
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/profile", headers={"Authorization": "Bearer fake"}).status_code == 401
