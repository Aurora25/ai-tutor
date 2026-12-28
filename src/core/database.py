"""Local SQLite persistence layer for QR sessions, handwriting evaluations, and spelling progress."""

from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

DEFAULT_PROFILE_ID = "niklas"
DEFAULT_PROFILE_NAME = "Niklas"
DEFAULT_PROFILE_AVATAR = "🦁"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS qr_sessions (
    session_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    grade_level INTEGER NOT NULL,
    skill_id TEXT NOT NULL,
    exercise_id TEXT NOT NULL,
    exercise_snapshot_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    mobile_connected_at REAL,
    latest_submission_id TEXT
);

CREATE TABLE IF NOT EXISTS handwriting_submissions (
    submission_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    grade_level INTEGER NOT NULL,
    skill_id TEXT NOT NULL,
    exercise_id TEXT NOT NULL,
    image_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    image_bytes_size INTEGER NOT NULL,
    evaluator_mode TEXT NOT NULL,
    model_name TEXT NOT NULL,
    image_quality TEXT NOT NULL,
    is_answer_correct INTEGER NOT NULL,
    completeness_ok INTEGER NOT NULL,
    neatness_score REAL NOT NULL,
    needs_remediation INTEGER NOT NULL,
    remediation_id TEXT,
    evaluation_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    FOREIGN KEY (session_id) REFERENCES qr_sessions(session_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_submissions_namespace
    ON handwriting_submissions(grade_level, skill_id, exercise_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_submissions_session
    ON handwriting_submissions(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS spelling_words_custom (
    grade_level INTEGER NOT NULL,
    word_id TEXT NOT NULL,
    word TEXT NOT NULL,
    skill_id TEXT NOT NULL DEFAULT 'ela.spelling.grade1_core',
    source TEXT NOT NULL DEFAULT 'parent_custom',
    source_week TEXT,
    phonics_group TEXT,
    phonics_chunks_json TEXT NOT NULL DEFAULT '[]',
    is_rule_exception INTEGER NOT NULL DEFAULT 0,
    teaching_tip TEXT,
    mnemonic_json TEXT,
    example_sentence TEXT,
    read_aloud_text TEXT,
    difficulty TEXT NOT NULL DEFAULT 'standard',
    watch_reversals_json TEXT NOT NULL DEFAULT '[]',
    remediation_id TEXT,
    paper_layout_hint TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (grade_level, word_id)
);

CREATE TABLE IF NOT EXISTS spelling_profiles (
    profile_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    avatar TEXT NOT NULL DEFAULT '🦁',
    grade_level INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS spelling_word_progress (
    profile_id TEXT NOT NULL DEFAULT 'niklas',
    grade_level INTEGER NOT NULL,
    word_id TEXT NOT NULL,
    word TEXT NOT NULL,
    mastery_level INTEGER NOT NULL DEFAULT 0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    incorrect_count INTEGER NOT NULL DEFAULT 0,
    current_streak INTEGER NOT NULL DEFAULT 0,
    best_streak INTEGER NOT NULL DEFAULT 0,
    effort_tokens_earned INTEGER NOT NULL DEFAULT 0,
    needs_reteach INTEGER NOT NULL DEFAULT 0,
    custom_mnemonic_text TEXT,
    introduced_at REAL,
    last_attempted_at REAL,
    last_correct_at REAL,
    last_incorrect_at REAL,
    next_review_at REAL,
    level_changed_at REAL,
    PRIMARY KEY (profile_id, grade_level, word_id)
);

CREATE TABLE IF NOT EXISTS spelling_attempts (
    attempt_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL DEFAULT 'niklas',
    grade_level INTEGER NOT NULL,
    word_id TEXT NOT NULL,
    word TEXT NOT NULL,
    context TEXT NOT NULL,
    response_mode TEXT NOT NULL,
    submitted_text TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    similarity_score REAL NOT NULL DEFAULT 0.0,
    improved_over_previous INTEGER NOT NULL DEFAULT 0,
    effort_tokens_awarded INTEGER NOT NULL DEFAULT 0,
    level_before INTEGER NOT NULL,
    level_after INTEGER NOT NULL,
    leveled_up INTEGER NOT NULL DEFAULT 0,
    submission_id TEXT,
    diagnostics_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    local_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spelling_lessons (
    lesson_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL DEFAULT 'niklas',
    grade_level INTEGER NOT NULL,
    lesson_number INTEGER NOT NULL,
    word_ids_json TEXT NOT NULL,
    completed_word_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    completed_at REAL
);

CREATE TABLE IF NOT EXISTS spelling_token_redemptions (
    redemption_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL DEFAULT 'niklas',
    grade_level INTEGER NOT NULL,
    tokens_spent INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    local_date TEXT NOT NULL
);
"""


class Database:
    """Thread-safe local SQLite store with grade-namespaced progress records."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
        with self.connect() as conn:
            self._migrate_spelling_profiles(conn)
            self._ensure_profile_indexes(conn)

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}

    def _migrate_spelling_profiles(self, conn: sqlite3.Connection) -> None:
        # Auto-seed default child profile ('niklas')
        conn.execute(
            """
            INSERT OR IGNORE INTO spelling_profiles (
                profile_id, display_name, avatar, grade_level, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (DEFAULT_PROFILE_ID, DEFAULT_PROFILE_NAME, DEFAULT_PROFILE_AVATAR, 1, time.time()),
        )

        # Migrate legacy spelling_word_progress (2-col PK -> 3-col PK with profile_id)
        prog_cols = self._table_columns(conn, "spelling_word_progress")
        if "profile_id" not in prog_cols:
            conn.execute("ALTER TABLE spelling_word_progress RENAME TO _legacy_spelling_word_progress")
            conn.execute(
                """
                CREATE TABLE spelling_word_progress (
                    profile_id TEXT NOT NULL DEFAULT 'niklas',
                    grade_level INTEGER NOT NULL,
                    word_id TEXT NOT NULL,
                    word TEXT NOT NULL,
                    mastery_level INTEGER NOT NULL DEFAULT 0,
                    correct_count INTEGER NOT NULL DEFAULT 0,
                    incorrect_count INTEGER NOT NULL DEFAULT 0,
                    current_streak INTEGER NOT NULL DEFAULT 0,
                    best_streak INTEGER NOT NULL DEFAULT 0,
                    effort_tokens_earned INTEGER NOT NULL DEFAULT 0,
                    needs_reteach INTEGER NOT NULL DEFAULT 0,
                    custom_mnemonic_text TEXT,
                    introduced_at REAL,
                    last_attempted_at REAL,
                    last_correct_at REAL,
                    last_incorrect_at REAL,
                    next_review_at REAL,
                    level_changed_at REAL,
                    PRIMARY KEY (profile_id, grade_level, word_id)
                )
                """
            )
            conn.execute(
                """
                INSERT INTO spelling_word_progress (
                    profile_id, grade_level, word_id, word, mastery_level,
                    correct_count, incorrect_count, current_streak, best_streak,
                    effort_tokens_earned, needs_reteach, custom_mnemonic_text,
                    introduced_at, last_attempted_at, last_correct_at,
                    last_incorrect_at, next_review_at, level_changed_at
                )
                SELECT
                    'niklas', grade_level, word_id, word, mastery_level,
                    correct_count, incorrect_count, current_streak, best_streak,
                    effort_tokens_earned, needs_reteach, custom_mnemonic_text,
                    introduced_at, last_attempted_at, last_correct_at,
                    last_incorrect_at, next_review_at, level_changed_at
                FROM _legacy_spelling_word_progress
                """
            )
            conn.execute("DROP TABLE _legacy_spelling_word_progress")

        # Migrate legacy spelling_attempts
        att_cols = self._table_columns(conn, "spelling_attempts")
        if "profile_id" not in att_cols:
            conn.execute(
                "ALTER TABLE spelling_attempts ADD COLUMN profile_id TEXT NOT NULL DEFAULT 'niklas'"
            )

        # Migrate legacy spelling_lessons
        les_cols = self._table_columns(conn, "spelling_lessons")
        if "profile_id" not in les_cols:
            conn.execute(
                "ALTER TABLE spelling_lessons ADD COLUMN profile_id TEXT NOT NULL DEFAULT 'niklas'"
            )

    @staticmethod
    def _ensure_profile_indexes(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_spelling_attempts_timeline
                ON spelling_attempts(profile_id, grade_level, word_id, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_spelling_attempts_grade
                ON spelling_attempts(profile_id, grade_level, created_at DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_spelling_lessons_grade
                ON spelling_lessons(profile_id, grade_level, status, lesson_number DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_spelling_redemptions_profile_grade
                ON spelling_token_redemptions(profile_id, grade_level, created_at DESC)
            """
        )

    def create_qr_session(
        self,
        *,
        session_id: str,
        token_hash: str,
        grade_level: int,
        skill_id: str,
        exercise_id: str,
        exercise_snapshot: dict[str, Any],
        expires_at: float,
    ) -> dict[str, Any]:
        now = time.time()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO qr_sessions (
                    session_id, token_hash, grade_level, skill_id, exercise_id,
                    exercise_snapshot_json, status, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?, ?)
                """,
                (
                    session_id,
                    token_hash,
                    grade_level,
                    skill_id,
                    exercise_id,
                    json.dumps(exercise_snapshot),
                    now,
                    expires_at,
                ),
            )
        return self.get_qr_session(session_id)  # type: ignore[return-value]

    def get_qr_session(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM qr_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return self._row_to_session(row) if row else None

    def get_qr_session_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM qr_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
        return self._row_to_session(row) if row else None

    def update_qr_session_status(
        self,
        session_id: str,
        status: str,
        *,
        mark_mobile_connected: bool = False,
        latest_submission_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        with self.connect() as conn:
            if mark_mobile_connected and latest_submission_id:
                conn.execute(
                    """
                    UPDATE qr_sessions
                    SET status = ?, mobile_connected_at = COALESCE(mobile_connected_at, ?),
                        latest_submission_id = ?
                    WHERE session_id = ?
                    """,
                    (status, now, latest_submission_id, session_id),
                )
            elif mark_mobile_connected:
                conn.execute(
                    """
                    UPDATE qr_sessions
                    SET status = ?, mobile_connected_at = COALESCE(mobile_connected_at, ?)
                    WHERE session_id = ?
                    """,
                    (status, now, session_id),
                )
            elif latest_submission_id:
                conn.execute(
                    """
                    UPDATE qr_sessions
                    SET status = ?, latest_submission_id = ?
                    WHERE session_id = ?
                    """,
                    (status, latest_submission_id, session_id),
                )
            else:
                conn.execute(
                    "UPDATE qr_sessions SET status = ? WHERE session_id = ?",
                    (status, session_id),
                )
        return self.get_qr_session(session_id)

    def save_submission(
        self,
        *,
        submission_id: str,
        session_id: str,
        grade_level: int,
        skill_id: str,
        exercise_id: str,
        image_filename: str,
        mime_type: str,
        image_bytes_size: int,
        evaluator_mode: str,
        model_name: str,
        evaluation: dict[str, Any],
    ) -> dict[str, Any]:
        now = time.time()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO handwriting_submissions (
                    submission_id, session_id, grade_level, skill_id, exercise_id,
                    image_filename, mime_type, image_bytes_size,
                    evaluator_mode, model_name, image_quality,
                    is_answer_correct, completeness_ok, neatness_score,
                    needs_remediation, remediation_id, evaluation_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    submission_id,
                    session_id,
                    grade_level,
                    skill_id,
                    exercise_id,
                    image_filename,
                    mime_type,
                    image_bytes_size,
                    evaluator_mode,
                    model_name,
                    str(evaluation.get("image_quality", "clear")),
                    1 if evaluation.get("is_answer_correct") else 0,
                    1 if evaluation.get("completeness_ok", True) else 0,
                    float(evaluation.get("neatness_score", 0.0)),
                    1 if evaluation.get("needs_remediation") else 0,
                    evaluation.get("remediation_id"),
                    json.dumps(evaluation),
                    now,
                ),
            )
        return self.get_submission(submission_id)  # type: ignore[return-value]

    def get_submission(self, submission_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT s.*, q.exercise_snapshot_json
                FROM handwriting_submissions s
                JOIN qr_sessions q ON q.session_id = s.session_id
                WHERE s.submission_id = ?
                """,
                (submission_id,),
            ).fetchone()
        return self._row_to_submission(row) if row else None

    def list_submissions(
        self,
        *,
        grade_level: int | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if grade_level is not None:
                rows = conn.execute(
                    """
                    SELECT s.*, q.exercise_snapshot_json
                    FROM handwriting_submissions s
                    JOIN qr_sessions q ON q.session_id = s.session_id
                    WHERE s.grade_level = ?
                    ORDER BY s.created_at DESC
                    LIMIT ?
                    """,
                    (grade_level, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT s.*, q.exercise_snapshot_json
                    FROM handwriting_submissions s
                    JOIN qr_sessions q ON q.session_id = s.session_id
                    ORDER BY s.created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [self._row_to_submission(r) for r in rows]

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "session_id": row["session_id"],
            "grade_level": row["grade_level"],
            "skill_id": row["skill_id"],
            "exercise_id": row["exercise_id"],
            "exercise": json.loads(row["exercise_snapshot_json"]),
            "status": row["status"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "mobile_connected_at": row["mobile_connected_at"],
            "latest_submission_id": row["latest_submission_id"],
        }

    @staticmethod
    def _row_to_submission(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "submission_id": row["submission_id"],
            "session_id": row["session_id"],
            "grade_level": row["grade_level"],
            "skill_id": row["skill_id"],
            "exercise_id": row["exercise_id"],
            "exercise": json.loads(row["exercise_snapshot_json"]),
            "image_filename": row["image_filename"],
            "image_url": f"/api/uploads/{row['image_filename']}",
            "mime_type": row["mime_type"],
            "image_bytes_size": row["image_bytes_size"],
            "evaluator_mode": row["evaluator_mode"],
            "model_name": row["model_name"],
            "image_quality": row["image_quality"],
            "is_answer_correct": bool(row["is_answer_correct"]),
            "completeness_ok": bool(row["completeness_ok"]),
            "neatness_score": row["neatness_score"],
            "needs_remediation": bool(row["needs_remediation"]),
            "remediation_id": row["remediation_id"],
            "evaluation": json.loads(row["evaluation_json"]),
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # Spelling custom words
    # ------------------------------------------------------------------

    def upsert_custom_spelling_word(
        self,
        *,
        grade_level: int,
        word_id: str,
        word: str,
        skill_id: str = "ela.spelling.grade1_core",
        source: str = "parent_custom",
        source_week: str | None = None,
        phonics_group: str | None = None,
        phonics_chunks: list[str] | None = None,
        is_rule_exception: bool = False,
        teaching_tip: str | None = None,
        mnemonic: dict[str, Any] | None = None,
        example_sentence: str | None = None,
        read_aloud_text: str | None = None,
        difficulty: str = "standard",
        watch_reversals: list[str] | None = None,
        remediation_id: str | None = None,
        paper_layout_hint: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        clean_word = word.strip()
        chunks = phonics_chunks if phonics_chunks is not None else [clean_word]
        reversals = watch_reversals if watch_reversals is not None else []
        sentence = example_sentence or f"Let's spell the word {clean_word}."
        read_aloud = read_aloud_text or f"Spell the word {clean_word}. {sentence} {clean_word}."
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_words_custom (
                    grade_level, word_id, word, skill_id, source, source_week,
                    phonics_group, phonics_chunks_json, is_rule_exception,
                    teaching_tip, mnemonic_json, example_sentence, read_aloud_text,
                    difficulty, watch_reversals_json, remediation_id,
                    paper_layout_hint, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(grade_level, word_id) DO UPDATE SET
                    word = excluded.word,
                    skill_id = excluded.skill_id,
                    source = excluded.source,
                    source_week = excluded.source_week,
                    phonics_group = excluded.phonics_group,
                    phonics_chunks_json = excluded.phonics_chunks_json,
                    is_rule_exception = excluded.is_rule_exception,
                    teaching_tip = excluded.teaching_tip,
                    mnemonic_json = excluded.mnemonic_json,
                    example_sentence = excluded.example_sentence,
                    read_aloud_text = excluded.read_aloud_text,
                    difficulty = excluded.difficulty,
                    watch_reversals_json = excluded.watch_reversals_json,
                    remediation_id = excluded.remediation_id,
                    paper_layout_hint = excluded.paper_layout_hint,
                    updated_at = excluded.updated_at
                """,
                (
                    grade_level,
                    word_id,
                    clean_word,
                    skill_id,
                    source,
                    source_week,
                    phonics_group,
                    json.dumps(chunks),
                    1 if is_rule_exception else 0,
                    teaching_tip,
                    json.dumps(mnemonic) if mnemonic is not None else None,
                    sentence,
                    read_aloud,
                    difficulty,
                    json.dumps(reversals),
                    remediation_id,
                    paper_layout_hint,
                    now,
                    now,
                ),
            )
        return self.get_custom_spelling_word(grade_level, word_id)  # type: ignore[return-value]

    def get_custom_spelling_word(self, grade_level: int, word_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_words_custom WHERE grade_level = ? AND word_id = ?",
                (grade_level, word_id),
            ).fetchone()
        return self._row_to_custom_word(row) if row else None

    def list_custom_spelling_words(self, grade_level: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_words_custom
                WHERE grade_level = ?
                ORDER BY created_at ASC, word_id ASC
                """,
                (grade_level,),
            ).fetchall()
        return [self._row_to_custom_word(r) for r in rows]

    def delete_custom_spelling_word(self, grade_level: int, word_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM spelling_words_custom WHERE grade_level = ? AND word_id = ?",
                (grade_level, word_id),
            )
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Child profiles
    # ------------------------------------------------------------------

    def list_profiles(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_profiles
                ORDER BY CASE WHEN profile_id = ? THEN 0 ELSE 1 END, created_at ASC, profile_id ASC
                """,
                (DEFAULT_PROFILE_ID,),
            ).fetchall()
        return [self._row_to_profile(r) for r in rows]

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_profiles WHERE profile_id = ?",
                (profile_id,),
            ).fetchone()
        return self._row_to_profile(row) if row else None

    def create_profile(
        self,
        display_name: str,
        *,
        avatar: str = "🦊",
        grade_level: int = 1,
        profile_id: str | None = None,
    ) -> dict[str, Any]:
        clean_name = str(display_name).strip()
        if not clean_name:
            raise ValueError("display_name must be non-empty")
        clean_avatar = (str(avatar).strip() or "🦊") if avatar is not None else "🦊"
        now = time.time()

        with self.connect() as conn:
            if profile_id is not None:
                slug = re.sub(r"[^a-z0-9_-]+", "-", str(profile_id).strip().lower()).strip("-")
                if not slug:
                    raise ValueError("profile_id must contain alphanumeric characters")
                existing = conn.execute(
                    "SELECT 1 FROM spelling_profiles WHERE profile_id = ?",
                    (slug,),
                ).fetchone()
                if existing:
                    raise ValueError(f"Profile '{slug}' already exists")
                final_id = slug
            else:
                base_slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "child"
                final_id = base_slug
                suffix = 2
                while conn.execute(
                    "SELECT 1 FROM spelling_profiles WHERE profile_id = ?",
                    (final_id,),
                ).fetchone():
                    final_id = f"{base_slug}-{suffix}"
                    suffix += 1

            conn.execute(
                """
                INSERT INTO spelling_profiles (
                    profile_id, display_name, avatar, grade_level, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (final_id, clean_name, clean_avatar, int(grade_level), now),
            )
        return self.get_profile(final_id)  # type: ignore[return-value]

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "profile_id": row["profile_id"],
            "display_name": row["display_name"],
            "avatar": row["avatar"],
            "grade_level": row["grade_level"],
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # Spelling word progress
    # ------------------------------------------------------------------

    def get_spelling_progress(
        self,
        grade_level: int,
        word_id: str,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM spelling_word_progress
                WHERE profile_id = ? AND grade_level = ? AND word_id = ?
                """,
                (profile_id, grade_level, word_id),
            ).fetchone()
        return self._row_to_spelling_progress(row) if row else None

    def list_spelling_progress(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_word_progress
                WHERE profile_id = ? AND grade_level = ?
                """,
                (profile_id, grade_level),
            ).fetchall()
        return {row["word_id"]: self._row_to_spelling_progress(row) for row in rows}

    def upsert_spelling_progress(
        self,
        *,
        grade_level: int,
        word_id: str,
        word: str,
        mastery_level: int = 0,
        correct_count: int = 0,
        incorrect_count: int = 0,
        current_streak: int = 0,
        best_streak: int = 0,
        effort_tokens_earned: int = 0,
        needs_reteach: bool = False,
        custom_mnemonic_text: str | None = None,
        introduced_at: float | None = None,
        last_attempted_at: float | None = None,
        last_correct_at: float | None = None,
        last_incorrect_at: float | None = None,
        next_review_at: float | None = None,
        level_changed_at: float | None = None,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_word_progress (
                    profile_id, grade_level, word_id, word, mastery_level,
                    correct_count, incorrect_count, current_streak, best_streak,
                    effort_tokens_earned, needs_reteach, custom_mnemonic_text,
                    introduced_at, last_attempted_at, last_correct_at,
                    last_incorrect_at, next_review_at, level_changed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, grade_level, word_id) DO UPDATE SET
                    word = excluded.word,
                    mastery_level = excluded.mastery_level,
                    correct_count = excluded.correct_count,
                    incorrect_count = excluded.incorrect_count,
                    current_streak = excluded.current_streak,
                    best_streak = excluded.best_streak,
                    effort_tokens_earned = excluded.effort_tokens_earned,
                    needs_reteach = excluded.needs_reteach,
                    custom_mnemonic_text = excluded.custom_mnemonic_text,
                    introduced_at = excluded.introduced_at,
                    last_attempted_at = excluded.last_attempted_at,
                    last_correct_at = excluded.last_correct_at,
                    last_incorrect_at = excluded.last_incorrect_at,
                    next_review_at = excluded.next_review_at,
                    level_changed_at = excluded.level_changed_at
                """,
                (
                    profile_id,
                    grade_level,
                    word_id,
                    word.strip(),
                    int(mastery_level),
                    int(correct_count),
                    int(incorrect_count),
                    int(current_streak),
                    int(best_streak),
                    int(effort_tokens_earned),
                    1 if needs_reteach else 0,
                    custom_mnemonic_text,
                    introduced_at,
                    last_attempted_at,
                    last_correct_at,
                    last_incorrect_at,
                    next_review_at,
                    level_changed_at,
                ),
            )
        return self.get_spelling_progress(grade_level, word_id, profile_id=profile_id)  # type: ignore[return-value]

    def set_profile_word_levels(
        self,
        profile_id: str,
        grade_level: int,
        word_levels: list[dict[str, Any]],
        *,
        reset_existing: bool = False,
    ) -> int:
        """Bulk-refresh mastery levels for a child profile (e.g., syncing box levels)."""
        now = time.time()
        updated = 0
        with self.connect() as conn:
            if reset_existing:
                conn.execute(
                    "DELETE FROM spelling_word_progress WHERE profile_id = ? AND grade_level = ?",
                    (profile_id, grade_level),
                )
            for entry in word_levels:
                wid = str(entry["word_id"]).strip()
                word = str(entry["word"]).strip()
                level = max(0, min(5, int(entry.get("mastery_level", 0))))
                existing = conn.execute(
                    """
                    SELECT * FROM spelling_word_progress
                    WHERE profile_id = ? AND grade_level = ? AND word_id = ?
                    """,
                    (profile_id, grade_level, wid),
                ).fetchone()

                correct_count = int(
                    entry["correct_count"]
                    if "correct_count" in entry
                    else (existing["correct_count"] if existing else max(0, level))
                )
                incorrect_count = int(
                    entry["incorrect_count"]
                    if "incorrect_count" in entry
                    else (existing["incorrect_count"] if existing else 0)
                )
                current_streak = int(
                    entry["current_streak"]
                    if "current_streak" in entry
                    else (existing["current_streak"] if existing else max(0, level))
                )
                best_streak = int(
                    entry["best_streak"]
                    if "best_streak" in entry
                    else max(current_streak, existing["best_streak"] if existing else 0)
                )
                effort_tokens = int(
                    entry["effort_tokens_earned"]
                    if "effort_tokens_earned" in entry
                    else (existing["effort_tokens_earned"] if existing else 0)
                )
                needs_reteach = bool(
                    entry["needs_reteach"]
                    if "needs_reteach" in entry
                    else (bool(existing["needs_reteach"]) if existing else False)
                )
                custom_mnemonic = (
                    entry["custom_mnemonic_text"]
                    if "custom_mnemonic_text" in entry
                    else (existing["custom_mnemonic_text"] if existing else None)
                )
                introduced_at = (
                    entry["introduced_at"]
                    if "introduced_at" in entry
                    else (existing["introduced_at"] if existing and existing["introduced_at"] is not None else (now if level >= 1 else None))
                )
                last_attempted_at = (
                    entry["last_attempted_at"]
                    if "last_attempted_at" in entry
                    else (existing["last_attempted_at"] if existing else None)
                )
                last_correct_at = (
                    entry["last_correct_at"]
                    if "last_correct_at" in entry
                    else (existing["last_correct_at"] if existing else None)
                )
                last_incorrect_at = (
                    entry["last_incorrect_at"]
                    if "last_incorrect_at" in entry
                    else (existing["last_incorrect_at"] if existing else None)
                )
                next_review_at = (
                    entry["next_review_at"]
                    if "next_review_at" in entry
                    else (existing["next_review_at"] if existing else None)
                )
                level_changed_at = (
                    entry["level_changed_at"]
                    if "level_changed_at" in entry
                    else (now if level >= 1 else (existing["level_changed_at"] if existing else None))
                )

                conn.execute(
                    """
                    INSERT INTO spelling_word_progress (
                        profile_id, grade_level, word_id, word, mastery_level,
                        correct_count, incorrect_count, current_streak, best_streak,
                        effort_tokens_earned, needs_reteach, custom_mnemonic_text,
                        introduced_at, last_attempted_at, last_correct_at,
                        last_incorrect_at, next_review_at, level_changed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(profile_id, grade_level, word_id) DO UPDATE SET
                        word = excluded.word,
                        mastery_level = excluded.mastery_level,
                        correct_count = excluded.correct_count,
                        incorrect_count = excluded.incorrect_count,
                        current_streak = excluded.current_streak,
                        best_streak = excluded.best_streak,
                        effort_tokens_earned = excluded.effort_tokens_earned,
                        needs_reteach = excluded.needs_reteach,
                        custom_mnemonic_text = excluded.custom_mnemonic_text,
                        introduced_at = excluded.introduced_at,
                        last_attempted_at = excluded.last_attempted_at,
                        last_correct_at = excluded.last_correct_at,
                        last_incorrect_at = excluded.last_incorrect_at,
                        next_review_at = excluded.next_review_at,
                        level_changed_at = excluded.level_changed_at
                    """,
                    (
                        profile_id,
                        grade_level,
                        wid,
                        word,
                        level,
                        correct_count,
                        incorrect_count,
                        current_streak,
                        best_streak,
                        effort_tokens,
                        1 if needs_reteach else 0,
                        custom_mnemonic,
                        introduced_at,
                        last_attempted_at,
                        last_correct_at,
                        last_incorrect_at,
                        next_review_at,
                        level_changed_at,
                    ),
                )
                updated += 1
        return updated

    def update_custom_mnemonic(
        self,
        grade_level: int,
        word_id: str,
        word: str,
        custom_mnemonic_text: str | None,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        clean_text = custom_mnemonic_text.strip() if custom_mnemonic_text else None
        if clean_text == "":
            clean_text = None
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_word_progress (
                    profile_id, grade_level, word_id, word, custom_mnemonic_text
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, grade_level, word_id) DO UPDATE SET
                    custom_mnemonic_text = excluded.custom_mnemonic_text
                """,
                (profile_id, grade_level, word_id, word.strip(), clean_text),
            )
        return self.get_spelling_progress(grade_level, word_id, profile_id=profile_id)  # type: ignore[return-value]

    def add_effort_tokens(
        self,
        grade_level: int,
        word_id: str,
        word: str,
        tokens: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        delta = max(0, int(tokens))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_word_progress (
                    profile_id, grade_level, word_id, word, effort_tokens_earned
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, grade_level, word_id) DO UPDATE SET
                    effort_tokens_earned = spelling_word_progress.effort_tokens_earned + excluded.effort_tokens_earned
                """,
                (profile_id, grade_level, word_id, word.strip(), delta),
            )
        return self.get_spelling_progress(grade_level, word_id, profile_id=profile_id)  # type: ignore[return-value]

    def _get_total_earned_effort_tokens(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> int:
        with self.connect() as conn:
            prog_row = conn.execute(
                """
                SELECT COALESCE(SUM(effort_tokens_earned), 0) AS total
                FROM spelling_word_progress
                WHERE profile_id = ? AND grade_level = ?
                """,
                (profile_id, grade_level),
            ).fetchone()
            att_row = conn.execute(
                """
                SELECT COALESCE(SUM(effort_tokens_awarded), 0) AS total
                FROM spelling_attempts
                WHERE profile_id = ? AND grade_level = ? AND effort_tokens_awarded > 0
                """,
                (profile_id, grade_level),
            ).fetchone()
        prog_total = int(prog_row["total"]) if prog_row else 0
        att_total = int(att_row["total"]) if att_row else 0
        return max(prog_total, att_total)

    def get_total_redeemed_tokens(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> int:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(tokens_spent), 0) AS total
                FROM spelling_token_redemptions
                WHERE profile_id = ? AND grade_level = ?
                """,
                (profile_id, grade_level),
            ).fetchone()
        return int(row["total"]) if row else 0

    def get_total_effort_tokens(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> int:
        total_earned = self._get_total_earned_effort_tokens(grade_level, profile_id=profile_id)
        total_spent = self.get_total_redeemed_tokens(grade_level, profile_id=profile_id)
        return max(0, total_earned - total_spent)

    def list_token_redemptions(
        self,
        grade_level: int,
        *,
        limit: int = 30,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT redemption_id, profile_id, grade_level, tokens_spent, note, created_at, local_date
                FROM spelling_token_redemptions
                WHERE profile_id = ? AND grade_level = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (profile_id, grade_level, max(1, int(limit))),
            ).fetchall()
        return [
            {
                "redemption_id": r["redemption_id"],
                "tokens_spent": int(r["tokens_spent"]),
                "note": str(r["note"]),
                "created_at": float(r["created_at"]),
                "local_date": str(r["local_date"]),
            }
            for r in rows
        ]

    def redeem_effort_tokens(
        self,
        grade_level: int,
        tokens: int,
        *,
        note: str = "",
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 1:
            raise ValueError("tokens must be a positive integer.")

        total_earned = self._get_total_earned_effort_tokens(grade_level, profile_id=profile_id)
        total_spent_before = self.get_total_redeemed_tokens(grade_level, profile_id=profile_id)
        balance_before = max(0, total_earned - total_spent_before)
        if tokens > balance_before:
            raise ValueError(f"Cannot redeem {tokens} tokens; only {balance_before} available.")

        now = time.time()
        local_date = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        redemption_id = f"rdm_{uuid.uuid4().hex[:12]}"
        clean_note = (str(note) if note is not None else "").strip()[:120]

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_token_redemptions (
                    redemption_id, profile_id, grade_level, tokens_spent, note, created_at, local_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (redemption_id, profile_id, grade_level, tokens, clean_note, now, local_date),
            )

        redemption = {
            "redemption_id": redemption_id,
            "tokens_spent": tokens,
            "note": clean_note,
            "created_at": now,
            "local_date": local_date,
        }
        return {
            "redemption": redemption,
            "balance_before": balance_before,
            "balance_after": balance_before - tokens,
            "total_earned": total_earned,
            "total_spent": total_spent_before + tokens,
        }

    def get_effort_token_history(
        self,
        grade_level: int,
        *,
        limit_events: int = 50,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT attempt_id, word_id, word, context, is_correct,
                       effort_tokens_awarded, leveled_up, level_after,
                       created_at, local_date
                FROM spelling_attempts
                WHERE profile_id = ? AND grade_level = ? AND effort_tokens_awarded > 0
                ORDER BY created_at ASC, rowid ASC
                """,
                (profile_id, grade_level),
            ).fetchall()

        all_events: list[dict[str, Any]] = []
        day_buckets: dict[str, dict[str, int]] = {}
        running_event_total = 0

        for r in rows:
            tokens = int(r["effort_tokens_awarded"])
            running_event_total += tokens
            day = str(r["local_date"])
            if day not in day_buckets:
                day_buckets[day] = {"tokens": 0, "attempts": 0}
            day_buckets[day]["tokens"] += tokens
            day_buckets[day]["attempts"] += 1

            all_events.append(
                {
                    "attempt_id": r["attempt_id"],
                    "word_id": r["word_id"],
                    "word": r["word"],
                    "tokens": tokens,
                    "context": r["context"],
                    "is_correct": bool(r["is_correct"]),
                    "leveled_up": bool(r["leveled_up"]),
                    "level_after": int(r["level_after"]),
                    "created_at": float(r["created_at"]),
                    "local_date": day,
                    "cumulative": running_event_total,
                }
            )

        by_day: list[dict[str, Any]] = []
        running_day_total = 0
        best_day: dict[str, Any] | None = None
        for day in sorted(day_buckets.keys()):
            day_tokens = day_buckets[day]["tokens"]
            running_day_total += day_tokens
            by_day.append(
                {
                    "date": day,
                    "tokens": day_tokens,
                    "cumulative": running_day_total,
                    "attempts": day_buckets[day]["attempts"],
                }
            )
            if best_day is None or day_tokens > best_day["tokens"]:
                best_day = {"date": day, "tokens": day_tokens}

        limit = max(1, int(limit_events))
        events = all_events[-limit:] if len(all_events) > limit else all_events
        total_earned = max(
            self._get_total_earned_effort_tokens(grade_level, profile_id=profile_id),
            running_event_total,
        )
        total_spent = self.get_total_redeemed_tokens(grade_level, profile_id=profile_id)
        total_tokens = max(0, total_earned - total_spent)
        redemptions = self.list_token_redemptions(grade_level, limit=30, profile_id=profile_id)

        return {
            "profile_id": profile_id,
            "grade_level": grade_level,
            "total_earned": total_earned,
            "total_spent": total_spent,
            "total_tokens": total_tokens,
            "active_days": len(by_day),
            "best_day": best_day,
            "by_day": by_day,
            "events": events,
            "redemptions": redemptions,
        }

    # ------------------------------------------------------------------
    # Spelling attempts timeline
    # ------------------------------------------------------------------

    def record_spelling_attempt(
        self,
        *,
        attempt_id: str,
        grade_level: int,
        word_id: str,
        word: str,
        context: str,
        response_mode: str,
        submitted_text: str,
        is_correct: bool,
        similarity_score: float = 0.0,
        improved_over_previous: bool = False,
        effort_tokens_awarded: int = 0,
        level_before: int = 0,
        level_after: int = 0,
        leveled_up: bool = False,
        submission_id: str | None = None,
        diagnostics: dict[str, Any] | None = None,
        created_at: float | None = None,
        local_date: str | None = None,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        ts = time.time() if created_at is None else float(created_at)
        day_str = local_date or datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_attempts (
                    attempt_id, profile_id, grade_level, word_id, word, context, response_mode,
                    submitted_text, is_correct, similarity_score, improved_over_previous,
                    effort_tokens_awarded, level_before, level_after, leveled_up,
                    submission_id, diagnostics_json, created_at, local_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    profile_id,
                    grade_level,
                    word_id,
                    word.strip(),
                    context,
                    response_mode,
                    submitted_text,
                    1 if is_correct else 0,
                    float(similarity_score),
                    1 if improved_over_previous else 0,
                    int(effort_tokens_awarded),
                    int(level_before),
                    int(level_after),
                    1 if leveled_up else 0,
                    submission_id,
                    json.dumps(diagnostics or {}),
                    ts,
                    day_str,
                ),
            )
            row = conn.execute(
                "SELECT * FROM spelling_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        return self._row_to_spelling_attempt(row)  # type: ignore[arg-type]

    def get_spelling_attempt(self, attempt_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        return self._row_to_spelling_attempt(row) if row else None

    def override_spelling_attempt_correct(
        self,
        attempt_id: str,
        *,
        new_level_after: int,
        leveled_up: bool,
        effort_tokens_awarded: int,
        diagnostics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if not row:
                return None
            existing_diag = json.loads(row["diagnostics_json"] or "{}")
            if diagnostics:
                existing_diag.update(diagnostics)
            existing_diag["parent_override"] = True
            conn.execute(
                """
                UPDATE spelling_attempts
                SET is_correct = 1,
                    similarity_score = 1.0,
                    improved_over_previous = 0,
                    level_after = ?,
                    leveled_up = ?,
                    effort_tokens_awarded = ?,
                    diagnostics_json = ?
                WHERE attempt_id = ?
                """,
                (
                    int(new_level_after),
                    1 if leveled_up else 0,
                    int(effort_tokens_awarded),
                    json.dumps(existing_diag),
                    attempt_id,
                ),
            )
        return self.get_spelling_attempt(attempt_id)

    def list_spelling_attempts(
        self,
        grade_level: int,
        word_id: str,
        *,
        limit: int = 50,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_attempts
                WHERE profile_id = ? AND grade_level = ? AND word_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (profile_id, grade_level, word_id, limit),
            ).fetchall()
        return [self._row_to_spelling_attempt(r) for r in rows]

    def list_all_spelling_attempts(
        self,
        grade_level: int,
        *,
        limit_per_word: int = 50,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, list[dict[str, Any]]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_attempts
                WHERE profile_id = ? AND grade_level = ?
                ORDER BY created_at DESC
                """,
                (profile_id, grade_level),
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            wid = r["word_id"]
            bucket = grouped.setdefault(wid, [])
            if len(bucket) < limit_per_word:
                bucket.append(self._row_to_spelling_attempt(r))
        return grouped

    @staticmethod
    def _row_to_custom_word(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "grade_level": row["grade_level"],
            "word_id": row["word_id"],
            "word": row["word"],
            "skill_id": row["skill_id"],
            "source": row["source"],
            "source_week": row["source_week"],
            "phonics_group": row["phonics_group"],
            "phonics_chunks": json.loads(row["phonics_chunks_json"]),
            "is_rule_exception": bool(row["is_rule_exception"]),
            "teaching_tip": row["teaching_tip"],
            "mnemonic": json.loads(row["mnemonic_json"]) if row["mnemonic_json"] else None,
            "example_sentence": row["example_sentence"],
            "read_aloud_text": row["read_aloud_text"],
            "difficulty": row["difficulty"],
            "watch_reversals": json.loads(row["watch_reversals_json"]),
            "remediation_id": row["remediation_id"],
            "paper_layout_hint": row["paper_layout_hint"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_spelling_progress(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "profile_id": row["profile_id"],
            "grade_level": row["grade_level"],
            "word_id": row["word_id"],
            "word": row["word"],
            "mastery_level": row["mastery_level"],
            "correct_count": row["correct_count"],
            "incorrect_count": row["incorrect_count"],
            "current_streak": row["current_streak"],
            "best_streak": row["best_streak"],
            "effort_tokens_earned": row["effort_tokens_earned"],
            "needs_reteach": bool(row["needs_reteach"]),
            "custom_mnemonic_text": row["custom_mnemonic_text"],
            "introduced_at": row["introduced_at"],
            "last_attempted_at": row["last_attempted_at"],
            "last_correct_at": row["last_correct_at"],
            "last_incorrect_at": row["last_incorrect_at"],
            "next_review_at": row["next_review_at"],
            "level_changed_at": row["level_changed_at"],
        }

    @staticmethod
    def _row_to_spelling_attempt(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "attempt_id": row["attempt_id"],
            "profile_id": row["profile_id"],
            "grade_level": row["grade_level"],
            "word_id": row["word_id"],
            "word": row["word"],
            "context": row["context"],
            "response_mode": row["response_mode"],
            "submitted_text": row["submitted_text"],
            "is_correct": bool(row["is_correct"]),
            "similarity_score": row["similarity_score"],
            "improved_over_previous": bool(row["improved_over_previous"]),
            "effort_tokens_awarded": row["effort_tokens_awarded"],
            "level_before": row["level_before"],
            "level_after": row["level_after"],
            "leveled_up": bool(row["leveled_up"]),
            "submission_id": row["submission_id"],
            "diagnostics": json.loads(row["diagnostics_json"]),
            "created_at": row["created_at"],
            "local_date": row["local_date"],
        }

    # ------------------------------------------------------------------
    # Spelling 10-word lessons
    # ------------------------------------------------------------------

    def get_lesson(self, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_lessons WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchone()
        return self._row_to_spelling_lesson(row) if row else None

    def get_active_lesson(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM spelling_lessons
                WHERE profile_id = ? AND grade_level = ? AND status = 'active'
                ORDER BY lesson_number DESC, created_at DESC
                LIMIT 1
                """,
                (profile_id, grade_level),
            ).fetchone()
        return self._row_to_spelling_lesson(row) if row else None

    def create_lesson(
        self,
        grade_level: int,
        lesson_id: str,
        lesson_number: int,
        word_ids: list[str],
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> dict[str, Any]:
        now = time.time()
        clean_ids = [str(wid) for wid in word_ids if wid]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO spelling_lessons (
                    lesson_id, profile_id, grade_level, lesson_number,
                    word_ids_json, completed_word_ids_json, status, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, '[]', 'active', ?, NULL)
                """,
                (lesson_id, profile_id, grade_level, int(lesson_number), json.dumps(clean_ids), now),
            )
        return self.get_lesson(lesson_id)  # type: ignore[return-value]

    def mark_lesson_word_completed(
        self,
        lesson_id: str,
        word_id: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spelling_lessons WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchone()
            if not row:
                return None
            word_ids: list[str] = json.loads(row["word_ids_json"])
            completed_ids: list[str] = json.loads(row["completed_word_ids_json"])
            if word_id not in completed_ids:
                completed_ids.append(word_id)
            all_done = bool(word_ids) and all(wid in completed_ids for wid in word_ids)
            if all_done and row["status"] != "completed":
                conn.execute(
                    """
                    UPDATE spelling_lessons
                    SET completed_word_ids_json = ?, status = 'completed', completed_at = ?
                    WHERE lesson_id = ?
                    """,
                    (json.dumps(completed_ids), time.time(), lesson_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE spelling_lessons
                    SET completed_word_ids_json = ?
                    WHERE lesson_id = ?
                    """,
                    (json.dumps(completed_ids), lesson_id),
                )
        return self.get_lesson(lesson_id)

    def complete_lesson(self, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE spelling_lessons
                SET status = 'completed', completed_at = COALESCE(completed_at, ?)
                WHERE lesson_id = ?
                """,
                (time.time(), lesson_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_lesson(lesson_id)

    def list_lessons(
        self,
        grade_level: int,
        *,
        profile_id: str = DEFAULT_PROFILE_ID,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM spelling_lessons
                WHERE profile_id = ? AND grade_level = ?
                ORDER BY lesson_number ASC, created_at ASC
                """,
                (profile_id, grade_level),
            ).fetchall()
        return [self._row_to_spelling_lesson(r) for r in rows]

    @staticmethod
    def _row_to_spelling_lesson(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "lesson_id": row["lesson_id"],
            "profile_id": row["profile_id"],
            "grade_level": row["grade_level"],
            "lesson_number": row["lesson_number"],
            "word_ids": json.loads(row["word_ids_json"]),
            "completed_word_ids": json.loads(row["completed_word_ids_json"]),
            "status": row["status"],
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
        }
