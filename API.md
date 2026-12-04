# URL shortener API and schema

| Operation | Input | Successful result | Errors |
| --- | --- | --- | --- |
| POST /links | JSON with required HTTP(S) `url`; optional custom `alias` and integer `ttl_seconds` | 201 with JSON `alias` and `path` | 400 invalid input, 409 duplicate alias |
| GET /r/{alias} | Alias | 302 with `Location` and `Cache-Control: no-store` | 404 missing or expired link |
| GET /links/{alias}/stats | Alias | 200 with JSON `clicks` | 404 unknown link |

Aliases are 3–32 ASCII letters, digits, underscores, or hyphens. TTLs are 1–31,536,000 seconds. Omitting TTL creates a non-expiring link. Statistics count accepted redirects, including repeated visits. Expired links retain their historical count.

SQLite table `links` has four columns. `alias` is the text primary key, `url` is required text, `expires` is a nullable Unix timestamp, and `clicks` is a required integer defaulting to zero. The redirect operation uses one SQL statement to check expiration and atomically increment the counter.
