"""Deterministic data generator for the ShopLab sample application.

Everything is derived from a seed, so a scenario seeded twice produces the same
documents. Sizes are chosen to fit a laptop with 8 GB of RAM.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
STATUSES = ["new", "paid", "shipped", "cancelled"]
STATUS_WEIGHTS = [0.15, 0.35, 0.45, 0.05]
COUNTRIES = ["IE", "ES", "DE", "FR", "NL", "IT", "PT", "PL", "SE", "US"]
CHANNELS = ["web", "app", "store"]
CATEGORIES = [
    "phones",
    "laptops",
    "audio",
    "cameras",
    "gaming",
    "home",
    "kitchen",
    "garden",
    "sports",
    "books",
    "toys",
    "beauty",
    "fashion",
    "shoes",
    "office",
    "pets",
    "auto",
    "tools",
    "music",
    "health",
]
ADJECTIVES = [
    "wireless",
    "smart",
    "compact",
    "pro",
    "eco",
    "classic",
    "ultra",
    "mini",
    "solar",
    "digital",
    "portable",
    "premium",
]
NOUNS = [
    "phone case",
    "speaker",
    "charger",
    "lamp",
    "backpack",
    "headphones",
    "kettle",
    "watch",
    "keyboard",
    "camera bag",
    "bottle",
    "mouse",
    "router",
    "drone",
    "blender",
]
BRANDS = ["Acme", "Globex", "Initech", "Umbrella", "Stark", "Wayne", "Hooli", "Vandelay"]


def customers(n: int, seed: int) -> Iterator[dict[str, Any]]:
    rng = random.Random(seed)
    for i in range(n):
        name = f"user{i}"
        yield {
            "_id": i,
            "name": name.capitalize(),
            "email": f"{name.capitalize()}@Example.com",
            "country": rng.choice(COUNTRIES),
            "createdAt": EPOCH + timedelta(minutes=i),
        }


def orders(n: int, n_customers: int, seed: int) -> Iterator[dict[str, Any]]:
    rng = random.Random(seed + 1)
    for i in range(n):
        items: list[dict[str, Any]] = [
            {
                "sku": f"SKU-{rng.randrange(20_000):06d}",
                "qty": rng.randint(1, 3),
                "price": round(rng.uniform(5, 300), 2),
            }
            for _ in range(rng.randint(1, 4))
        ]
        yield {
            "_id": i,
            "customerId": rng.randrange(n_customers),
            "status": rng.choices(STATUSES, STATUS_WEIGHTS)[0],
            "total": round(sum(it["qty"] * it["price"] for it in items), 2),
            "createdAt": EPOCH + timedelta(seconds=37 * i),
            "channel": rng.choice(CHANNELS),
            "couponCode": f"C{rng.randrange(500):03d}" if rng.random() < 0.2 else None,
            "items": items,
        }


def products(n: int, seed: int) -> Iterator[dict[str, Any]]:
    rng = random.Random(seed + 2)
    for i in range(n):
        yield {
            "_id": i,
            "sku": f"SKU-{i:06d}",
            "name": f"{rng.choice(BRANDS)} {rng.choice(ADJECTIVES)} {rng.choice(NOUNS)}",
            "category": rng.choice(CATEGORIES),
            "brand": rng.choice(BRANDS),
            "price": round(rng.uniform(3, 900), 2),
            "stock": rng.randint(0, 500),
        }


def posts(n: int, seed: int, heavy_share: float = 0.05) -> Iterator[dict[str, Any]]:
    """Blog posts; a few have thousands of embedded comments (unbounded array)."""
    rng = random.Random(seed + 3)
    for i in range(n):
        heavy = rng.random() < heavy_share
        n_comments = rng.randint(2_000, 4_000) if heavy else rng.randint(0, 20)
        yield {
            "_id": i,
            "title": f"Post {i}",
            "authorId": rng.randrange(500),
            "comments": [
                {"u": rng.randrange(10_000), "t": "nice post", "likes": rng.randint(0, 9)}
                for _ in range(n_comments)
            ],
        }


def reports(n: int, seed: int, payload_kb: int = 300) -> Iterator[dict[str, Any]]:
    """Documents that embed a large raw payload (oversized documents)."""
    rng = random.Random(seed + 4)
    for i in range(n):
        size = payload_kb * 1024 + rng.randint(0, 64 * 1024)
        yield {
            "_id": i,
            "customerId": rng.randrange(2_000),
            "month": f"2026-{1 + i % 12:02d}",
            "summary": {"orders": rng.randint(0, 50), "spent": round(rng.uniform(0, 5_000), 2)},
            "rawPayload": "x" * size,
        }


def event(i: int, rng: random.Random) -> dict[str, Any]:
    return {
        "deviceId": f"dev-{rng.randrange(1_000):04d}",
        "ts": EPOCH + timedelta(milliseconds=250 * i),
        "seq": i,
        "kind": rng.choice(["click", "view", "scroll", "purchase"]),
        "value": rng.random(),
    }
