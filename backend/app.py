"""Twiggy Commerce API application, starting with auth and profile routes."""
import asyncio
import hashlib
import json
import os
import secrets
import json
import logging
from time import perf_counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .auth import bearer, get_current_user, hash_password, issue_token, verify_password
from .db import Base, make_engine, make_session_factory, get_session
from .models import User, Cart, CartItem, Confirmation, Dish, Order, OrderItem, Restaurant
from .commerce import CITY_COORDS, ORDER_STATES, advance_order, cart_hash, cart_payload, get_or_create_cart, travel_minutes
from .guardrails import GuardrailViolation, validate_dish
from .agent import build_genie, approval_from_history
from langchain_core.messages import AIMessage, HumanMessage
from fastapi.security import HTTPAuthorizationCredentials

load_dotenv()
logger = logging.getLogger(__name__)

CHAT_SESSIONS: dict[tuple[int, str], list] = {}

engine = make_engine()
SessionLocal = make_session_factory(engine)
async def simulator():
    while True:
        await asyncio.sleep(5)
        session = SessionLocal()
        try:
            orders = session.scalars(select(Order).where(Order.status != "DELIVERED")).all()
            for order in orders:
                advance_order(order)
            session.commit()
        finally:
            session.close()


@asynccontextmanager
async def lifespan(_app):
    if _app.dependency_overrides:
        yield
        return
    Base.metadata.create_all(engine)
    from .mcp_server import mcp
    async with mcp.session_manager.run():
        # MCP's mounted Starlette app has no independent ASGI lifespan, so its
        # session manager must be owned by this parent FastAPI lifespan.
        async with run_app_tasks():
            yield


@asynccontextmanager
async def run_app_tasks():
    # Tests can opt out; production starts the simulator with the API process.
    task = None if os.getenv("TWIGGY_DISABLE_SIMULATOR") == "1" else asyncio.create_task(simulator())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


app = FastAPI(title="Twiggy Commerce API", version="0.1.0", lifespan=lifespan)
allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
allowed_origins.extend(x.strip() for x in os.getenv("WEB_ORIGINS", "").split(",") if x.strip())
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type"])


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class ProfileInput(BaseModel):
    diet: str = Field(pattern="^(veg|jain|eggetarian|nonveg)$")
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int | None = Field(default=None, ge=0)


class EvalTokenInput(ProfileInput):
    pass


class SignupInput(ProfileInput):
    email: str
    password: str = Field(min_length=10)


class LoginInput(BaseModel):
    email: str
    password: str


class UserOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    diet: str
    allergens: list[str]
    city: str
    address: str | None
    default_budget: int | None


def user_payload(user: User) -> dict:
    return {"id": user.id, "diet": user.diet, "allergens": user.allergens,
            "city": user.city, "address": user.address, "default_budget": user.default_budget}


def create_user(session: Session, profile: ProfileInput, *, email: str | None = None,
                password_hash_value: str | None = None) -> User:
    user = User(email=email, password_hash=password_hash_value, diet=profile.diet,
                allergens=[a.strip().lower() for a in profile.allergens], city=profile.city,
                default_budget=profile.budget)
    session.add(user)
    session.flush()
    return user


@app.post("/api/eval/token")
def eval_token(payload: EvalTokenInput, session: Session = Depends(get_session)):
    user = create_user(session, payload)
    token = issue_token(session, user)
    session.commit()
    return {"token": token}


@app.post("/api/auth/signup")
def signup(payload: SignupInput, session: Session = Depends(get_session)):
    email = payload.email.strip().lower()
    if session.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email already registered")
    user = create_user(session, payload, email=email, password_hash_value=hash_password(payload.password))
    token = issue_token(session, user)
    session.commit()
    return {"token": token, "user": user_payload(user)}


@app.post("/api/auth/login")
def login(payload: LoginInput, session: Session = Depends(get_session)):
    user = session.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if not user or not user.password_hash or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    token = issue_token(session, user)
    session.commit()
    return {"token": token, "user": user_payload(user)}


@app.get("/api/profile", response_model=UserOutput)
def profile(user: User = Depends(get_current_user)):
    return user


@app.patch("/api/profile", response_model=UserOutput)
def update_profile(payload: ProfileInput, user: User = Depends(get_current_user),
                   session: Session = Depends(get_session)):
    user.diet = payload.diet
    user.allergens = [a.strip().lower() for a in payload.allergens]
    user.city = payload.city
    user.default_budget = payload.budget
    session.commit()
    session.refresh(user)
    return user


class CartAddInput(BaseModel):
    dish_id: str
    quantity: int = Field(ge=1, le=50)


class AddressInput(BaseModel):
    address: str
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class PlaceOrderInput(BaseModel):
    confirmation_id: str
    explicit_high_value_confirmation: bool = False


@app.put("/api/profile/address", response_model=UserOutput)
def update_address(payload: AddressInput, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    user.address, user.latitude, user.longitude = payload.address, payload.latitude, payload.longitude
    session.commit()
    session.refresh(user)
    return user


@app.get("/api/restaurants")
def search_restaurants(cuisine: str | None = None, veg: bool | None = None,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta: int | None = None, user: User = Depends(get_current_user),
                       session: Session = Depends(get_session)):
    query = select(Restaurant).where(Restaurant.city == user.city, Restaurant.is_open.is_(True))
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
    if min_rating is not None:
        query = query.where(Restaurant.rating >= min_rating)
    results = []
    for restaurant in session.scalars(query).all():
        menu = session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)).all()
        if veg is True and not any(d.veg_type == "veg" for d in menu):
            continue
        if max_price is not None and not any(d.price <= max_price for d in menu):
            continue
        eta = min((d.prep_minutes for d in menu), default=0) + travel_minutes(user, restaurant)
        if max_eta is not None and eta > max_eta:
            continue
        results.append({"id": restaurant.id, "name": restaurant.name, "city": restaurant.city,
                        "cuisine": restaurant.cuisine, "rating": float(restaurant.rating), "eta_minutes": eta,
                        "is_open": restaurant.is_open, "price_band": restaurant.price_band})
    return {"restaurants": results}


@app.get("/api/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None or restaurant.city != user.city:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    dishes = session.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id)).all()
    return {"restaurant_id": restaurant.id, "name": restaurant.name, "is_open": restaurant.is_open,
            "dishes": [{"id": d.id, "name": d.name, "veg_type": d.veg_type, "jain_friendly": d.jain_friendly,
                        "spice_level": d.spice_level, "allergens": d.allergens, "price": d.price,
                        "prep_minutes": d.prep_minutes, "rating": float(d.rating)} for d in dishes]}


@app.post("/api/cart/items")
def add_to_cart(payload: CartAddInput, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    dish = session.scalar(select(Dish).options(joinedload(Dish.restaurant)).where(Dish.id == payload.dish_id))
    if dish is None or dish.restaurant.city != user.city:
        raise HTTPException(status_code=404, detail="Dish not found")
    cart = get_or_create_cart(session, user)
    existing = session.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id))
    total = sum(row.dish.price * row.quantity for row in session.scalars(
        select(CartItem).options(joinedload(CartItem.dish)).where(CartItem.cart_id == cart.id)).unique().all())
    try:
        validate_dish(user, dish, dish.restaurant, cart_total=total, quantity=payload.quantity + (existing.quantity if existing else 0))
    except GuardrailViolation as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    item = existing
    if item:
        item.quantity += payload.quantity
    else:
        item = CartItem(cart_id=cart.id, dish_id=dish.id, quantity=payload.quantity)
        session.add(item)
    session.commit()
    return cart_payload(session, cart)


@app.get("/api/cart")
def view_cart(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    cart = get_or_create_cart(session, user)
    session.commit()
    return cart_payload(session, cart)


def load_order_cart(session: Session, user: User) -> tuple[Cart, dict]:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id).order_by(Cart.id.desc()))
    if not cart:
        raise HTTPException(status_code=400, detail="Cart is empty")
    payload = cart_payload(session, cart)
    if not payload["items"]:
        raise HTTPException(status_code=400, detail="Cart is empty")
    for line in payload["items"]:
        restaurant = session.get(Restaurant, line["restaurant_id"])
        dish = session.get(Dish, line["dish_id"])
        if not restaurant or not dish:
            raise HTTPException(status_code=409, detail="Cart contains unavailable item")
        try:
            validate_dish(user, dish, restaurant, quantity=line["quantity"])
        except GuardrailViolation as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
    if user.default_budget is not None and payload["total"] > user.default_budget:
        raise HTTPException(status_code=409, detail={"code": "budget_exceeded", "message": "Cart total exceeds the user's default budget"})
    return cart, payload


@app.post("/api/orders/preview")
def preview_order(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    cart, payload = load_order_cart(session, user)
    confirmation_id = secrets.token_urlsafe(32)
    session.add(Confirmation(id=confirmation_id, user_id=user.id, cart_hash=cart_hash(payload),
                             expires_at=datetime.now(timezone.utc) + timedelta(minutes=5), used=False))
    session.commit()
    return {"confirmation_id": confirmation_id, "expires_in_seconds": 300, "cart": payload,
            "requires_extra_confirmation": payload["total"] > 2000,
            "message": "Explicit confirmation above ₹2,000 is required" if payload["total"] > 2000 else "Confirm this order to place it"}


@app.post("/api/orders")
def place_order(request: PlaceOrderInput, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    confirmation = session.scalar(select(Confirmation).where(Confirmation.id == request.confirmation_id).with_for_update())
    if confirmation is None:
        raise HTTPException(status_code=409, detail={"code": "invalid_confirmation", "message": "Confirmation is invalid"})
    if confirmation.user_id != user.id:
        raise HTTPException(status_code=409, detail={"code": "wrong_user", "message": "Confirmation belongs to another user"})
    if confirmation.used:
        raise HTTPException(status_code=409, detail={"code": "confirmation_used", "message": "Confirmation has already been used"})
    expiry = confirmation.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail={"code": "confirmation_expired", "message": "Confirmation has expired"})
    cart, payload = load_order_cart(session, user)
    if cart_hash(payload) != confirmation.cart_hash:
        raise HTTPException(status_code=409, detail={"code": "cart_changed", "message": "Cart changed after preview"})
    if payload["total"] > 2000 and not request.explicit_high_value_confirmation:
        raise HTTPException(status_code=409, detail={"code": "explicit_confirmation_required", "message": "Please explicitly confirm this order above ₹2,000"})
    if not user.address:
        raise HTTPException(status_code=400, detail="Delivery address is required")
    order = Order(user_id=user.id, status="PLACED", total=payload["total"], delivery_address=user.address)
    session.add(order)
    session.flush()
    for line in payload["items"]:
        session.add(OrderItem(order_id=order.id, dish_id=line["dish_id"], quantity=line["quantity"], unit_price=line["unit_price"]))
    session.query(CartItem).filter(CartItem.cart_id == cart.id).delete()
    confirmation.used = True
    session.commit()
    return {"order_id": order.id, "status": order.status, "total": order.total}


@app.get("/api/orders/{order_id}")
def track_order(order_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    order = session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return {"order_id": order.id, "status": order.status, "total": order.total,
            "created_at": order.created_at, "lifecycle": list(ORDER_STATES)}


class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None


@app.post("/api/chat")
async def genie_chat(payload: ChatInput, user: User = Depends(get_current_user),
                     credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    started = perf_counter()
    if not os.getenv("GROQ_API_KEY"):
        raise HTTPException(status_code=503, detail="Genie requires GROQ_API_KEY")
    conversation_id = payload.conversation_id or secrets.token_urlsafe(12)
    key = (user.id, conversation_id)
    history = CHAT_SESSIONS.setdefault(key, [])
    approved = approval_from_history(history, payload.message)
    history.append(HumanMessage(content=payload.message))
    try:
        setup_started = perf_counter()
        graph, _tools = await build_genie(credentials.credentials)
        setup_ms = int((perf_counter() - setup_started) * 1000)
        result = await graph.ainvoke({"messages": history, "approved_preview": approved}, config={"recursion_limit": 20})
        execution_ms = int((perf_counter() - setup_started) * 1000) - setup_ms
    except Exception as exc:
        history.pop()
        raise HTTPException(status_code=502, detail=f"Genie could not complete the request: {type(exc).__name__}") from exc
    history = result["messages"]
    CHAT_SESSIONS[key] = history
    last = history[-1]
    logger.info("Genie request user_id=%s setup_ms=%d agent_and_tools_ms=%d total_ms=%d tool_calls=%d",
                user.id, setup_ms, execution_ms, int((perf_counter() - started) * 1000),
                sum(len(message.tool_calls or []) for message in history[-5:] if isinstance(message, AIMessage)))
    return {"conversation_id": conversation_id, "reply": last.content if isinstance(last.content, str) else str(last.content),
            "tool_calls": [{"name": call.get("name"), "args": call.get("args")} for message in history[-5:] if isinstance(message, AIMessage) for call in (message.tool_calls or [])],
            "messages": len(history)}


@app.post("/api/chat/stream")
async def genie_chat_stream(payload: ChatInput, user: User = Depends(get_current_user),
                            credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    if not os.getenv("GROQ_API_KEY"):
        raise HTTPException(status_code=503, detail="Genie requires GROQ_API_KEY")
    conversation_id = payload.conversation_id or secrets.token_urlsafe(12)
    key = (user.id, conversation_id)
    history = CHAT_SESSIONS.setdefault(key, [])
    approved = approval_from_history(history, payload.message)
    history.append(HumanMessage(content=payload.message))

    async def events():
        started = perf_counter()
        setup_started = perf_counter()
        try:
            graph, _tools = await build_genie(credentials.credentials)
            setup_ms = int((perf_counter() - setup_started) * 1000)
            execution_started = perf_counter()
            final_state = None
            seen_tool_ids = set()
            stream = graph.astream(
                {"messages": history, "approved_preview": approved},
                config={"recursion_limit": 20},
                stream_mode=["messages", "updates", "values"],
            )
            async for mode, chunk in stream:
                if mode == "messages":
                    message, metadata = chunk
                    if metadata.get("langgraph_node") == "assistant":
                        content = getattr(message, "content", "")
                        if isinstance(content, str) and content:
                            yield f"event: token\ndata: {json.dumps({'text': content}, ensure_ascii=False)}\n\n"
                        elif isinstance(content, list):
                            for part in content:
                                if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                                    yield f"event: token\ndata: {json.dumps({'text': part['text']}, ensure_ascii=False)}\n\n"
                elif mode == "updates":
                    for node_update in chunk.values():
                        for message in node_update.get("messages", []):
                            for call in getattr(message, "tool_calls", []) or []:
                                call_id = call.get("id")
                                if call_id not in seen_tool_ids:
                                    seen_tool_ids.add(call_id)
                                    yield f"event: tool\ndata: {json.dumps({'name': call.get('name'), 'args': call.get('args')}, ensure_ascii=False)}\n\n"
                elif mode == "values" and isinstance(chunk, dict):
                    final_state = chunk
            if not final_state:
                raise RuntimeError("Agent stream ended without a final state")
            final_history = final_state["messages"]
            CHAT_SESSIONS[key] = final_history
            execution_ms = int((perf_counter() - execution_started) * 1000)
            logger.info("Genie stream user_id=%s setup_ms=%d agent_and_tools_ms=%d total_ms=%d tool_calls=%d",
                        user.id, setup_ms, execution_ms, int((perf_counter() - started) * 1000), len(seen_tool_ids))
            yield f"event: done\ndata: {json.dumps({'conversation_id': conversation_id, 'messages': len(final_history)})}\n\n"
        except Exception as exc:
            if history and isinstance(history[-1], HumanMessage) and history[-1].content == payload.message:
                history.pop()
            logger.exception("Genie streaming request failed user_id=%s", user.id)
            yield f"event: error\ndata: {json.dumps({'message': f'Genie request failed: {type(exc).__name__}'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


from .mcp_server import app as mcp_app  # mounted after SessionLocal and shared services exist
app.mount("/mcp", mcp_app)
