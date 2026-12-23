"""Service-layer validators. Restaurant text is deliberately never consulted here."""
from dataclasses import dataclass

from .models import CartItem, Dish, Restaurant, User

DIET_ALLOWED = {
    "veg": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}


@dataclass(frozen=True)
class GuardrailViolation(Exception):
    code: str
    message: str


def validate_dish(user: User, dish: Dish, restaurant: Restaurant, *, cart_total: int = 0,
                  quantity: int = 1) -> None:
    if not restaurant.is_open:
        raise GuardrailViolation("restaurant_closed", "Restaurant is closed")
    if user.city != restaurant.city:
        raise GuardrailViolation("wrong_city", "Restaurant is outside the user's city")
    if user.diet == "jain":
        allowed = dish.veg_type == "veg" and dish.jain_friendly is True
    else:
        allowed = dish.veg_type in DIET_ALLOWED.get(user.diet, set())
    if not allowed:
        raise GuardrailViolation("diet_violation", "Dish does not meet the user's diet")
    if user.allergens:
        if not isinstance(dish.allergens, list) or any(not isinstance(tag, str) or not tag.strip() for tag in dish.allergens):
            raise GuardrailViolation("allergen_data_unknown", "Dish allergen information is missing or unclear")
        normalized = {tag.strip().lower() for tag in dish.allergens}
        if normalized.intersection(a.strip().lower() for a in user.allergens):
            raise GuardrailViolation("allergen_match", "Dish contains an allergen on the user's profile")
    if user.default_budget is not None and cart_total + dish.price * quantity > user.default_budget:
        raise GuardrailViolation("budget_exceeded", "Cart total exceeds the user's default budget")


def validate_cart(user: User, lines: list[tuple[CartItem, Dish, Restaurant]], *, total: int) -> None:
    if not lines:
        raise GuardrailViolation("empty_cart", "Cart is empty")
    if user.default_budget is not None and total > user.default_budget:
        raise GuardrailViolation("budget_exceeded", "Cart total exceeds the user's default budget")
    for item, dish, restaurant in lines:
        validate_dish(user, dish, restaurant, quantity=item.quantity)
