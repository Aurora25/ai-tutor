"""End-to-end integration tests for the Standalone Spelling Game API, UI assets, and QR paper-photo flow."""

from __future__ import annotations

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


class SpellingApiAndQrIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["QUIET_HTTP_LOGS"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.ctx = TutorAppContext(
            root_dir=ROOT_DIR,
            db_path=tmp_path / "spelling_integration.db",
            uploads_dir=tmp_path / "uploads",
            default_vision_mode="mock",
            signing_secret="spelling-integration-secret",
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

    def test_serves_spelling_page_static_assets_bootstrap_and_desktop_link(self) -> None:
        # Standalone spelling HTML page & trailing slash
        for route in ("/spelling", "/spelling/"):
            resp = self.http.get(f"{self.base_url}{route}", timeout=5)
            self.assertEqual(resp.status_code, 200, f"Failed to serve {route}")
            self.assertIn("text/html", resp.headers.get("Content-Type", ""))
            self.assertIn("spelling.js", resp.text)
            self.assertIn("spelling.css", resp.text)

        # Static assets
        js_resp = self.http.get(f"{self.base_url}/static/spelling.js", timeout=5)
        self.assertEqual(js_resp.status_code, 200)
        self.assertIn("javascript", js_resp.headers.get("Content-Type", ""))
        self.assertIn("/api/spelling/words", js_resp.text)

        css_resp = self.http.get(f"{self.base_url}/static/spelling.css", timeout=5)
        self.assertEqual(css_resp.status_code, 200)
        self.assertIn("text/css", css_resp.headers.get("Content-Type", ""))

        # Desktop header links to /spelling
        desktop = self.http.get(f"{self.base_url}/", timeout=5)
        self.assertEqual(desktop.status_code, 200)
        self.assertIn("/spelling", desktop.text)

        # Bootstrap endpoint provides theme, vision, and candidate_base_urls
        boot = self.http.get(f"{self.base_url}/api/bootstrap", timeout=5)
        self.assertEqual(boot.status_code, 200)
        boot_json = boot.json()
        self.assertEqual(boot_json["grade_level"], 1)
        self.assertIn("theme", boot_json)
        self.assertIn("vision", boot_json)
        self.assertTrue(boot_json["candidate_base_urls"])

    def test_spelling_words_custom_add_mnemonic_teach_warmup_and_attempt_flow(self) -> None:
        # 1. GET /api/spelling/words
        words_resp = self.http.get(f"{self.base_url}/api/spelling/words", timeout=5)
        self.assertEqual(words_resp.status_code, 200)
        words_data = words_resp.json()
        self.assertEqual(words_data["grade_level"], 1)
        self.assertEqual(len(words_data["tiers"]), 6)
        self.assertGreaterEqual(words_data["summary"]["total_words"], 20)
        by_id = {w["word_id"]: w for w in words_data["words"]}
        self.assertIn("g1-sp-their", by_id)
        self.assertTrue(by_id["g1-sp-their"]["is_rule_exception"])

        # 2. POST /api/spelling/words (custom school word)
        bad_add = self.http.post(f"{self.base_url}/api/spelling/words", json={"word": "   "}, timeout=5)
        self.assertEqual(bad_add.status_code, 400)

        add_resp = self.http.post(
            f"{self.base_url}/api/spelling/words",
            json={
                "word": "people",
                "example_sentence": "Many people visited the zoo.",
                "teaching_tip": "Watch the silent 'o' in p-e-o-p-l-e!",
                "is_rule_exception": True,
                "mnemonic_text": "People Eat Omelets People Like Eggs!",
                "source": "school_email:Alison Thomas",
            },
            timeout=5,
        )
        self.assertEqual(add_resp.status_code, 201)
        custom_word = add_resp.json()["word"]
        custom_id = custom_word["word_id"]
        self.assertEqual(custom_word["word"], "people")
        self.assertTrue(custom_word["is_rule_exception"])
        self.assertEqual(custom_word["mnemonic"]["trick_text"], "People Eat Omelets People Like Eggs!")

        # 3. PATCH /api/spelling/words/<word_id>/mnemonic
        patch_resp = self.http.patch(
            f"{self.base_url}/api/spelling/words/{custom_id}/mnemonic",
            json={"custom_mnemonic_text": "P-E-O-P-L-E = Purple Elephants Open Pink Lunchboxes Easily!"},
            timeout=5,
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(
            patch_resp.json()["word"]["custom_mnemonic_text"],
            "P-E-O-P-L-E = Purple Elephants Open Pink Lunchboxes Easily!",
        )

        # 404 on unknown word_id
        missing_patch = self.http.patch(
            f"{self.base_url}/api/spelling/words/does-not-exist/mnemonic",
            json={"custom_mnemonic_text": "abc"},
            timeout=5,
        )
        self.assertEqual(missing_patch.status_code, 404)

        # 4. GET /api/spelling/teach/<word_id>
        teach_resp = self.http.get(f"{self.base_url}/api/spelling/teach/g1-sp-their", timeout=5)
        self.assertEqual(teach_resp.status_code, 200)
        teach_data = teach_resp.json()
        self.assertTrue(teach_data["show_mnemonic_workshop"])
        self.assertEqual(teach_data["word"]["word"], "their")
        self.assertEqual(teach_data["word"]["mnemonic"]["contrast_word"], "there")

        # 5. POST /api/spelling/warmup
        warmup_resp = self.http.post(
            f"{self.base_url}/api/spelling/warmup",
            json={"total_words": 6, "input_mode": "typing"},
            timeout=5,
        )
        self.assertEqual(warmup_resp.status_code, 200)
        warmup_data = warmup_resp.json()
        self.assertTrue(warmup_data["warmup_id"].startswith("wup_"))
        self.assertEqual(len(warmup_data["items"]), 6)
        self.assertEqual(len({it["word_id"] for it in warmup_data["items"]}), 6)

        # 6. POST /api/spelling/attempt: miss -> closer miss -> bounce-back breakthrough level-up
        a1 = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={
                "word_id": "g1-sp-their",
                "submitted_text": "thare",
                "context": "warmup",
                "bucket": "challenging",
            },
            timeout=5,
        )
        self.assertEqual(a1.status_code, 200)
        d1 = a1.json()
        self.assertFalse(d1["evaluation"]["is_correct"])
        self.assertEqual(d1["progression"]["level_after"], 0)
        self.assertGreaterEqual(d1["progression"]["effort_tokens_awarded"], 1)

        a2 = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={
                "word_id": "g1-sp-their",
                "submitted_text": "thier",
                "context": "warmup",
                "bucket": "challenging",
            },
            timeout=5,
        )
        self.assertEqual(a2.status_code, 200)
        d2 = a2.json()
        self.assertFalse(d2["evaluation"]["is_correct"])
        self.assertTrue(d2["evaluation"]["improved_over_previous"])
        self.assertTrue(d2["evaluation"]["closer_than_last_time"])

        a3 = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={
                "word_id": "g1-sp-their",
                "submitted_text": "their",
                "context": "warmup",
                "bucket": "challenging",
                "used_mnemonic": True,
                "is_retry": True,
            },
            timeout=5,
        )
        self.assertEqual(a3.status_code, 200)
        d3 = a3.json()
        self.assertTrue(d3["evaluation"]["is_correct"])
        self.assertEqual(d3["progression"]["level_before"], 0)
        self.assertEqual(d3["progression"]["level_after"], 1)
        self.assertTrue(d3["progression"]["leveled_up"])
        self.assertTrue(d3["progression"]["is_breakthrough"])
        self.assertTrue(d3["progression"]["is_bounce_back"])
        self.assertGreaterEqual(d3["progression"]["effort_tokens_awarded"], 3)

        # 7. GET /api/spelling/words/<word_id>/timeline
        tl_resp = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-their/timeline", timeout=5)
        self.assertEqual(tl_resp.status_code, 200)
        tl_data = tl_resp.json()
        self.assertEqual(len(tl_data["attempts"]), 3)
        self.assertEqual(tl_data["progress"]["mastery_level"], 1)
        self.assertEqual(tl_data["timeline_stats"]["correct_count"], 1)
        self.assertEqual(tl_data["timeline_stats"]["incorrect_count"], 2)

        # Verify summary effort_tokens updated on GET /api/spelling/words
        words_after = self.http.get(f"{self.base_url}/api/spelling/words", timeout=5).json()
        self.assertGreaterEqual(words_after["summary"]["effort_tokens"], 5)

    def test_qr_paper_photo_spelling_end_to_end_with_reversal_and_sse(self) -> None:
        # 1. Create a paper session for 'bag' (watches 'b' reversal -> rem-letter-b)
        sess_resp = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={
                "word_id": "g1-sp-bag",
                "context": "warmup",
                "base_url": self.base_url,
            },
            timeout=5,
        )
        self.assertEqual(sess_resp.status_code, 201)
        sess = sess_resp.json()
        session_id = sess["session_id"]
        token = sess["token"]
        self.assertIn("<svg", sess["qr_svg"])
        self.assertTrue(sess["mobile_url"].startswith(f"{self.base_url}/capture/"))
        self.assertEqual(sess["word"]["word"], "bag")

        # 2. Subscribe to SSE stream on /api/qr-sessions/<id>/events
        sse_events: list[tuple[str, dict]] = []
        connected = threading.Event()

        def listen_sse() -> None:
            with self.http.get(
                f"{self.base_url}/api/qr-sessions/{session_id}/events",
                stream=True,
                timeout=10,
            ) as resp:
                current_ev = ""
                for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=True):
                    if not raw_line:
                        continue
                    if raw_line.startswith("event: "):
                        current_ev = raw_line[len("event: "):].strip()
                    elif raw_line.startswith("data: "):
                        parsed = json.loads(raw_line[len("data: "):])
                        sse_events.append((current_ev, parsed))
                        if current_ev == "CONNECTED":
                            connected.set()
                        if current_ev == "evaluation_completed":
                            break

        listener = threading.Thread(target=listen_sse, daemon=True)
        listener.start()
        self.assertTrue(connected.wait(timeout=3), "Spelling SSE stream did not connect in time")

        # 3. Mobile opens QR link & uploads photo in mock mode (reversal_b scenario)
        mobile_sess = self.http.get(f"{self.base_url}/api/mobile/session/{token}", timeout=5)
        self.assertEqual(mobile_sess.status_code, 200)

        upload_resp = self.http.post(
            f"{self.base_url}/api/mobile/upload/{token}",
            files={"photo": ("bed.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "reversal_b"},
            timeout=5,
        )
        self.assertEqual(upload_resp.status_code, 200)
        up_json = upload_resp.json()
        sub = up_json["submission"]
        sp_res = up_json["spelling_result"]

        # Verify handwriting reversal detection + remediation drill
        self.assertTrue(sub["is_answer_correct"])
        self.assertTrue(sub["needs_remediation"])
        self.assertEqual(sub["remediation_id"], "rem-letter-b")
        self.assertEqual(sub["remediation_drill"]["character"], "b")

        # Verify spelling evaluation + progression Level 0 -> 1
        self.assertTrue(sp_res["evaluation"]["is_correct"])
        self.assertEqual(sp_res["progression"]["level_before"], 0)
        self.assertEqual(sp_res["progression"]["level_after"], 1)
        self.assertTrue(sp_res["progression"]["leveled_up"])

        # Verify SSE delivered evaluation_completed with spelling_result
        listener.join(timeout=5)
        ev_names = [name for name, _ in sse_events]
        self.assertIn("CONNECTED", ev_names)
        self.assertIn("REVERSAL_DETECTED", ev_names)
        self.assertIn("evaluation_completed", ev_names)
        eval_payload = dict(sse_events)["evaluation_completed"]["payload"]
        self.assertEqual(eval_payload["spelling_result"]["progression"]["level_after"], 1)

        # Verify SQLite persistence via timeline endpoint
        tl = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-bag/timeline", timeout=5).json()
        self.assertEqual(tl["progress"]["mastery_level"], 1)
        self.assertEqual(len(tl["attempts"]), 1)
        att = tl["attempts"][0]
        self.assertEqual(att["response_mode"], "paper_photo")
        self.assertEqual(att["submission_id"], sub["submission_id"])
        self.assertTrue(att["diagnostics"]["detected_reversals"])

    def test_desktop_session_upload_alias_with_incorrect_spelling_and_local_ollama(self) -> None:
        # 1. Incorrect spelling via /api/qr-sessions/<session_id>/upload alias (mock 'incorrect')
        sess = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={"word_id": "g1-sp-chop", "context": "teaching", "base_url": self.base_url},
            timeout=5,
        ).json()

        upload_bad = self.http.post(
            f"{self.base_url}/api/qr-sessions/{sess['session_id']}/upload",
            files={"photo": ("chop_miss.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "incorrect"},
            timeout=5,
        )
        self.assertEqual(upload_bad.status_code, 200)
        bad_sp = upload_bad.json()["spelling_result"]
        self.assertFalse(bad_sp["evaluation"]["is_correct"])
        self.assertEqual(bad_sp["progression"]["level_after"], 0)

        # 2. Correct spelling via mocked local_ollama mode
        with patch("src.vision.handwriting_evaluator._build_http_session") as mock_build_sess:
            fake_session = MagicMock()
            chat_resp = MagicMock()
            chat_resp.status_code = 200
            chat_resp.json.return_value = {
                "model": "qwen3-vl:4b",
                "message": {
                    "content": json.dumps(
                        {
                            "image_quality": "clear",
                            "transcribed_work": "chop",
                            "is_answer_correct": True,
                            "completeness_ok": True,
                            "missing_elements": [],
                            "detected_reversals": [],
                            "neatness_score": 0.91,
                            "needs_remediation": False,
                            "remediation_id": None,
                            "encouraging_feedback": "Awesome spelling of 'chop'!",
                            "parent_notes": "Clear handwriting.",
                        }
                    )
                },
            }
            fake_session.post.return_value = chat_resp
            mock_build_sess.return_value = fake_session

            upload_ok = self.http.post(
                f"{self.base_url}/api/qr-sessions/{sess['session_id']}/upload",
                files={"photo": ("ship_ok.png", SAMPLE_PNG, "image/png")},
                data={"mode": "local_ollama", "model": "qwen3-vl:4b"},
                timeout=5,
            )
            self.assertEqual(upload_ok.status_code, 200)
            ok_json = upload_ok.json()
            self.assertEqual(ok_json["submission"]["evaluator_mode"], "local_ollama")
            self.assertTrue(ok_json["spelling_result"]["evaluation"]["is_correct"])
            self.assertEqual(ok_json["spelling_result"]["progression"]["level_after"], 1)

    def test_ten_word_lesson_lifecycle_home_and_practice_cooldown_flow(self) -> None:
        # 1. Cold-start GET /api/spelling/home & POST /api/spelling/practice
        home0 = self.http.get(f"{self.base_url}/api/spelling/home", timeout=5)
        self.assertEqual(home0.status_code, 200)
        h0 = home0.json()
        self.assertIsNone(h0["active_lesson"])
        self.assertEqual(h0["completed_lessons_count"], 0)
        self.assertEqual(h0["practiced_count"], 0)
        self.assertGreaterEqual(h0["unstarted_count"], 20)
        self.assertFalse(h0["all_in_cooldown"])

        cold_prac = self.http.post(
            f"{self.base_url}/api/spelling/practice",
            json={"total_words": 6},
            timeout=5,
        )
        self.assertEqual(cold_prac.status_code, 200)
        cp = cold_prac.json()
        self.assertTrue(cp["cold_start_simplest"])
        self.assertFalse(cp["all_in_cooldown"])
        self.assertEqual(len(cp["items"]), 6)
        self.assertEqual(cp["items"][0]["difficulty"], "easier")

        # 2. Start Lesson 1 (10 simplest Level 0 words) and confirm resume idempotency
        start1 = self.http.post(
            f"{self.base_url}/api/spelling/lesson/start",
            json={"lesson_size": 10},
            timeout=5,
        )
        self.assertEqual(start1.status_code, 200)
        s1 = start1.json()
        lesson1 = s1["lesson"]
        self.assertEqual(lesson1["lesson_number"], 1)
        self.assertEqual(lesson1["status"], "active")
        self.assertEqual(len(s1["words"]), 10)
        self.assertFalse(s1["all_words_started"])

        resume1 = self.http.post(
            f"{self.base_url}/api/spelling/lesson/start",
            json={"lesson_size": 10},
            timeout=5,
        ).json()
        self.assertEqual(resume1["lesson"]["lesson_id"], lesson1["lesson_id"])

        # 3. Complete all 10 words via recall attempt + lesson/complete-word
        lesson1_word_ids = [w["word_id"] for w in s1["words"]]
        last_comp = None
        for idx, w in enumerate(s1["words"]):
            att = self.http.post(
                f"{self.base_url}/api/spelling/attempt",
                json={
                    "word_id": w["word_id"],
                    "submitted_text": w["word"],
                    "context": "teaching",
                },
                timeout=5,
            )
            self.assertEqual(att.status_code, 200)
            comp = self.http.post(
                f"{self.base_url}/api/spelling/lesson/complete-word",
                json={"lesson_id": lesson1["lesson_id"], "word_id": w["word_id"]},
                timeout=5,
            )
            self.assertEqual(comp.status_code, 200)
            last_comp = comp.json()
            if idx < 9:
                self.assertFalse(last_comp["lesson_completed"])
            else:
                self.assertTrue(last_comp["lesson_completed"])

        assert last_comp is not None
        self.assertEqual(last_comp["lesson"]["status"], "completed")
        self.assertEqual(len(last_comp["word_placements"]), 10)
        self.assertTrue(all(p["mastery_level"] == 1 for p in last_comp["word_placements"]))

        # 4. Home now reflects 1 completed lesson, 10 practiced, and all practiced words resting on cooldown
        h1 = self.http.get(f"{self.base_url}/api/spelling/home", timeout=5).json()
        self.assertIsNone(h1["active_lesson"])
        self.assertEqual(h1["completed_lessons_count"], 1)
        self.assertEqual(h1["practiced_count"], 10)
        self.assertTrue(h1["all_in_cooldown"])
        self.assertIsNotNone(h1["next_practice_available_at"])
        self.assertGreater(h1["cooldown_remaining_seconds"], 0)

        # 5. Practice blocked by cooldown, but ignore_cooldown=True overrides it
        blocked = self.http.post(
            f"{self.base_url}/api/spelling/practice",
            json={"total_words": 6, "ignore_cooldown": False},
            timeout=5,
        ).json()
        self.assertTrue(blocked["all_in_cooldown"])
        self.assertEqual(blocked["items"], [])
        self.assertIsNotNone(blocked["next_available_at"])

        override = self.http.post(
            f"{self.base_url}/api/spelling/practice",
            json={"total_words": 6, "ignore_cooldown": True},
            timeout=5,
        ).json()
        self.assertFalse(override["all_in_cooldown"])
        self.assertEqual(len(override["items"]), 6)
        self.assertIn("repractice_score", override["items"][0])

        # 6. GET /api/spelling/words exposes repractice_score & cooldown fields
        words_data = self.http.get(f"{self.base_url}/api/spelling/words", timeout=5).json()["words"]
        by_id = {w["word_id"]: w for w in words_data}
        first_w = by_id[lesson1_word_ids[0]]
        self.assertIn("repractice_score", first_w)
        self.assertIn("repractice_components", first_w)
        self.assertTrue(first_w["blocked_by_cooldown"])
        self.assertFalse(first_w["eligible_for_practice"])
        self.assertIsNotNone(first_w["cooldown_until"])

        # 7. Starting next lesson picks Lesson 2 with 10 brand-new unstarted words
        start2 = self.http.post(
            f"{self.base_url}/api/spelling/lesson/start",
            json={"lesson_size": 10},
            timeout=5,
        ).json()
        self.assertEqual(start2["lesson"]["lesson_number"], 2)
        lesson2_word_ids = [w["word_id"] for w in start2["words"]]
        self.assertEqual(len(lesson2_word_ids), 10)
        self.assertTrue(set(lesson1_word_ids).isdisjoint(set(lesson2_word_ids)))

    def test_tokens_history_endpoint_empty_and_after_attempts(self) -> None:
        # Empty state
        empty = self.http.get(f"{self.base_url}/api/spelling/tokens/history", timeout=5)
        self.assertEqual(empty.status_code, 200)
        ed = empty.json()
        self.assertEqual(ed["grade_level"], 1)
        self.assertEqual(ed["total_tokens"], 0)
        self.assertEqual(ed["active_days"], 0)
        self.assertIsNone(ed["best_day"])
        self.assertEqual(ed["by_day"], [])
        self.assertEqual(ed["events"], [])

        # Record two correct attempts (each 0 -> 1 awards +2: correct_word + level_up)
        for wid, word in (("g1-sp-had", "had"), ("g1-sp-bag", "bag")):
            r = self.http.post(
                f"{self.base_url}/api/spelling/attempt",
                json={"word_id": wid, "submitted_text": word, "context": "teaching"},
                timeout=5,
            )
            self.assertEqual(r.status_code, 200)

        hist = self.http.get(f"{self.base_url}/api/spelling/tokens/history", timeout=5)
        self.assertEqual(hist.status_code, 200)
        hd = hist.json()
        self.assertEqual(hd["total_tokens"], 4)
        self.assertEqual(hd["active_days"], 1)
        self.assertEqual(hd["best_day"]["tokens"], 4)
        self.assertEqual(len(hd["by_day"]), 1)
        self.assertEqual(hd["by_day"][0]["tokens"], 4)
        self.assertEqual(hd["by_day"][0]["cumulative"], 4)
        self.assertEqual(len(hd["events"]), 2)
        self.assertEqual([e["word"] for e in hd["events"]], ["had", "bag"])
        self.assertEqual([e["cumulative"] for e in hd["events"]], [2, 4])

    def test_guided_copy_paper_session_grades_reversals_and_sse_without_promoting_level(self) -> None:
        # 1. Create a guided_copy paper session for 'bag' (Level 0)
        sess_resp = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={
                "word_id": "g1-sp-bag",
                "context": "guided_copy",
                "base_url": self.base_url,
            },
            timeout=5,
        )
        self.assertEqual(sess_resp.status_code, 201)
        sess = sess_resp.json()
        session_id = sess["session_id"]
        token = sess["token"]

        # 2. Subscribe to SSE stream
        sse_events: list[tuple[str, dict]] = []
        connected = threading.Event()

        def listen_sse() -> None:
            with self.http.get(
                f"{self.base_url}/api/qr/sessions/{session_id}/events",
                stream=True,
                timeout=10,
            ) as resp:
                current_ev = ""
                for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=True):
                    if not raw_line:
                        continue
                    if raw_line.startswith("event: "):
                        current_ev = raw_line[len("event: "):].strip()
                    elif raw_line.startswith("data: "):
                        parsed = json.loads(raw_line[len("data: "):])
                        sse_events.append((current_ev, parsed))
                        if current_ev == "CONNECTED":
                            connected.set()
                        if current_ev == "evaluation_completed":
                            break

        listener = threading.Thread(target=listen_sse, daemon=True)
        listener.start()
        self.assertTrue(connected.wait(timeout=3), "guided_copy SSE stream did not connect in time")

        # 3. Upload photo in mock reversal_b scenario
        up_resp = self.http.post(
            f"{self.base_url}/api/mobile/upload/{token}",
            files={"photo": ("bed_copy.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "reversal_b"},
            timeout=5,
        )
        self.assertEqual(up_resp.status_code, 200)
        up = up_resp.json()
        sp = up["spelling_result"]
        self.assertEqual(sp["context"], "guided_copy")
        self.assertTrue(sp["is_correct"])
        self.assertTrue(sp["needs_remediation"])
        self.assertEqual(sp["remediation_id"], "rem-letter-b")
        self.assertTrue(sp["reversal_drills"])

        # 4. Verify SSE delivered evaluation_completed with guided_copy spelling_result
        listener.join(timeout=5)
        ev_map = dict(sse_events)
        self.assertIn("evaluation_completed", ev_map)
        self.assertEqual(ev_map["evaluation_completed"]["payload"]["spelling_result"]["context"], "guided_copy")

        # 5. Verify Level 0 was NOT prematurely promoted and no recall attempt was logged
        tl = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-bag/timeline", timeout=5).json()
        self.assertEqual(tl["word"]["mastery_level"], 0)
        self.assertEqual(tl["attempts"], [])

    def test_child_profiles_api_and_qr_paper_session_isolation(self) -> None:
        # 1. Default 'niklas' profile exists
        prof_list = self.http.get(f"{self.base_url}/api/spelling/profiles", timeout=5)
        self.assertEqual(prof_list.status_code, 200)
        pl = prof_list.json()
        self.assertEqual(pl["default_profile_id"], "niklas")
        self.assertEqual(pl["profiles"][0]["profile_id"], "niklas")

        # 2. Blank display_name rejected (400); creating 'Mia' succeeds (201)
        bad_create = self.http.post(
            f"{self.base_url}/api/spelling/profiles",
            json={"display_name": "   "},
            timeout=5,
        )
        self.assertEqual(bad_create.status_code, 400)

        create_mia = self.http.post(
            f"{self.base_url}/api/spelling/profiles",
            json={"display_name": "Mia", "avatar": "🦊"},
            timeout=5,
        )
        self.assertEqual(create_mia.status_code, 201)
        mia = create_mia.json()["profile"]
        self.assertEqual(mia["profile_id"], "mia")
        self.assertEqual(mia["avatar"], "🦊")

        # Unknown X-Profile-Id returns 404
        unknown = self.http.get(
            f"{self.base_url}/api/spelling/home",
            headers={"X-Profile-Id": "does-not-exist"},
            timeout=5,
        )
        self.assertEqual(unknown.status_code, 404)

        # 3. Niklas attempts 'had' & starts Lesson 1
        niklas_hdr = {"X-Profile-Id": "niklas"}
        mia_hdr = {"X-Profile-Id": "mia"}

        self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            headers=niklas_hdr,
            json={"word_id": "g1-sp-had", "submitted_text": "had", "context": "teaching"},
            timeout=5,
        )
        self.http.post(
            f"{self.base_url}/api/spelling/lesson/start",
            headers=niklas_hdr,
            json={"lesson_size": 10},
            timeout=5,
        )

        # Verify Mia is completely untouched across /home, /words, /practice, /tokens/history
        home_n = self.http.get(f"{self.base_url}/api/spelling/home", headers=niklas_hdr, timeout=5).json()
        home_m = self.http.get(f"{self.base_url}/api/spelling/home", headers=mia_hdr, timeout=5).json()
        self.assertEqual(home_n["profile_id"], "niklas")
        self.assertEqual(home_n["practiced_count"], 1)
        self.assertIsNotNone(home_n["active_lesson"])
        self.assertEqual(home_m["profile_id"], "mia")
        self.assertEqual(home_m["practiced_count"], 0)
        self.assertIsNone(home_m["active_lesson"])

        words_m = self.http.get(f"{self.base_url}/api/spelling/words", headers=mia_hdr, timeout=5).json()
        had_m = next(w for w in words_m["words"] if w["word_id"] == "g1-sp-had")
        self.assertEqual(had_m["mastery_level"], 0)

        prac_m = self.http.post(
            f"{self.base_url}/api/spelling/practice",
            headers=mia_hdr,
            json={"total_words": 4},
            timeout=5,
        ).json()
        self.assertTrue(prac_m["cold_start_simplest"])

        hist_n = self.http.get(f"{self.base_url}/api/spelling/tokens/history", headers=niklas_hdr, timeout=5).json()
        hist_m = self.http.get(f"{self.base_url}/api/spelling/tokens/history", headers=mia_hdr, timeout=5).json()
        self.assertEqual(hist_n["total_tokens"], 2)
        self.assertEqual(hist_m["total_tokens"], 0)

        # 4. QR Paper-Photo Session created by Mia -> mobile uploads WITHOUT X-Profile-Id -> credits Mia ONLY!
        ps_mia = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            headers=mia_hdr,
            json={"word_id": "g1-sp-bag", "context": "warmup", "base_url": self.base_url},
            timeout=5,
        )
        self.assertEqual(ps_mia.status_code, 201)
        token_mia = ps_mia.json()["token"]

        up_mia = self.http.post(
            f"{self.base_url}/api/mobile/upload/{token_mia}",
            files={"photo": ("mia_bag.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(up_mia.status_code, 200)
        self.assertEqual(up_mia.json()["spelling_result"]["progression"]["level_after"], 1)

        # Confirm 'bag' moved to Level 1 for Mia, and stayed Level 0 for Niklas
        tl_mia = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-bag/timeline", headers=mia_hdr, timeout=5).json()
        tl_nik = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-bag/timeline", headers=niklas_hdr, timeout=5).json()
        self.assertEqual(tl_mia["word"]["mastery_level"], 1)
        self.assertEqual(len(tl_mia["attempts"]), 1)
        self.assertEqual(tl_nik["word"]["mastery_level"], 0)
        self.assertEqual(tl_nik["attempts"], [])

    def test_handwriting_first_input_policy_blocks_level_4_5_typing_but_allows_paper_and_override(self) -> None:
        # Promote 'g1-sp-end' directly to Level 4 in DB for niklas
        self.ctx.db.upsert_spelling_progress(
            grade_level=1,
            word_id="g1-sp-end",
            word="end",
            mastery_level=4,
            correct_count=7,
            current_streak=3,
            best_streak=3,
            profile_id="niklas",
        )

        # 1. GET /api/spelling/words, POST /api/spelling/practice, POST /api/spelling/lesson/start include input_policy
        words = self.http.get(f"{self.base_url}/api/spelling/words", timeout=5).json()["words"]
        end_w = next(w for w in words if w["word_id"] == "g1-sp-end")
        self.assertTrue(end_w["input_policy"]["handwriting_only"])
        self.assertFalse(end_w["input_policy"]["typing_allowed"])
        self.assertEqual(end_w["input_policy"]["recommended_mode"], "paper_photo")

        prac = self.http.post(
            f"{self.base_url}/api/spelling/practice",
            json={"total_words": 6, "ignore_cooldown": True},
            timeout=5,
        ).json()
        self.assertIn("input_policy", prac["items"][0])

        lesson = self.http.post(
            f"{self.base_url}/api/spelling/lesson/start",
            json={"lesson_size": 10},
            timeout=5,
        ).json()
        self.assertIn("input_policy", lesson["words"][0])
        self.assertEqual(lesson["words"][0]["input_policy"]["recommended_mode"], "paper_photo")

        # 2. Typed attempt on Level 4 word returns HTTP 400 handwriting_only
        blocked = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={"word_id": "g1-sp-end", "submitted_text": "end", "context": "warmup"},
            timeout=5,
        )
        self.assertEqual(blocked.status_code, 400)
        b_json = blocked.json()
        self.assertEqual(b_json["code"], "handwriting_only")
        self.assertTrue(b_json["input_policy"]["handwriting_only"])

        # 3. Typed attempt with parent_override=True succeeds (HTTP 200)
        override = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={
                "word_id": "g1-sp-end",
                "submitted_text": "end",
                "context": "warmup",
                "parent_override": True,
            },
            timeout=5,
        )
        self.assertEqual(override.status_code, 200)
        self.assertTrue(override.json()["evaluation"]["is_correct"])

        # 4. QR Paper-Photo submission succeeds cleanly for Level 4/5 word
        ps = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={"word_id": "g1-sp-end", "context": "warmup", "base_url": self.base_url},
            timeout=5,
        )
        self.assertEqual(ps.status_code, 201)
        up = self.http.post(
            f"{self.base_url}/api/mobile/upload/{ps.json()['token']}",
            files={"photo": ("end.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(up.status_code, 200)
        self.assertTrue(up.json()["spelling_result"]["evaluation"]["is_correct"])

    def test_pwa_manifest_icons_and_direct_tablet_camera_inputs(self) -> None:
        # 1. GET /static/manifest.json serves valid standalone PWA manifest with application/manifest+json
        manifest_resp = self.http.get(f"{self.base_url}/static/manifest.json", timeout=5)
        self.assertEqual(manifest_resp.status_code, 200)
        self.assertIn("application/manifest+json", manifest_resp.headers.get("Content-Type", ""))
        manifest = manifest_resp.json()
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/spelling")
        icon_srcs = [ic["src"] for ic in manifest.get("icons", [])]
        self.assertIn("/static/icon-192.svg", icon_srcs)
        self.assertIn("/static/icon-512.svg", icon_srcs)

        # 2. Both SVG app icons serve cleanly as image/svg+xml
        for icon_path in ("/static/icon-192.svg", "/static/icon-512.svg"):
            ic_resp = self.http.get(f"{self.base_url}{icon_path}", timeout=5)
            self.assertEqual(ic_resp.status_code, 200)
            self.assertIn("image/svg+xml", ic_resp.headers.get("Content-Type", ""))
            self.assertIn("<svg", ic_resp.text)

        # 3. GET /spelling wires manifest link and all 3 direct camera inputs (capture="environment")
        page = self.http.get(f"{self.base_url}/spelling", timeout=5)
        self.assertEqual(page.status_code, 200)
        self.assertIn('<link rel="manifest" href="/static/manifest.json"', page.text)
        self.assertGreaterEqual(page.text.count('capture="environment"'), 3)
        for cam_id in ("warmup-camera-input", "teach-copy-camera-input", "teach-camera-input"):
            self.assertIn(f'id="{cam_id}"', page.text)

    def test_parent_override_flips_failed_paper_attempt_and_target_practice_units(self) -> None:
        # 1. Create a paper-photo session for 'chop' and upload a mock 'incorrect' photo
        ps = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={"word_id": "g1-sp-chop", "context": "warmup", "base_url": self.base_url},
            timeout=5,
        )
        self.assertEqual(ps.status_code, 201)
        up = self.http.post(
            f"{self.base_url}/api/mobile/upload/{ps.json()['token']}",
            files={"photo": ("chop.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "incorrect"},
            timeout=5,
        )
        self.assertEqual(up.status_code, 200)
        failed_sp = up.json()["spelling_result"]
        attempt_id = failed_sp["attempt"]["attempt_id"]
        self.assertFalse(failed_sp["evaluation"]["is_correct"])
        self.assertEqual(failed_sp["progression"]["level_after"], 0)

        # 2. Parent overrides the failed attempt -> flips to correct, promotes Level 0 -> 1, awards tokens
        ovr = self.http.post(
            f"{self.base_url}/api/spelling/attempt/override",
            json={"attempt_id": attempt_id, "reason": "parent_photo_override"},
            timeout=5,
        )
        self.assertEqual(ovr.status_code, 200)
        od = ovr.json()
        self.assertTrue(od["evaluation"]["is_correct"])
        self.assertTrue(od["evaluation"]["parent_override"])
        self.assertEqual(od["progression"]["level_before"], 0)
        self.assertEqual(od["progression"]["level_after"], 1)
        self.assertTrue(od["progression"]["leveled_up"])
        self.assertGreaterEqual(od["progression"]["effort_tokens_awarded"], 2)
        self.assertEqual(od["progress"]["mastery_level"], 1)
        self.assertEqual(od["progress"]["correct_count"], 1)
        self.assertEqual(od["progress"]["incorrect_count"], 0)

        # Re-overriding an already-correct attempt returns 400; unknown attempt_id returns 404
        dup_ovr = self.http.post(
            f"{self.base_url}/api/spelling/attempt/override",
            json={"attempt_id": attempt_id},
            timeout=5,
        )
        self.assertEqual(dup_ovr.status_code, 400)
        missing_ovr = self.http.post(
            f"{self.base_url}/api/spelling/attempt/override",
            json={"attempt_id": "nonexistent-att"},
            timeout=5,
        )
        self.assertEqual(missing_ovr.status_code, 404)

        # 3. GET /api/spelling/units lists all 26 units with live progress counts
        units_resp = self.http.get(f"{self.base_url}/api/spelling/units", timeout=5)
        self.assertEqual(units_resp.status_code, 200)
        ud = units_resp.json()
        self.assertEqual(len(ud["units"]), 26)
        w9 = next(u for u in ud["units"] if u["school_week"] == 9)
        self.assertEqual(w9["practiced_count"], 1)
        self.assertEqual(w9["level_counts"]["1"] if "1" in w9["level_counts"] else w9["level_counts"][1], 1)

        # 4. POST /api/spelling/target-practice launches all words from Week 9 ignoring cooldown
        tp_resp = self.http.post(
            f"{self.base_url}/api/spelling/target-practice",
            json={"unit_name": w9["unit_name"]},
            timeout=5,
        )
        self.assertEqual(tp_resp.status_code, 200)
        tp = tp_resp.json()
        self.assertEqual(tp["mode"], "target_practice")
        self.assertFalse(tp["all_in_cooldown"])
        self.assertEqual(tp["total_words"], w9["total_words"])
        self.assertIn("chop", [it["word"] for it in tp["items"]])
        self.assertIn("input_policy", tp["items"][0])

    def test_audio_spelling_attempt_whole_word_retry_and_429_rate_limit_fallback(self) -> None:
        fake_audio = b"OggS\x00\x02fake-audio-payload"

        # 1. Whole-word spoken only -> gentle retry without recording a miss or attempt
        whole_resp = self.http.post(
            f"{self.base_url}/api/spelling/audio-attempt",
            files={"audio": ("attempt.webm", fake_audio, "audio/webm")},
            data={"word_id": "g1-sp-their", "context": "warmup", "mode": "mock", "mock_scenario": "whole_word"},
            timeout=5,
        )
        self.assertEqual(whole_resp.status_code, 200)
        wd = whole_resp.json()
        self.assertTrue(wd["retry_spell_letters"])
        self.assertTrue(wd["audio_evaluation"]["said_whole_word_only"])
        tl_after_whole = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-their/timeline", timeout=5).json()
        self.assertEqual(tl_after_whole["attempts"], [])

        # 2. Correct spoken spelling -> records response_mode="voice_spelling" and promotes Level 0 -> 1
        ok_resp = self.http.post(
            f"{self.base_url}/api/spelling/audio-attempt",
            files={"audio": ("attempt.webm", fake_audio, "audio/webm")},
            data={"word_id": "g1-sp-their", "context": "warmup", "mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(ok_resp.status_code, 200)
        okd = ok_resp.json()
        self.assertFalse(okd["retry_spell_letters"])
        self.assertTrue(okd["evaluation"]["is_correct"])
        self.assertEqual(okd["attempt"]["response_mode"], "voice_spelling")
        self.assertEqual(okd["progression"]["level_after"], 1)

        # 3. Rate-limited audio attempt -> HTTP 429 gemini_rate_limited + fallback_to_typing=True
        rl_resp = self.http.post(
            f"{self.base_url}/api/spelling/audio-attempt",
            files={"audio": ("attempt.webm", fake_audio, "audio/webm")},
            data={"word_id": "g1-sp-their", "context": "warmup", "mode": "mock", "mock_scenario": "rate_limit"},
            timeout=5,
        )
        self.assertEqual(rl_resp.status_code, 429)
        rld = rl_resp.json()
        self.assertEqual(rld["code"], "gemini_rate_limited")
        self.assertTrue(rld["fallback_to_typing"])

        # 4. Level 4 word still blocks plain typing (400), but allows fallback_reason="gemini_rate_limited" (200)
        self.ctx.db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-end", word="end", mastery_level=4, correct_count=7, profile_id="niklas"
        )
        blocked = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={"word_id": "g1-sp-end", "submitted_text": "end", "context": "warmup"},
            timeout=5,
        )
        self.assertEqual(blocked.status_code, 400)

        fallback_ok = self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            json={
                "word_id": "g1-sp-end",
                "submitted_text": "end",
                "context": "warmup",
                "fallback_reason": "gemini_rate_limited",
            },
            timeout=5,
        )
        self.assertEqual(fallback_ok.status_code, 200)
        self.assertTrue(fallback_ok.json()["evaluation"]["is_correct"])

        # 5. Level 4 word blocks voice_spelling recall with HTTP 400 handwriting_only
        voice_blocked = self.http.post(
            f"{self.base_url}/api/spelling/audio-attempt",
            files={"audio": ("end.webm", fake_audio, "audio/webm")},
            data={"word_id": "g1-sp-end", "context": "warmup", "mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(voice_blocked.status_code, 400)
        self.assertEqual(voice_blocked.json()["code"], "handwriting_only")

        # 6. context="guided_spell" grades spoken spelling without promoting Level 0 -> 1 or logging an attempt
        gs_resp = self.http.post(
            f"{self.base_url}/api/spelling/audio-attempt",
            files={"audio": ("chin.webm", fake_audio, "audio/webm")},
            data={"word_id": "g1-sp-chin", "context": "guided_spell", "mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        )
        self.assertEqual(gs_resp.status_code, 200)
        gsd = gs_resp.json()
        self.assertEqual(gsd["context"], "guided_spell")
        self.assertTrue(gsd["is_correct"])
        tl_chin = self.http.get(f"{self.base_url}/api/spelling/words/g1-sp-chin/timeline", timeout=5).json()
        self.assertEqual(tl_chin["word"]["mastery_level"], 0)
        self.assertEqual(tl_chin["attempts"], [])

        # 7. Paper-photo recall awards handwriting_bonus (+1 extra treasure on top of correct_word + level_up)
        ps_chin = self.http.post(
            f"{self.base_url}/api/spelling/paper-session",
            json={"word_id": "g1-sp-chin", "context": "teaching", "base_url": self.base_url},
            timeout=5,
        ).json()
        up_chin = self.http.post(
            f"{self.base_url}/api/mobile/upload/{ps_chin['token']}",
            files={"photo": ("chin.png", SAMPLE_PNG, "image/png")},
            data={"mode": "mock", "mock_scenario": "perfect"},
            timeout=5,
        ).json()
        prog_chin = up_chin["spelling_result"]["progression"]
        self.assertIn("handwriting_bonus", prog_chin["effort_token_reasons"])
        self.assertEqual(prog_chin["effort_tokens_awarded"], 3)  # correct_word + handwriting_bonus + level_up

    def test_tokens_redeem_endpoint_balance_overspend_and_profile_isolation(self) -> None:
        # 1. Niklas earns 4 tokens (two 0->1 typed recalls); Mia earns 2 tokens
        self.http.post(
            f"{self.base_url}/api/spelling/profiles",
            json={"display_name": "Mia", "avatar": "🦊"},
            timeout=5,
        )
        niklas_hdr = {"X-Profile-Id": "niklas"}
        mia_hdr = {"X-Profile-Id": "mia"}

        for wid, word in (("g1-sp-had", "had"), ("g1-sp-bag", "bag")):
            r = self.http.post(
                f"{self.base_url}/api/spelling/attempt",
                headers=niklas_hdr,
                json={"word_id": wid, "submitted_text": word, "context": "teaching"},
                timeout=5,
            )
            self.assertEqual(r.status_code, 200)

        self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            headers=mia_hdr,
            json={"word_id": "g1-sp-had", "submitted_text": "had", "context": "teaching"},
            timeout=5,
        )

        # 2. Invalid and overspend requests return HTTP 400
        for bad_payload in ({"tokens": 0}, {"tokens": -2}, {"tokens": "abc"}, {"tokens": 5}):
            bad = self.http.post(
                f"{self.base_url}/api/spelling/tokens/redeem",
                headers=niklas_hdr,
                json=bad_payload,
                timeout=5,
            )
            self.assertEqual(bad.status_code, 400, f"Expected 400 for {bad_payload}")

        # 3. Happy path: Niklas redeems 3 tokens for "Extra story"
        ok = self.http.post(
            f"{self.base_url}/api/spelling/tokens/redeem",
            headers=niklas_hdr,
            json={"tokens": 3, "note": "Extra story"},
            timeout=5,
        )
        self.assertEqual(ok.status_code, 200)
        od = ok.json()
        self.assertEqual(od["profile_id"], "niklas")
        self.assertEqual(od["balance_before"], 4)
        self.assertEqual(od["balance_after"], 1)
        self.assertEqual(od["total_earned"], 4)
        self.assertEqual(od["total_spent"], 3)
        self.assertEqual(od["redemption"]["note"], "Extra story")

        # 4. /home and /tokens/history reflect deducted balance for Niklas; Mia untouched
        home_n = self.http.get(f"{self.base_url}/api/spelling/home", headers=niklas_hdr, timeout=5).json()
        hist_n = self.http.get(f"{self.base_url}/api/spelling/tokens/history", headers=niklas_hdr, timeout=5).json()
        self.assertEqual(home_n["total_effort_tokens"], 1)
        self.assertEqual(hist_n["total_tokens"], 1)
        self.assertEqual(hist_n["total_earned"], 4)
        self.assertEqual(hist_n["total_spent"], 3)
        self.assertEqual(len(hist_n["redemptions"]), 1)
        self.assertEqual(hist_n["redemptions"][0]["tokens_spent"], 3)

        home_m = self.http.get(f"{self.base_url}/api/spelling/home", headers=mia_hdr, timeout=5).json()
        hist_m = self.http.get(f"{self.base_url}/api/spelling/tokens/history", headers=mia_hdr, timeout=5).json()
        self.assertEqual(home_m["total_effort_tokens"], 2)
        self.assertEqual(hist_m["total_tokens"], 2)
        self.assertEqual(hist_m["total_spent"], 0)
        self.assertEqual(hist_m["redemptions"], [])

    def test_portable_backup_export_and_cors_backup_sync_merge(self) -> None:
        # 1. Record progress + redemption for Niklas and export portable backup JSON
        self.http.post(
            f"{self.base_url}/api/spelling/attempt",
            headers={"X-Profile-Id": "niklas"},
            json={"word_id": "g1-sp-had", "submitted_text": "had", "context": "teaching"},
            timeout=5,
        )
        self.http.post(
            f"{self.base_url}/api/spelling/tokens/redeem",
            headers={"X-Profile-Id": "niklas"},
            json={"tokens": 1, "note": "Sticker"},
            timeout=5,
        )

        exp = self.http.get(
            f"{self.base_url}/api/spelling/export?profile_id=niklas",
            timeout=5,
        )
        self.assertEqual(exp.status_code, 200)
        self.assertEqual(exp.headers.get("Access-Control-Allow-Origin"), "*")
        backup = exp.json()
        self.assertEqual(backup["schema_version"], 1)
        self.assertEqual(backup["grade_level"], 1)
        self.assertEqual(len(backup["profiles"]), 1)
        self.assertEqual(backup["profiles"][0]["profile_id"], "niklas")
        self.assertEqual(len(backup["word_progress"]), 1)
        self.assertEqual(len(backup["attempts"]), 1)
        self.assertEqual(len(backup["redemptions"]), 1)

        # 2. CORS preflight OPTIONS on /api/spelling/backup/sync
        opt = self.http.options(f"{self.base_url}/api/spelling/backup/sync", timeout=5)
        self.assertIn(opt.status_code, (200, 204))
        self.assertEqual(opt.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertIn("POST", opt.headers.get("Access-Control-Allow-Methods", ""))

        # 3. POST /api/spelling/backup/sync merges a standalone phone backup for a new profile into SQLite
        incoming_backup = {
            "schema_version": 1,
            "grade_level": 1,
            "profiles": [{"profile_id": "pixel_kid", "display_name": "Pixel Kid", "avatar": "🐼", "grade_level": 1}],
            "word_progress": [
                {
                    "profile_id": "pixel_kid",
                    "grade_level": 1,
                    "word_id": "g1-sp-bag",
                    "word": "bag",
                    "mastery_level": 3,
                    "correct_count": 5,
                    "incorrect_count": 0,
                    "current_streak": 3,
                    "best_streak": 3,
                    "effort_tokens_earned": 8,
                }
            ],
            "attempts": [
                {
                    "attempt_id": "pwa_att_1",
                    "profile_id": "pixel_kid",
                    "grade_level": 1,
                    "word_id": "g1-sp-bag",
                    "word": "bag",
                    "context": "warmup",
                    "response_mode": "paper_photo",
                    "submitted_text": "bag",
                    "is_correct": True,
                    "similarity_score": 1.0,
                    "effort_tokens_awarded": 3,
                    "level_before": 2,
                    "level_after": 3,
                    "leveled_up": True,
                    "created_at": 1766900000.0,
                    "local_date": "2026-12-28",
                }
            ],
            "lessons": [],
            "custom_words": [],
            "redemptions": [
                {
                    "redemption_id": "rdm_pwa_001",
                    "profile_id": "pixel_kid",
                    "grade_level": 1,
                    "tokens_spent": 2,
                    "note": "Lego",
                    "created_at": 1766900100.0,
                    "local_date": "2026-12-28",
                }
            ],
        }
        sync_resp = self.http.post(
            f"{self.base_url}/api/spelling/backup/sync",
            json=incoming_backup,
            timeout=5,
        )
        self.assertEqual(sync_resp.status_code, 200)
        self.assertEqual(sync_resp.headers.get("Access-Control-Allow-Origin"), "*")
        sd = sync_resp.json()
        self.assertTrue(sd["ok"])
        self.assertTrue(sd.get("backup_file"))
        # Snapshot file was written to temp backups directory alongside db_path
        backups_dir = Path(self.tmp.name) / "backups"
        self.assertTrue((backups_dir / sd["backup_file"]).is_file())

        # Merged data is immediately visible via /api/spelling/words & /api/spelling/tokens/history
        pk_words = self.http.get(
            f"{self.base_url}/api/spelling/words",
            headers={"X-Profile-Id": "pixel_kid"},
            timeout=5,
        ).json()["words"]
        bag = next(w for w in pk_words if w["word_id"] == "g1-sp-bag")
        self.assertEqual(bag["mastery_level"], 3)
        pk_hist = self.http.get(
            f"{self.base_url}/api/spelling/tokens/history",
            headers={"X-Profile-Id": "pixel_kid"},
            timeout=5,
        ).json()
        self.assertEqual(pk_hist["total_earned"], 8)
        self.assertEqual(pk_hist["total_spent"], 2)
        self.assertEqual(pk_hist["total_tokens"], 6)


if __name__ == "__main__":
    unittest.main()
