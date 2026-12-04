import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from shortener import server

class ShortenerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.http = server(Path(temp.name) / "test.sqlite", 0)
        self.addCleanup(self.http.server_close)
        worker = Thread(target=self.http.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)
        self.client = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)
        self.addCleanup(self.client.close)

    def request(self, method, path, body=None):
        self.client.request(method, path, None if body is None else json.dumps(body))
        response = self.client.getresponse()
        return response.status, dict(response.getheaders()), response.read()

    def test_create_redirect_analytics(self):
        self.assertEqual(self.request("POST", "/links", {"url": "https://example.org", "alias": "demo"})[0], 201)
        status, headers, _ = self.request("GET", "/r/demo")
        self.assertEqual((status, headers["Location"]), (302, "https://example.org"))
        self.assertEqual(json.loads(self.request("GET", "/links/demo/stats")[2]), {"clicks": 1})

    def test_invalid_and_duplicate(self):
        self.assertEqual(self.request("POST", "/links", {"url": "file:///private"})[0], 400)
        self.assertEqual(self.request("GET", "/r/absent")[0], 404)
        body = {"url": "https://example.org", "alias": "duplicate"}
        self.assertEqual(self.request("POST", "/links", body)[0], 201)
        self.assertEqual(self.request("POST", "/links", body)[0], 409)

    def test_redirect_expiration_boundary(self):
        store = self.http.store
        alias = store.create("https://example.org", ttl=60)
        from contextlib import closing
        with closing(store.connect()) as db:
            expires = db.execute("SELECT expires FROM links WHERE alias=?", (alias,)).fetchone()[0]
        self.assertIsNotNone(store.redirect(alias, now=expires - 1))
        self.assertIsNone(store.redirect(alias, now=expires))
        self.assertEqual(store.stats(alias), {"clicks": 1})

    def test_expiration_preserves_analytics(self):
        store = self.http.store
        alias = store.create("https://example.org", ttl=60)
        self.assertIsNotNone(store.redirect(alias))
        self.assertIsNone(store.redirect(alias, now=float("inf")))
        self.assertEqual(store.stats(alias), {"clicks": 1})

    @unittest.skipUnless(Path("generated-contract.json").is_file(), "No model-generated contract")
    def test_generated_contract(self):
        spec = json.loads(Path("generated-contract.json").read_text())
        alias, destination = spec["alias"], spec["destination"]
        status, _, body = self.request("POST", "/links", {"alias": alias, "url": destination})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body)["path"], f"/r/{alias}")
        for _ in range(spec["redirects"]):
            status, headers, _ = self.request("GET", f"/r/{alias}")
            self.assertEqual((status, headers["Location"]), (302, destination))
        status, _, body = self.request("GET", f"/links/{alias}/stats")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"clicks": spec["expected_clicks"]})

    def test_analytics_is_aggregate_only(self):
        store = self.http.store
        alias = store.create("https://example.org")
        store.redirect(alias)
        store.redirect(alias)
        self.assertEqual(set(store.stats(alias)), {"clicks"})
        self.assertEqual(store.stats(alias)["clicks"], 2)

if __name__ == "__main__":
    unittest.main()
