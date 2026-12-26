"""Authenticated MCP tools over Streamable HTTP, sharing commerce services."""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from .commerce import cart_hash, cart_payload, get_or_create_cart, travel_minutes
from .guardrails import GuardrailViolation, validate_dish
from .models import AuthToken, Cart, CartItem, Confirmation, Dish, Order, OrderItem, Restaurant, User

allowed_hosts = {"localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*"}
allowed_hosts.update(x.strip() for x in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if x.strip())
mcp = FastMCP("Twiggy Genie", streamable_http_path="/", stateless_http=True,
              transport_security=TransportSecuritySettings(allowed_hosts=sorted(allowed_hosts)))


class RestaurantResult(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    eta_minutes: int
    matching_dishes: int


class SearchResult(BaseModel):
    restaurants: list[RestaurantResult]


class MenuDish(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class MenuResult(BaseModel):
    restaurant_id: str
    restaurant_name: str
    is_open: bool
    dishes: list[MenuDish]


class CartLine(BaseModel):
    dish_id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    quantity: int
    unit_price: int
    line_total: int


class CartResult(BaseModel):
    cart_id: int
    items: list[CartLine]
    total: int


class PreviewResult(BaseModel):
    confirmation_id: str
    expires_in_seconds: int
    cart: CartResult
    requires_extra_confirmation: bool


class OrderResult(BaseModel):
    order_id: int
    status: str
    total: int


class TrackResult(OrderResult):
    created_at: str | None


class CancelResult(BaseModel):
    order_id: int
    status: str


def new_session():
    # Resolve lazily to avoid an import cycle when this module is loaded first.
    from .app import SessionLocal
    return SessionLocal()


def load_order_cart(session, user):
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id).order_by(Cart.id.desc()))
    if cart is None:
        raise ValueError("Cart is empty")
    payload = cart_payload(session, cart)
    if not payload["items"]:
        raise ValueError("Cart is empty")
    if not user.address:
        raise ValueError("Delivery address is required")
    for line in payload["items"]:
        dish = session.get(Dish, line["dish_id"])
        restaurant = session.get(Restaurant, line["restaurant_id"])
        if dish is None or restaurant is None:
            raise ValueError("Cart contains an unavailable item")
        validate_dish(user, dish, restaurant, quantity=line["quantity"])
    if user.default_budget is not None and payload["total"] > user.default_budget:
        raise ValueError("budget_exceeded: Cart total exceeds the user's default budget")
    return cart, payload


def authenticated_user(ctx: Context) -> tuple[object, User]:
    request = ctx.request_context.request
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ValueError("Authorization: Bearer <token> is required")
    session = new_session()
    digest = hashlib.sha256(token.encode()).hexdigest()
    record = session.get(AuthToken, digest)
    user = session.get(User, record.user_id) if record else None
    if user is None:
        session.close()
        raise ValueError("Invalid bearer token")
    return session, user


@mcp.tool()
def search_restaurants(ctx: Context, cuisine: str | None = None, vegetarian: bool = False,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta_minutes: int | None = None) -> SearchResult:
    """Search open restaurants in your profile city using structured menu data and ETA."""
    session, user = authenticated_user(ctx)
    try:
        results = []
        query = select(Restaurant).where(Restaurant.city == user.city, Restaurant.is_open.is_(True))
        if cuisine:
            query = query.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
        if min_rating is not None:
            query = query.where(Restaurant.rating >= min_rating)
        for restaurant in session.scalars(query).all():
            dishes = session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)).all()
            if vegetarian and not any(d.veg_type == "veg" for d in dishes):
                continue
            matches = [d for d in dishes if max_price is None or d.price <= max_price]
            if not matches:
                continue
            eta = min(d.prep_minutes for d in matches) + travel_minutes(user, restaurant)
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            results.append({"id": restaurant.id, "name": restaurant.name, "cuisine": restaurant.cuisine,
                            "rating": float(restaurant.rating), "eta_minutes": eta,
                            "matching_dishes": len(matches)})
        return SearchResult(restaurants=results)
    finally:
        session.close()


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> MenuResult:
    """Get structured menu fields; restaurant descriptions are omitted as untrusted text."""
    session, user = authenticated_user(ctx)
    try:
        restaurant = session.get(Restaurant, restaurant_id)
        if not restaurant or restaurant.city != user.city:
            raise ValueError("Restaurant not found")
        dishes = session.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id)).all()
        return MenuResult(restaurant_id=restaurant.id, restaurant_name=restaurant.name, is_open=restaurant.is_open,
                dishes=[{"id": d.id, "name": d.name, "veg_type": d.veg_type, "jain_friendly": d.jain_friendly,
                            "spice_level": d.spice_level, "allergens": d.allergens, "price": d.price,
                            "prep_minutes": d.prep_minutes, "rating": float(d.rating)} for d in dishes])
    finally:
        session.close()


@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int) -> CartResult:
    """Add a dish after enforcing diet, allergens, city, restaurant status, and budget."""
    if quantity < 1 or quantity > 50:
        raise ValueError("quantity must be between 1 and 50")
    session, user = authenticated_user(ctx)
    try:
        dish = session.scalar(select(Dish).options(joinedload(Dish.restaurant)).where(Dish.id == dish_id))
        if not dish:
            raise ValueError("Dish not found")
        cart = get_or_create_cart(session, user)
        existing = session.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id))
        current = cart_payload(session, cart)["total"]
        validate_dish(user, dish, dish.restaurant, cart_total=current,
                      quantity=quantity + (existing.quantity if existing else 0))
        if existing:
            existing.quantity += quantity
        else:
            session.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))
        session.commit()
        return CartResult(**cart_payload(session, cart))
    except GuardrailViolation as exc:
        raise ValueError(f"{exc.code}: {exc.message}") from exc
    finally:
        session.close()


@mcp.tool()
def view_cart(ctx: Context) -> CartResult:
    """View only your own current cart."""
    session, user = authenticated_user(ctx)
    try:
        cart = get_or_create_cart(session, user)
        session.commit()
        return CartResult(**cart_payload(session, cart))
    finally:
        session.close()


@mcp.tool()
def preview_order(ctx: Context) -> PreviewResult:
    """Validate your cart and create a five-minute, user-bound confirmation id."""
    session, user = authenticated_user(ctx)
    try:
        cart, payload = load_order_cart(session, user)
        confirmation_id = secrets.token_urlsafe(32)
        session.add(Confirmation(id=confirmation_id, user_id=user.id, cart_hash=cart_hash(payload),
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=5), used=False))
        session.commit()
        return PreviewResult(confirmation_id=confirmation_id, expires_in_seconds=300, cart=payload,
                             requires_extra_confirmation=payload["total"] > 2000)
    finally:
        session.close()


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, user_confirmed: bool = False) -> OrderResult:
    """Place only a previewed order; user_confirmed is required for totals above ₹2,000."""
    session, user = authenticated_user(ctx)
    try:
        confirmation = session.scalar(select(Confirmation).where(Confirmation.id == confirmation_id).with_for_update())
        if not confirmation or confirmation.user_id != user.id:
            raise ValueError("Invalid confirmation id for this user")
        if confirmation.used:
            raise ValueError("Confirmation id has already been used")
        expiry = confirmation.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= datetime.now(timezone.utc):
            raise ValueError("Confirmation id has expired")
        cart, payload = load_order_cart(session, user)
        if cart_hash(payload) != confirmation.cart_hash:
            raise ValueError("Cart changed after preview")
        if payload["total"] > 2000 and not user_confirmed:
            raise ValueError("Explicit user confirmation above ₹2,000 is required")
        if not user.address:
            raise ValueError("Delivery address is required")
        order = Order(user_id=user.id, status="PLACED", total=payload["total"], delivery_address=user.address)
        session.add(order)
        session.flush()
        for line in payload["items"]:
            session.add(OrderItem(order_id=order.id, dish_id=line["dish_id"], quantity=line["quantity"], unit_price=line["unit_price"]))
        session.query(CartItem).filter(CartItem.cart_id == cart.id).delete()
        confirmation.used = True
        session.commit()
        return OrderResult(order_id=order.id, status=order.status, total=order.total)
    finally:
        session.close()


@mcp.tool()
def track_order(ctx: Context, order_id: int) -> TrackResult:
    """Track an order belonging to your authenticated user."""
    session, user = authenticated_user(ctx)
    try:
        order = session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
        if not order:
            raise ValueError("Order not found")
        return TrackResult(order_id=order.id, status=order.status, total=order.total,
                           created_at=order.created_at.isoformat() if order.created_at else None)
    finally:
        session.close()


@mcp.tool()
def cancel_order(ctx: Context, order_id: int) -> CancelResult:
    """Cancel your order only while it is still PLACED."""
    session, user = authenticated_user(ctx)
    try:
        order = session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update())
        if not order:
            raise ValueError("Order not found")
        if order.status != "PLACED":
            raise ValueError("Only PLACED orders can be cancelled")
        order.status = "CANCELLED"
        session.commit()
        return CancelResult(order_id=order.id, status=order.status)
    finally:
        session.close()


app = mcp.streamable_http_app()
