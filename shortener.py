"""Local URL shortener. Start with python3 shortener.py."""
import json
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit

SCHEMA = """CREATE TABLE IF NOT EXISTS links (
    alias TEXT PRIMARY KEY, url TEXT NOT NULL, expires REAL,
    clicks INTEGER NOT NULL DEFAULT 0
)"""

class Store:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.execute(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5, isolation_level=None)

    def create(self, url, alias=None, ttl=None):
        if not isinstance(url, str) or len(url) > 2048 or any(c.isspace() or ord(c) < 32 or c == chr(127) or c == chr(92) for c in url):
            raise ValueError("Invalid destination")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
            raise ValueError("Use an HTTP(S) URL without credentials")
        parsed.port  # Validate explicit port.
        alias = secrets.token_urlsafe(6) if alias is None else alias
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", alias):
            raise ValueError("Invalid alias")
        if ttl is not None and (type(ttl) is not int or not 1 <= ttl <= 31536000):
            raise ValueError("ttl_seconds must be an integer between 1 and 31536000")
        expires = None if ttl is None else time.time() + ttl
        with closing(self.connect()) as db:
            db.execute("INSERT INTO links(alias,url,expires) VALUES (?,?,?)", (alias, url, expires))
        return alias

    def redirect(self, alias, now=None):
        with closing(self.connect()) as db:
            return db.execute(
                "UPDATE links SET clicks=clicks+1 WHERE alias=? AND (expires IS NULL OR expires>?) RETURNING url",
                (alias, time.time() if now is None else now),
            ).fetchone()

    def stats(self, alias):
        with closing(self.connect()) as db:
            row = db.execute("SELECT clicks FROM links WHERE alias=?", (alias,)).fetchone()
        return None if row is None else {"clicks": row[0]}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Keep request paths and client addresses out of demo logs.

    def reply(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.path != "/links":
            return self.reply(404, {"error": "Route not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 8192:
                raise ValueError("Request body must be between 1 and 8192 bytes")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            url = body.get("url")
            alias = self.server.store.create(url, body.get("alias"), body.get("ttl_seconds"))
            return self.reply(201, {"alias": alias, "path": "/r/" + alias})
        except (ValueError, UnicodeError) as error:
            return self.reply(400, {"error": str(error)})
        except sqlite3.IntegrityError:
            return self.reply(409, {"error": "Alias already exists"})

    def do_GET(self):
        if match := re.fullmatch(r"/links/([A-Za-z0-9_-]{3,32})/stats", self.path):
            stats = self.server.store.stats(match[1])
            if stats is not None:
                return self.reply(200, stats)
        if match := re.fullmatch(r"/r/([A-Za-z0-9_-]{3,32})", self.path):
            target = self.server.store.redirect(match[1])
            if target:
                from urllib.parse import quote
                self.send_response(302)
                self.send_header("Location", quote(target[0], safe=":/?#[]@!$&'()*+,;=%"))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
        return self.reply(404, {"error": "Link or route not found"})

def server(path, port=8080):
    listener = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    listener.store = Store(path)
    return listener

if __name__ == "__main__":
    with server(Path("links.sqlite")) as listener:
        print("Listening on http://127.0.0.1:8080")
        listener.serve_forever()
