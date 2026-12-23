"""Seed the supplied restaurant and dish JSON files into the configured database.

Run from the repository root with DATABASE_URL set:
    python -m backend.seed
This command creates missing tables and upserts the dataset rows by their fixed IDs.
"""
import json
import os
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import Base, make_engine
from . import models  # noqa: F401 - registers mapped tables with Base


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("TWIGGY_DATA_DIR", ROOT / "data"))


def load_rows(filename: str) -> list[dict]:
    with (DATA_DIR / filename).open(encoding="utf-8") as source:
        payload = json.load(source)
    if not isinstance(payload, list):
        raise ValueError(f"{filename} must contain a JSON array")
    return payload


def seed(url: str | None = None) -> tuple[int, int]:
    restaurants = load_rows("restaurants.json")
    dishes = load_rows("dishes.json")
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for table, rows in ((models.Restaurant.__table__, restaurants), (models.Dish.__table__, dishes)):
            if not rows:
                continue
            normalized = []
            for original in rows:
                row = dict(original)
                if "lat" in row:
                    row["latitude"] = row.pop("lat")
                if "lng" in row:
                    row["longitude"] = row.pop("lng")
                normalized.append(row)
            if engine.dialect.name == "postgresql":
                statement = pg_insert(table).values(normalized)
            elif engine.dialect.name == "sqlite":
                statement = sqlite_insert(table).values(normalized)
            else:
                raise RuntimeError(f"Unsupported seed database: {engine.dialect.name}")
            updates = {column.name: getattr(statement.excluded, column.name)
                       for column in table.columns if column.name != "id"}
            connection.execute(statement.on_conflict_do_update(index_elements=[table.c.id], set_=updates))
    engine.dispose()
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    restaurant_count, dish_count = seed()
    print(f"Seeded {restaurant_count} restaurants and {dish_count} dishes.")
