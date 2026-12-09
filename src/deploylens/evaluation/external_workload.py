"""A workload on MongoDB's public sample datasets, written from MongoDB's own code.

Every query template below is taken from code that MongoDB published for these
datasets, not from DeployLens's rules. The `source` of each template says where:

- MFLIX: the MongoDB University MFlix course application, `mflix/db.py` in
  github.com/mongodb-university/mflix-python. Where the course leaves a TODO, the
  template implements what the ticket text asks for (noted per template).
- NODE_QS: github.com/mongodb-developer/nodejs-quickstart (read.js, update.js,
  aggregation.js), the Node.js Quick Start series on sample_airbnb.
- NODE_DOCS: Node.js driver usage examples for find() and findOne()
  (mongodb.com/docs/drivers/node/current/usage-examples/find).
- PY_QS: the Python Quick Start on aggregation
  (mongodb.com/developer/languages/python/python-quickstart-aggregation).
- MONGOSH_DOCS: "Run Aggregation Pipelines" in the mongosh docs
  (mongodb.com/docs/mongodb-shell/run-agg-pipelines).
- PYMONGO_DOCS: PyMongo "Find Documents"
  (mongodb.com/docs/languages/python/pymongo-driver/current/crud/query/find).

Literal values (titles, names, ids, countries) are drawn from the data itself. The
weights say how often each template runs; they model an application whose pages are
visited far more often than its reports, and they were fixed before DeployLens was run.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from pymongo import DESCENDING
from pymongo.database import Database

MFLIX = "https://github.com/mongodb-university/mflix-python/blob/master/mflix/db.py"
NODE_QS = "https://github.com/mongodb-developer/nodejs-quickstart"
NODE_DOCS = "https://www.mongodb.com/docs/drivers/node/current/usage-examples/find"
PY_QS = "https://www.mongodb.com/developer/languages/python/python-quickstart-aggregation"
MONGOSH_DOCS = "https://www.mongodb.com/docs/mongodb-shell/run-agg-pipelines"
PYMONGO_DOCS = (
    "https://www.mongodb.com/docs/languages/python/pymongo-driver/current/crud/query/find"
)

DATABASES = ("sample_mflix", "sample_airbnb", "sample_restaurants")

Op = dict[str, Any]
Params = dict[str, list[Any]]


@dataclass(frozen=True)
class Template:
    tid: str
    name: str
    ns: str
    source: str
    weight: int
    build: Callable[[random.Random, Params], Op]
    # Fields the query filters, sorts or joins on, per collection, with the sort
    # direction where there is one. The ground-truth oracle tries every index made
    # of them (see external.py); it does not use DeployLens's ESR logic.
    fields: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    note: str = ""
    write: bool = False


# --------------------------------------------------------------------- params


def load_params(client: Any, seed: int) -> Params:
    """Literal values for the templates, sampled from the data with a fixed seed."""
    rng = random.Random(seed)
    mflix = client["sample_mflix"]
    airbnb = client["sample_airbnb"]["listingsAndReviews"]

    def sample(coll: Any, pipeline: list[dict[str, Any]], key: str, n: int) -> list[Any]:
        values = [d[key] for d in coll.aggregate(pipeline) if d.get(key) not in (None, "")]
        rng.shuffle(values)
        return values[:n]

    titles = sorted({d["title"] for d in mflix.movies.find({}, {"title": 1}) if d.get("title")})
    cast_groups = mflix.movies.aggregate([{"$unwind": "$cast"}, {"$group": {"_id": "$cast"}}])
    cast = sorted({d["_id"] for d in cast_groups})
    words = sorted({w for t in titles for w in t.split() if len(w) > 4 and w.isalpha()})
    pairs = list(
        airbnb.aggregate(
            [
                {"$group": {"_id": {"c": "$address.country", "m": "$address.market"}}},
                {"$match": {"_id.m": {"$ne": ""}}},
            ]
        )
    )
    return {
        "title": rng.sample(titles, 300),
        "cast": rng.sample(cast, 300),
        "genre": sorted(mflix.movies.distinct("genres")),
        "word": rng.sample(words, 200),
        "movie_id": sample(mflix.movies, [{"$sample": {"size": 400}}], "_id", 400),
        "email": sorted(mflix.users.distinct("email")),
        "listing": sorted(airbnb.distinct("name"))[:: max(1, 5555 // 300)],
        "country_market": sorted((p["_id"]["c"], p["_id"]["m"]) for p in pairs),
        "cuisine": sorted(c for c in client["sample_restaurants"].restaurants.distinct("cuisine")),
    }


def _pick(rng: random.Random, params: Params, key: str) -> Any:
    return rng.choice(params[key])


# ----------------------------------------------------------------- templates

_NUM_REVIEWS = "tomatoes.viewer.numReviews"


def _home(rng: random.Random, p: Params) -> Op:
    return {"op": "find", "filter": {}, "sort": [(_NUM_REVIEWS, DESCENDING)], "limit": 20}


def _home_count(rng: random.Random, p: Params) -> Op:
    return {"op": "count", "filter": {}}


def _by_cast(rng: random.Random, p: Params) -> Op:
    return {
        "op": "find",
        "filter": {"cast": {"$in": [_pick(rng, p, "cast")]}},
        "sort": [(_NUM_REVIEWS, DESCENDING)],
        "limit": 20,
    }


def _by_cast_count(rng: random.Random, p: Params) -> Op:
    return {"op": "count", "filter": {"cast": {"$in": [_pick(rng, p, "cast")]}}}


def _by_genre(rng: random.Random, p: Params) -> Op:
    return {
        "op": "find",
        "filter": {"genres": {"$in": [_pick(rng, p, "genre")]}},
        "sort": [(_NUM_REVIEWS, DESCENDING)],
        "limit": 20,
    }


def _by_genre_count(rng: random.Random, p: Params) -> Op:
    return {"op": "count", "filter": {"genres": {"$in": [_pick(rng, p, "genre")]}}}


def _text(rng: random.Random, p: Params) -> Op:
    score = {"$meta": "textScore"}
    return {
        "op": "find",
        "filter": {"$text": {"$search": _pick(rng, p, "word")}},
        "projection": {"score": score},
        "sort": [("score", score)],
        "limit": 20,
    }


def _facets(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$match": {"cast": {"$in": [_pick(rng, p, "cast")]}}},
            {"$sort": {_NUM_REVIEWS: -1}},
            {"$skip": 0},
            {"$limit": 20},
            {
                "$facet": {
                    "runtime": [
                        {
                            "$bucket": {
                                "groupBy": "$runtime",
                                "boundaries": [0, 60, 90, 120, 180],
                                "default": "other",
                                "output": {"count": {"$sum": 1}},
                            }
                        }
                    ],
                    "rating": [
                        {
                            "$bucket": {
                                "groupBy": "$metacritic",
                                "boundaries": [0, 50, 70, 90, 100],
                                "default": "other",
                                "output": {"count": {"$sum": 1}},
                            }
                        }
                    ],
                    "movies": [{"$addFields": {"title": "$title"}}],
                }
            },
        ],
    }


def _movie_page(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$match": {"_id": _pick(rng, p, "movie_id")}},
            {
                "$lookup": {
                    "from": "comments",
                    "let": {"id": "$_id"},
                    "pipeline": [
                        {"$match": {"$expr": {"$eq": ["$movie_id", "$$id"]}}},
                        {"$sort": {"date": -1}},
                    ],
                    "as": "comments",
                }
            },
        ],
    }


def _all_genres(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$unwind": "$genres"},
            {"$group": {"_id": None, "genres": {"$addToSet": "$genres"}}},
        ],
    }


def _add_comment(rng: random.Random, p: Params) -> Op:
    email = _pick(rng, p, "email")
    return {
        "op": "insert",
        "doc": {
            "name": email.split("@")[0],
            "email": email,
            "movie_id": _pick(rng, p, "movie_id"),
            "text": "Great movie.",
            "date": datetime.now(UTC),
        },
    }


def _update_comment(rng: random.Random, p: Params) -> Op:
    return {"op": "update_comment"}


def _delete_comment(rng: random.Random, p: Params) -> Op:
    return {"op": "delete_comment"}


def _login(rng: random.Random, p: Params) -> Op:
    return {"op": "find_one", "filter": {"email": _pick(rng, p, "email")}}


def _session(rng: random.Random, p: Params) -> Op:
    return {"op": "find_one", "filter": {"user_id": _pick(rng, p, "email")}}


def _session_upsert(rng: random.Random, p: Params) -> Op:
    return {
        "op": "update",
        "filter": {"user_id": _pick(rng, p, "email")},
        "update": {"$set": {"jwt": f"token-{rng.randrange(10**9)}"}},
        "upsert": True,
    }


def _top_commenters(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$group": {"_id": "$email", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 20},
        ],
    }


def _find_one_title(rng: random.Random, p: Params) -> Op:
    return {
        "op": "find",
        "filter": {"title": _pick(rng, p, "title")},
        "projection": {"_id": 0, "title": 1, "imdb": 1},
        "sort": [("imdb.rating", -1)],
        "limit": 1,
    }


def _short_films(rng: random.Random, p: Params) -> Op:
    return {
        "op": "find",
        "filter": {"runtime": {"$lt": rng.choice([10, 15, 20])}},
        "projection": {"_id": 0, "title": 1, "imdb": 1},
        "sort": [("title", 1)],
    }


def _title_by_year(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$match": {"title": _pick(rng, p, "title")}},
            {"$sort": {"year": -1}},
            {"$limit": 1},
        ],
    }


def _lookup_comments(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {
                "$lookup": {
                    "from": "comments",
                    "localField": "_id",
                    "foreignField": "movie_id",
                    "as": "related_comments",
                }
            },
            {"$limit": 5},
        ],
    }


def _movies_with_comments(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {
                "$lookup": {
                    "from": "comments",
                    "localField": "_id",
                    "foreignField": "movie_id",
                    "as": "related_comments",
                }
            },
            {"$addFields": {"comment_count": {"$size": "$related_comments"}}},
            {"$match": {"comment_count": {"$gt": 2}}},
            {"$limit": 5},
        ],
    }


def _movies_per_year(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$match": {"year": {"$type": "number"}}},
            {"$group": {"_id": "$year", "movie_count": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        ],
    }


def _genre_rating(rng: random.Random, p: Params) -> Op:
    return {
        "op": "aggregate",
        "pipeline": [
            {"$project": {"_id": 0, "genres": 1, "imdb": 1, "title": 1}},
            {"$unwind": "$genres"},
            {"$group": {"_id": "$genres", "averageGenreRating": {"$avg": "$imdb.rating"}}},
            {"$sort": {"averageGenreRating": -1}},
        ],
    }


def _listing_by_name(rng: random.Random, p: Params) -> Op:
    return {"op": "find_one", "filter": {"name": _pick(rng, p, "listing")}}


def _bedrooms(rng: random.Random, p: Params) -> Op:
    return {
        "op": "find",
        "filter": {
            "bedrooms": {"$gte": rng.choice([2, 3, 4, 5])},
            "bathrooms": {"$gte": rng.choice([1, 2, 3])},
        },
        "sort": [("last_review", -1)],
        "limit": 5,
    }


def _suburb_prices(rng: random.Random, p: Params) -> Op:
    country, market = _pick(rng, p, "country_market")
    return {
        "op": "aggregate",
        "pipeline": [
            {
                "$match": {
                    "bedrooms": 1,
                    "address.country": country,
                    "address.market": market,
                    "address.suburb": {"$exists": 1, "$ne": ""},
                    "room_type": "Entire home/apt",
                }
            },
            {"$group": {"_id": "$address.suburb", "averagePrice": {"$avg": "$price"}}},
            {"$sort": {"averagePrice": 1}},
            {"$limit": 10},
        ],
    }


def _update_listing(rng: random.Random, p: Params) -> Op:
    return {
        "op": "update",
        "filter": {"name": _pick(rng, p, "listing")},
        "update": {"$set": {"beds": rng.randint(1, 8)}},
    }


def _missing_type(rng: random.Random, p: Params) -> Op:
    return {
        "op": "update_many",
        "filter": {"property_type": {"$exists": False}},
        "update": {"$set": {"property_type": "Unknown"}},
    }


def _cuisine_one(rng: random.Random, p: Params) -> Op:
    return {"op": "find_one", "filter": {"cuisine": _pick(rng, p, "cuisine")}}


def _cuisine_all(rng: random.Random, p: Params) -> Op:
    return {"op": "find", "filter": {"cuisine": _pick(rng, p, "cuisine")}}


_M = "sample_mflix"
_NR = (_NUM_REVIEWS, -1)

TEMPLATES: list[Template] = [
    # MFlix application pages: visited most.
    Template(
        "X01",
        "home page (sorted by reviews)",
        f"{_M}.movies",
        MFLIX,
        60,
        _home,
        {f"{_M}.movies": [_NR]},
    ),
    Template("X02", "home page count", f"{_M}.movies", MFLIX, 15, _home_count),
    Template(
        "X03",
        "search by cast",
        f"{_M}.movies",
        MFLIX,
        30,
        _by_cast,
        {f"{_M}.movies": [("cast", 1), _NR]},
    ),
    Template(
        "X04",
        "search by cast count",
        f"{_M}.movies",
        MFLIX,
        8,
        _by_cast_count,
        {f"{_M}.movies": [("cast", 1)]},
    ),
    Template(
        "X05",
        "search by genre",
        f"{_M}.movies",
        MFLIX,
        30,
        _by_genre,
        {f"{_M}.movies": [("genres", 1), _NR]},
        note="Genre ticket is a TODO in the course; implemented as its text asks.",
    ),
    Template(
        "X06",
        "search by genre count",
        f"{_M}.movies",
        MFLIX,
        8,
        _by_genre_count,
        {f"{_M}.movies": [("genres", 1)]},
    ),
    Template("X07", "full-text search", f"{_M}.movies", MFLIX, 20, _text),
    Template(
        "X08",
        "faceted search",
        f"{_M}.movies",
        MFLIX,
        10,
        _facets,
        {f"{_M}.movies": [("cast", 1), _NR]},
    ),
    Template(
        "X09",
        "movie page with comments ($lookup let/pipeline)",
        f"{_M}.movies",
        MFLIX,
        40,
        _movie_page,
        {f"{_M}.comments": [("movie_id", 1), ("date", -1)]},
        note="Get Comments ticket: 'joined from the comments collection using expressive $lookup'.",
    ),
    Template("X10", "list all genres", f"{_M}.movies", MFLIX, 5, _all_genres),
    Template("X11", "post a comment", f"{_M}.comments", MFLIX, 8, _add_comment, write=True),
    Template(
        "X12",
        "edit own comment",
        f"{_M}.comments",
        MFLIX,
        3,
        _update_comment,
        write=True,
        note="By _id and email, as the course's update_comment asks.",
    ),
    Template("X13", "delete own comment", f"{_M}.comments", MFLIX, 2, _delete_comment, write=True),
    Template(
        "X14",
        "log in (user by email)",
        f"{_M}.users",
        MFLIX,
        15,
        _login,
        {f"{_M}.users": [("email", 1)]},
    ),
    Template(
        "X15",
        "read session",
        f"{_M}.sessions",
        MFLIX,
        15,
        _session,
        {f"{_M}.sessions": [("user_id", 1)]},
    ),
    Template(
        "X16",
        "store session (upsert)",
        f"{_M}.sessions",
        MFLIX,
        5,
        _session_upsert,
        {f"{_M}.sessions": [("user_id", 1)]},
        write=True,
    ),
    Template("X17", "top 20 commenters report", f"{_M}.comments", MFLIX, 2, _top_commenters),
    # Driver docs and quick starts.
    Template(
        "X18",
        "findOne by title, best rated",
        f"{_M}.movies",
        NODE_DOCS,
        15,
        _find_one_title,
        {f"{_M}.movies": [("title", 1), ("imdb.rating", -1)]},
    ),
    Template(
        "X19",
        "short films sorted by title",
        f"{_M}.movies",
        NODE_DOCS,
        5,
        _short_films,
        {f"{_M}.movies": [("runtime", 1), ("title", 1)]},
    ),
    Template(
        "X20",
        "latest movie with a title",
        f"{_M}.movies",
        PY_QS,
        5,
        _title_by_year,
        {f"{_M}.movies": [("title", 1), ("year", -1)]},
    ),
    Template(
        "X21",
        "first 5 movies with their comments",
        f"{_M}.movies",
        PY_QS,
        3,
        _lookup_comments,
        {f"{_M}.comments": [("movie_id", 1)]},
    ),
    Template(
        "X22",
        "5 movies with more than 2 comments",
        f"{_M}.movies",
        PY_QS,
        2,
        _movies_with_comments,
        {f"{_M}.comments": [("movie_id", 1)]},
    ),
    Template(
        "X23",
        "movies per year",
        f"{_M}.movies",
        PY_QS,
        2,
        _movies_per_year,
        {f"{_M}.movies": [("year", 1)]},
    ),
    Template("X24", "average rating per genre", f"{_M}.movies", MONGOSH_DOCS, 2, _genre_rating),
    Template(
        "X25",
        "listing by name",
        "sample_airbnb.listingsAndReviews",
        NODE_QS,
        20,
        _listing_by_name,
        {"sample_airbnb.listingsAndReviews": [("name", 1)]},
    ),
    Template(
        "X26",
        "min bedrooms and bathrooms, newest reviews",
        "sample_airbnb.listingsAndReviews",
        NODE_QS,
        15,
        _bedrooms,
        {
            "sample_airbnb.listingsAndReviews": [
                ("bedrooms", 1),
                ("bathrooms", 1),
                ("last_review", -1),
            ]
        },
    ),
    Template(
        "X27",
        "cheapest suburbs in a market",
        "sample_airbnb.listingsAndReviews",
        NODE_QS,
        8,
        _suburb_prices,
        {
            "sample_airbnb.listingsAndReviews": [
                ("bedrooms", 1),
                ("address.country", 1),
                ("address.market", 1),
                ("address.suburb", 1),
                ("room_type", 1),
            ]
        },
    ),
    Template(
        "X28",
        "update listing by name",
        "sample_airbnb.listingsAndReviews",
        NODE_QS,
        5,
        _update_listing,
        {"sample_airbnb.listingsAndReviews": [("name", 1)]},
        write=True,
    ),
    Template(
        "X29",
        "set missing property type",
        "sample_airbnb.listingsAndReviews",
        NODE_QS,
        1,
        _missing_type,
        {"sample_airbnb.listingsAndReviews": [("property_type", 1)]},
        write=True,
    ),
    Template(
        "X30",
        "first restaurant of a cuisine",
        "sample_restaurants.restaurants",
        PYMONGO_DOCS,
        10,
        _cuisine_one,
        {"sample_restaurants.restaurants": [("cuisine", 1)]},
    ),
    Template(
        "X31",
        "all restaurants of a cuisine",
        "sample_restaurants.restaurants",
        PYMONGO_DOCS,
        10,
        _cuisine_all,
        {"sample_restaurants.restaurants": [("cuisine", 1)]},
    ),
]

BY_ID = {t.tid: t for t in TEMPLATES}


# ------------------------------------------------------------------ execution


def execute(db: Database[Any], coll_name: str, op: Op, comment: str | None = None) -> int:
    """Run one operation to completion and return the number of documents it returned."""
    coll = db[coll_name]
    kind = op["op"]
    extra: dict[str, Any] = {"comment": comment} if comment else {}
    if kind == "find":
        cursor = coll.find(op.get("filter", {}), op.get("projection"), **extra)
        if op.get("sort"):
            cursor = cursor.sort(op["sort"])
        if op.get("limit"):
            cursor = cursor.limit(op["limit"])
        return sum(1 for _ in cursor)
    if kind == "find_one":
        return int(coll.find_one(op["filter"], **extra) is not None)
    if kind == "count":
        return coll.count_documents(op["filter"], **extra)
    if kind == "aggregate":
        return sum(1 for _ in coll.aggregate(op["pipeline"], **extra))
    if kind == "insert":
        doc = dict(op["doc"])
        coll.insert_one(doc, **extra)
        if "posted" in op:
            op["posted"].append((doc["_id"], doc.get("email", "")))
        return 1
    if kind == "update":
        res = coll.update_one(op["filter"], op["update"], upsert=op.get("upsert", False), **extra)
        return res.modified_count
    if kind == "update_many":
        return coll.update_many(op["filter"], op["update"], **extra).modified_count
    if kind in ("update_comment", "delete_comment"):
        # The app knows the comment id from the page; here it is one this run posted.
        posted: list[tuple[Any, str]] = op["posted"]
        if not posted:
            return 0
        cid, email = posted.pop() if kind == "delete_comment" else posted[-1]
        flt = {"_id": cid, "email": email}
        if kind == "update_comment":
            upd = {"$set": {"text": "Edited.", "date": datetime.now(UTC)}}
            return coll.update_one(flt, upd, **extra).modified_count
        return coll.delete_one(flt, **extra).deleted_count
    raise ValueError(f"unknown op {kind}")


def as_read(op: Op) -> Op | None:
    """The read part of a template, used to measure it for ground truth."""
    kind = op["op"]
    if kind in ("find", "find_one", "count", "aggregate"):
        return op
    if kind in ("update", "update_many"):
        return {"op": "find", "filter": op["filter"], "limit": 1 if kind == "update" else 0}
    return None


def schedule(n_ops: int, seed: int) -> list[str]:
    """Template ids in run order, proportional to the weights, shuffled with a fixed seed."""
    rng = random.Random(seed)
    total = sum(t.weight for t in TEMPLATES)
    ids: list[str] = []
    for t in TEMPLATES:
        ids.extend([t.tid] * max(1, round(n_ops * t.weight / total)))
    rng.shuffle(ids)
    return ids


__all__ = [
    "BY_ID",
    "DATABASES",
    "TEMPLATES",
    "ObjectId",
    "Template",
    "as_read",
    "execute",
    "load_params",
    "schedule",
]
