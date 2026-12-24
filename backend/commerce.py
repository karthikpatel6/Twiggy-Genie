"""Commerce rules and calculations shared by the HTTP and MCP interfaces."""
import math
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .models import Cart, CartItem, Dish, Order, OrderItem, Restaurant, User


def cart_hash(payload: dict) -> str:
    canonical = [{"dish_id": line["dish_id"], "quantity": line["quantity"], "unit_price": line["unit_price"]}
                 for line in sorted(payload["items"], key=lambda row: row["dish_id"])]
    return hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode()).hexdigest()

CITY_COORDS = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}
TRAVEL_SPEED_KMH = 20
ORDER_STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
DIET_TYPES = {"veg": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rad = math.pi / 180
    dlat, dlon = (lat2 - lat1) * rad, (lon2 - lon1) * rad
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin(dlon / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def travel_minutes(user: User, restaurant: Restaurant) -> int:
    origin = (float(user.latitude), float(user.longitude)) if user.latitude is not None and user.longitude is not None else CITY_COORDS.get(user.city)
    if not origin:
        raise ValueError(f"No default coordinates configured for {user.city}")
    distance = haversine_km(origin[0], origin[1], float(restaurant.latitude), float(restaurant.longitude))
    return math.ceil(distance / TRAVEL_SPEED_KMH * 60)


def get_or_create_cart(session: Session, user: User) -> Cart:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id).order_by(Cart.id.desc()))
    if cart is None:
        cart = Cart(user_id=user.id)
        session.add(cart)
        session.flush()
    return cart


def cart_payload(session: Session, cart: Cart) -> dict:
    items = session.scalars(select(CartItem).options(joinedload(CartItem.dish).joinedload(Dish.restaurant)).where(CartItem.cart_id == cart.id)).unique().all()
    rows = []
    total = 0
    for item in items:
        dish = item.dish
        total += dish.price * item.quantity
        rows.append({"dish_id": dish.id, "name": dish.name, "restaurant_id": dish.restaurant_id,
                     "restaurant_name": dish.restaurant.name, "quantity": item.quantity, "unit_price": dish.price,
                     "line_total": dish.price * item.quantity})
    return {"cart_id": cart.id, "items": rows, "total": total}


def advance_order(order: Order) -> bool:
    if order.status not in ORDER_STATES or order.status == "DELIVERED":
        return False
    order.status = ORDER_STATES[ORDER_STATES.index(order.status) + 1]
    return True
