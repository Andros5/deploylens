# External datasets: DeployLens 1.0.0 on MongoDB 9.0.9

3002 operations from 31 query templates, 32 shapes captured. Analysis took 6.0 s.

Ground truth: best candidate index at least 2x faster and saving at least 1 ms per execution.

| | TP | FP | FN | TN | precision | recall |
|---|---:|---:|---:|---:|---:|---:|
| query templates | 15 | 2 | 0 | 11 | 88% | 100% |

Real problems detected with an index within 25% of the oracle's best: 14 of 15.

| id | template | runs | as found ms | plan | best index (oracle) | best ms | truth | DeployLens | DeployLens index | its ms | verdict |
|---|---|---:|---:|---|---|---:|---|---|---|---:|---|
| X01 | home page (sorted by reviews) | 475 | 13.3 | COLLSCAN+SORT | {tomatoes.viewer.numReviews: -1} | 1.3 | problem | DL001, DL003 | {tomatoes.viewer.numReviews: -1} | 1.3 | verified |
| X02 | home page count | 119 | 4.4 |  |  | n/a | fine | - |  | n/a |  |
| X03 | search by cast | 237 | 9.7 | COLLSCAN+SORT | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.61 | problem | DL001, DL003 | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.74 | verified |
| X04 | search by cast count | 63 | 11.0 | COLLSCAN | {cast: 1} | 1.3 | problem | DL001 | {cast: 1} | 1.0 | verified |
| X05 | search by genre | 237 | 9.7 | COLLSCAN+SORT | {genres: 1, tomatoes.viewer.numReviews: -1} | 1.9 | problem | DL001, DL003 | {genres: 1, tomatoes.viewer.numReviews: -1} | 1.7 | verified |
| X06 | search by genre count | 63 | 7.8 | COLLSCAN | {genres: 1} | 1.3 | problem | DL001 | {genres: 1} | 1.2 | verified |
| X07 | full-text search | 158 | 1.2 | IXSCAN+SORT+TEXT_MATCH |  | n/a | fine | - |  | n/a |  |
| X08 | faceted search | 79 | 11.0 | COLLSCAN+SORT | {cast: 1, tomatoes.viewer.numReviews: -1} | 1.4 | problem | DL001, DL003 | {cast: 1, tomatoes.viewer.numReviews: -1} | 0.88 | verified |
| X09 | movie page with comments ($lookup let/pipeline) | 317 | 13.8 | IXSCAN | {movie_id: 1} | 0.98 | problem | DL007 | {movie_id: 1, date: -1} | 1.3 | verified |
| X10 | list all genres | 40 | 21.5 | COLLSCAN |  | n/a | fine | - |  | n/a |  |
| X11 | post a comment | 63 | write only | | | | | - | | | |
| X12 | edit own comment | 24 | write only | | | | | - | | | |
| X13 | delete own comment | 16 | write only | | | | | - | | | |
| X14 | log in (user by email) | 119 | 0.78 | IXSCAN | {email: 1} | 0.72 | fine | - |  | n/a |  |
| X15 | read session | 119 | 0.86 | IXSCAN | {user_id: 1} | 0.74 | fine | - |  | n/a |  |
| X16 | store session (upsert) | 40 | 0.84 | IXSCAN | {user_id: 1} | 0.66 | fine | - |  | n/a |  |
| X17 | top 20 commenters report | 16 | 10.1 | COLLSCAN |  | n/a | fine | - |  | n/a |  |
| X18 | findOne by title, best rated | 119 | 10.8 | COLLSCAN+SORT | {title: 1, imdb.rating: -1} | 0.77 | problem | DL001, DL003 | {title: 1, imdb.rating: -1} | 0.83 | verified |
| X19 | short films sorted by title | 40 | 9.1 | COLLSCAN+SORT | {runtime: 1} | 2.4 | problem | DL001, DL003 | {runtime: 1, title: 1} | 2.2 | verified |
| X20 | latest movie with a title | 40 | 7.0 | COLLSCAN+SORT | {title: 1} | 0.79 | problem | DL001, DL003 | {title: 1, year: -1} | 0.64 | verified |
| X21 | first 5 movies with their comments | 24 | 39.4 | COLLSCAN+EQ_LOOKUP | {movie_id: 1} | 1.0 | problem | DL007 | {movie_id: 1} | 1.2 | verified |
| X22 | 5 movies with more than 2 comments | 16 | 6492.4 | COLLSCAN+EQ_LOOKUP | {movie_id: 1} | 10.7 | problem | DL007 | {movie_id: 1} | 7.8 | verified |
| X23 | movies per year | 16 | 11.0 | COLLSCAN | {year: 1} | 7.6 | fine | DL001 | {year: 1} | 4.8 | verified |
| X24 | average rating per genre | 16 | 22.5 | COLLSCAN |  | n/a | fine | - |  | n/a |  |
| X25 | listing by name | 158 | 0.95 | IXSCAN |  | n/a | fine | - |  | n/a |  |
| X26 | min bedrooms and bathrooms, newest reviews | 119 | 8.5 | COLLSCAN+SORT | {bedrooms: 1, bathrooms: 1, last_review: -1} | 1.9 | problem | DL001, DL003 | {bathrooms: 1, bedrooms: 1, last_review: -1} | 1.8 | verified |
| X27 | cheapest suburbs in a market | 63 | 8.4 | COLLSCAN | {address.market: 1, address.country: 1} | 1.3 | problem | DL001 | {address.country: 1, address.market: 1, bedrooms: 1, room_type: 1, address.suburb: 1} | 2.0 | verified |
| X28 | update listing by name | 40 | 0.82 | IXSCAN |  | n/a | fine | - |  | n/a |  |
| X29 | set missing property type | 8 | 0.74 | IXSCAN | {property_type: 1} | 0.78 | fine | - |  | n/a |  |
| X30 | first restaurant of a cuisine | 79 | 0.80 | COLLSCAN | {cuisine: 1} | 0.64 | fine | DL001 | {cuisine: 1} | 0.73 | verified |
| X31 | all restaurants of a cuisine | 79 | 8.2 | COLLSCAN | {cuisine: 1} | 2.4 | problem | DL001 | {cuisine: 1} | 3.1 | verified |

## Findings not tied to a query


## Index usage after the workload ($indexStats)

- sample_mflix.comments _id_: 40 ops
- sample_mflix.embedded_movies _id_: 0 ops
- sample_mflix.movies _id_: 317 ops
- sample_mflix.movies cast_text_fullplot_text_genres_text_title_text: 158 ops
- sample_mflix.sessions _id_: 0 ops
- sample_mflix.sessions user_id_1: 159 ops
- sample_mflix.theaters _id_: 0 ops
- sample_mflix.theaters geo index: 0 ops
- sample_mflix.users _id_: 0 ops
- sample_mflix.users email_1: 120 ops
- sample_airbnb.listingsAndReviews _id_: 0 ops
- sample_airbnb.listingsAndReviews name_1: 199 ops
- sample_airbnb.listingsAndReviews address.location_2dsphere: 0 ops
- sample_airbnb.listingsAndReviews property_type_1_room_type_1_beds_1: 8 ops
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
