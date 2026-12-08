"""The scenario library: seeded problems with known ground truth.

Each scenario lives in its own database (`dl_s01`, ...), seeds its data,
creates its indexes, then runs a workload. `expected` lists the findings a
correct tool must report; `acceptable` lists findings that are true side
effects of the same problem and are not counted as false positives.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from deploylens.lab import data

Op = dict[str, Any]  # {"op": "find"|"aggregate"|"insert"|"update", "coll": ..., ...}


@dataclass(frozen=True)
class Expected:
    rule_id: str
    collection: str
    index_name: str | None = None
    keys: tuple[tuple[str, int], ...] | None = None
    index_on: str | None = None  # collection the index belongs to, if not `collection`

    @property
    def index_collection(self) -> str:
        return self.index_on or self.collection


@dataclass(frozen=True)
class Scale:
    orders: int = 50_000
    customers: int = 2_000
    products: int = 20_000
    posts: int = 2_000
    reports: int = 150
    ops: int = 300

    @classmethod
    def small(cls) -> Scale:
        return cls(orders=6_000, customers=1_500, products=10_000, posts=400, reports=40, ops=120)


@dataclass
class Scenario:
    sid: str
    title: str
    problem: str
    seed_fn: Callable[[Any, Scale, int], None]
    workload_fn: Callable[[random.Random, Scale], Iterator[Op]]
    expected: list[Expected] = field(default_factory=list)
    acceptable: list[tuple[str, str]] = field(default_factory=list)
    healthy: bool = False

    @property
    def database(self) -> str:
        return f"dl_{self.sid.lower()}"


# ---------------------------------------------------------------------------
# Seeding helpers
# ---------------------------------------------------------------------------


def _insert(db: Any, coll: str, docs: Iterator[dict[str, Any]], batch: int = 2_000) -> None:
    buf: list[dict[str, Any]] = []
    for d in docs:
        buf.append(d)
        if len(buf) >= batch:
            db[coll].insert_many(buf, ordered=False)
            buf = []
    if buf:
        db[coll].insert_many(buf, ordered=False)


def _orders(db: Any, s: Scale, seed: int, indexes: list[list[tuple[str, int]]]) -> None:
    _insert(db, "orders", data.orders(s.orders, s.customers, seed))
    for keys in indexes:
        db["orders"].create_index(keys)


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def _s01_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [])


def _s01_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {"op": "find", "coll": "orders", "filter": {"customerId": rng.randrange(s.customers)}}


def _s02_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [[("status", 1)], [("status", 1), ("createdAt", -1)]])


def _s02_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {
            "op": "find",
            "coll": "orders",
            "filter": {"status": rng.choice(data.STATUSES)},
            "sort": [("createdAt", -1)],
            "limit": 20,
        }


def _s03_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [[("customerId", 1)], [("couponCode", 1)]])


def _s03_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {"op": "find", "coll": "orders", "filter": {"customerId": rng.randrange(s.customers)}}


def _s04_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "posts", data.posts(s.posts, seed), batch=50)


def _s04_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        pid = rng.randrange(s.posts)
        if rng.random() < 0.5:
            yield {"op": "find", "coll": "posts", "filter": {"_id": pid}}
        else:
            yield {
                "op": "update",
                "coll": "posts",
                "filter": {"_id": pid},
                "update": {
                    "$push": {"comments": {"u": rng.randrange(10_000), "t": "+1", "likes": 0}}
                },
            }


def _s05_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "customers", data.customers(s.customers, seed))
    _orders(db, s, seed, [])


def _s05_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(max(s.ops // 4, 20)):
        ids = [rng.randrange(s.customers) for _ in range(3)]
        yield {
            "op": "aggregate",
            "coll": "customers",
            "pipeline": [
                {"$match": {"_id": {"$in": ids}}},
                {
                    "$lookup": {
                        "from": "orders",
                        "localField": "_id",
                        "foreignField": "customerId",
                        "as": "orders",
                    }
                },
                {"$project": {"name": 1, "orders.total": 1}},
            ],
        }


def _s06_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "products", data.products(s.products, seed))
    db["products"].create_index([("name", 1)])


def _s06_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    words = ["phone", "speaker", "lamp", "watch", "drone", "bottle"]
    for _ in range(s.ops):
        yield {
            "op": "find",
            "coll": "products",
            "filter": {"name": {"$regex": rng.choice(words)}},
            "projection": {"name": 1},
        }


def _s07_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "customers", data.customers(s.customers * 10, seed))
    db["customers"].create_index([("email", 1)])


def _s07_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {
            "op": "find",
            "coll": "customers",
            "filter": {
                "email": {"$regex": f"^user{rng.randrange(s.customers * 10)}@", "$options": "i"}
            },
        }


def _s08_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "reports", data.reports(s.reports, seed), batch=20)
    db["reports"].create_index([("customerId", 1)])


def _s08_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops // 2):
        yield {"op": "find", "coll": "reports", "filter": {"customerId": rng.randrange(2_000)}}


def _s09_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [[("status", 1)]])


def _s09_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {
            "op": "find",
            "coll": "orders",
            "filter": {"status": rng.choice(["paid", "new"])},
            "sort": [("createdAt", -1)],
            "limit": 50,
        }


def _s10_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [[("status", 1), ("total", 1), ("createdAt", -1)]])


def _s10_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        yield {
            "op": "find",
            "coll": "orders",
            "filter": {"status": "shipped", "total": {"$gte": rng.uniform(50, 150)}},
            "sort": [("createdAt", -1)],
            "limit": 20,
        }


def _s11_seed(db: Any, s: Scale, seed: int) -> None:
    db.create_collection("events")
    db["events"].create_index([("deviceId", 1), ("ts", -1)])


def _s11_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for i in range(s.ops * 2):
        yield {"op": "insert", "coll": "events", "doc": data.event(i, rng)}
        if i % 5 == 0:
            yield {
                "op": "find",
                "coll": "events",
                "filter": {"deviceId": f"dev-{rng.randrange(1_000):04d}"},
                "sort": [("ts", -1)],
                "limit": 10,
            }


def _s12_seed(db: Any, s: Scale, seed: int) -> None:
    _orders(db, s, seed, [[("customerId", 1), ("createdAt", -1)]])


def _s12_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        if rng.random() < 0.7:
            yield {
                "op": "find",
                "coll": "orders",
                "filter": {"customerId": rng.randrange(s.customers)},
                "sort": [("createdAt", -1)],
                "limit": 20,
            }
        else:
            yield {"op": "find", "coll": "orders", "filter": {"_id": rng.randrange(s.orders)}}


def _s13_seed(db: Any, s: Scale, seed: int) -> None:
    _insert(db, "products", data.products(s.products, seed))
    db["products"].create_index([("sku", 1)], unique=True)
    db["products"].create_index([("category", 1), ("price", 1)])


def _s13_work(rng: random.Random, s: Scale) -> Iterator[Op]:
    for _ in range(s.ops):
        r = rng.random()
        if r < 0.5:
            yield {
                "op": "find",
                "coll": "products",
                "filter": {"sku": f"SKU-{rng.randrange(s.products):06d}"},
            }
        elif r < 0.85:
            yield {
                "op": "find",
                "coll": "products",
                "filter": {
                    "category": rng.choice(data.CATEGORIES),
                    "price": {"$lt": rng.uniform(20, 200)},
                },
                "sort": [("price", 1)],
                "limit": 10,
            }
        else:
            yield {
                "op": "aggregate",
                "coll": "products",
                "pipeline": [
                    {"$match": {"category": rng.choice(data.CATEGORIES)}},
                    {"$group": {"_id": "$brand", "n": {"$sum": 1}}},
                ],
            }


SCENARIOS: dict[str, Scenario] = {
    s.sid: s
    for s in [
        Scenario(
            "S01",
            "Missing index",
            "Orders are looked up by customerId with no index.",
            _s01_seed,
            _s01_work,
            expected=[Expected("DL001", "orders", keys=(("customerId", 1),))],
        ),
        Scenario(
            "S02",
            "Redundant prefix index",
            "{status: 1} duplicates the prefix of {status: 1, createdAt: -1}.",
            _s02_seed,
            _s02_work,
            expected=[Expected("DL004", "orders", index_name="status_1")],
            acceptable=[("DL005", "orders")],
        ),
        Scenario(
            "S03",
            "Unused index",
            "An index on couponCode that no query uses.",
            _s03_seed,
            _s03_work,
            expected=[Expected("DL005", "orders", index_name="couponCode_1")],
        ),
        Scenario(
            "S04",
            "Unbounded array",
            "Some posts embed thousands of comments.",
            _s04_seed,
            _s04_work,
            expected=[Expected("DL008", "posts")],
            acceptable=[("DL009", "posts")],
        ),
        Scenario(
            "S05",
            "$lookup without index",
            "Customers are joined to orders on an unindexed customerId.",
            _s05_seed,
            _s05_work,
            expected=[Expected("DL007", "customers", keys=(("customerId", 1),), index_on="orders")],
            acceptable=[("DL001", "customers"), ("DL002", "customers")],
        ),
        Scenario(
            "S06",
            "Unanchored regex",
            "Product search uses an unanchored regex.",
            _s06_seed,
            _s06_work,
            expected=[Expected("DL006", "products")],
            acceptable=[("DL001", "products"), ("DL002", "products")],
        ),
        Scenario(
            "S07",
            "Case-insensitive regex",
            "Login looks up email with a case-insensitive regex.",
            _s07_seed,
            _s07_work,
            expected=[Expected("DL006", "customers")],
            acceptable=[("DL001", "customers"), ("DL002", "customers")],
        ),
        Scenario(
            "S08",
            "Oversized documents",
            "Reports embed a raw payload of about 300 KB.",
            _s08_seed,
            _s08_work,
            expected=[Expected("DL009", "reports")],
        ),
        Scenario(
            "S09",
            "In-memory sort",
            "Orders filtered by status are sorted by date in memory.",
            _s09_seed,
            _s09_work,
            expected=[Expected("DL003", "orders", keys=(("status", 1), ("createdAt", -1)))],
            acceptable=[("DL002", "orders")],
        ),
        Scenario(
            "S10",
            "Index violates ESR",
            "{status, total, createdAt} puts the range before the sort.",
            _s10_seed,
            _s10_work,
            expected=[
                Expected("DL003", "orders", keys=(("status", 1), ("createdAt", -1), ("total", 1)))
            ],
            acceptable=[("DL002", "orders")],
        ),
        Scenario(
            "S11",
            "Monotonic shard-key candidate",
            "An insert-heavy events collection keyed by an increasing timestamp.",
            _s11_seed,
            _s11_work,
            expected=[Expected("DL010", "events")],
        ),
        Scenario(
            "S12",
            "Healthy orders",
            "Well-indexed customer order history.",
            _s12_seed,
            _s12_work,
            healthy=True,
        ),
        Scenario(
            "S13",
            "Healthy catalog",
            "Well-indexed product catalog with an aggregation.",
            _s13_seed,
            _s13_work,
            healthy=True,
        ),
    ]
}
