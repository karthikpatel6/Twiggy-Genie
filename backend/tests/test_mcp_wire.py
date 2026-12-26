"""One protocol-level Streamable HTTP client check using an in-process ASGI transport."""
import os

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.app as api
from backend.db import Base
from backend.models import Dish, Restaurant


@pytest.mark.asyncio
async def test_streamable_http_mcp_auth_and_search(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(api, "engine", engine)
    monkeypatch.setattr(api, "SessionLocal", factory)
    monkeypatch.setenv("TWIGGY_DISABLE_SIMULATOR", "1")

    Base.metadata.create_all(engine)
    session = factory()
    session.add(Restaurant(id="R001", name="Protocol Kitchen", city="Pune", cuisine="Indian", description="",
                           latitude=18.52, longitude=73.85, rating=4.8, open_hours="", is_open=True, price_band=2))
    session.add(Dish(id="D0001", restaurant_id="R001", name="Plain Dosa", veg_type="veg", jain_friendly=True,
                     spice_level=2, allergens=[], price=180, prep_minutes=10, rating=4.7))
    session.commit()
    session.close()

    async with api.app.router.lifespan_context(api.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://localhost") as api_client:
            token_response = await api_client.post("/api/eval/token", json={
                "diet": "veg", "allergens": [], "city": "Pune", "budget": 500,
            })
            token = token_response.json()["token"]
            mcp_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://localhost",
                                         headers={"Authorization": f"Bearer {token}"})
            async with mcp_http:
                async with streamable_http_client("http://localhost/mcp/", http_client=mcp_http) as (read, write, _):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        tools = await client.list_tools()
                        names = {tool.name for tool in tools.tools}
                        assert {"search_restaurants", "preview_order", "place_order", "cancel_order"} <= names
                        assert all(tool.outputSchema for tool in tools.tools)
                        result = await client.call_tool("search_restaurants", {"vegetarian": True})
                        assert not result.isError
                        assert "Protocol Kitchen" in str(result.content)

            unauthenticated = httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://localhost")
            async with unauthenticated:
                async with streamable_http_client("http://localhost/mcp/", http_client=unauthenticated) as (read, write, _):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        denied = await client.call_tool("search_restaurants", {})
                        assert denied.isError
    Base.metadata.drop_all(engine)
    engine.dispose()
