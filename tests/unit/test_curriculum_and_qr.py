"""Unit tests for curriculum loader, QR session bridge, and Gemini handwriting evaluator."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.curriculum_loader import load_curriculum, load_theme
from src.core.database import Database
from src.core.event_bus import EventBus
from src.vision.handwriting_evaluator import (
    HandwritingEvaluator,
    VisionEvaluationError,
    build_grading_prompt,
    normalize_evaluation,
)
from src.vision.qr_session_bridge import (
    QRSessionBridge,
    QRTokenError,
    UploadValidationError,
    detect_image_mime_from_bytes,
)


ROOT_DIR = Path(__file__).resolve().parent.parent.parent

# Minimal valid 1x1 PNG bytes
SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class CurriculumAndThemeTests(unittest.TestCase):
    def test_load_grade_1_curriculum_and_theme(self) -> None:
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        self.assertEqual(bundle.grade_level, 1)
        self.assertGreaterEqual(len(bundle.paper_exercises()), 9)
        self.assertIn("rem-digit-3", bundle.drills_by_id)
        self.assertIn("rem-letter-b", bundle.drills_by_id)
        self.assertEqual(bundle.get_drill_for_character("3")["remediation_id"], "rem-digit-3")

        theme = load_theme(ROOT_DIR / "themes", "blank")
        self.assertEqual(theme["theme_id"], "blank")
        self.assertEqual(theme["tokens"]["background_primary"], "#FFFFFF")


class QRBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.db = Database(tmp_path / "test.db")
        self.bus = EventBus()
        self.bridge = QRSessionBridge(
            db=self.db,
            event_bus=self.bus,
            uploads_dir=tmp_path / "uploads",
            signing_secret="test-secret-key",
            default_ttl_seconds=120,
        )
        self.bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        self.exercise = self.bundle.exercises_by_id["g1-math-ops-003"]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_create_and_verify_qr_session(self) -> None:
        created = self.bridge.create_session(
            exercise=self.exercise,
            base_url="http://192.168.1.50:8000",
        )
        self.assertIn("<svg", created["qr_svg"])
        self.assertTrue(created["capture_url"].startswith("http://192.168.1.50:8000/capture/"))

        verified = self.bridge.verify_token(created["token"])
        self.assertEqual(verified["session_id"], created["session_id"])
        self.assertEqual(verified["exercise_id"], "g1-math-ops-003")

    def test_rejects_tampered_and_expired_tokens(self) -> None:
        created = self.bridge.create_session(
            exercise=self.exercise,
            base_url="http://127.0.0.1:8000",
            ttl_seconds=60,
        )
        tampered = created["token"][:-1] + ("0" if created["token"][-1] != "0" else "1")
        with self.assertRaises(QRTokenError) as ctx:
            self.bridge.verify_token(tampered)
        self.assertEqual(ctx.exception.status_code, 401)

        # Force expiration in SQLite
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE qr_sessions SET expires_at = ? WHERE session_id = ?",
                (time.time() - 5, created["session_id"]),
            )
        with self.assertRaises(QRTokenError) as exp_ctx:
            self.bridge.verify_token(created["token"])
        self.assertEqual(exp_ctx.exception.status_code, 410)

    def test_image_signature_and_path_traversal_checks(self) -> None:
        self.assertEqual(detect_image_mime_from_bytes(SAMPLE_PNG), "image/png")
        self.assertEqual(detect_image_mime_from_bytes(b"\xff\xd8\xff\xe0test"), "image/jpeg")
        with self.assertRaises(UploadValidationError):
            detect_image_mime_from_bytes(b"not an image at all", "image/png")
        self.assertIsNone(self.bridge.resolve_upload_path("../secret.txt"))
        self.assertIsNone(self.bridge.resolve_upload_path("subdir/file.png"))


class HandwritingEvaluatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        self.exercise = self.bundle.exercises_by_id["g1-math-ops-003"]

    def test_prompt_includes_watch_reversals_and_drills(self) -> None:
        prompt = build_grading_prompt(self.exercise, self.bundle)
        self.assertIn("8 + ___ = 11", prompt)
        self.assertIn("rem-digit-3", prompt)
        self.assertIn("watch_reversals" if "watch_reversals" in prompt else "Priority reversals", prompt)

    def test_normalize_resolves_remediation_drill_from_reversal(self) -> None:
        raw = {
            "image_quality": "clear",
            "transcribed_work": "8 + 3 = 11",
            "is_answer_correct": True,
            "completeness_ok": True,
            "missing_elements": [],
            "detected_reversals": [
                {"character": "3", "observed_as": "E", "confidence": 0.92, "note": "Backwards 3"}
            ],
            "neatness_score": 1.4,  # Should clamp to 1.0
            "needs_remediation": True,
            "remediation_id": None,  # Should auto-resolve to rem-digit-3
            "encouraging_feedback": "Nice math!",
            "parent_notes": "Reversed 3.",
        }
        norm, drill = normalize_evaluation(raw, exercise=self.exercise, curriculum=self.bundle)
        self.assertEqual(norm["neatness_score"], 1.0)
        self.assertEqual(norm["remediation_id"], "rem-digit-3")
        self.assertIsNotNone(drill)
        self.assertEqual(drill["character"], "3")

    @patch("src.vision.handwriting_evaluator.requests.post")
    def test_gemini_api_call_and_parsing(self, mock_post: MagicMock) -> None:
        fake_response_json = {
            "id": "int_test_123",
            "status": "completed",
            "model": "gemini-4-hydrogen",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "image_quality": "clear",
                                    "transcribed_work": "8 + 3 = 11",
                                    "is_answer_correct": True,
                                    "completeness_ok": True,
                                    "missing_elements": [],
                                    "detected_reversals": [
                                        {
                                            "character": "3",
                                            "observed_as": "mirrored 3",
                                            "confidence": 0.95,
                                            "note": "Digit 3 faces left.",
                                        }
                                    ],
                                    "neatness_score": 0.85,
                                    "needs_remediation": True,
                                    "remediation_id": "rem-digit-3",
                                    "encouraging_feedback": "Great addition! Let's practice our 3.",
                                    "parent_notes": "Correct answer, reversed digit 3.",
                                }
                            ),
                        }
                    ],
                }
            ],
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = fake_response_json
        mock_post.return_value = mock_resp

        evaluator = HandwritingEvaluator(
            curriculum=self.bundle,
            api_key="fake-gemini-key",
            model_name="gemini-4-hydrogen",
            default_mode="gemini",
        )
        out = evaluator.evaluate(
            image_bytes=SAMPLE_PNG,
            mime_type="image/png",
            exercise=self.exercise,
        )
        self.assertEqual(out.evaluator_mode, "gemini")
        self.assertTrue(out.evaluation["is_answer_correct"])
        self.assertEqual(out.evaluation["remediation_id"], "rem-digit-3")
        self.assertIsNotNone(out.remediation_drill)

        # Confirm v1 Interactions endpoint, privacy store=False, and header API key
        called_url = mock_post.call_args.args[0]
        called_headers = mock_post.call_args.kwargs["headers"]
        called_body = mock_post.call_args.kwargs["json"]
        self.assertEqual(called_url, "https://generativelanguage.googleapis.com/v1/interactions")
        self.assertEqual(called_headers["x-goog-api-key"], "fake-gemini-key")
        self.assertEqual(called_body["model"], "gemini-4-hydrogen")
        self.assertFalse(called_body["store"])
        self.assertEqual(called_body["response_format"]["mime_type"], "application/json")

    def test_gemini_mode_without_api_key_raises_clear_error(self) -> None:
        evaluator = HandwritingEvaluator(
            curriculum=self.bundle,
            api_key="",
            default_mode="mock",
        )
        with self.assertRaises(VisionEvaluationError):
            evaluator.evaluate(
                image_bytes=SAMPLE_PNG,
                mime_type="image/png",
                exercise=self.exercise,
                mode="gemini",
            )

    @patch("src.vision.handwriting_evaluator._build_http_session")
    def test_local_ollama_call_sends_top_level_think_false_and_schema(
        self, mock_build_sess: MagicMock
    ) -> None:
        fake_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "model": "qwen3-vl:4b",
            "message": {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "image_quality": "clear",
                        "transcribed_work": "8 + 3 = 11",
                        "is_answer_correct": True,
                        "completeness_ok": True,
                        "missing_elements": [],
                        "detected_reversals": [
                            {
                                "character": "3",
                                "observed_as": "mirrored 3",
                                "confidence": 0.9,
                                "note": "Curves open right.",
                            }
                        ],
                        "neatness_score": 0.84,
                        "needs_remediation": True,
                        "remediation_id": "rem-digit-3",
                        "encouraging_feedback": "Awesome math! Let's practice our 3.",
                        "parent_notes": "Local Ollama detected reversed digit 3.",
                    }
                ),
            },
        }
        fake_session.post.return_value = mock_resp
        mock_build_sess.return_value = fake_session

        evaluator = HandwritingEvaluator(
            curriculum=self.bundle,
            ollama_base_url="http://127.0.0.1:11434",
            ollama_model="qwen3-vl:4b",
            ollama_num_ctx=4096,
            default_mode="local_ollama",
        )
        out = evaluator.evaluate(
            image_bytes=SAMPLE_PNG,
            mime_type="image/png",
            exercise=self.exercise,
            mode="local_ollama",
        )
        self.assertEqual(out.evaluator_mode, "local_ollama")
        self.assertEqual(out.model_name, "qwen3-vl:4b")
        self.assertTrue(out.evaluation["is_answer_correct"])
        self.assertEqual(out.evaluation["remediation_id"], "rem-digit-3")
        self.assertIsNotNone(out.remediation_drill)

        called_url = fake_session.post.call_args.args[0]
        called_payload = fake_session.post.call_args.kwargs["json"]
        self.assertEqual(called_url, "http://127.0.0.1:11434/api/chat")
        self.assertIs(called_payload["think"], False)
        self.assertNotIn("think", called_payload["options"])
        self.assertEqual(called_payload["options"]["num_ctx"], 4096)
        self.assertEqual(called_payload["format"]["type"], "object")
        user_msg = called_payload["messages"][-1]
        self.assertEqual(len(user_msg["images"]), 1)
        self.assertIn("/no_think", user_msg["content"])

    @patch("src.vision.handwriting_evaluator._build_http_session")
    def test_local_ollama_retries_without_think_if_model_rejects_flag(
        self, mock_build_sess: MagicMock
    ) -> None:
        fake_session = MagicMock()
        err_resp = MagicMock()
        err_resp.status_code = 400
        err_resp.text = "error: model does not support think parameter"

        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {
            "message": {
                "content": json.dumps(
                    {
                        "image_quality": "clear",
                        "transcribed_work": "8 + 3 = 11",
                        "is_answer_correct": True,
                        "completeness_ok": True,
                        "missing_elements": [],
                        "detected_reversals": [],
                        "neatness_score": 0.9,
                        "needs_remediation": False,
                        "remediation_id": None,
                        "encouraging_feedback": "Nice job!",
                        "parent_notes": "Clean.",
                    }
                )
            }
        }
        fake_session.post.side_effect = [err_resp, ok_resp]
        mock_build_sess.return_value = fake_session

        evaluator = HandwritingEvaluator(
            curriculum=self.bundle,
            default_mode="local_ollama",
        )
        out = evaluator.evaluate(
            image_bytes=SAMPLE_PNG,
            mime_type="image/png",
            exercise=self.exercise,
            mode="local_ollama",
            model_override="qwen2.5vl:3b",
        )
        self.assertEqual(out.model_name, "qwen2.5vl:3b")
        self.assertEqual(fake_session.post.call_count, 2)
        second_payload = fake_session.post.call_args_list[1].kwargs["json"]
        self.assertNotIn("think", second_payload)

    @patch("src.vision.handwriting_evaluator._build_http_session")
    def test_local_ollama_missing_model_gives_pull_hint(
        self, mock_build_sess: MagicMock
    ) -> None:
        fake_session = MagicMock()
        not_found = MagicMock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": "model 'gemma4:e4b' not found"}
        not_found.text = "model 'gemma4:e4b' not found"
        fake_session.post.return_value = not_found
        mock_build_sess.return_value = fake_session

        evaluator = HandwritingEvaluator(curriculum=self.bundle, default_mode="mock")
        with self.assertRaises(VisionEvaluationError) as ctx:
            evaluator.evaluate(
                image_bytes=SAMPLE_PNG,
                mime_type="image/png",
                exercise=self.exercise,
                mode="local_ollama",
                model_override="gemma4:e4b",
            )
        self.assertIn("ollama pull gemma4:e4b", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
