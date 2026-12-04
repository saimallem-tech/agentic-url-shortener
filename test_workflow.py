import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer
import unittest

ROOT = Path(__file__).resolve().parent

class ModelEndpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert request["model"] == "test-model"
        proposal = {
            "acceptance": ["Redirect after successful creation"],
            "design": "Persist the validated link in SQLite",
            "risks": ["Duplicate aliases"],
            "test": {"alias":"trial", "destination":"https://example.org", "redirects":3, "expected_clicks":3},
        }
        result = {"choices": [{"message": {"content": json.dumps(proposal)}}]}
        payload = json.dumps(result).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass

class WorkflowTests(unittest.TestCase):
    def launch(self, scenario, output, *flags, env=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "workflow.py"), scenario, "--out", str(output), *flags],
            capture_output=True, text=True, timeout=50, env=env,
        )

    def test_resume_invalidates_draft(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "run"
            self.assertEqual(self.launch("ambiguous", output).returncode, 1)
            result = self.launch("ambiguous", output, "--resume", "--decision", "aggregate",
                                 "--approve-design", "--approve-release")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('"invalidated": ["requirements", "design"]', (output / "events.jsonl").read_text())
            self.assertTrue((output / "candidate.py").is_file())

    def test_denied_release_rolls_back(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "run"
            self.assertEqual(self.launch("brownfield", output, "--approve-design").returncode, 1)
            metrics = json.loads((output / "metrics.json").read_text())
            self.assertEqual((metrics["retries"], metrics["rollbacks"]), (1, 1))
            self.assertFalse((output / "candidate.py").exists())

    def test_live_planning_transport_and_gate(self):
        with HTTPServer(("127.0.0.1", 0), ModelEndpoint) as server, TemporaryDirectory() as tmp:
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                env = {**os.environ, "ASSESSMENT_MODEL_URL": f"http://127.0.0.1:{server.server_port}",
                       "ASSESSMENT_MODEL": "test-model", "ASSESSMENT_MODEL_KEY": ""}
                output = Path(tmp) / "run"
                result = self.launch("greenfield", output, "--live", env=env)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("model_plan_received", (output / "events.jsonl").read_text())
                self.assertFalse((output / "candidate.py").exists())
                self.assertTrue(any("Persist the validated link" in p.read_text() for p in output.glob("design-*.json")))
                result = self.launch("greenfield", output, "--live", "--resume",
                                     "--approve-design", "--approve-release", env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("test_generated_contract", (output / "tests-attempt-1.txt").read_text())
                self.assertTrue((output / "candidate.py").is_file())
            finally:
                server.shutdown()
                worker.join()
