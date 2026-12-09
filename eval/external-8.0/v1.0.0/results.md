# External datasets: DeployLens 1.0.0 on MongoDB 8.0.40

3002 operations from 31 query templates, 32 shapes captured. Analysis took 5.97 s.

Ground truth: best candidate index at least 2x faster and saving at least 1 ms per execution.

| | TP | FP | FN | TN | precision | recall |
|---|---:|---:|---:|---:|---:|---:|
| query templates | 16 | 6 | 0 | 6 | 73% | 100% |

Real problems detected with an index within 25% of the oracle's best: 13 of 16.

| id | template | runs | as found ms | plan | best index (oracle) | best ms | truth | DeployLens | DeployLens index | its ms | verdict |
|---|---|---:|---:|---|---|---:|---|---|---|---:|---|
| X01 | home page (sorted by reviews) | 475 | 13.2 | COLLSCAN+SORT | {tomatoes.viewer.numReviews: -1} | 1.4 | problem | DL001, DL003 | {tomatoes.viewer.numReviews: -1} | 1.4 | None |
| X02 | home page count | 119 | 6.4 |  |  | n/a | fine | DL001 |  | n/a |  |
| X03 | search by cast | 237 | 13.2 | COLLSCAN+SORT | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.85 | problem | DL001, DL003 | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.90 | None |
| X04 | search by cast count | 63 | 8.8 | COLLSCAN | {cast: 1} | 0.88 | problem | DL001 | {cast: 1} | 0.88 | None |
| X05 | search by genre | 237 | 9.8 | COLLSCAN+SORT | {genres: 1, tomatoes.viewer.numReviews: -1} | 1.1 | problem | DL001, DL003 | {genres: 1, tomatoes.viewer.numReviews: -1} | 1.0 | None |
| X06 | search by genre count | 63 | 6.6 | COLLSCAN | {genres: 1} | 1.0 | problem | DL001 | {genres: 1} | 1.3 | None |
| X07 | full-text search | 158 | 0.83 | IXSCAN+SORT+TEXT_MATCH |  | n/a | fine | DL003 |  | n/a |  |
| X08 | faceted search | 79 | 10.2 | COLLSCAN+SORT | {cast: 1, tomatoes.viewer.numReviews: -1} | 1.0 | problem | DL001, DL003 | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.91 | None |
| X09 | movie page with comments ($lookup let/pipeline) | 317 | 11.9 | IXSCAN | {movie_id: 1} | 0.92 | problem | DL002, DL003 |  | n/a |  |
| X10 | list all genres | 40 | 21.6 | COLLSCAN |  | n/a | fine | DL001 |  | n/a |  |
| X11 | post a comment | 63 | write only | | | | | - | | | |
| X12 | edit own comment | 24 | write only | | | | | - | | | |
| X13 | delete own comment | 16 | write only | | | | | - | | | |
| X14 | log in (user by email) | 119 | 0.53 | IXSCAN | {email: 1} | 0.51 | fine | - |  | n/a |  |
| X15 | read session | 119 | 0.46 | IXSCAN | {user_id: 1} | 0.58 | fine | - |  | n/a |  |
| X16 | store session (upsert) | 40 | 0.54 | IXSCAN | {user_id: 1} | 0.53 | fine | - |  | n/a |  |
| X17 | top 20 commenters report | 16 | 8.9 | COLLSCAN |  | n/a | fine | DL001, DL003 |  | n/a |  |
| X18 | findOne by title, best rated | 119 | 11.0 | COLLSCAN+SORT | {title: 1} | 0.97 | problem | DL001, DL003 | {title: 1, imdb.rating: -1} | 0.97 | None |
| X19 | short films sorted by title | 40 | 13.0 | COLLSCAN+SORT | {runtime: 1, title: 1} | 2.9 | problem | DL001, DL003 |  | n/a | None |
| X20 | latest movie with a title | 40 | 8.1 | COLLSCAN+SORT | {title: 1} | 1.2 | problem | DL001, DL003 | {title: 1, year: -1} | 0.86 | None |
| X21 | first 5 movies with their comments | 24 | 39.8 | COLLSCAN+EQ_LOOKUP | {movie_id: 1} | 1.2 | problem | DL007 | {movie_id: 1} | 1.1 | None |
| X22 | 5 movies with more than 2 comments | 16 | 6769.1 | COLLSCAN+EQ_LOOKUP | {movie_id: 1} | 12.9 | problem | DL007 | {movie_id: 1} | 9.3 | None |
| X23 | movies per year | 16 | 15.3 | COLLSCAN | {year: 1} | 5.5 | problem | DL001, DL003 | {year: 1} | 7.0 | None |
| X24 | average rating per genre | 16 | 26.4 | COLLSCAN |  | n/a | fine | DL001, DL003 |  | n/a |  |
| X25 | listing by name | 158 | 0.58 | IXSCAN |  | n/a | fine | - |  | n/a |  |
| X26 | min bedrooms and bathrooms, newest reviews | 119 | 10.3 | COLLSCAN+SORT | {bedrooms: 1, last_review: -1} | 2.5 | problem | DL001, DL003 |  | n/a | None |
| X27 | cheapest suburbs in a market | 63 | 14.1 | COLLSCAN | {room_type: 1, address.market: 1, bedrooms: 1} | 1.3 | problem | DL001, DL003 | {address.country: 1, address.market: 1, bedrooms: 1, room_type: 1, address.suburb: 1} | 1.5 | None |
| X28 | update listing by name | 40 | 0.57 | IXSCAN |  | n/a | fine | - |  | n/a |  |
| X29 | set missing property type | 8 | 0.56 | IXSCAN | {property_type: 1} | 0.54 | fine | - |  | n/a |  |
| X30 | first restaurant of a cuisine | 79 | 0.69 | COLLSCAN | {cuisine: 1} | 0.55 | fine | DL001 | {cuisine: 1} | 0.52 | None |
| X31 | all restaurants of a cuisine | 79 | 9.5 | COLLSCAN | {cuisine: 1} | 2.2 | problem | DL001 | {cuisine: 1} | 2.5 | None |

## Findings not tied to a query


## Index usage after the workload ($indexStats)

- sample_mflix.comments _id_: 40 ops
- sample_mflix.embedded_movies _id_: 0 ops
- sample_mflix.movies _id_: 317 ops
- sample_mflix.movies cast_text_fullplot_text_genres_text_title_text: 158 ops
- sample_mflix.sessions user_id_1: 159 ops
- sample_mflix.sessions _id_: 0 ops
- sample_mflix.theaters geo index: 0 ops
- sample_mflix.theaters _id_: 0 ops
- sample_mflix.users email_1: 120 ops
- sample_mflix.users _id_: 0 ops
- sample_airbnb.listingsAndReviews _id_: 0 ops
- sample_airbnb.listingsAndReviews address.location_2dsphere: 0 ops
- sample_airbnb.listingsAndReviews property_type_1_room_type_1_beds_1: 8 ops
- sample_airbnb.listingsAndReviews name_1: 199 ops
- sample_restaurants.neighborhoods _id_: 0 ops
- sample_restaurants.restaurants _id_: 0 ops

## Schema facts (whole collections)

| collection | docs | avg bytes | p95 bytes | max bytes | longest array |
|---|---:|---:|---:|---:|---|
| sample_mflix.comments | 41126 | 284 | 328 | 348 |  |
| sample_mflix.embedded_movies | 3483 | 23810 | 25112 | 27495 | writers (25) |
| sample_mflix.movies | 21349 | 1598 | 2407 | 8922 | writers (31) |
| sample_mflix.sessions | 38 | 101 | 97 | 540 |  |
| sample_mflix.theaters | 1564 | 224 | 243 | 266 |  |
| sample_mflix.users | 185 | 160 | 168 | 177 |  |
| sample_airbnb.listingsAndReviews | 5555 | 16987 | 64699 | 241578 | reviews (533) |
| sample_restaurants.neighborhoods | 195 | 17384 | 69838 | 479686 |  |
| sample_restaurants.restaurants | 25359 | 419 | 541 | 694 | grades (9) |
