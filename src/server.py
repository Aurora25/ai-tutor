"""Standalone HTTP + SSE server for QR Phone Capture & Gemini Handwriting Recognizer."""

from __future__ import annotations

import argparse
import base64
import json
import logging
from logging.handlers import RotatingFileHandler
import mimetypes
import os
import queue
import re
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default as email_default_policy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.core import spelling_engine
from src.core.curriculum_loader import CurriculumBundle, load_curriculum, load_theme
from src.core.database import DEFAULT_PROFILE_ID, Database
from src.core.event_bus import EventBus
from src.vision.handwriting_evaluator import (
    HandwritingEvaluator,
    VisionEvaluationError,
    VisionRateLimitError,
    extract_transcribed_spelling_word,
    is_spelling_exercise,
    load_dotenv_file,
)
from src.vision.qr_session_bridge import (
    MAX_UPLOAD_BYTES,
    QRSessionBridge,
    QRTokenError,
    UploadValidationError,
    detect_lan_ipv4_addresses,
)


class TutorAppContext:
    """Wires together curriculum, theme, SQLite database, event bus, QR bridge, and evaluator."""

    def __init__(
        self,
        *,
        root_dir: Path,
        db_path: Path | None = None,
        uploads_dir: Path | None = None,
        grade_level: int = 1,
        theme_id: str = "blank",
        public_base_url: str | None = None,
        api_key: str | None = None,
        model_name: str | None = None,
        ollama_base_url: str | None = None,
        ollama_model: str | None = None,
        default_vision_mode: str | None = None,
        signing_secret: str | None = None,
        default_ttl_seconds: int = 600,
    ) -> None:
        self.root_dir = Path(root_dir)
        load_dotenv_file(self.root_dir / ".env")

        self.curriculum: CurriculumBundle = load_curriculum(
            self.root_dir / "curriculum", grade_level=grade_level
        )
        self.theme: dict[str, Any] = load_theme(self.root_dir / "themes", theme_id=theme_id)
        self.static_dir = self.root_dir / "src" / "ui" / "static"

        data_dir = self.root_dir / "data"
        self.db = Database(db_path or (data_dir / "ai_tutor.db"))
        self.log_path = self.db.db_path.parent / "server.log"
        self.logger = self._init_logger(self.log_path)
        self.event_bus = EventBus()
        self.qr_bridge = QRSessionBridge(
            db=self.db,
            event_bus=self.event_bus,
            uploads_dir=uploads_dir or (data_dir / "uploads"),
            signing_secret=signing_secret or os.environ.get("QR_SIGNING_SECRET") or None,
            default_ttl_seconds=default_ttl_seconds,
        )
        self.evaluator = HandwritingEvaluator(
            curriculum=self.curriculum,
            api_key=api_key,
            model_name=model_name,
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
            default_mode=default_vision_mode,
        )
        self.public_base_url = (
            public_base_url or os.environ.get("PUBLIC_BASE_URL") or ""
        ).strip().rstrip("/")

    @staticmethod
    def _init_logger(log_path: Path) -> logging.Logger:
        """Configure a lightweight rotating file logger for server errors and exceptions."""
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logger_name = f"ai_tutor.server.{log_path.resolve()}"
        logger = logging.getLogger(logger_name)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            handler = RotatingFileHandler(
                str(log_path),
                maxBytes=1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(
                logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
            )
            logger.addHandler(handler)
        return logger

    def candidate_base_urls(self, request_host: str, port: int) -> list[str]:
        urls: list[str] = []
        if self.public_base_url:
            urls.append(self.public_base_url)
        for ip in detect_lan_ipv4_addresses():
            candidate = f"http://{ip}:{port}"
            if candidate not in urls:
                urls.append(candidate)
        if request_host:
            req_url = f"http://{request_host}"
            if req_url not in urls:
                urls.append(req_url)
        return urls

    def all_spelling_words(self) -> list[dict[str, Any]]:
        """Merge curriculum spelling words and SQLite custom/school-imported words for active grade."""
        grade = self.curriculum.grade_level
        by_id: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for w in self.curriculum.spelling_words():
            wid = str(w["word_id"])
            by_id[wid] = dict(w)
            order.append(wid)
        for cw in self.db.list_custom_spelling_words(grade):
            wid = str(cw["word_id"])
            if wid not in by_id:
                order.append(wid)
            by_id[wid] = dict(cw)
        return [by_id[wid] for wid in order]

    def get_spelling_word(self, word_id: str) -> dict[str, Any] | None:
        grade = self.curriculum.grade_level
        custom = self.db.get_custom_spelling_word(grade, word_id)
        if custom:
            return dict(custom)
        base = self.curriculum.spelling_words_by_id.get(word_id)
        return dict(base) if base else None

    @staticmethod
    def _enrich_timeline_stats(stats: dict[str, Any]) -> dict[str, Any]:
        enriched = dict(stats)
        dots = stats.get("timeline_dots") or []
        enriched["recent_dots"] = [bool(d.get("is_correct")) for d in dots]
        return enriched

    def build_spelling_word_view(
        self,
        word_meta: dict[str, Any],
        progress: dict[str, Any] | None = None,
        attempts: list[dict[str, Any]] | None = None,
        now: float | None = None,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        """Build the unified spelling word payload combining metadata, progress, and timeline stats."""
        grade = self.curriculum.grade_level
        wid = str(word_meta["word_id"])
        prog = progress if progress is not None else self.db.get_spelling_progress(grade, wid, profile_id=profile_id)
        att = attempts if attempts is not None else self.db.list_spelling_attempts(grade, wid, limit=50, profile_id=profile_id)
        level = int(prog["mastery_level"]) if prog else 0
        tier = spelling_engine.get_tier_info(level)
        stats = self._enrich_timeline_stats(
            spelling_engine.compute_timeline_stats(
                att,
                now=now,
                mastery_level=level,
                level_changed_at=prog.get("level_changed_at") if prog else None,
            )
        )
        word_str = str(word_meta["word"]).strip()
        repractice = spelling_engine.compute_repractice_score(
            prog,
            stats,
            now=now,
            recent_attempts_asc=list(reversed(att)),
        )
        policy_cfg = (
            (self.curriculum.lesson_plan.get("session_defaults") or {})
            .get("spelling_warmup", {})
            .get("input_policy")
        )
        input_policy = spelling_engine.determine_input_policy(
            level, att, config=policy_cfg
        )
        return {
            "word_id": wid,
            "word": word_str,
            "grade_level": int(word_meta.get("grade_level", grade)),
            "skill_id": word_meta.get("skill_id", "ela.spelling.grade1_core"),
            "source": word_meta.get("source", "curriculum"),
            "source_week": word_meta.get("source_week"),
            "phonics_group": word_meta.get("phonics_group"),
            "phonics_chunks": list(word_meta.get("phonics_chunks") or [word_str]),
            "is_rule_exception": bool(word_meta.get("is_rule_exception", False)),
            "teaching_tip": word_meta.get("teaching_tip") or f"Sound out each chunk of '{word_str}'.",
            "mnemonic": word_meta.get("mnemonic"),
            "custom_mnemonic_text": (prog or {}).get("custom_mnemonic_text"),
            "example_sentence": word_meta.get("example_sentence") or "",
            "read_aloud_text": word_meta.get("read_aloud_text") or f"Spell the word {word_str}. {word_str}.",
            "difficulty": word_meta.get("difficulty", "standard"),
            "watch_reversals": list(word_meta.get("watch_reversals") or []),
            "remediation_id": word_meta.get("remediation_id"),
            "paper_layout_hint": word_meta.get("paper_layout_hint") or f"Write '{word_str}' neatly on the line.",
            "mastery_level": level,
            "level_label": tier["label"],
            "tier_label": tier["label"],
            "correct_count": int((prog or {}).get("correct_count", 0)),
            "incorrect_count": int((prog or {}).get("incorrect_count", 0)),
            "current_streak": int((prog or {}).get("current_streak", 0)),
            "best_streak": int((prog or {}).get("best_streak", 0)),
            "effort_tokens_earned": int((prog or {}).get("effort_tokens_earned", 0)),
            "needs_reteach": bool((prog or {}).get("needs_reteach", False)),
            "introduced_at": (prog or {}).get("introduced_at"),
            "last_attempted_at": (prog or {}).get("last_attempted_at"),
            "last_correct_at": (prog or {}).get("last_correct_at"),
            "last_incorrect_at": (prog or {}).get("last_incorrect_at"),
            "next_review_at": (prog or {}).get("next_review_at"),
            "level_changed_at": (prog or {}).get("level_changed_at"),
            "timeline_stats": stats,
            "repractice_score": repractice["repractice_score"],
            "repractice_components": repractice["score_components"],
            "eligible_for_practice": repractice["eligible"],
            "blocked_by_cooldown": repractice["blocked_by_cooldown"],
            "cooldown_until": repractice["cooldown_until"],
            "cooldown_remaining_seconds": repractice["cooldown_remaining_seconds"],
            "repractice_reason": repractice["reason"],
            "input_policy": input_policy,
        }

    def record_spelling_attempt_and_progress(
        self,
        *,
        word_meta: dict[str, Any],
        submitted_text: str,
        context: str = "warmup",
        response_mode: str = "typing",
        used_mnemonic: bool = False,
        is_retry: bool = False,
        bucket: str | None = None,
        submission_id: str | None = None,
        extra_diagnostics: dict[str, Any] | None = None,
        now: float | None = None,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        """Evaluate a spelling attempt, update progression in SQLite, emit domain events, and return payload."""
        current_ts = time.time() if now is None else float(now)
        grade = self.curriculum.grade_level
        wid = str(word_meta["word_id"])
        word_str = str(word_meta["word"]).strip()

        progress = self.db.get_spelling_progress(grade, wid, profile_id=profile_id)
        prior_attempts = self.db.list_spelling_attempts(grade, wid, limit=50, profile_id=profile_id)

        eval_result = spelling_engine.evaluate_typed_attempt(
            word_str,
            submitted_text,
            prior_attempts,
            word_meta=word_meta,
        )
        if eval_result.get("closer_than_last_time") and eval_result.get("hints"):
            eval_result["improvement_message"] = eval_result["hints"][0]
        elif eval_result.get("improved_over_previous") and eval_result.get("is_correct"):
            eval_result["improvement_message"] = f"Awesome bounce-back! You spelled '{word_str}' right!"
        else:
            eval_result["improvement_message"] = ""

        resolved_bucket = bucket
        if resolved_bucket is None:
            prior_stats = spelling_engine.compute_timeline_stats(
                prior_attempts,
                now=current_ts,
                mastery_level=int((progress or {}).get("mastery_level", 0)),
                level_changed_at=(progress or {}).get("level_changed_at"),
            )
            resolved_bucket = spelling_engine.classify_word_bucket(progress, prior_stats, now=current_ts)

        prog_result = spelling_engine.apply_progression(
            progress,
            prior_attempts,
            eval_result,
            context=context,
            now=current_ts,
            word_meta=word_meta,
            bucket=resolved_bucket,
            used_mnemonic=used_mnemonic,
            is_retry=is_retry,
            response_mode=response_mode,
        )

        up = prog_result["updated_progress"]
        saved_progress = self.db.upsert_spelling_progress(
            grade_level=grade,
            word_id=wid,
            word=word_str,
            mastery_level=up["mastery_level"],
            correct_count=up["correct_count"],
            incorrect_count=up["incorrect_count"],
            current_streak=up["current_streak"],
            best_streak=up["best_streak"],
            effort_tokens_earned=up["effort_tokens_earned"],
            needs_reteach=up["needs_reteach"],
            custom_mnemonic_text=up["custom_mnemonic_text"],
            introduced_at=up["introduced_at"],
            last_attempted_at=up["last_attempted_at"],
            last_correct_at=up["last_correct_at"],
            last_incorrect_at=up["last_incorrect_at"],
            next_review_at=up["next_review_at"],
            level_changed_at=up["level_changed_at"],
            profile_id=profile_id,
        )

        diagnostics: dict[str, Any] = {
            "letter_diff": eval_result["letter_diff"],
            "hints": eval_result["hints"],
            "remembered_highlight_chars": eval_result["remembered_highlight_chars"],
            "used_mnemonic": bool(used_mnemonic),
            "is_retry": bool(is_retry),
            "bucket": resolved_bucket,
        }
        if extra_diagnostics:
            diagnostics.update(extra_diagnostics)

        attempt_id = f"att_{uuid.uuid4().hex[:12]}"
        saved_attempt = self.db.record_spelling_attempt(
            attempt_id=attempt_id,
            grade_level=grade,
            word_id=wid,
            word=word_str,
            context=context,
            response_mode=response_mode,
            submitted_text=submitted_text.strip(),
            is_correct=eval_result["is_correct"],
            similarity_score=eval_result["similarity_score"],
            improved_over_previous=eval_result["improved_over_previous"],
            effort_tokens_awarded=prog_result["effort_tokens_awarded"],
            level_before=prog_result["level_before"],
            level_after=prog_result["level_after"],
            leveled_up=prog_result["leveled_up"],
            submission_id=submission_id,
            diagnostics=diagnostics,
            created_at=current_ts,
            local_date=spelling_engine.local_date_from_timestamp(current_ts),
            profile_id=profile_id,
        )

        # Emit structured domain events
        self.event_bus.publish(
            "spelling.attempt_recorded",
            {
                "word_id": wid,
                "word": word_str,
                "attempt_id": attempt_id,
                "is_correct": eval_result["is_correct"],
                "response_mode": response_mode,
                "level_before": prog_result["level_before"],
                "level_after": prog_result["level_after"],
            },
        )
        if prog_result["leveled_up"]:
            celeb = prog_result["level_up_celebration"] or {}
            self.event_bus.publish(
                "spelling.word_leveled_up",
                {
                    "word_id": wid,
                    "word": word_str,
                    "level_before": prog_result["level_before"],
                    "level_after": prog_result["level_after"],
                    "level_label": prog_result["level_label"],
                    "celebration_tier": celeb.get("celebration_tier"),
                },
            )
            if prog_result["level_after"] >= 5:
                self.event_bus.publish(
                    "spelling.word_mastered",
                    {"word_id": wid, "word": word_str, "level_after": prog_result["level_after"]},
                )
        if prog_result["micro_celebrations"]:
            self.event_bus.publish(
                "spelling.micro_celebration",
                {
                    "word_id": wid,
                    "word": word_str,
                    "micro_celebrations": prog_result["micro_celebrations"],
                    "effort_tokens_awarded": prog_result["effort_tokens_awarded"],
                },
            )
        if prog_result["needs_reteach"] and not eval_result["is_correct"]:
            self.event_bus.publish(
                "spelling.reteach_triggered",
                {"word_id": wid, "word": word_str, "level_after": prog_result["level_after"]},
            )

        enriched_stats = self._enrich_timeline_stats(prog_result["timeline_stats"])
        ptnl = dict(prog_result["progress_to_next_level"])
        ptnl["message"] = ptnl.get("summary_text", "")

        progression_payload = dict(prog_result)
        progression_payload["timeline_stats"] = enriched_stats
        progression_payload["progress_to_next_level"] = ptnl
        progression_payload["celebration"] = prog_result["level_up_celebration"]
        progression_payload["micro_celebration"] = (
            prog_result["micro_celebrations"][0] if prog_result["micro_celebrations"] else None
        )

        updated_attempts = [saved_attempt] + prior_attempts
        word_view = self.build_spelling_word_view(
            word_meta, progress=saved_progress, attempts=updated_attempts, now=current_ts, profile_id=profile_id
        )

        return {
            "profile_id": profile_id,
            "attempt": saved_attempt,
            "progress": saved_progress,
            "timeline_stats": enriched_stats,
            "evaluation": eval_result,
            "progression": progression_payload,
            "word": word_view,
        }

    def evaluate_and_record(
        self,
        *,
        session: dict[str, Any],
        submission_id: str,
        image_path: Path,
        mime_type: str,
        image_bytes: bytes,
        mode: str | None = None,
        model_override: str | None = None,
        mock_scenario: str = "auto",
    ) -> dict[str, Any]:
        result = self.evaluator.evaluate(
            image_bytes=image_bytes,
            mime_type=mime_type,
            exercise=session["exercise"],
            mode=mode,
            model_override=model_override,
            mock_scenario=mock_scenario,
        )
        evaluation = result.evaluation
        saved = self.db.save_submission(
            submission_id=submission_id,
            session_id=session["session_id"],
            grade_level=int(session["grade_level"]),
            skill_id=str(session["skill_id"]),
            exercise_id=str(session["exercise_id"]),
            image_filename=image_path.name,
            mime_type=mime_type,
            image_bytes_size=len(image_bytes),
            evaluator_mode=result.evaluator_mode,
            model_name=result.model_name,
            evaluation=evaluation,
        )
        saved["remediation_drill"] = result.remediation_drill
        saved["duration_ms"] = result.duration_ms

        if evaluation["image_quality"] != "clear":
            self.db.update_qr_session_status(
                session["session_id"],
                "rescan_needed",
                latest_submission_id=submission_id,
            )
            self.event_bus.publish(
                "RESCAN_REQUIRED",
                {
                    "session_id": session["session_id"],
                    "submission": saved,
                    "reason": evaluation["encouraging_feedback"],
                },
                session_id=session["session_id"],
            )
        else:
            self.db.update_qr_session_status(
                session["session_id"],
                "completed",
                latest_submission_id=submission_id,
            )
            if evaluation.get("detected_reversals"):
                self.event_bus.publish(
                    "REVERSAL_DETECTED",
                    {
                        "session_id": session["session_id"],
                        "submission_id": submission_id,
                        "reversals": evaluation["detected_reversals"],
                        "remediation_id": evaluation.get("remediation_id"),
                        "remediation_drill": result.remediation_drill,
                    },
                    session_id=session["session_id"],
                )

            exercise = session["exercise"]
            spelling_result: dict[str, Any] | None = None
            if is_spelling_exercise(exercise):
                wid = str(exercise.get("spelling_word_id") or exercise.get("exercise_id") or "")
                word_meta = self.get_spelling_word(wid)
                if not word_meta:
                    exp = exercise.get("expected_answer") or {}
                    target_w = str(exp.get("word") or exp.get("expected") or "").strip()
                    word_meta = {
                        "word_id": wid or f"custom-{int(time.time())}",
                        "word": target_w,
                        "grade_level": int(session["grade_level"]),
                        "skill_id": str(session["skill_id"]),
                    }
                transcribed_word = extract_transcribed_spelling_word(
                    str(evaluation.get("transcribed_work") or "")
                )
                spelling_context = str(exercise.get("spelling_context") or "warmup").strip()
                spelling_profile_id = str(exercise.get("profile_id") or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
                if spelling_context == "guided_copy":
                    copy_eval = spelling_engine.evaluate_typed_attempt(
                        str(word_meta["word"]).strip(),
                        transcribed_word,
                        [],
                        word_meta=word_meta,
                    )
                    reversal_drills: list[dict[str, Any]] = []
                    seen_drill_ids: set[str] = set()
                    if result.remediation_drill:
                        did = str(result.remediation_drill.get("remediation_id") or "")
                        if did:
                            seen_drill_ids.add(did)
                        reversal_drills.append(result.remediation_drill)
                    for rev in evaluation.get("detected_reversals") or []:
                        ch = str(rev.get("character") or "").strip()
                        if ch and self.curriculum:
                            matched = self.curriculum.get_drill_for_character(ch)
                            if matched:
                                did = str(matched.get("remediation_id") or "")
                                if did and did not in seen_drill_ids:
                                    seen_drill_ids.add(did)
                                    reversal_drills.append(matched)
                    spelling_result = {
                        "profile_id": spelling_profile_id,
                        "context": "guided_copy",
                        "word": self.build_spelling_word_view(word_meta, profile_id=spelling_profile_id),
                        "target_word": str(word_meta["word"]).strip(),
                        "transcribed_word": transcribed_word,
                        "is_correct": bool(copy_eval["is_correct"]),
                        "evaluation": copy_eval,
                        "detected_reversals": evaluation.get("detected_reversals") or [],
                        "needs_remediation": bool(evaluation.get("needs_remediation", False)),
                        "remediation_id": evaluation.get("remediation_id"),
                        "remediation_drill": result.remediation_drill,
                        "reversal_drills": reversal_drills,
                        "encouraging_feedback": evaluation.get("encouraging_feedback", ""),
                    }
                else:
                    spelling_result = self.record_spelling_attempt_and_progress(
                        word_meta=word_meta,
                        submitted_text=transcribed_word,
                        context=spelling_context,
                        response_mode="paper_photo",
                        submission_id=submission_id,
                        profile_id=spelling_profile_id,
                        extra_diagnostics={
                            "detected_reversals": evaluation.get("detected_reversals") or [],
                            "remediation_id": evaluation.get("remediation_id"),
                            "neatness_score": evaluation.get("neatness_score"),
                            "evaluator_mode": result.evaluator_mode,
                            "model_name": result.model_name,
                        },
                    )
                saved["spelling_result"] = spelling_result
                self.event_bus.publish(
                    "evaluation_completed",
                    {
                        "session_id": session["session_id"],
                        "submission": saved,
                        "spelling_result": spelling_result,
                    },
                    session_id=session["session_id"],
                )
            else:
                self.event_bus.publish(
                    "SET_EVALUATED",
                    {
                        "session_id": session["session_id"],
                        "submission": saved,
                    },
                    session_id=session["session_id"],
                )

        return saved


def _parse_multipart_upload(
    content_type: str,
    raw_body: bytes,
    *,
    file_fields: tuple[str, ...] = ("photo", "image", "file"),
) -> tuple[bytes, str | None, dict[str, str]]:
    """Parse multipart/form-data using Python's stdlib email parser (Python 3.13 safe)."""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
    if not msg.is_multipart():
        raise UploadValidationError("Invalid multipart/form-data request.")

    file_bytes: bytes | None = None
    file_mime: str | None = None
    fields: dict[str, str] = {}

    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename or name in file_fields:
            if payload:
                file_bytes = payload
                file_mime = part.get_content_type()
        elif name:
            fields[name] = payload.decode("utf-8", errors="replace").strip()

    if file_bytes is None:
        expected_label = file_fields[0] if file_fields else "file"
        raise UploadValidationError(f"No file found in upload form (expected field '{expected_label}').")
    return file_bytes, file_mime, fields


def make_handler(ctx: TutorAppContext) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to a TutorAppContext."""

    CLIENT_DISCONNECT_ERRORS = (
        BrokenPipeError,
        ConnectionResetError,
        ConnectionAbortedError,
        TimeoutError,
    )

    CORS_BACKUP_PATHS = ("/api/spelling/backup/sync", "/api/spelling/export")

    class TutorRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _should_send_cors(self) -> bool:
            raw_path = urllib.parse.urlparse(getattr(self, "path", "") or "").path
            return raw_path in CORS_BACKUP_PATHS

        def _send_cors_headers(self) -> None:
            if self._should_send_cors():
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Profile-Id")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._body_consumed = True
            try:
                self.send_response(HTTPStatus.NO_CONTENT)
                self._send_cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            if os.environ.get("QUIET_HTTP_LOGS") == "1":
                return
            super().log_message(format, *args)

        def _drain_unread_body(self) -> None:
            """Drain small unread request bodies on early-return responses to protect HTTP/1.1 keep-alive."""
            if getattr(self, "_body_consumed", False):
                return
            self._body_consumed = True
            raw_len = self.headers.get("Content-Length") if self.headers else None
            if not raw_len:
                return
            try:
                length = int(raw_len)
            except ValueError:
                self.close_connection = True
                return
            if length <= 0:
                return
            if length <= 2 * 1024 * 1024:
                try:
                    self.rfile.read(length)
                except OSError:
                    self.close_connection = True
            else:
                self.close_connection = True

        def _send_json(self, status: int, payload: Any) -> None:
            self._drain_unread_body()
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def _send_bytes(
            self, status: int, data: bytes, content_type: str, cache_control: str = "no-cache"
        ) -> None:
            self._drain_unread_body()
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                self.wfile.write(data)
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def _read_body(self, max_bytes: int = MAX_UPLOAD_BYTES + 2 * 1024 * 1024) -> bytes:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                self._body_consumed = True
                return b""
            length = int(raw_len)
            if length > max_bytes:
                self.close_connection = True
                self._body_consumed = True
                raise UploadValidationError(
                    f"Request body exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
                    status_code=413,
                )
            self._body_consumed = True
            return self.rfile.read(length)

        def _read_json_body(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("JSON body must be an object.")
                return parsed
            except Exception as exc:
                raise UploadValidationError(f"Invalid JSON payload: {exc}") from exc

        def _serve_static_file(self, filename: str) -> None:
            if "/" in filename or "\\" in filename or ".." in filename:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid static asset path."})
                return
            path = (ctx.static_dir / filename).resolve()
            if path.parent != ctx.static_dir.resolve() or not path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static file not found."})
                return
            ctype, _ = mimetypes.guess_type(str(path))
            cache_control = "no-cache"
            if path.name == "manifest.json" or path.suffix == ".webmanifest":
                ctype = "application/manifest+json; charset=utf-8"
                cache_control = "public, max-age=3600"
            elif path.suffix == ".svg":
                ctype = "image/svg+xml"
                cache_control = "public, max-age=86400"
            elif path.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif path.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif path.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            self._send_bytes(
                HTTPStatus.OK,
                path.read_bytes(),
                ctype or "application/octet-stream",
                cache_control=cache_control,
            )

        def _enrich_submission(self, sub: dict[str, Any] | None) -> dict[str, Any] | None:
            if not sub:
                return None
            rem_id = sub.get("remediation_id")
            if rem_id and rem_id in ctx.curriculum.drills_by_id:
                sub["remediation_drill"] = ctx.curriculum.drills_by_id[rem_id]
            else:
                sub.setdefault("remediation_drill", None)
            return sub

        def _resolve_profile(
            self,
            *,
            query: dict[str, list[str]] | None = None,
            body: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Resolve active child profile from body -> query -> X-Profile-Id header -> default 'niklas'."""
            raw_pid = None
            if body and body.get("profile_id"):
                raw_pid = str(body.get("profile_id")).strip()
            elif query and query.get("profile_id") and query["profile_id"][0].strip():
                raw_pid = query["profile_id"][0].strip()
            elif self.headers and self.headers.get("X-Profile-Id"):
                raw_pid = str(self.headers.get("X-Profile-Id")).strip()

            profile_id = raw_pid or DEFAULT_PROFILE_ID
            profile = ctx.db.get_profile(profile_id)
            if not profile:
                raise UploadValidationError(
                    f"Unknown profile_id: {profile_id}",
                    status_code=int(HTTPStatus.NOT_FOUND),
                )
            return profile

        def _handle_session_upload(self, session: dict[str, Any]) -> None:
            content_type = self.headers.get("Content-Type", "")
            raw_body = self._read_body()

            mode: str | None = None
            model_override: str | None = None
            mock_scenario = "auto"

            if content_type.startswith("multipart/form-data"):
                image_bytes, declared_mime, fields = _parse_multipart_upload(
                    content_type, raw_body
                )
                mode = fields.get("mode") or None
                model_override = fields.get("model") or None
                mock_scenario = fields.get("mock_scenario") or "auto"
            else:
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                except Exception as exc:
                    raise UploadValidationError(f"Invalid upload payload: {exc}") from exc
                b64_data = str(body.get("image_base64") or "")
                if "," in b64_data and b64_data.startswith("data:"):
                    header_part, b64_data = b64_data.split(",", 1)
                    declared_mime = header_part[5:].split(";")[0]
                else:
                    declared_mime = body.get("mime_type")
                try:
                    image_bytes = base64.b64decode(b64_data, validate=True)
                except Exception as exc:
                    raise UploadValidationError(f"Invalid base64 image data: {exc}") from exc
                mode = body.get("mode") or None
                model_override = body.get("model") or None
                mock_scenario = str(body.get("mock_scenario") or "auto")

            submission_id, image_path, canonical_mime = ctx.qr_bridge.store_uploaded_image(
                session=session,
                image_bytes=image_bytes,
                declared_mime=declared_mime,
            )
            try:
                saved = ctx.evaluate_and_record(
                    session=session,
                    submission_id=submission_id,
                    image_path=image_path,
                    mime_type=canonical_mime,
                    image_bytes=image_bytes,
                    mode=mode,
                    model_override=model_override,
                    mock_scenario=mock_scenario,
                )
            except VisionRateLimitError as exc:
                ctx.event_bus.publish(
                    "rate_limited",
                    {
                        "session_id": session["session_id"],
                        "code": "gemini_rate_limited",
                        "fallback_to_typing": True,
                        "error": str(exc),
                    },
                    session_id=session["session_id"],
                )
                raise
            resp_payload: dict[str, Any] = {"submission": saved}
            if saved.get("spelling_result") is not None:
                resp_payload["spelling_result"] = saved["spelling_result"]
            self._send_json(HTTPStatus.OK, resp_payload)

        def do_GET(self) -> None:  # noqa: N802
            self._body_consumed = False
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/" or path == "/index.html":
                    self._serve_static_file("desktop.html")
                    return

                if path == "/spelling" or path == "/spelling/":
                    self._serve_static_file("spelling.html")
                    return

                if path.startswith("/capture/"):
                    self._serve_static_file("mobile.html")
                    return

                if path.startswith("/static/"):
                    self._serve_static_file(path[len("/static/"):])
                    return

                if path == "/api/health":
                    host_header = self.headers.get("Host", "")
                    port = self.server.server_address[1]
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "status": "ok",
                            "grade_level": ctx.curriculum.grade_level,
                            "evaluator": ctx.evaluator.status_summary(),
                            "base_urls": ctx.candidate_base_urls(host_header, port),
                        },
                    )
                    return

                if path == "/api/bootstrap":
                    host_header = self.headers.get("Host", "")
                    port = self.server.server_address[1]
                    base_urls = ctx.candidate_base_urls(host_header, port)
                    ev_summary = ctx.evaluator.status_summary()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "status": "ok",
                            "grade_level": ctx.curriculum.grade_level,
                            "theme": ctx.theme,
                            "vision": ev_summary,
                            "evaluator": ev_summary,
                            "ollama_models": ctx.evaluator.check_ollama_status(timeout=0.6),
                            "candidate_base_urls": base_urls,
                            "base_urls": base_urls,
                        },
                    )
                    return

                if path == "/api/ollama/status":
                    self._send_json(HTTPStatus.OK, ctx.evaluator.check_ollama_status())
                    return

                if path == "/api/theme":
                    self._send_json(HTTPStatus.OK, ctx.theme)
                    return

                if path == "/api/spelling/export":
                    grade = ctx.curriculum.grade_level
                    all_flag = str(query.get("all_profiles", ["0"])[0]).strip().lower() in (
                        "1",
                        "true",
                        "yes",
                    )
                    if all_flag:
                        profiles = ctx.db.list_profiles()
                    else:
                        profiles = [self._resolve_profile(query=query)]

                    word_progress: list[dict[str, Any]] = []
                    attempts: list[dict[str, Any]] = []
                    lessons: list[dict[str, Any]] = []
                    redemptions: list[dict[str, Any]] = []
                    for prof in profiles:
                        pid = str(prof["profile_id"])
                        prog_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                        word_progress.extend(prog_map.values())
                        att_map = ctx.db.list_all_spelling_attempts(
                            grade, limit_per_word=500, profile_id=pid
                        )
                        for att_list in att_map.values():
                            attempts.extend(att_list)
                        lessons.extend(ctx.db.list_lessons(grade, profile_id=pid))
                        for rdm in ctx.db.list_token_redemptions(grade, limit=500, profile_id=pid):
                            rdm_copy = dict(rdm)
                            rdm_copy["profile_id"] = pid
                            rdm_copy["grade_level"] = grade
                            redemptions.append(rdm_copy)

                    attempts.sort(key=lambda a: float(a.get("created_at") or 0.0))
                    custom_words = ctx.db.list_custom_spelling_words(grade)
                    payload = {
                        "schema_version": 1,
                        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "grade_level": grade,
                        "profiles": profiles,
                        "word_progress": word_progress,
                        "attempts": attempts,
                        "lessons": lessons,
                        "custom_words": custom_words,
                        "redemptions": redemptions,
                    }
                    self._send_json(HTTPStatus.OK, payload)
                    return

                if path == "/api/spelling/profiles":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profiles": ctx.db.list_profiles(),
                            "default_profile_id": DEFAULT_PROFILE_ID,
                        },
                    )
                    return

                if path == "/api/spelling/tokens/history":
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    raw_limit = query.get("limit_events", ["50"])[0]
                    try:
                        limit_events = max(1, min(200, int(raw_limit)))
                    except ValueError:
                        limit_events = 50
                    history = ctx.db.get_effort_token_history(
                        grade, limit_events=limit_events, profile_id=pid
                    )
                    history["profile_id"] = pid
                    self._send_json(HTTPStatus.OK, history)
                    return

                if path == "/api/spelling/home":
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    lessons = ctx.db.list_lessons(grade, profile_id=pid)
                    active_lesson = ctx.db.get_active_lesson(grade, profile_id=pid)
                    completed_lessons_count = sum(
                        1 for les in lessons if les.get("status") == "completed"
                    )
                    now_ts = time.time()
                    plan_defaults = (ctx.curriculum.lesson_plan.get("session_defaults") or {}).get(
                        "spelling_warmup"
                    ) or {}
                    practice_preview = spelling_engine.build_practice_queue(
                        all_words, progress_map, attempts_map, config=plan_defaults, now=now_ts
                    )
                    unstarted_count = 0
                    practiced_count = 0
                    mastered_count = 0
                    for w in all_words:
                        prog = progress_map.get(str(w["word_id"]))
                        lvl = int(prog["mastery_level"]) if prog else 0
                        if lvl == 0:
                            unstarted_count += 1
                        else:
                            practiced_count += 1
                        if lvl >= 5:
                            mastered_count += 1
                    total_tokens = ctx.db.get_total_effort_tokens(grade, profile_id=pid)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "grade_level": grade,
                            "profile_id": pid,
                            "profile": profile,
                            "active_lesson": active_lesson,
                            "completed_lessons_count": completed_lessons_count,
                            "lesson_size": int(plan_defaults.get("lesson_size", 10)),
                            "total_words": len(all_words),
                            "unstarted_count": unstarted_count,
                            "practiced_count": practiced_count,
                            "ready_to_practice_count": practice_preview["ready_count"],
                            "all_in_cooldown": practice_preview["all_in_cooldown"],
                            "next_practice_available_at": practice_preview["next_available_at"],
                            "cooldown_remaining_seconds": practice_preview["cooldown_remaining_seconds"],
                            "cold_start_simplest": practice_preview["cold_start_simplest"],
                            "total_effort_tokens": total_tokens,
                            "mastered_count": mastered_count,
                        },
                    )
                    return

                if path == "/api/spelling/units":
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    units = spelling_engine.list_curriculum_units(all_words, progress_map)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "grade_level": grade,
                            "profile_id": pid,
                            "units": units,
                        },
                    )
                    return

                if path == "/api/spelling/words":
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    now_ts = time.time()
                    word_views = [
                        ctx.build_spelling_word_view(
                            w,
                            progress=progress_map.get(str(w["word_id"])),
                            attempts=attempts_map.get(str(w["word_id"]), []),
                            now=now_ts,
                            profile_id=pid,
                        )
                        for w in all_words
                    ]
                    total_tokens = ctx.db.get_total_effort_tokens(grade, profile_id=pid)
                    mastered_count = sum(1 for w in word_views if w["mastery_level"] >= 5)
                    not_started_count = sum(1 for w in word_views if w["mastery_level"] == 0)
                    reteach_count = sum(1 for w in word_views if w["needs_reteach"])
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "grade_level": grade,
                            "profile_id": pid,
                            "profile": profile,
                            "tiers": spelling_engine.get_all_tiers(),
                            "summary": {
                                "total_words": len(word_views),
                                "effort_tokens": total_tokens,
                                "total_effort_tokens": total_tokens,
                                "mastered_count": mastered_count,
                                "active_count": len(word_views) - not_started_count,
                                "not_started_count": not_started_count,
                                "reteach_count": reteach_count,
                            },
                            "words": word_views,
                        },
                    )
                    return

                m_sp_timeline = re.fullmatch(r"/api/spelling/words/([^/]+)/timeline", path)
                if m_sp_timeline:
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    word_id = urllib.parse.unquote(m_sp_timeline.group(1))
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return
                    grade = ctx.curriculum.grade_level
                    progress = ctx.db.get_spelling_progress(grade, word_id, profile_id=pid)
                    attempts = ctx.db.list_spelling_attempts(grade, word_id, limit=100, profile_id=pid)
                    word_view = ctx.build_spelling_word_view(
                        word_meta, progress=progress, attempts=attempts, profile_id=pid
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "word": word_view,
                            "progress": progress,
                            "timeline_stats": word_view["timeline_stats"],
                            "attempts": attempts,
                        },
                    )
                    return

                m_sp_teach = re.fullmatch(r"/api/spelling/teach/([^/]+)", path)
                if m_sp_teach:
                    profile = self._resolve_profile(query=query)
                    pid = profile["profile_id"]
                    word_id = urllib.parse.unquote(m_sp_teach.group(1))
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return
                    grade = ctx.curriculum.grade_level
                    progress = ctx.db.get_spelling_progress(grade, word_id, profile_id=pid)
                    attempts = ctx.db.list_spelling_attempts(grade, word_id, limit=50, profile_id=pid)
                    word_view = ctx.build_spelling_word_view(
                        word_meta, progress=progress, attempts=attempts, profile_id=pid
                    )
                    card = spelling_engine.build_teaching_card(word_meta, progress=progress)
                    merged_word = dict(word_view)
                    merged_word.update(card)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "word": merged_word,
                            "teaching_card": card,
                            "progress": progress,
                            "timeline_stats": word_view["timeline_stats"],
                            "show_mnemonic_workshop": bool(card.get("show_mnemonic_proactively")),
                        },
                    )
                    return

                if path == "/api/curriculum/exercises":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "grade_level": ctx.curriculum.grade_level,
                            "plan_title": ctx.curriculum.lesson_plan.get("title"),
                            "exercises": ctx.curriculum.paper_exercises(),
                            "remediation_drills": list(ctx.curriculum.drills_by_id.values()),
                        },
                    )
                    return

                if path == "/api/submissions":
                    limit = max(1, min(100, int(query.get("limit", ["25"])[0])))
                    subs = [
                        self._enrich_submission(s)
                        for s in ctx.db.list_submissions(limit=limit)
                    ]
                    self._send_json(HTTPStatus.OK, {"submissions": subs})
                    return

                if path.startswith("/api/uploads/"):
                    filename = urllib.parse.unquote(path[len("/api/uploads/"):])
                    upload_path = ctx.qr_bridge.resolve_upload_path(filename)
                    if not upload_path:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Image not found."})
                        return
                    ctype, _ = mimetypes.guess_type(str(upload_path))
                    self._send_bytes(
                        HTTPStatus.OK,
                        upload_path.read_bytes(),
                        ctype or "application/octet-stream",
                        cache_control="private, max-age=3600",
                    )
                    return

                m_mobile = re.fullmatch(r"/api/mobile/session/([^/]+)", path)
                if m_mobile:
                    token = urllib.parse.unquote(m_mobile.group(1))
                    session = ctx.qr_bridge.mark_mobile_connected(token)
                    latest_sub = (
                        self._enrich_submission(ctx.db.get_submission(session["latest_submission_id"]))
                        if session.get("latest_submission_id")
                        else None
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "session": session,
                            "latest_submission": latest_sub,
                            "seconds_remaining": max(0, int(session["expires_at"] - time.time())),
                            "evaluator": ctx.evaluator.status_summary(),
                        },
                    )
                    return

                m_sse = re.fullmatch(r"/api/qr(?:/sessions|-sessions)/([^/]+)/events", path)
                if m_sse:
                    session_id = urllib.parse.unquote(m_sse.group(1))
                    self._handle_sse(session_id)
                    return

                m_sess = re.fullmatch(r"/api/qr/sessions/([^/]+)", path)
                if m_sess:
                    session_id = urllib.parse.unquote(m_sess.group(1))
                    session = ctx.db.get_qr_session(session_id)
                    if not session:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Session not found."})
                        return
                    latest_sub = (
                        self._enrich_submission(ctx.db.get_submission(session["latest_submission_id"]))
                        if session.get("latest_submission_id")
                        else None
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "session": session,
                            "latest_submission": latest_sub,
                            "seconds_remaining": max(0, int(session["expires_at"] - time.time())),
                            "events": ctx.event_bus.recent_events(session_id=session_id, limit=20),
                        },
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})
            except QRTokenError as exc:
                self._send_json(exc.status_code, {"error": str(exc)})
            except UploadValidationError as exc:
                self._send_json(exc.status_code, {"error": str(exc)})
            except Exception as exc:
                ctx.logger.exception("Unhandled GET error on %s", path)
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_PATCH(self) -> None:  # noqa: N802
            self._body_consumed = False
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                m_mnemonic = re.fullmatch(r"/api/spelling/words/([^/]+)/mnemonic", path)
                if m_mnemonic:
                    word_id = urllib.parse.unquote(m_mnemonic.group(1))
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    raw_text = body.get("custom_mnemonic_text")
                    custom_text = str(raw_text).strip() if raw_text is not None else None
                    if custom_text == "":
                        custom_text = None
                    grade = ctx.curriculum.grade_level
                    updated_progress = ctx.db.update_custom_mnemonic(
                        grade, word_id, str(word_meta["word"]), custom_text, profile_id=pid
                    )
                    word_view = ctx.build_spelling_word_view(word_meta, progress=updated_progress, profile_id=pid)
                    self._send_json(
                        HTTPStatus.OK,
                        {"profile_id": pid, "word": word_view, "progress": updated_progress},
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})
            except UploadValidationError as exc:
                self._send_json(exc.status_code, {"error": str(exc)})
            except Exception as exc:
                ctx.logger.exception("Unhandled PATCH error on %s", path)
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            self._body_consumed = False
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/api/spelling/backup/sync":
                    body = self._read_json_body()
                    grade = int(body.get("grade_level") or ctx.curriculum.grade_level)
                    incoming_profiles = body.get("profiles") if isinstance(body.get("profiles"), list) else []
                    incoming_progress = (
                        body.get("word_progress") if isinstance(body.get("word_progress"), list) else []
                    )
                    incoming_attempts = body.get("attempts") if isinstance(body.get("attempts"), list) else []
                    incoming_lessons = body.get("lessons") if isinstance(body.get("lessons"), list) else []
                    incoming_custom = (
                        body.get("custom_words") if isinstance(body.get("custom_words"), list) else []
                    )
                    incoming_redemptions = (
                        body.get("redemptions") if isinstance(body.get("redemptions"), list) else []
                    )

                    # Determine profile tag for snapshot filename
                    header_pid = str(self.headers.get("X-Profile-Id") or "").strip()
                    first_pid = (
                        str(incoming_profiles[0].get("profile_id") or "").strip()
                        if incoming_profiles and isinstance(incoming_profiles[0], dict)
                        else ""
                    )
                    profile_tag = re.sub(
                        r"[^a-zA-Z0-9_-]+", "_", header_pid or first_pid or DEFAULT_PROFILE_ID
                    ).strip("_") or DEFAULT_PROFILE_ID

                    # Save timestamped snapshot in data/backups/ (keep latest 20)
                    backups_dir = ctx.db.db_path.parent / "backups"
                    backups_dir.mkdir(parents=True, exist_ok=True)
                    now_utc = datetime.now(timezone.utc)
                    stamp = now_utc.strftime("%Y-%m-%d_%H%M%S")
                    backup_filename = f"{profile_tag}_{stamp}.json"
                    backup_path = backups_dir / backup_filename
                    backup_path.write_text(
                        json.dumps(body, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    existing_snaps = sorted(
                        backups_dir.glob("*.json"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    for old_snap in existing_snaps[20:]:
                        try:
                            old_snap.unlink()
                        except OSError:
                            pass

                    counts = {
                        "profiles": 0,
                        "progress": 0,
                        "attempts": 0,
                        "lessons": 0,
                        "custom_words": 0,
                        "redemptions": 0,
                    }

                    # 1. Merge profiles
                    for prof in incoming_profiles:
                        if not isinstance(prof, dict):
                            continue
                        pid = str(prof.get("profile_id") or "").strip()
                        dname = str(prof.get("display_name") or "").strip()
                        if not pid or not dname:
                            continue
                        if not ctx.db.get_profile(pid):
                            ctx.db.create_profile(
                                dname,
                                avatar=str(prof.get("avatar") or "🦊"),
                                grade_level=int(prof.get("grade_level") or grade),
                                profile_id=pid,
                            )
                        counts["profiles"] += 1

                    # 2. Merge custom words
                    for cw in incoming_custom:
                        if not isinstance(cw, dict):
                            continue
                        wid = str(cw.get("word_id") or "").strip()
                        wstr = str(cw.get("word") or "").strip()
                        if not wid or not wstr:
                            continue
                        ctx.db.upsert_custom_spelling_word(
                            grade_level=int(cw.get("grade_level") or grade),
                            word_id=wid,
                            word=wstr,
                            skill_id=str(cw.get("skill_id") or "ela.spelling.grade1_core"),
                            source=str(cw.get("source") or "parent_custom"),
                            source_week=cw.get("source_week"),
                            phonics_group=cw.get("phonics_group"),
                            phonics_chunks=cw.get("phonics_chunks"),
                            is_rule_exception=bool(cw.get("is_rule_exception", False)),
                            teaching_tip=cw.get("teaching_tip"),
                            mnemonic=cw.get("mnemonic"),
                            example_sentence=cw.get("example_sentence"),
                            read_aloud_text=cw.get("read_aloud_text"),
                            difficulty=str(cw.get("difficulty") or "standard"),
                            watch_reversals=cw.get("watch_reversals"),
                            remediation_id=cw.get("remediation_id"),
                            paper_layout_hint=cw.get("paper_layout_hint"),
                        )
                        counts["custom_words"] += 1

                    # 3. Merge word progress (keep newer last_attempted_at or higher counts)
                    for wp in incoming_progress:
                        if not isinstance(wp, dict):
                            continue
                        wid = str(wp.get("word_id") or "").strip()
                        wstr = str(wp.get("word") or "").strip()
                        if not wid or not wstr:
                            continue
                        pid = str(wp.get("profile_id") or header_pid or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
                        w_grade = int(wp.get("grade_level") or grade)
                        existing = ctx.db.get_spelling_progress(w_grade, wid, profile_id=pid)
                        inc_ts = float(wp.get("last_attempted_at") or 0.0)
                        ex_ts = float((existing or {}).get("last_attempted_at") or 0.0)
                        if existing and ex_ts > inc_ts and (
                            int(existing.get("correct_count", 0)) + int(existing.get("incorrect_count", 0))
                            >= int(wp.get("correct_count", 0)) + int(wp.get("incorrect_count", 0))
                        ):
                            continue
                        ctx.db.upsert_spelling_progress(
                            grade_level=w_grade,
                            word_id=wid,
                            word=wstr,
                            mastery_level=int(wp.get("mastery_level", 0)),
                            correct_count=int(wp.get("correct_count", 0)),
                            incorrect_count=int(wp.get("incorrect_count", 0)),
                            current_streak=int(wp.get("current_streak", 0)),
                            best_streak=max(
                                int(wp.get("best_streak", 0)),
                                int((existing or {}).get("best_streak", 0)),
                            ),
                            effort_tokens_earned=max(
                                int(wp.get("effort_tokens_earned", 0)),
                                int((existing or {}).get("effort_tokens_earned", 0)),
                            ),
                            needs_reteach=bool(wp.get("needs_reteach", False)),
                            custom_mnemonic_text=wp.get("custom_mnemonic_text")
                            or (existing or {}).get("custom_mnemonic_text"),
                            introduced_at=wp.get("introduced_at") or (existing or {}).get("introduced_at"),
                            last_attempted_at=wp.get("last_attempted_at"),
                            last_correct_at=wp.get("last_correct_at") or (existing or {}).get("last_correct_at"),
                            last_incorrect_at=wp.get("last_incorrect_at")
                            or (existing or {}).get("last_incorrect_at"),
                            next_review_at=wp.get("next_review_at"),
                            level_changed_at=wp.get("level_changed_at")
                            or (existing or {}).get("level_changed_at"),
                            profile_id=pid,
                        )
                        counts["progress"] += 1

                    # 4. Merge attempts (insert if attempt_id not already present)
                    for att in incoming_attempts:
                        if not isinstance(att, dict):
                            continue
                        aid = str(att.get("attempt_id") or "").strip()
                        wid = str(att.get("word_id") or "").strip()
                        wstr = str(att.get("word") or "").strip()
                        if not aid or not wid or not wstr:
                            continue
                        if ctx.db.get_spelling_attempt(aid):
                            continue
                        pid = str(att.get("profile_id") or header_pid or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
                        ctx.db.record_spelling_attempt(
                            attempt_id=aid,
                            grade_level=int(att.get("grade_level") or grade),
                            word_id=wid,
                            word=wstr,
                            context=str(att.get("context") or "practice"),
                            response_mode=str(att.get("response_mode") or "typing"),
                            submitted_text=str(att.get("submitted_text") or ""),
                            is_correct=bool(att.get("is_correct", False)),
                            similarity_score=float(att.get("similarity_score", 0.0)),
                            improved_over_previous=bool(att.get("improved_over_previous", False)),
                            effort_tokens_awarded=int(att.get("effort_tokens_awarded", 0)),
                            level_before=int(att.get("level_before", 0)),
                            level_after=int(att.get("level_after", 0)),
                            leveled_up=bool(att.get("leveled_up", False)),
                            submission_id=att.get("submission_id"),
                            diagnostics=att.get("diagnostics") if isinstance(att.get("diagnostics"), dict) else {},
                            created_at=float(att.get("created_at") or time.time()),
                            local_date=str(att.get("local_date") or ""),
                            profile_id=pid,
                        )
                        counts["attempts"] += 1

                    # 5. Merge lessons & redemptions cleanly inside SQLite
                    with ctx.db.connect() as conn:
                        for les in incoming_lessons:
                            if not isinstance(les, dict):
                                continue
                            lid = str(les.get("lesson_id") or "").strip()
                            if not lid:
                                continue
                            pid = str(les.get("profile_id") or header_pid or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
                            w_ids = les.get("word_ids") if isinstance(les.get("word_ids"), list) else []
                            c_ids = (
                                les.get("completed_word_ids")
                                if isinstance(les.get("completed_word_ids"), list)
                                else []
                            )
                            conn.execute(
                                """
                                INSERT INTO spelling_lessons (
                                    lesson_id, profile_id, grade_level, lesson_number,
                                    word_ids_json, completed_word_ids_json, status, created_at, completed_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(lesson_id) DO UPDATE SET
                                    completed_word_ids_json = CASE
                                        WHEN length(excluded.completed_word_ids_json) >= length(spelling_lessons.completed_word_ids_json)
                                        THEN excluded.completed_word_ids_json
                                        ELSE spelling_lessons.completed_word_ids_json
                                    END,
                                    status = CASE
                                        WHEN excluded.status = 'completed' OR spelling_lessons.status = 'completed'
                                        THEN 'completed'
                                        ELSE excluded.status
                                    END,
                                    completed_at = COALESCE(spelling_lessons.completed_at, excluded.completed_at)
                                """,
                                (
                                    lid,
                                    pid,
                                    int(les.get("grade_level") or grade),
                                    int(les.get("lesson_number") or 1),
                                    json.dumps(w_ids, ensure_ascii=False),
                                    json.dumps(c_ids, ensure_ascii=False),
                                    str(les.get("status") or "active"),
                                    float(les.get("created_at") or time.time()),
                                    les.get("completed_at"),
                                ),
                            )
                            counts["lessons"] += 1

                        for rdm in incoming_redemptions:
                            if not isinstance(rdm, dict):
                                continue
                            rid = str(rdm.get("redemption_id") or "").strip()
                            if not rid:
                                continue
                            pid = str(rdm.get("profile_id") or header_pid or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
                            cur = conn.execute(
                                """
                                INSERT OR IGNORE INTO spelling_token_redemptions (
                                    redemption_id, profile_id, grade_level, tokens_spent, note, created_at, local_date
                                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    rid,
                                    pid,
                                    int(rdm.get("grade_level") or grade),
                                    int(rdm.get("tokens_spent") or 0),
                                    str(rdm.get("note") or "")[:120],
                                    float(rdm.get("created_at") or time.time()),
                                    str(rdm.get("local_date") or ""),
                                ),
                            )
                            if cur.rowcount > 0:
                                counts["redemptions"] += 1

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "synced_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "backup_file": backup_filename,
                            "counts": counts,
                        },
                    )
                    return

                if path == "/api/spelling/tokens/redeem":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    raw_tokens = body.get("tokens")
                    if isinstance(raw_tokens, bool) or raw_tokens is None:
                        raise UploadValidationError("Field 'tokens' must be a positive integer.")
                    try:
                        tokens = int(raw_tokens)
                        if isinstance(raw_tokens, float) and not raw_tokens.is_integer():
                            raise ValueError("must be integer")
                    except (TypeError, ValueError) as exc:
                        raise UploadValidationError("Field 'tokens' must be a positive integer.") from exc
                    if tokens < 1:
                        raise UploadValidationError("Field 'tokens' must be at least 1.")
                    note = str(body.get("note") or "").strip()[:120]
                    try:
                        redeem_res = ctx.db.redeem_effort_tokens(
                            grade, tokens, note=note, profile_id=pid
                        )
                    except ValueError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return
                    history = ctx.db.get_effort_token_history(grade, profile_id=pid)
                    history["profile_id"] = pid
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "redemption": redeem_res["redemption"],
                            "balance_before": redeem_res["balance_before"],
                            "balance_after": redeem_res["balance_after"],
                            "total_earned": redeem_res["total_earned"],
                            "total_spent": redeem_res["total_spent"],
                            "history": history,
                        },
                    )
                    return

                if path == "/api/spelling/profiles":
                    body = self._read_json_body()
                    display_name = str(body.get("display_name") or "").strip()
                    if not display_name:
                        raise UploadValidationError("Profile requires a non-empty 'display_name'.")
                    avatar = str(body.get("avatar") or "🦊").strip() or "🦊"
                    grade_level = int(body.get("grade_level") or ctx.curriculum.grade_level)
                    raw_pid = body.get("profile_id")
                    profile_id_arg = str(raw_pid).strip() if raw_pid else None
                    profile = ctx.db.create_profile(
                        display_name,
                        avatar=avatar,
                        grade_level=grade_level,
                        profile_id=profile_id_arg,
                    )
                    self._send_json(HTTPStatus.CREATED, {"profile": profile})
                    return

                if path == "/api/spelling/words":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    raw_word = str(body.get("word") or "").strip()
                    if not raw_word:
                        raise UploadValidationError("Spelling word requires a non-empty 'word' field.")
                    grade = ctx.curriculum.grade_level
                    slug = re.sub(r"[^a-z0-9]+", "-", raw_word.lower()).strip("-") or f"w-{int(time.time())}"
                    word_id = str(body.get("word_id") or f"g{grade}-sp-custom-{slug}").strip()
                    mnemonic_obj = body.get("mnemonic")
                    if not isinstance(mnemonic_obj, dict):
                        trick_text = str(body.get("mnemonic_text") or "").strip()
                        contrast_word = str(body.get("contrast_word") or "").strip() or None
                        contrast_note = str(body.get("contrast_note") or "").strip() or None
                        highlight_chars = body.get("highlight_chars") or []
                        if trick_text or contrast_word or contrast_note:
                            mnemonic_obj = {
                                "trick_text": trick_text,
                                "highlight_chars": list(highlight_chars) if isinstance(highlight_chars, list) else [],
                                "contrast_word": contrast_word,
                                "contrast_note": contrast_note,
                            }
                        else:
                            mnemonic_obj = None

                    watch_reversals = body.get("watch_reversals")
                    if watch_reversals is None:
                        watch_reversals = [
                            ch for ch in ("b", "d", "p", "q") if ch in raw_word.lower()
                        ]
                    elif isinstance(watch_reversals, str):
                        watch_reversals = [c.strip() for c in watch_reversals.split(",") if c.strip()]

                    phonics_chunks = body.get("phonics_chunks")
                    if isinstance(phonics_chunks, str):
                        phonics_chunks = [c.strip() for c in phonics_chunks.split(",") if c.strip()]

                    saved_word = ctx.db.upsert_custom_spelling_word(
                        grade_level=grade,
                        word_id=word_id,
                        word=raw_word,
                        skill_id=str(body.get("skill_id") or "ela.spelling.grade1_core"),
                        source=str(body.get("source") or "parent_custom"),
                        source_week=body.get("source_week"),
                        phonics_group=body.get("phonics_group"),
                        phonics_chunks=phonics_chunks or [raw_word],
                        is_rule_exception=bool(body.get("is_rule_exception", False)),
                        teaching_tip=body.get("teaching_tip"),
                        mnemonic=mnemonic_obj,
                        example_sentence=body.get("example_sentence"),
                        read_aloud_text=body.get("read_aloud_text"),
                        difficulty=str(body.get("difficulty") or "standard"),
                        watch_reversals=watch_reversals,
                        remediation_id=body.get("remediation_id"),
                        paper_layout_hint=body.get("paper_layout_hint"),
                    )
                    word_view = ctx.build_spelling_word_view(saved_word, profile_id=pid)
                    self._send_json(HTTPStatus.CREATED, {"word": word_view})
                    return

                if path == "/api/spelling/warmup":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    plan_defaults = (ctx.curriculum.lesson_plan.get("session_defaults") or {}).get(
                        "spelling_warmup"
                    ) or {}
                    cfg = dict(plan_defaults)
                    if body.get("total_words") is not None:
                        cfg["total_words"] = max(1, min(20, int(body["total_words"])))
                    if body.get("input_mode"):
                        cfg["default_input_mode"] = str(body["input_mode"])
                    if isinstance(body.get("mix"), dict):
                        cfg["mix"] = body["mix"]

                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    now_ts = time.time()
                    queue_data = spelling_engine.build_warmup_queue(
                        all_words, progress_map, attempts_map, config=cfg, now=now_ts
                    )
                    enriched_items: list[dict[str, Any]] = []
                    for item in queue_data["items"]:
                        wv = ctx.build_spelling_word_view(
                            item["word_meta"],
                            progress=item["progress"],
                            attempts=attempts_map.get(item["word_id"], []),
                            now=now_ts,
                            profile_id=pid,
                        )
                        merged_item = dict(wv)
                        merged_item.update(
                            {
                                "position": item["position"],
                                "bucket": item["bucket"],
                                "slot_bucket": item["slot_bucket"],
                                "needs_teach": item["needs_teach"],
                                "input_policy": item.get("input_policy", wv.get("input_policy")),
                            }
                        )
                        enriched_items.append(merged_item)

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "warmup_id": f"wup_{uuid.uuid4().hex[:10]}",
                            "total_words": queue_data["total_words"],
                            "default_input_mode": queue_data["default_input_mode"],
                            "bucket_counts": queue_data["bucket_counts"],
                            "items": enriched_items,
                        },
                    )
                    return

                if path == "/api/spelling/lesson/start":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    plan_defaults = (ctx.curriculum.lesson_plan.get("session_defaults") or {}).get(
                        "spelling_warmup"
                    ) or {}
                    default_size = int(plan_defaults.get("lesson_size", 10))
                    lesson_size = max(1, min(30, int(body.get("lesson_size") or default_size)))

                    all_words = ctx.all_spelling_words()
                    words_by_id = {str(w["word_id"]): w for w in all_words}
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    now_ts = time.time()

                    active_lesson = ctx.db.get_active_lesson(grade, profile_id=pid)
                    if not active_lesson:
                        selected = spelling_engine.select_next_lesson_words(
                            all_words, progress_map, lesson_size=lesson_size
                        )
                        if not selected:
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "profile_id": pid,
                                    "lesson": None,
                                    "words": [],
                                    "remaining_word_ids": [],
                                    "all_words_started": True,
                                },
                            )
                            return
                        existing_lessons = ctx.db.list_lessons(grade, profile_id=pid)
                        next_num = max((int(l["lesson_number"]) for l in existing_lessons), default=0) + 1
                        lesson_id = f"les_{uuid.uuid4().hex[:10]}"
                        active_lesson = ctx.db.create_lesson(
                            grade,
                            lesson_id,
                            next_num,
                            [str(w["word_id"]) for w in selected],
                            profile_id=pid,
                        )

                    words_out: list[dict[str, Any]] = []
                    for wid in active_lesson["word_ids"]:
                        w_meta = words_by_id.get(wid) or ctx.get_spelling_word(wid)
                        if not w_meta:
                            continue
                        prog = progress_map.get(wid)
                        wv = ctx.build_spelling_word_view(
                            w_meta,
                            progress=prog,
                            attempts=attempts_map.get(wid, []),
                            now=now_ts,
                            profile_id=pid,
                        )
                        card = spelling_engine.build_teaching_card(w_meta, progress=prog)
                        merged_word = dict(wv)
                        merged_word.update(card)
                        merged_word["teaching_card"] = card
                        words_out.append(merged_word)

                    completed_set = set(active_lesson.get("completed_word_ids") or [])
                    remaining_ids = [wid for wid in active_lesson["word_ids"] if wid not in completed_set]
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "lesson": active_lesson,
                            "words": words_out,
                            "remaining_word_ids": remaining_ids,
                            "all_words_started": False,
                        },
                    )
                    return

                if path == "/api/spelling/lesson/complete-word":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    lesson_id = str(body.get("lesson_id") or "").strip()
                    word_id = str(body.get("word_id") or "").strip()
                    if not lesson_id or not word_id:
                        raise UploadValidationError("Both 'lesson_id' and 'word_id' are required.")
                    existing_lesson = ctx.db.get_lesson(lesson_id)
                    if not existing_lesson:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown lesson_id: {lesson_id}"})
                        return
                    lesson_pid = str(existing_lesson.get("profile_id") or pid)
                    updated_lesson = ctx.db.mark_lesson_word_completed(lesson_id, word_id)
                    assert updated_lesson is not None
                    grade = ctx.curriculum.grade_level
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=lesson_pid)
                    word_placements: list[dict[str, Any]] = []
                    for wid in updated_lesson["word_ids"]:
                        w_meta = ctx.get_spelling_word(wid)
                        prog = progress_map.get(wid)
                        lvl = int(prog["mastery_level"]) if prog else 0
                        tier = spelling_engine.get_tier_info(lvl)
                        word_placements.append(
                            {
                                "word_id": wid,
                                "word": str((w_meta or {}).get("word") or (prog or {}).get("word") or wid),
                                "mastery_level": lvl,
                                "level_label": tier["label"],
                            }
                        )
                    completed_set = set(updated_lesson.get("completed_word_ids") or [])
                    remaining_ids = [wid for wid in updated_lesson["word_ids"] if wid not in completed_set]
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": lesson_pid,
                            "lesson": updated_lesson,
                            "lesson_completed": updated_lesson["status"] == "completed",
                            "remaining_word_ids": remaining_ids,
                            "word_placements": word_placements,
                        },
                    )
                    return

                if path == "/api/spelling/practice":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    plan_defaults = (ctx.curriculum.lesson_plan.get("session_defaults") or {}).get(
                        "spelling_warmup"
                    ) or {}
                    cfg = dict(plan_defaults)
                    if body.get("total_words") is not None:
                        cfg["total_words"] = max(1, min(20, int(body["total_words"])))
                    if body.get("input_mode"):
                        cfg["default_input_mode"] = str(body["input_mode"])
                    ignore_cooldown = bool(body.get("ignore_cooldown", False))

                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    now_ts = time.time()
                    queue_data = spelling_engine.build_practice_queue(
                        all_words,
                        progress_map,
                        attempts_map,
                        config=cfg,
                        now=now_ts,
                        ignore_cooldown=ignore_cooldown,
                    )
                    enriched_items: list[dict[str, Any]] = []
                    for item in queue_data["items"]:
                        wv = ctx.build_spelling_word_view(
                            item["word_meta"],
                            progress=item["progress"],
                            attempts=attempts_map.get(item["word_id"], []),
                            now=now_ts,
                            profile_id=pid,
                        )
                        merged_item = dict(wv)
                        merged_item.update(
                            {
                                "position": item["position"],
                                "bucket": item["bucket"],
                                "needs_teach": item["needs_teach"],
                                "repractice_score": item["repractice_score"],
                                "score_components": item["score_components"],
                                "repractice_components": item["score_components"],
                                "input_policy": item.get("input_policy", wv.get("input_policy")),
                            }
                        )
                        enriched_items.append(merged_item)

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "practice_id": f"prc_{uuid.uuid4().hex[:10]}",
                            "total_words": queue_data["total_words"],
                            "default_input_mode": queue_data["default_input_mode"],
                            "bucket_counts": queue_data["bucket_counts"],
                            "all_in_cooldown": queue_data["all_in_cooldown"],
                            "next_available_at": queue_data["next_available_at"],
                            "cooldown_remaining_seconds": queue_data["cooldown_remaining_seconds"],
                            "cold_start_simplest": queue_data["cold_start_simplest"],
                            "ready_count": queue_data["ready_count"],
                            "cooldown_count": queue_data["cooldown_count"],
                            "items": enriched_items,
                        },
                    )
                    return

                if path == "/api/spelling/target-practice":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    plan_defaults = (ctx.curriculum.lesson_plan.get("session_defaults") or {}).get(
                        "spelling_warmup"
                    ) or {}
                    unit_name = str(body.get("unit_name")).strip() if body.get("unit_name") else None
                    raw_week = body.get("school_week")
                    school_week = int(raw_week) if raw_week is not None and str(raw_week).strip() != "" else None
                    raw_word_ids = body.get("word_ids")
                    word_ids = (
                        [str(w).strip() for w in raw_word_ids if str(w).strip()]
                        if isinstance(raw_word_ids, list)
                        else None
                    )
                    all_words = ctx.all_spelling_words()
                    progress_map = ctx.db.list_spelling_progress(grade, profile_id=pid)
                    attempts_map = ctx.db.list_all_spelling_attempts(grade, limit_per_word=50, profile_id=pid)
                    now_ts = time.time()
                    queue_data = spelling_engine.build_target_practice_queue(
                        all_words,
                        progress_map,
                        attempts_map,
                        unit_name=unit_name,
                        school_week=school_week,
                        word_ids=word_ids,
                        config=plan_defaults,
                        now=now_ts,
                    )
                    enriched_items: list[dict[str, Any]] = []
                    for item in queue_data["items"]:
                        wv = ctx.build_spelling_word_view(
                            item["word_meta"],
                            progress=item["progress"],
                            attempts=attempts_map.get(item["word_id"], []),
                            now=now_ts,
                            profile_id=pid,
                        )
                        merged_item = dict(wv)
                        merged_item.update(
                            {
                                "position": item["position"],
                                "bucket": item["bucket"],
                                "needs_teach": item["needs_teach"],
                                "repractice_score": item["repractice_score"],
                                "score_components": item["score_components"],
                                "repractice_components": item["score_components"],
                                "input_policy": item.get("input_policy", wv.get("input_policy")),
                            }
                        )
                        enriched_items.append(merged_item)

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "practice_id": f"tpr_{uuid.uuid4().hex[:10]}",
                            "mode": "target_practice",
                            "unit_name": queue_data["unit_name"],
                            "school_week": queue_data["school_week"],
                            "total_words": queue_data["total_words"],
                            "default_input_mode": queue_data["default_input_mode"],
                            "bucket_counts": queue_data["bucket_counts"],
                            "all_in_cooldown": False,
                            "cold_start_simplest": False,
                            "items": enriched_items,
                        },
                    )
                    return

                if path == "/api/spelling/attempt/override":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    grade = ctx.curriculum.grade_level
                    attempt_id = str(body.get("attempt_id") or "").strip()
                    if not attempt_id:
                        raise UploadValidationError("Missing required field 'attempt_id'.")
                    attempt = ctx.db.get_spelling_attempt(attempt_id)
                    if not attempt or str(attempt.get("profile_id") or DEFAULT_PROFILE_ID) != pid:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown attempt_id: {attempt_id}"})
                        return
                    if attempt.get("is_correct"):
                        raise UploadValidationError("Attempt is already marked correct.")

                    word_id = str(attempt["word_id"])
                    word_meta = ctx.get_spelling_word(word_id) or {
                        "word_id": word_id,
                        "word": str(attempt["word"]),
                        "grade_level": grade,
                    }
                    word_str = str(word_meta["word"]).strip()
                    reason = str(body.get("reason") or "parent_photo_override").strip()

                    # Reconstruct pre-attempt progress & prior attempts (excluding this failed attempt)
                    all_att_desc = ctx.db.list_spelling_attempts(grade, word_id, limit=200, profile_id=pid)
                    attempt_ts = float(attempt.get("created_at") or time.time())
                    prior_attempts = [
                        a
                        for a in all_att_desc
                        if a["attempt_id"] != attempt_id
                        and float(a.get("created_at", 0.0)) <= attempt_ts
                    ]
                    prior_asc = sorted(prior_attempts, key=lambda a: float(a.get("created_at", 0.0)))

                    current_prog = ctx.db.get_spelling_progress(grade, word_id, profile_id=pid)
                    pre_streak = 0
                    for pa in reversed(prior_asc):
                        if pa.get("is_correct"):
                            pre_streak += 1
                        else:
                            break
                    last_corr_ts = next(
                        (float(pa["created_at"]) for pa in reversed(prior_asc) if pa.get("is_correct")),
                        (current_prog or {}).get("last_correct_at"),
                    )
                    last_inc_ts = next(
                        (float(pa["created_at"]) for pa in reversed(prior_asc) if not pa.get("is_correct")),
                        None,
                    )
                    pre_progress = dict(current_prog or {})
                    pre_progress.update(
                        {
                            "grade_level": grade,
                            "word_id": word_id,
                            "word": word_str,
                            "mastery_level": int(attempt["level_before"]),
                            "correct_count": int((current_prog or {}).get("correct_count", 0)),
                            "incorrect_count": max(0, int((current_prog or {}).get("incorrect_count", 0)) - 1),
                            "current_streak": pre_streak,
                            "best_streak": int((current_prog or {}).get("best_streak", 0)),
                            "effort_tokens_earned": max(
                                0,
                                int((current_prog or {}).get("effort_tokens_earned", 0))
                                - int(attempt.get("effort_tokens_awarded", 0)),
                            ),
                            "last_correct_at": last_corr_ts,
                            "last_incorrect_at": last_inc_ts,
                        }
                    )

                    override_eval = spelling_engine.evaluate_typed_attempt(
                        word_str, word_str, prior_attempts, word_meta=word_meta
                    )
                    override_eval["parent_override"] = True
                    override_eval["improvement_message"] = ""

                    att_diag = attempt.get("diagnostics") or {}
                    prog_result = spelling_engine.apply_progression(
                        pre_progress,
                        prior_attempts,
                        override_eval,
                        context=str(attempt.get("context") or "practice"),
                        now=attempt_ts,
                        word_meta=word_meta,
                        bucket=att_diag.get("bucket"),
                        used_mnemonic=bool(att_diag.get("used_mnemonic", False)),
                        is_retry=bool(att_diag.get("is_retry", False)),
                        response_mode=str(attempt.get("response_mode") or "paper_photo"),
                    )

                    up = prog_result["updated_progress"]
                    saved_progress = ctx.db.upsert_spelling_progress(
                        grade_level=grade,
                        word_id=word_id,
                        word=word_str,
                        mastery_level=up["mastery_level"],
                        correct_count=up["correct_count"],
                        incorrect_count=up["incorrect_count"],
                        current_streak=up["current_streak"],
                        best_streak=up["best_streak"],
                        effort_tokens_earned=up["effort_tokens_earned"],
                        needs_reteach=up["needs_reteach"],
                        custom_mnemonic_text=up["custom_mnemonic_text"],
                        introduced_at=up["introduced_at"],
                        last_attempted_at=up["last_attempted_at"],
                        last_correct_at=up["last_correct_at"],
                        last_incorrect_at=up["last_incorrect_at"],
                        next_review_at=up["next_review_at"],
                        level_changed_at=up["level_changed_at"],
                        profile_id=pid,
                    )

                    updated_attempt = ctx.db.override_spelling_attempt_correct(
                        attempt_id,
                        new_level_after=prog_result["level_after"],
                        leveled_up=prog_result["leveled_up"],
                        effort_tokens_awarded=prog_result["effort_tokens_awarded"],
                        diagnostics={"override_reason": reason},
                    )

                    ctx.event_bus.publish(
                        "spelling.attempt_recorded",
                        {
                            "word_id": word_id,
                            "word": word_str,
                            "attempt_id": attempt_id,
                            "is_correct": True,
                            "parent_override": True,
                            "response_mode": attempt.get("response_mode", "paper_photo"),
                            "level_before": prog_result["level_before"],
                            "level_after": prog_result["level_after"],
                        },
                    )
                    if prog_result["leveled_up"]:
                        celeb = prog_result["level_up_celebration"] or {}
                        ctx.event_bus.publish(
                            "spelling.word_leveled_up",
                            {
                                "word_id": word_id,
                                "word": word_str,
                                "level_before": prog_result["level_before"],
                                "level_after": prog_result["level_after"],
                                "level_label": prog_result["level_label"],
                                "celebration_tier": celeb.get("celebration_tier"),
                            },
                        )
                        if prog_result["level_after"] >= 5:
                            ctx.event_bus.publish(
                                "spelling.word_mastered",
                                {"word_id": word_id, "word": word_str, "level_after": prog_result["level_after"]},
                            )

                    enriched_stats = ctx._enrich_timeline_stats(prog_result["timeline_stats"])
                    ptnl = dict(prog_result["progress_to_next_level"])
                    ptnl["message"] = ptnl.get("summary_text", "")
                    progression_payload = dict(prog_result)
                    progression_payload["timeline_stats"] = enriched_stats
                    progression_payload["progress_to_next_level"] = ptnl
                    progression_payload["celebration"] = prog_result["level_up_celebration"]
                    progression_payload["micro_celebration"] = (
                        prog_result["micro_celebrations"][0] if prog_result["micro_celebrations"] else None
                    )
                    refreshed_attempts = ctx.db.list_spelling_attempts(grade, word_id, limit=50, profile_id=pid)
                    word_view = ctx.build_spelling_word_view(
                        word_meta, progress=saved_progress, attempts=refreshed_attempts, profile_id=pid
                    )

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile_id": pid,
                            "attempt": updated_attempt,
                            "progress": saved_progress,
                            "timeline_stats": enriched_stats,
                            "evaluation": override_eval,
                            "progression": progression_payload,
                            "word": word_view,
                        },
                    )
                    return

                if path == "/api/spelling/audio-attempt":
                    content_type = self.headers.get("Content-Type", "")
                    raw_body = self._read_body()
                    if content_type.startswith("multipart/form-data"):
                        audio_bytes, audio_mime, fields = _parse_multipart_upload(
                            content_type, raw_body, file_fields=("audio", "file")
                        )
                    else:
                        try:
                            fields = json.loads(raw_body.decode("utf-8"))
                        except Exception as exc:
                            raise UploadValidationError(f"Invalid audio upload payload: {exc}") from exc
                        b64_data = str(fields.get("audio_base64") or "")
                        if "," in b64_data and b64_data.startswith("data:"):
                            header_part, b64_data = b64_data.split(",", 1)
                            audio_mime = header_part[5:].split(";")[0]
                        else:
                            audio_mime = str(fields.get("mime_type") or "audio/webm")
                        try:
                            audio_bytes = base64.b64decode(b64_data, validate=True)
                        except Exception as exc:
                            raise UploadValidationError(f"Invalid base64 audio data: {exc}") from exc

                    profile = self._resolve_profile(query=query, body=fields)
                    pid = profile["profile_id"]
                    word_id = str(fields.get("word_id") or "").strip()
                    if not word_id:
                        raise UploadValidationError("Missing required field 'word_id'.")
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return

                    raw_context = str(fields.get("context") or "practice").strip()
                    is_guided_spell = raw_context == "guided_spell"
                    context = raw_context if raw_context in ("warmup", "teaching", "reteach", "practice", "guided_spell") else "practice"
                    parent_override = str(fields.get("parent_override") or "").lower() in ("1", "true", "yes")
                    mode = str(fields.get("mode") or "").strip() or None
                    model_override = str(fields.get("model") or "").strip() or None
                    mock_scenario = str(fields.get("mock_scenario") or "auto").strip()
                    used_mnemonic = str(fields.get("used_mnemonic") or "").lower() in ("1", "true", "yes")
                    is_retry = str(fields.get("is_retry") or "").lower() in ("1", "true", "yes")

                    if not is_guided_spell and not parent_override:
                        grade = ctx.curriculum.grade_level
                        current_prog = ctx.db.get_spelling_progress(grade, word_id, profile_id=pid)
                        current_level = int((current_prog or {}).get("mastery_level", 0))
                        policy_cfg = (
                            (ctx.curriculum.lesson_plan.get("session_defaults") or {})
                            .get("spelling_warmup", {})
                            .get("input_policy")
                        )
                        min_hw_level = int(
                            (policy_cfg or {}).get(
                                "handwriting_only_min_level",
                                spelling_engine.DEFAULT_INPUT_POLICY_CONFIG["handwriting_only_min_level"],
                            )
                        )
                        if current_level >= min_hw_level:
                            prior_att = ctx.db.list_spelling_attempts(grade, word_id, limit=50, profile_id=pid)
                            policy = spelling_engine.determine_input_policy(
                                current_level, prior_att, config=policy_cfg
                            )
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {
                                    "error": "Level 4 and 5 words require handwriting (Paper Photo).",
                                    "code": "handwriting_only",
                                    "input_policy": policy,
                                },
                            )
                            return

                    audio_eval = ctx.evaluator.evaluate_spoken_spelling(
                        audio_bytes=audio_bytes,
                        mime_type=audio_mime or "audio/webm",
                        target_word=str(word_meta["word"]).strip(),
                        mode=mode,
                        model_override=model_override,
                        mock_scenario=mock_scenario,
                    )

                    if is_guided_spell:
                        word_view = ctx.build_spelling_word_view(word_meta, profile_id=pid)
                        if audio_eval["said_whole_word_only"] or audio_eval["audio_quality"] == "inaudible":
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "profile_id": pid,
                                    "context": "guided_spell",
                                    "retry_spell_letters": True,
                                    "audio_evaluation": audio_eval,
                                    "is_correct": False,
                                    "evaluation": None,
                                    "word": word_view,
                                },
                            )
                            return
                        guided_eval = spelling_engine.evaluate_typed_attempt(
                            str(word_meta["word"]).strip(),
                            audio_eval["spelled_letters"],
                            [],
                            word_meta=word_meta,
                        )
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "profile_id": pid,
                                "context": "guided_spell",
                                "retry_spell_letters": False,
                                "audio_evaluation": audio_eval,
                                "is_correct": bool(guided_eval["is_correct"]),
                                "evaluation": guided_eval,
                                "word": word_view,
                            },
                        )
                        return

                    if audio_eval["said_whole_word_only"] or audio_eval["audio_quality"] == "inaudible":
                        word_view = ctx.build_spelling_word_view(word_meta, profile_id=pid)
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "profile_id": pid,
                                "retry_spell_letters": True,
                                "audio_evaluation": audio_eval,
                                "word": word_view,
                            },
                        )
                        return

                    result = ctx.record_spelling_attempt_and_progress(
                        word_meta=word_meta,
                        submitted_text=audio_eval["spelled_letters"],
                        context=context,
                        response_mode="voice_spelling",
                        used_mnemonic=used_mnemonic,
                        is_retry=is_retry,
                        profile_id=pid,
                        extra_diagnostics={
                            "heard_transcript": audio_eval["heard_transcript"],
                            "audio_quality": audio_eval["audio_quality"],
                            "evaluator_mode": audio_eval["evaluator_mode"],
                            "model_name": audio_eval["model_name"],
                        },
                    )
                    payload = dict(result)
                    payload["retry_spell_letters"] = False
                    payload["audio_evaluation"] = audio_eval
                    self._send_json(HTTPStatus.OK, payload)
                    return

                if path == "/api/spelling/attempt":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    word_id = str(body.get("word_id") or "").strip()
                    if not word_id:
                        raise UploadValidationError("Missing required field 'word_id'.")
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return
                    if body.get("submitted_text") is None:
                        raise UploadValidationError("Missing required field 'submitted_text'.")
                    parent_override = bool(body.get("parent_override", False))
                    fallback_reason = str(body.get("fallback_reason") or "").strip()
                    grade = ctx.curriculum.grade_level
                    current_prog = ctx.db.get_spelling_progress(grade, word_id, profile_id=pid)
                    current_level = int((current_prog or {}).get("mastery_level", 0))
                    policy_cfg = (
                        (ctx.curriculum.lesson_plan.get("session_defaults") or {})
                        .get("spelling_warmup", {})
                        .get("input_policy")
                    )
                    min_hw_level = int(
                        (policy_cfg or {}).get(
                            "handwriting_only_min_level",
                            spelling_engine.DEFAULT_INPUT_POLICY_CONFIG["handwriting_only_min_level"],
                        )
                    )
                    if (
                        current_level >= min_hw_level
                        and not parent_override
                        and fallback_reason != "gemini_rate_limited"
                    ):
                        prior_att = ctx.db.list_spelling_attempts(grade, word_id, limit=50, profile_id=pid)
                        policy = spelling_engine.determine_input_policy(
                            current_level, prior_att, config=policy_cfg
                        )
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "error": "Level 4 and 5 words require handwriting (Paper Photo).",
                                "code": "handwriting_only",
                                "input_policy": policy,
                            },
                        )
                        return
                    submitted_text = str(body.get("submitted_text") or "").strip()
                    context = str(body.get("context") or "warmup").strip()
                    if context not in ("warmup", "teaching", "reteach", "practice"):
                        context = "practice"
                    result = ctx.record_spelling_attempt_and_progress(
                        word_meta=word_meta,
                        submitted_text=submitted_text,
                        context=context,
                        response_mode="typing",
                        used_mnemonic=bool(body.get("used_mnemonic", False)),
                        is_retry=bool(body.get("is_retry", False)),
                        bucket=body.get("bucket"),
                        profile_id=pid,
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/spelling/paper-session":
                    body = self._read_json_body()
                    profile = self._resolve_profile(query=query, body=body)
                    pid = profile["profile_id"]
                    word_id = str(body.get("word_id") or "").strip()
                    if not word_id:
                        raise UploadValidationError("Missing required field 'word_id'.")
                    word_meta = ctx.get_spelling_word(word_id)
                    if not word_meta:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown spelling word_id: {word_id}"})
                        return
                    context = str(body.get("context") or "warmup").strip()
                    word_str = str(word_meta["word"]).strip()
                    watch_reversals = list(word_meta.get("watch_reversals") or [])
                    exercise = {
                        "exercise_id": word_id,
                        "spelling_word_id": word_id,
                        "spelling_context": context,
                        "profile_id": pid,
                        "grade_level": ctx.curriculum.grade_level,
                        "skill_id": str(word_meta.get("skill_id") or "ela.spelling.grade1_core"),
                        "skill_title": "Spelling Practice (Paper Photo)",
                        "subject": "spelling",
                        "difficulty": str(word_meta.get("difficulty") or "standard"),
                        "response_mode": "spelling_paper_photo",
                        "prompt_text": f"Write the spelling word on paper (listen to the read-aloud).",
                        "read_aloud_text": str(
                            word_meta.get("read_aloud_text") or f"Spell the word {word_str}. {word_str}."
                        ),
                        "paper_layout_hint": str(
                            word_meta.get("paper_layout_hint")
                            or "Write the word neatly on lined paper with clear spacing."
                        ),
                        "expected_answer": {"word": word_str},
                        "handwriting_focus": {
                            "target_characters": list(word_str),
                            "watch_reversals": watch_reversals,
                        },
                        "remediation_id": word_meta.get("remediation_id"),
                    }
                    host_header = self.headers.get("Host", "")
                    port = self.server.server_address[1]
                    default_urls = ctx.candidate_base_urls(host_header, port)
                    base_url = str(body.get("base_url") or default_urls[0]).strip()
                    ttl_seconds = body.get("ttl_seconds")
                    session_payload = ctx.qr_bridge.create_session(
                        exercise=exercise,
                        base_url=base_url,
                        ttl_seconds=ttl_seconds,
                    )
                    word_view = ctx.build_spelling_word_view(word_meta, profile_id=pid)
                    response_payload = dict(session_payload)
                    response_payload["profile_id"] = pid
                    response_payload["mobile_url"] = session_payload["capture_url"]
                    response_payload["word"] = word_view
                    self._send_json(HTTPStatus.CREATED, response_payload)
                    return

                if path == "/api/qr/sessions":
                    body = self._read_json_body()
                    exercise_id = body.get("exercise_id")
                    custom = body.get("custom_exercise")

                    if custom and isinstance(custom, dict):
                        prompt_text = str(custom.get("prompt_text", "")).strip()
                        if not prompt_text:
                            raise UploadValidationError("Custom exercise requires a prompt_text.")
                        watch_raw = custom.get("watch_reversals") or []
                        if isinstance(watch_raw, str):
                            watch_reversals = [c.strip() for c in watch_raw.split(",") if c.strip()]
                        else:
                            watch_reversals = [str(c).strip() for c in watch_raw if str(c).strip()]
                        exercise = {
                            "exercise_id": f"custom-{int(time.time())}",
                            "grade_level": ctx.curriculum.grade_level,
                            "skill_id": str(custom.get("skill_id") or "custom.handwriting"),
                            "skill_title": "Custom Handwriting Prompt",
                            "subject": "custom",
                            "difficulty": "standard",
                            "response_mode": "paper_photo",
                            "prompt_text": prompt_text,
                            "read_aloud_text": str(custom.get("read_aloud_text") or prompt_text),
                            "paper_layout_hint": str(
                                custom.get("paper_layout_hint")
                                or "Write clearly on paper with good lighting."
                            ),
                            "expected_answer": {
                                "expected": str(custom.get("expected_answer") or "").strip()
                            },
                            "handwriting_focus": {
                                "target_characters": watch_reversals,
                                "watch_reversals": watch_reversals,
                            },
                        }
                    elif exercise_id:
                        exercise = ctx.curriculum.exercises_by_id.get(str(exercise_id))
                        if not exercise:
                            self._send_json(
                                HTTPStatus.NOT_FOUND,
                                {"error": f"Unknown exercise_id: {exercise_id}"},
                            )
                            return
                    else:
                        paper_list = ctx.curriculum.paper_exercises()
                        if not paper_list:
                            raise UploadValidationError("No paper exercises available.")
                        exercise = paper_list[0]

                    host_header = self.headers.get("Host", "")
                    port = self.server.server_address[1]
                    default_urls = ctx.candidate_base_urls(host_header, port)
                    base_url = str(body.get("base_url") or default_urls[0]).strip()
                    ttl_seconds = body.get("ttl_seconds")

                    session_payload = ctx.qr_bridge.create_session(
                        exercise=exercise,
                        base_url=base_url,
                        ttl_seconds=ttl_seconds,
                    )
                    self._send_json(HTTPStatus.CREATED, session_payload)
                    return

                m_rescan = re.fullmatch(r"/api/qr/sessions/([^/]+)/rescan", path)
                if m_rescan:
                    session_id = urllib.parse.unquote(m_rescan.group(1))
                    body = self._read_json_body()
                    reason = str(body.get("reason") or "Please take a clearer photo of the paper.")
                    updated = ctx.qr_bridge.request_rescan(session_id, reason=reason)
                    if not updated:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Session not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"session": updated})
                    return

                m_upload = re.fullmatch(r"/api/mobile/upload/([^/]+)", path)
                if m_upload:
                    token = urllib.parse.unquote(m_upload.group(1))
                    session = ctx.qr_bridge.verify_token(token)
                    self._handle_session_upload(session)
                    return

                m_sess_upload = re.fullmatch(r"/api/qr(?:/sessions|-sessions)/([^/]+)/upload", path)
                if m_sess_upload:
                    session_id = urllib.parse.unquote(m_sess_upload.group(1))
                    session = ctx.db.get_qr_session(session_id)
                    if not session:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Session not found."})
                        return
                    self._handle_session_upload(session)
                    return

                m_reeval = re.fullmatch(r"/api/submissions/([^/]+)/reevaluate", path)
                if m_reeval:
                    sub_id = urllib.parse.unquote(m_reeval.group(1))
                    existing = ctx.db.get_submission(sub_id)
                    if not existing:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Submission not found."})
                        return
                    session = ctx.db.get_qr_session(existing["session_id"])
                    if not session:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Parent QR session not found."})
                        return
                    img_path = ctx.qr_bridge.resolve_upload_path(existing["image_filename"])
                    if not img_path:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Stored photo not found on disk."})
                        return
                    body = self._read_json_body()
                    mode = body.get("mode") or None
                    model_override = body.get("model") or None
                    mock_scenario = str(body.get("mock_scenario") or "auto")
                    new_sub_id = f"sub_{int(time.time() * 1000) % 100000000:08x}"
                    saved = ctx.evaluate_and_record(
                        session=session,
                        submission_id=new_sub_id,
                        image_path=img_path,
                        mime_type=existing["mime_type"],
                        image_bytes=img_path.read_bytes(),
                        mode=mode,
                        model_override=model_override,
                        mock_scenario=mock_scenario,
                    )
                    self._send_json(HTTPStatus.OK, {"submission": saved})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})
            except QRTokenError as exc:
                self._send_json(exc.status_code, {"error": str(exc)})
            except UploadValidationError as exc:
                self._send_json(exc.status_code, {"error": str(exc)})
            except VisionRateLimitError as exc:
                ctx.logger.warning("Gemini rate limit reached on POST %s: %s", path, exc)
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {
                        "error": "Gemini free-tier rate limit reached. Falling back to typing mode.",
                        "code": "gemini_rate_limited",
                        "fallback_to_typing": True,
                    },
                )
            except VisionEvaluationError as exc:
                ctx.logger.warning("Vision evaluation error on POST %s: %s", path, exc)
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            except Exception as exc:
                ctx.logger.exception("Unhandled POST error on %s", path)
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def _handle_sse(self, session_id: str) -> None:
            session = ctx.db.get_qr_session(session_id)
            if not session:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Session not found."})
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            sub_queue = ctx.event_bus.subscribe_session(session_id)
            try:
                init_msg = json.dumps({"session": session}, ensure_ascii=False)
                self.wfile.write(f"event: CONNECTED\ndata: {init_msg}\n\n".encode("utf-8"))
                self.wfile.flush()

                while True:
                    try:
                        event = sub_queue.get(timeout=15.0)
                        payload = json.dumps(event.to_dict(), ensure_ascii=False)
                        chunk = f"event: {event.event_type}\ndata: {payload}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                self.close_connection = True
            finally:
                ctx.event_bus.unsubscribe_session(session_id, sub_queue)

    return TutorRequestHandler


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that silences harmless mobile client disconnects and logs real errors."""

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler_class: type[BaseHTTPRequestHandler],
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._logger = logger
        super().__init__(server_address, request_handler_class)

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc_type, exc_val, _ = sys.exc_info()
        if exc_type is not None and issubclass(
            exc_type, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)
        ):
            return
        if self._logger is not None:
            self._logger.exception("Unhandled server socket error from %s: %s", client_address, exc_val)
        else:
            super().handle_error(request, client_address)


def create_server(
    ctx: TutorAppContext, host: str = "0.0.0.0", port: int = 8000
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer ready to serve or run in tests."""
    handler_cls = make_handler(ctx)
    server = QuietThreadingHTTPServer((host, port), handler_cls, logger=ctx.logger)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="First Grade AI Tutor — Standalone QR Capture & Gemini Handwriting Recognizer"
    )
    parser.add_argument("--host", default="0.0.0.0", help="Host interface to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--public-url", default=None, help="Explicit base URL encoded into QR codes")
    parser.add_argument(
        "--mode",
        choices=["local_ollama", "gemini", "mock"],
        default=None,
        help="Force default vision evaluator mode (auto-selects local_ollama -> gemini -> mock)",
    )
    parser.add_argument(
        "--ollama-model",
        default=None,
        help="Override local Ollama model tag (default: qwen3-vl:4b)",
    )
    args = parser.parse_args()

    root_dir = Path(__file__).resolve().parent.parent
    ctx = TutorAppContext(
        root_dir=root_dir,
        public_base_url=args.public_url,
        default_vision_mode=args.mode,
        ollama_model=args.ollama_model,
    )
    server = create_server(ctx, host=args.host, port=args.port)
    lan_ips = detect_lan_ipv4_addresses()

    print("============================================================")
    print(" First Grade AI Tutor — QR + Handwriting Recognizer")
    print("============================================================")
    print(f" Local URL : http://127.0.0.1:{args.port}")
    for ip in lan_ips:
        if ip != "127.0.0.1":
            print(f" Phone LAN : http://{ip}:{args.port}")
    print(f" Default   : {ctx.evaluator.default_mode.upper()}")
    print(f" Gemini    : {'READY' if ctx.evaluator.gemini_configured else 'NO API KEY'} (model: {ctx.evaluator.model_name})")
    if not ctx.evaluator.gemini_configured:
        print(" Note      : Add GEMINI_API_KEY to .env to enable live Gemini evaluation.")
    print(f" SQLite DB : {ctx.db.db_path}")
    print("============================================================")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
