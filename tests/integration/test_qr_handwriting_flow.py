"""End-to-end integration tests for the QR Capture & Handwriting Recognizer HTTP server."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from src.server import TutorAppContext, create_server


ROOT_DIR = Path(__file__).resolve().parent.parent.parent

SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class QRHandwritingIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["QUIET_HTTP_LOGS"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.ctx = TutorAppContext(
            root_dir=ROOT_DIR,
            db_path=tmp_path / "integration.db",
            uploads_dir=tmp_path / "uploads",
            default_vision_mode="mock",
            signing_secret="integration-secret",
        )
        self.server = create_server(self.ctx, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.http = requests.Session()
        self.http.trust_env = False
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.http.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def test_full_qr_mobile_upload_reversal_and_sqlite_persistence(self) -> None:
        # 1. Health, theme, and curriculum endpoints
        health = self.http.get(f"{self.base_url}/api/health", timeout=5)
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["grade_level"], 1)

        theme = self.http.get(f"{self.base_url}/api/theme", timeout=5)
        self.assertEqual(theme.status_code, 200)
        self.assertEqual(theme.json()["theme_id"], "blank")

        ex_resp = self.http.get(f"{self.base_url}/api/curriculum/exercises", timeout=5)
        self.assertEqual(ex_resp.status_code, 200)
        self.assertGreaterEqual(len(ex_resp.json()["exercises"]), 9)

        # 2. Create QR session for missing-addend exercise (watches digit '3')
        create_resp = self.http.post(
            f"{self.base_url}/api/qr/sessions",
            json={"exercise_id": "g1-math-ops-003", "base_url": self.base_url},
            timeout=5,
        )
        self.assertEqual(create_resp.status_code, 201)
        session = create_resp.json()
        token = session["token"]
        session_id = session["session_id"]
        self.assertIn("<svg", session["qr_svg"])

        # 3. Mobile opens the QR link
        mobile_page = self.http.get(f"{self.base_url}/capture/{token}", timeout=5)
        self.assertEqual(mobile_page.status_code, 200)
        self.assertIn("AI Tutor Paper Camera", mobile_page.text)

        mobile_sess = self.http.get(f"{self.base_url}/api/mobile/session/{token}", timeout=5)
        self.assertEqual(mobile_sess.status_code, 200)
        self.assertEqual(mobile_sess.json()["session"]["status"], "mobile_connected")

        # 4. Mobile uploads handwritten photo via multipart/form-data (reversal_3 scenario)
        upload_resp = self.http.post(
            f"{self.base_url}/api/mobile/upload/{token}",
            files={"photo": ("paper.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "reversal_3"},
            timeout=5,
        )
        self.assertEqual(upload_resp.status_code, 200)
        sub = upload_resp.json()["submission"]
        self.assertTrue(sub["is_answer_correct"])
        self.assertTrue(sub["needs_remediation"])
        self.assertEqual(sub["remediation_id"], "rem-digit-3")
        self.assertEqual(sub["remediation_drill"]["character"], "3")

        # 5. Verify image is served and SQLite history persisted
        img_resp = self.http.get(f"{self.base_url}{sub['image_url']}", timeout=5)
        self.assertEqual(img_resp.status_code, 200)
        self.assertEqual(img_resp.content, SAMPLE_PNG)

        hist = self.http.get(f"{self.base_url}/api/submissions", timeout=5)
        self.assertEqual(hist.status_code, 200)
        self.assertEqual(len(hist.json()["submissions"]), 1)

        # 6. Verify session events include REVERSAL_DETECTED and SET_EVALUATED
        sess_state = self.http.get(f"{self.base_url}/api/qr/sessions/{session_id}", timeout=5).json()
        event_types = [e["event_type"] for e in sess_state["events"]]
        self.assertIn("SESSION_OPENED_ON_MOBILE", event_types)
        self.assertIn("PHOTO_UPLOADED", event_types)
        self.assertIn("REVERSAL_DETECTED", event_types)
        self.assertIn("SET_EVALUATED", event_types)

        # 7. Re-evaluate the saved photo under 'perfect' scenario
        reeval = self.http.post(
            f"{self.base_url}/api/submissions/{sub['submission_id']}/reevaluate",
            json={"mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(reeval.status_code, 200)
        self.assertFalse(reeval.json()["submission"]["needs_remediation"])

    def test_blurry_photo_triggers_rescan_and_json_base64_upload_works(self) -> None:
        create_resp = self.http.post(
            f"{self.base_url}/api/qr/sessions",
            json={
                "custom_exercise": {
                    "prompt_text": "Write a neat letter b",
                    "expected_answer": "b",
                    "watch_reversals": ["b", "d"],
                },
                "base_url": self.base_url,
            },
            timeout=5,
        )
        self.assertEqual(create_resp.status_code, 201)
        session = create_resp.json()

        b64_img = base64.b64encode(SAMPLE_PNG).decode("ascii")
        upload_resp = self.http.post(
            f"{self.base_url}/api/mobile/upload/{session['token']}",
            json={
                "image_base64": f"data:image/png;base64,{b64_img}",
                "mode": "mock",
                "mock_scenario": "blurry",
            },
            timeout=5,
        )
        self.assertEqual(upload_resp.status_code, 200)
        sub = upload_resp.json()["submission"]
        self.assertEqual(sub["image_quality"], "blurry")

        sess_state = self.http.get(
            f"{self.base_url}/api/qr/sessions/{session['session_id']}", timeout=5
        ).json()
        self.assertEqual(sess_state["session"]["status"], "rescan_needed")
        event_types = [e["event_type"] for e in sess_state["events"]]
        self.assertIn("RESCAN_REQUIRED", event_types)

    def test_rejects_invalid_token_and_non_image_upload(self) -> None:
        bad = self.http.get(f"{self.base_url}/api/mobile/session/bad.token.sig", timeout=5)
        self.assertEqual(bad.status_code, 401)

        create_resp = self.http.post(
            f"{self.base_url}/api/qr/sessions",
            json={"exercise_id": "g1-math-ops-001", "base_url": self.base_url},
            timeout=5,
        ).json()
        bad_upload = self.http.post(
            f"{self.base_url}/api/mobile/upload/{create_resp['token']}",
            files={"photo": ("evil.txt", b"hello world", "text/plain")},
            timeout=5,
        )
        self.assertEqual(bad_upload.status_code, 400)

    def test_sse_stream_delivers_live_upload_and_evaluation_events(self) -> None:
        # Also verify desktop static assets serve cleanly
        for path in ("/", "/static/styles.css", "/static/desktop.js", "/static/mobile.js"):
            resp = self.http.get(f"{self.base_url}{path}", timeout=5)
            self.assertEqual(resp.status_code, 200, f"Failed to serve {path}")

        session = self.http.post(
            f"{self.base_url}/api/qr/sessions",
            json={"exercise_id": "g1-math-ops-003", "base_url": self.base_url},
            timeout=5,
        ).json()

        received_events: list[str] = []
        connected_flag = threading.Event()

        def listen_sse() -> None:
            with self.http.get(
                f"{self.base_url}/api/qr/sessions/{session['session_id']}/events",
                stream=True,
                timeout=10,
            ) as resp:
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if raw_line and raw_line.startswith("event: "):
                        ev_name = raw_line[len("event: "):].strip()
                        received_events.append(ev_name)
                        if ev_name == "CONNECTED":
                            connected_flag.set()
                        if ev_name == "SET_EVALUATED":
                            break

        listener = threading.Thread(target=listen_sse, daemon=True)
        listener.start()
        self.assertTrue(connected_flag.wait(timeout=3), "SSE stream did not connect in time")

        upload = self.http.post(
            f"{self.base_url}/api/mobile/upload/{session['token']}",
            files={"photo": ("paper.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "reversal_3"},
            timeout=5,
        )
        self.assertEqual(upload.status_code, 200)
        listener.join(timeout=5)

        self.assertIn("CONNECTED", received_events)
        self.assertIn("PHOTO_UPLOADED", received_events)
        self.assertIn("REVERSAL_DETECTED", received_events)
        self.assertIn("SET_EVALUATED", received_events)

    @patch("src.vision.handwriting_evaluator._build_http_session")
    def test_local_ollama_status_and_reevaluate_end_to_end(
        self, mock_build_sess: MagicMock
    ) -> None:
        fake_session = MagicMock()

        tags_resp = MagicMock()
        tags_resp.status_code = 200
        tags_resp.raise_for_status.return_value = None
        tags_resp.json.return_value = {
            "models": [{"name": "qwen3-vl:4b"}, {"name": "gemma4:e4b"}]
        }
        fake_session.get.return_value = tags_resp

        chat_resp = MagicMock()
        chat_resp.status_code = 200
        chat_resp.json.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "image_quality": "clear",
                        "transcribed_work": "Random grocery list",
                        "is_answer_correct": False,
                        "completeness_ok": False,
                        "missing_elements": ["photo does not match the current question"],
                        "detected_reversals": [],
                        "neatness_score": 0.75,
                        "needs_remediation": False,
                        "remediation_id": None,
                        "encouraging_feedback": "This looks like a different page! Snap a photo of 7 + 5 = ___.",
                        "parent_notes": "Off-topic page detected by local Ollama.",
                    }
                )
            }
        }
        fake_session.post.return_value = chat_resp
        mock_build_sess.return_value = fake_session

        # 1. Check /api/ollama/status lists both installed models
        ollama_status = self.http.get(f"{self.base_url}/api/ollama/status", timeout=5)
        self.assertEqual(ollama_status.status_code, 200)
        status_json = ollama_status.json()
        self.assertTrue(status_json["reachable"])
        self.assertIn("qwen3-vl:4b", status_json["installed_models"])
        self.assertIn("gemma4:e4b", status_json["installed_models"])

        # 2. Upload once in mock mode, then re-evaluate using local_ollama + gemma4:e4b
        session = self.http.post(
            f"{self.base_url}/api/qr/sessions",
            json={"exercise_id": "g1-math-ops-001", "base_url": self.base_url},
            timeout=5,
        ).json()
        upload = self.http.post(
            f"{self.base_url}/api/mobile/upload/{session['token']}",
            files={"photo": ("paper.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        ).json()
        sub_id = upload["submission"]["submission_id"]

        reeval = self.http.post(
            f"{self.base_url}/api/submissions/{sub_id}/reevaluate",
            json={"mode": "local_ollama", "model": "gemma4:e4b"},
            timeout=5,
        )
        self.assertEqual(reeval.status_code, 200)
        new_sub = reeval.json()["submission"]
        self.assertEqual(new_sub["evaluator_mode"], "local_ollama")
        self.assertEqual(new_sub["model_name"], "gemma4:e4b")
        self.assertFalse(new_sub["is_answer_correct"])
        self.assertIn("photo does not match the current question", new_sub["evaluation"]["missing_elements"])


if __name__ == "__main__":
    unittest.main()
