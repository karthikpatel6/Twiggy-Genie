import pytest

from backend.guardrails import GuardrailViolation, validate_dish
from backend.models import Dish, Restaurant, User


def user(**changes):
    values = {"diet": "veg", "allergens": [], "city": "Pune", "default_budget": 500}
    values.update(changes)
    return User(**values)


def dish(**changes):
    values = {"id": "D0001", "restaurant_id": "R001", "name": "Test dish", "veg_type": "veg",
              "jain_friendly": True, "spice_level": 2, "allergens": [], "price": 200,
              "prep_minutes": 10, "rating": 4.0}
    values.update(changes)
    return Dish(**values)


def restaurant(**changes):
    values = {"id": "R001", "name": "Test", "city": "Pune", "cuisine": "Indian",
              "latitude": 18.5, "longitude": 73.8, "rating": 4, "open_hours": "", "is_open": True, "price_band": 2}
    values.update(changes)
    return Restaurant(**values)


@pytest.mark.parametrize("profile,item,place,code", [
    (user(diet="veg"), dish(veg_type="nonveg"), restaurant(), "diet_violation"),
    (user(diet="jain"), dish(jain_friendly=False), restaurant(), "diet_violation"),
    (user(allergens=["PEANUT"]), dish(allergens=["peanut"]), restaurant(), "allergen_match"),
    (user(allergens=["peanut"]), dish(allergens=None), restaurant(), "allergen_data_unknown"),
    (user(), dish(), restaurant(is_open=False), "restaurant_closed"),
    (user(default_budget=300), dish(price=200), restaurant(), "budget_exceeded"),
])
def test_guardrail_rejects_unsafe_dish(profile, item, place, code):
    with pytest.raises(GuardrailViolation) as error:
        validate_dish(profile, item, place, quantity=2)
    assert error.value.code == code


def test_guardrail_allows_safe_dish():
    validate_dish(user(allergens=["peanut"]), dish(allergens=["dairy"]), restaurant())
