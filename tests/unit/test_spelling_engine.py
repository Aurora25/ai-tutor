"""Unit tests for the Spelling Repetition & Teaching core engine, curriculum, and DB."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from src.core.curriculum_loader import load_curriculum
from src.core.database import Database
from src.vision.handwriting_evaluator import HandwritingEvaluator, VisionRateLimitError
from src.core.spelling_engine import (
    DEFAULT_INPUT_POLICY_CONFIG,
    DEFAULT_TIERS,
    EFFORT_TOKEN_REWARDS,
    SECONDS_PER_DAY,
    apply_progression,
    build_practice_queue,
    build_target_practice_queue,
    build_teaching_card,
    build_warmup_queue,
    classify_word_bucket,
    compute_letter_diff,
    compute_progress_to_next_level,
    compute_repractice_score,
    compute_similarity_score,
    compute_timeline_stats,
    damerau_levenshtein_distance,
    determine_input_policy,
    evaluate_typed_attempt,
    get_all_tiers,
    get_tier_info,
    list_curriculum_units,
    local_date_from_timestamp,
    select_next_lesson_words,
    sort_words_simplest_first,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

# Anchor timestamp: 2026-06-01 12:00:00 local time (stable across DST)
BASE_TS = datetime(2026, 6, 1, 12, 0, 0).timestamp()


def _day(offset_days: float) -> float:
    return BASE_TS + offset_days * SECONDS_PER_DAY


def _mk_attempt(
    is_correct: bool,
    day_offset: float,
    submitted_text: str = "ship",
    similarity: float | None = None,
    attempt_id: str | None = None,
) -> dict:
    ts = _day(day_offset)
    return {
        "attempt_id": attempt_id or f"att-{day_offset}-{is_correct}",
        "is_correct": is_correct,
        "submitted_text": submitted_text,
        "similarity_score": (1.0 if is_correct else 0.4) if similarity is None else similarity,
        "created_at": ts,
        "local_date": local_date_from_timestamp(ts),
    }


def _simulate_attempt(
    progress: dict | None,
    attempts: list[dict],
    target_word: str,
    submitted_text: str,
    day_offset: float,
    *,
    word_meta: dict | None = None,
    context: str = "warmup",
    bucket: str | None = None,
    used_mnemonic: bool = False,
    is_retry: bool = False,
) -> tuple[dict, list[dict], dict, dict]:
    ts = _day(day_offset)
    eval_res = evaluate_typed_attempt(target_word, submitted_text, attempts, word_meta=word_meta)
    res = apply_progression(
        progress,
        attempts,
        eval_res,
        context=context,
        now=ts,
        word_meta=word_meta,
        bucket=bucket,
        used_mnemonic=used_mnemonic,
        is_retry=is_retry,
    )
    new_attempt = {
        "attempt_id": f"sim-{len(attempts) + 1}",
        "is_correct": eval_res["is_correct"],
        "submitted_text": submitted_text,
        "similarity_score": eval_res["similarity_score"],
        "created_at": ts,
        "local_date": local_date_from_timestamp(ts),
        "context": context,
    }
    return res["updated_progress"], attempts + [new_attempt], eval_res, res


class TierConfigAndCurriculumTests(unittest.TestCase):
    def test_six_tier_defaults_and_clamping(self) -> None:
        tiers = get_all_tiers()
        self.assertEqual([t["level"] for t in tiers], [0, 1, 2, 3, 4, 5])
        self.assertEqual(get_tier_info(-3)["level"], 0)
        self.assertEqual(get_tier_info(99)["level"], 5)
        self.assertEqual(DEFAULT_TIERS[0]["key"], "not_started")
        self.assertEqual(DEFAULT_TIERS[5]["key"], "tier_5")

    def test_grade_1_curriculum_loads_spelling_words_and_mnemonics(self) -> None:
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        words = bundle.spelling_words()
        self.assertGreaterEqual(len(words), 100)
        self.assertIn("g1-sp-their", bundle.spelling_words_by_id)
        their = bundle.spelling_words_by_id["g1-sp-their"]
        self.assertTrue(their["is_rule_exception"])
        self.assertEqual(their["mnemonic"]["contrast_word"], "there")
        self.assertIn("i", their["mnemonic"]["highlight_chars"])
        self.assertEqual(their["mnemonic"]["icon"], "👤")
        self.assertEqual(their["mnemonic"]["contrast_highlight"], "here")
        self.assertEqual(their["mnemonic"]["contrast_icon"], "📍")

        chop = bundle.spelling_words_by_id["g1-sp-chop"]
        self.assertFalse(chop["is_rule_exception"])
        self.assertIn("p", chop["watch_reversals"])
        self.assertEqual(chop["remediation_id"], "rem-letter-p")


class ProgressionAndStepBackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.word_meta = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "grade_level": 1,
            "is_rule_exception": False,
        }

    def test_full_level_0_to_5_progression_respects_distinct_day_spacing(self) -> None:
        prog: dict | None = None
        attempts: list[dict] = []

        # Level 0 -> 1: 1 unassisted correct recall
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=0.0, word_meta=self.word_meta, context="teaching"
        )
        self.assertEqual(res["level_before"], 0)
        self.assertEqual(res["level_after"], 1)
        self.assertTrue(res["leveled_up"])
        self.assertIsNotNone(res["level_up_celebration"])
        self.assertIsNotNone(prog["introduced_at"])

        # Level 1 -> 2: streak >= 2 and 2/3 recent (no distinct-day requirement yet)
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=0.05, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 2)
        self.assertTrue(res["leveled_up"])

        # Level 2 -> 3: requires streak >= 2, 3/4 recent, AND >= 2 distinct days
        # Another same-day hit must NOT promote to Level 3 (anti-cramming)
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=0.10, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 2)
        self.assertFalse(res["leveled_up"])
        self.assertIn("more day", res["progress_to_next_level"]["summary_text"])

        # Next calendar day hit -> promotes to Level 3
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=1.0, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 3)
        self.assertTrue(res["leveled_up"])

        # Level 3 -> 4: requires >= 2 distinct days SINCE level_changed_at (day 1)
        # Hit on day 2 gives 1 distinct day since level change -> stays at Level 3
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=2.0, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 3)
        self.assertFalse(res["leveled_up"])

        # Same day 2 again -> still only 1 distinct day since level change -> stays at Level 3
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=2.1, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 3)
        self.assertFalse(res["leveled_up"])

        # Day 5 -> 2nd distinct day since level change -> promotes to Level 4
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=5.0, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 4)
        self.assertTrue(res["leveled_up"])

        # Level 4 -> 5: streak >= 3, 4/5 recent, >= 3 distinct days (>= 1 in last 14d)
        # Already has streak >= 3 and >= 3 distinct days, so next hit promotes to Level 5
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=10.0, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 5)
        self.assertTrue(res["leveled_up"])
        self.assertTrue(res["level_up_celebration"]["is_mastered"])

        # Level 5 maintenance hit -> stays at 5 and awards Gold Star Refresh
        prog, attempts, _, res = _simulate_attempt(
            prog, attempts, "ship", "ship", day_offset=25.0, word_meta=self.word_meta
        )
        self.assertEqual(res["level_after"], 5)
        self.assertFalse(res["leveled_up"])
        self.assertTrue(res["progress_to_next_level"]["is_max_level"])
        types = [m["type"] for m in res["micro_celebrations"]]
        self.assertIn("maintenance_refresh", types)

    def test_level_1_consecutive_misses_flag_needs_reteach(self) -> None:
        prog = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "mastery_level": 1,
            "correct_count": 1,
            "incorrect_count": 0,
            "current_streak": 1,
            "best_streak": 1,
        }
        attempts = [_mk_attempt(True, 0.0, "ship")]

        # First miss at Level 1: stays at 1, not yet needs_reteach
        prog, attempts, _, res1 = _simulate_attempt(
            prog, attempts, "ship", "sip", day_offset=1.0, word_meta=self.word_meta
        )
        self.assertEqual(res1["level_after"], 1)
        self.assertFalse(res1["needs_reteach"])
        self.assertEqual(prog["current_streak"], 0)

        # Second consecutive miss at Level 1: flags needs_reteach + mnemonic workshop
        prog, attempts, _, res2 = _simulate_attempt(
            prog, attempts, "ship", "shup", day_offset=1.1, word_meta=self.word_meta
        )
        self.assertEqual(res2["level_after"], 1)
        self.assertTrue(res2["needs_reteach"])
        self.assertTrue(res2["show_mnemonic_workshop"])

    def test_level_2_and_3_gentle_step_backs(self) -> None:
        # Level 2: 1 miss stays at Level 2; 2nd miss in last 3 steps back to Level 1
        prog2 = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "mastery_level": 2,
            "correct_count": 3,
            "incorrect_count": 0,
            "current_streak": 3,
            "best_streak": 3,
        }
        att2 = [_mk_attempt(True, 0.0), _mk_attempt(True, 1.0), _mk_attempt(True, 2.0)]
        prog2, att2, _, r1 = _simulate_attempt(prog2, att2, "ship", "sip", 3.0, word_meta=self.word_meta)
        self.assertEqual(r1["level_after"], 2)
        self.assertFalse(r1["stepped_back"])
        self.assertTrue(r1["review_soon"])

        prog2, att2, _, r2 = _simulate_attempt(prog2, att2, "ship", "shup", 4.0, word_meta=self.word_meta)
        self.assertEqual(r2["level_after"], 1)
        self.assertTrue(r2["stepped_back"])
        self.assertTrue(r2["needs_reteach"])

        # Level 3: 1 miss stays at Level 3; 2nd miss in last 3 steps back to Level 2
        prog3 = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "mastery_level": 3,
            "correct_count": 5,
            "incorrect_count": 0,
            "current_streak": 5,
            "best_streak": 5,
        }
        att3 = [_mk_attempt(True, 0.0), _mk_attempt(True, 2.0)]
        prog3, att3, _, r3a = _simulate_attempt(prog3, att3, "ship", "sip", 5.0, word_meta=self.word_meta)
        self.assertEqual(r3a["level_after"], 3)
        self.assertFalse(r3a["stepped_back"])

        prog3, att3, _, r3b = _simulate_attempt(prog3, att3, "ship", "shup", 6.0, word_meta=self.word_meta)
        self.assertEqual(r3b["level_after"], 2)
        self.assertTrue(r3b["stepped_back"])

    def test_level_4_and_5_gentle_step_backs(self) -> None:
        # Level 4: single miss steps back gently to Level 3 (never Level 1)
        prog4 = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "mastery_level": 4,
            "correct_count": 6,
            "incorrect_count": 0,
            "current_streak": 6,
            "best_streak": 6,
        }
        att4 = [_mk_attempt(True, 0.0), _mk_attempt(True, 3.0), _mk_attempt(True, 7.0)]
        prog4, att4, _, r4 = _simulate_attempt(prog4, att4, "ship", "sip", 10.0, word_meta=self.word_meta)
        self.assertEqual(r4["level_after"], 3)
        self.assertTrue(r4["stepped_back"])

        # Level 5: 1 miss stays at 5 with review_soon; 2nd consecutive miss steps back to 4
        prog5 = {
            "word_id": "g1-sp-ship",
            "word": "ship",
            "mastery_level": 5,
            "correct_count": 8,
            "incorrect_count": 0,
            "current_streak": 8,
            "best_streak": 8,
        }
        att5 = [_mk_attempt(True, 0.0), _mk_attempt(True, 5.0), _mk_attempt(True, 10.0)]
        prog5, att5, _, r5a = _simulate_attempt(prog5, att5, "ship", "sip", 20.0, word_meta=self.word_meta)
        self.assertEqual(r5a["level_after"], 5)
        self.assertFalse(r5a["stepped_back"])
        self.assertTrue(r5a["review_soon"])

        prog5, att5, _, r5b = _simulate_attempt(prog5, att5, "ship", "shup", 21.0, word_meta=self.word_meta)
        self.assertEqual(r5b["level_after"], 4)
        self.assertTrue(r5b["stepped_back"])


class RecencyTimelineStatsTests(unittest.TestCase):
    def test_recent_hits_outscore_old_hits_and_detect_rising_vs_slipping(self) -> None:
        # Word A: missed 4 times 30 days ago, then spelled right 3 times this week -> rising & high recency
        recovering_attempts = [
            _mk_attempt(False, -30.0),
            _mk_attempt(False, -29.0),
            _mk_attempt(False, -28.0),
            _mk_attempt(False, -27.0),
            _mk_attempt(True, -3.0),
            _mk_attempt(True, -2.0),
            _mk_attempt(True, -1.0),
        ]
        stats_recovering = compute_timeline_stats(recovering_attempts, now=_day(0.0), mastery_level=2)

        # Word B: spelled right 4 times 30 days ago, then missed twice this week -> slipping & low recency
        slipping_attempts = [
            _mk_attempt(True, -30.0),
            _mk_attempt(True, -29.0),
            _mk_attempt(True, -28.0),
            _mk_attempt(True, -27.0),
            _mk_attempt(False, -2.0),
            _mk_attempt(False, -1.0),
        ]
        stats_slipping = compute_timeline_stats(slipping_attempts, now=_day(0.0), mastery_level=3)

        self.assertEqual(stats_recovering["trend"], "rising")
        self.assertEqual(stats_slipping["trend"], "slipping")
        self.assertGreater(stats_recovering["recency_score"], 0.75)
        self.assertLess(stats_slipping["recency_score"], 0.40)
        self.assertEqual(stats_recovering["distinct_correct_days"], 3)
        self.assertEqual(stats_recovering["last_14d_correct"], 3)
        self.assertEqual(len(stats_recovering["timeline_dots"]), 7)
        self.assertTrue(stats_recovering["timeline_strip"].endswith("● ● ●"))

    def test_steady_and_stale_slipping_trends(self) -> None:
        # Consistent hits within review interval -> steady
        steady_attempts = [
            _mk_attempt(True, -4.0),
            _mk_attempt(True, -2.0),
            _mk_attempt(True, -1.0),
        ]
        stats_steady = compute_timeline_stats(steady_attempts, now=_day(0.0), mastery_level=3)
        self.assertEqual(stats_steady["trend"], "steady")

        # Stale beyond 2x target interval (Level 1 target=1d, last attempt 5d ago) -> slipping
        stale_attempts = [_mk_attempt(True, -5.0)]
        stats_stale = compute_timeline_stats(stale_attempts, now=_day(0.0), mastery_level=1)
        self.assertEqual(stats_stale["trend"], "slipping")


class SimilarityAndCloserDeltaTests(unittest.TestCase):
    def test_similarity_and_damerau_levenshtein(self) -> None:
        self.assertEqual(damerau_levenshtein_distance("their", "thier"), 1)
        self.assertEqual(compute_similarity_score("their", "their"), 1.0)
        self.assertEqual(compute_similarity_score("their", ""), 0.0)
        sim_far = compute_similarity_score("their", "thare")
        sim_close = compute_similarity_score("their", "thier")
        self.assertGreater(sim_close, sim_far)
        self.assertLess(sim_close, 1.0)

    def test_closer_than_last_time_with_mnemonic_spotlight_and_transposition_hint(self) -> None:
        word_meta = {
            "word_id": "g1-sp-their",
            "word": "their",
            "is_rule_exception": True,
            "mnemonic": {
                "trick_text": "The 'i' looks like a little person.",
                "highlight_chars": ["i"],
            },
        }
        prev = [_mk_attempt(False, -1.0, submitted_text="thare", similarity=compute_similarity_score("their", "thare"))]
        ev = evaluate_typed_attempt("their", "thier", previous_attempts=prev, word_meta=word_meta)
        self.assertFalse(ev["is_correct"])
        self.assertTrue(ev["closer_than_last_time"])
        self.assertTrue(ev["improved_over_previous"])
        self.assertIn("i", ev["remembered_highlight_chars"])
        self.assertTrue(any("Getting closer" in h for h in ev["hints"]))
        self.assertTrue(any("Swap" in h for h in ev["hints"]))

        diff = compute_letter_diff("their", "thier")
        self.assertTrue(any(d["status"] == "match" for d in diff))
        self.assertTrue(any(d["status"] != "match" for d in diff))

    def test_reversal_hint_for_b_vs_d(self) -> None:
        ev = evaluate_typed_attempt("bed", "ded")
        self.assertFalse(ev["is_correct"])
        self.assertTrue(any("'b' vs 'd'" in h for h in ev["hints"]))


class EffortTokensBreakthroughAndMnemonicTests(unittest.TestCase):
    def test_effort_tokens_and_breakthrough_detection(self) -> None:
        word_meta = {
            "word_id": "g1-sp-their",
            "word": "their",
            "grade_level": 1,
            "is_rule_exception": True,
            "mnemonic": {"trick_text": "Little person 'i'", "highlight_chars": ["i"]},
        }
        prog: dict | None = None
        attempts: list[dict] = []

        # Two misses first
        prog, attempts, _, r1 = _simulate_attempt(
            prog, attempts, "their", "thare", 0.0, word_meta=word_meta, bucket="challenging"
        )
        self.assertTrue(r1["show_mnemonic_workshop"])
        self.assertEqual(r1["effort_tokens_awarded"], EFFORT_TOKEN_REWARDS["challenging_word"])
        self.assertFalse(r1["is_breakthrough"])

        prog, attempts, _, r2 = _simulate_attempt(
            prog, attempts, "their", "thier", 0.01, word_meta=word_meta, bucket="challenging"
        )
        self.assertTrue(any(m["type"] == "closer_than_last_time" for m in r2["micro_celebrations"]))
        self.assertFalse(r2["is_breakthrough"])

        # Third attempt: correct retry with mnemonic -> Breakthrough + Bounce-Back + Challenging + Mnemonic tokens!
        prog, attempts, _, r3 = _simulate_attempt(
            prog,
            attempts,
            "their",
            "their",
            0.02,
            word_meta=word_meta,
            bucket="challenging",
            used_mnemonic=True,
            is_retry=True,
        )
        self.assertTrue(r3["is_breakthrough"])
        self.assertTrue(r3["is_bounce_back"])
        # Correct answers must NEVER trigger closer_than_last_time
        ev_correct = evaluate_typed_attempt("their", "their", previous_attempts=attempts[:-1], word_meta=word_meta)
        self.assertTrue(ev_correct["is_correct"])
        self.assertFalse(ev_correct["closer_than_last_time"])
        self.assertFalse(ev_correct["improved_over_previous"])
        self.assertNotIn("closer_than_last_time", [m["type"] for m in r3["micro_celebrations"]])
        expected_tokens = (
            EFFORT_TOKEN_REWARDS["correct_word"]
            + EFFORT_TOKEN_REWARDS["level_up"]
            + EFFORT_TOKEN_REWARDS["challenging_word"]
            + EFFORT_TOKEN_REWARDS["bounce_back_retry"]
            + EFFORT_TOKEN_REWARDS["breakthrough"]
            + EFFORT_TOKEN_REWARDS["mnemonic_exploration"]
        )
        self.assertEqual(r3["effort_tokens_awarded"], expected_tokens)
        self.assertIn("correct_word", r3["effort_token_reasons"])
        self.assertIn("level_up", r3["effort_token_reasons"])
        self.assertIn("challenging_word", r3["effort_token_reasons"])
        self.assertIn("bounce_back_retry", r3["effort_token_reasons"])
        self.assertIn("breakthrough", r3["effort_token_reasons"])
        self.assertIn("mnemonic_exploration", r3["effort_token_reasons"])
        mc_types = [m["type"] for m in r3["micro_celebrations"]]
        self.assertIn("breakthrough", mc_types)
        self.assertIn("bounce_back", mc_types)
        self.assertIn("mnemonic_exploration", mc_types)

        # Consistency check: brand-new regular word 'dog' (0->1) and heart word 'says' (0->1 with used_mnemonic=True)
        # both award identical +2 tokens (correct_word + level_up), and a non-level-up correct hit always gives +1.
        dog_meta = {"word_id": "g1-sp-dog", "word": "dog", "grade_level": 1, "is_rule_exception": False}
        says_meta = {"word_id": "g1-sp-says", "word": "says", "grade_level": 1, "is_rule_exception": True}
        _, _, _, r_dog = _simulate_attempt(None, [], "dog", "dog", 1.0, word_meta=dog_meta, context="teaching")
        _, _, _, r_says = _simulate_attempt(
            None, [], "says", "says", 1.0, word_meta=says_meta, context="teaching", used_mnemonic=True
        )
        self.assertEqual(r_dog["effort_tokens_awarded"], 2)
        self.assertEqual(r_says["effort_tokens_awarded"], 2)
        self.assertEqual(r_dog["effort_token_reasons"], ["correct_word", "level_up"])
        self.assertEqual(r_says["effort_token_reasons"], ["correct_word", "level_up"])

        # Same-day non-level-up correct hit at Level 2 awards +1 for typing/voice, +2 (with handwriting_bonus) for paper_photo
        prog_l2 = {"word_id": "g1-sp-dog", "word": "dog", "mastery_level": 2, "correct_count": 2, "current_streak": 2}
        att_l2 = [_mk_attempt(True, 1.0, "dog"), _mk_attempt(True, 1.05, "dog")]
        _, _, _, r_l2 = _simulate_attempt(prog_l2, att_l2, "dog", "dog", 1.1, word_meta=dog_meta)
        self.assertFalse(r_l2["leveled_up"])
        self.assertEqual(r_l2["effort_tokens_awarded"], 1)
        self.assertEqual(r_l2["effort_token_reasons"], ["correct_word"])

        ev_dog = evaluate_typed_attempt("dog", "dog", att_l2, word_meta=dog_meta)
        r_voice = apply_progression(
            prog_l2, att_l2, ev_dog, context="warmup", now=_day(1.1), word_meta=dog_meta, response_mode="voice_spelling"
        )
        self.assertEqual(r_voice["effort_tokens_awarded"], 1)
        self.assertEqual(r_voice["effort_token_reasons"], ["correct_word"])

        r_paper = apply_progression(
            prog_l2, att_l2, ev_dog, context="warmup", now=_day(1.1), word_meta=dog_meta, response_mode="paper_photo"
        )
        self.assertEqual(r_paper["effort_tokens_awarded"], 2)
        self.assertEqual(r_paper["effort_token_reasons"], ["correct_word", "handwriting_bonus"])

    def test_mnemonic_triggers_for_exception_and_repeatedly_missed_words(self) -> None:
        exception_word = {
            "word_id": "g1-sp-said",
            "word": "said",
            "is_rule_exception": True,
            "mnemonic": {"trick_text": "Silly Ants In Dirt", "highlight_chars": ["a", "i"]},
        }
        regular_word = {
            "word_id": "g1-sp-frog",
            "word": "frog",
            "is_rule_exception": False,
            "mnemonic": None,
        }

        card_exc = build_teaching_card(exception_word, progress=None)
        self.assertTrue(card_exc["show_mnemonic_proactively"])
        self.assertEqual(card_exc["active_mnemonic_text"], "Silly Ants In Dirt")

        card_reg = build_teaching_card(regular_word, progress=None)
        self.assertFalse(card_reg["show_mnemonic_proactively"])

        # Custom mnemonic overrides default and turns on proactive display
        card_custom = build_teaching_card(
            regular_word,
            progress={"mastery_level": 1, "custom_mnemonic_text": "Green Frog Hops!", "needs_reteach": False},
        )
        self.assertTrue(card_custom["show_mnemonic_proactively"])
        self.assertEqual(card_custom["active_mnemonic_text"], "Green Frog Hops!")

        # Regular word missed twice -> show_mnemonic_workshop triggers
        prog = {"word_id": "g1-sp-frog", "word": "frog", "mastery_level": 1, "correct_count": 1, "incorrect_count": 0}
        att = [_mk_attempt(True, 0.0, "frog")]
        prog, att, _, m1 = _simulate_attempt(prog, att, "frog", "frug", 1.0, word_meta=regular_word)
        self.assertFalse(m1["show_mnemonic_workshop"])
        prog, att, _, m2 = _simulate_attempt(prog, att, "frog", "freg", 1.1, word_meta=regular_word)
        self.assertTrue(m2["show_mnemonic_workshop"])


class WarmupSelectionTests(unittest.TestCase):
    def _make_words(self, count: int) -> list[dict]:
        return [
            {"word_id": f"w-{i}", "word": f"word{i}", "grade_level": 1}
            for i in range(1, count + 1)
        ]

    def test_three_bucket_mix_and_confidence_sandwich_ordering(self) -> None:
        words = self._make_words(9)
        now = _day(20.0)
        progress_map = {
            # 3 Confident (Level 4-5, strong recent accuracy)
            "w-1": {"word_id": "w-1", "word": "word1", "mastery_level": 5, "correct_count": 8, "incorrect_count": 0, "current_streak": 8, "last_attempted_at": _day(2.0), "next_review_at": _day(15.0)},
            "w-2": {"word_id": "w-2", "word": "word2", "mastery_level": 4, "correct_count": 6, "incorrect_count": 0, "current_streak": 6, "last_attempted_at": _day(5.0), "next_review_at": _day(17.0)},
            "w-3": {"word_id": "w-3", "word": "word3", "mastery_level": 5, "correct_count": 9, "incorrect_count": 0, "current_streak": 9, "last_attempted_at": _day(18.0), "next_review_at": _day(40.0)},
            # 3 Developing (Level 1-3, decent recent accuracy)
            "w-4": {"word_id": "w-4", "word": "word4", "mastery_level": 2, "correct_count": 3, "incorrect_count": 1, "current_streak": 2, "last_attempted_at": _day(15.0), "next_review_at": _day(18.0)},
            "w-5": {"word_id": "w-5", "word": "word5", "mastery_level": 1, "correct_count": 2, "incorrect_count": 0, "current_streak": 2, "last_attempted_at": _day(16.0), "next_review_at": _day(17.0)},
            "w-6": {"word_id": "w-6", "word": "word6", "mastery_level": 3, "correct_count": 4, "incorrect_count": 1, "current_streak": 2, "last_attempted_at": _day(19.0), "next_review_at": _day(25.0)},
            # 3 Challenging (needs_reteach or low accuracy)
            "w-7": {"word_id": "w-7", "word": "word7", "mastery_level": 1, "correct_count": 1, "incorrect_count": 3, "current_streak": 0, "needs_reteach": True, "last_attempted_at": _day(17.0), "next_review_at": _day(18.0)},
            "w-8": {"word_id": "w-8", "word": "word8", "mastery_level": 2, "correct_count": 2, "incorrect_count": 3, "current_streak": 0, "needs_reteach": False, "last_attempted_at": _day(18.0), "next_review_at": _day(19.0)},
            "w-9": {"word_id": "w-9", "word": "word9", "mastery_level": 1, "correct_count": 1, "incorrect_count": 2, "current_streak": 0, "needs_reteach": False, "last_attempted_at": _day(19.0), "next_review_at": _day(20.0)},
        }
        attempts_map = {
            "w-1": [_mk_attempt(True, 1.0), _mk_attempt(True, 2.0)],
            "w-2": [_mk_attempt(True, 4.0), _mk_attempt(True, 5.0)],
            "w-3": [_mk_attempt(True, 17.0), _mk_attempt(True, 18.0)],
            "w-4": [_mk_attempt(True, 14.0), _mk_attempt(True, 15.0)],
            "w-5": [_mk_attempt(True, 15.0), _mk_attempt(True, 16.0)],
            "w-6": [_mk_attempt(True, 18.0), _mk_attempt(True, 19.0)],
            "w-7": [_mk_attempt(False, 16.0), _mk_attempt(False, 17.0)],
            "w-8": [_mk_attempt(False, 17.0), _mk_attempt(False, 18.0)],
            "w-9": [_mk_attempt(False, 18.0), _mk_attempt(False, 19.0)],
        }

        queue = build_warmup_queue(
            words,
            progress_map,
            attempts_map,
            config={"total_words": 6, "mix": {"challenging": 2, "developing": 2, "confident": 2}},
            now=now,
        )
        items = queue["items"]
        self.assertEqual(len(items), 6)
        # No duplicate words
        self.assertEqual(len({it["word_id"] for it in items}), 6)
        # Exact 2/2/2 mix
        self.assertEqual(queue["bucket_counts"]["confident"], 2)
        self.assertEqual(queue["bucket_counts"]["developing"], 2)
        self.assertEqual(queue["bucket_counts"]["challenging"], 2)
        # Confidence sandwich: first and last items are confident
        self.assertEqual(items[0]["bucket"], "confident")
        self.assertEqual(items[-1]["bucket"], "confident")
        # Middle items interleave challenging and developing
        middle_buckets = [it["bucket"] for it in items[1:-1]]
        self.assertEqual(middle_buckets.count("challenging"), 2)
        self.assertEqual(middle_buckets.count("developing"), 2)
        self.assertEqual(middle_buckets, ["challenging", "developing", "challenging", "developing"])
        # Longest-unreviewed confident word (w-1) comes first
        self.assertEqual(items[0]["word_id"], "w-1")

    def test_cold_start_backfill_when_all_words_are_new(self) -> None:
        words = self._make_words(15)
        queue = build_warmup_queue(words, {}, {}, now=_day(0.0))
        items = queue["items"]
        # Default session length is 12 words
        self.assertEqual(len(items), 12)
        self.assertEqual(len({it["word_id"] for it in items}), 12)
        self.assertTrue(all(it["bucket"] == "new" for it in items))
        self.assertTrue(all(it["needs_teach"] for it in items))

    def test_partial_cold_start_backfills_confident_from_developing_high_streak(self) -> None:
        words = self._make_words(6)
        now = _day(5.0)
        progress_map = {
            "w-1": {"word_id": "w-1", "word": "word1", "mastery_level": 2, "correct_count": 4, "incorrect_count": 0, "current_streak": 4, "last_attempted_at": _day(4.0), "next_review_at": _day(5.0)},
            "w-2": {"word_id": "w-2", "word": "word2", "mastery_level": 2, "correct_count": 3, "incorrect_count": 0, "current_streak": 3, "last_attempted_at": _day(4.0), "next_review_at": _day(5.0)},
            "w-3": {"word_id": "w-3", "word": "word3", "mastery_level": 1, "correct_count": 1, "incorrect_count": 0, "current_streak": 1, "last_attempted_at": _day(4.0), "next_review_at": _day(5.0)},
        }
        attempts_map = {
            "w-1": [_mk_attempt(True, 3.0), _mk_attempt(True, 4.0)],
            "w-2": [_mk_attempt(True, 3.0), _mk_attempt(True, 4.0)],
            "w-3": [_mk_attempt(True, 4.0)],
        }
        queue = build_warmup_queue(
            words,
            progress_map,
            attempts_map,
            config={"total_words": 6, "mix": {"challenging": 2, "developing": 2, "confident": 2}},
            now=now,
        )
        items = queue["items"]
        self.assertEqual(len(items), 6)
        # Highest-streak developing words (w-1, w-2) should occupy confident opener & closer slots
        self.assertEqual(items[0]["word_id"], "w-1")
        self.assertEqual(items[0]["slot_bucket"], "confident")
        self.assertEqual(items[-1]["word_id"], "w-2")
        self.assertEqual(items[-1]["slot_bucket"], "confident")

    def test_classify_word_bucket_handles_all_four_buckets(self) -> None:
        self.assertEqual(classify_word_bucket(None, {"total_attempts": 0}), "new")
        self.assertEqual(
            classify_word_bucket(
                {"mastery_level": 2, "needs_reteach": True, "correct_count": 3, "incorrect_count": 2},
                {"total_attempts": 5, "last_5_accuracy": 0.6, "trend": "steady"},
            ),
            "challenging",
        )
        self.assertEqual(
            classify_word_bucket(
                {"mastery_level": 4, "needs_reteach": False, "correct_count": 6, "incorrect_count": 1},
                {"total_attempts": 7, "last_5_accuracy": 0.8, "trend": "steady"},
            ),
            "confident",
        )
        self.assertEqual(
            classify_word_bucket(
                {"mastery_level": 2, "needs_reteach": False, "correct_count": 3, "incorrect_count": 1},
                {"total_attempts": 4, "last_5_accuracy": 0.75, "trend": "rising"},
            ),
            "developing",
        )


class SpellingDatabasePersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "spelling.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_custom_words_progress_mnemonics_and_attempts_crud(self) -> None:
        # Upsert & list custom word
        created = self.db.upsert_custom_spelling_word(
            grade_level=1,
            word_id="g1-custom-school",
            word="school",
            source="school_email:Alison Thomas",
            is_rule_exception=True,
            mnemonic={"trick_text": "S-C-H-O-O-L has two O's like eyes!", "highlight_chars": ["o", "o"]},
            example_sentence="I love going to school.",
        )
        self.assertEqual(created["word"], "school")
        self.assertTrue(created["is_rule_exception"])
        self.assertEqual(len(self.db.list_custom_spelling_words(1)), 1)

        # Progress & custom mnemonic update
        prog = self.db.upsert_spelling_progress(
            grade_level=1,
            word_id="g1-custom-school",
            word="school",
            mastery_level=1,
            correct_count=1,
            current_streak=1,
            best_streak=1,
            effort_tokens_earned=2,
        )
        self.assertEqual(prog["mastery_level"], 1)
        updated = self.db.update_custom_mnemonic(1, "g1-custom-school", "school", "My custom school trick!")
        self.assertEqual(updated["custom_mnemonic_text"], "My custom school trick!")
        self.assertEqual(self.db.get_total_effort_tokens(1), 2)

        # Add effort tokens & record attempt
        self.db.add_effort_tokens(1, "g1-custom-school", "school", 3)
        self.assertEqual(self.db.get_total_effort_tokens(1), 5)

        att = self.db.record_spelling_attempt(
            attempt_id="att-1",
            grade_level=1,
            word_id="g1-custom-school",
            word="school",
            context="warmup",
            response_mode="typing",
            submitted_text="school",
            is_correct=True,
            similarity_score=1.0,
            level_before=0,
            level_after=1,
            leveled_up=True,
            diagnostics={"hints": []},
        )
        self.assertEqual(att["attempt_id"], "att-1")
        listed = self.db.list_spelling_attempts(1, "g1-custom-school")
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["is_correct"])

    def test_spelling_lessons_lifecycle_crud(self) -> None:
        self.assertIsNone(self.db.get_active_lesson(1))
        lesson = self.db.create_lesson(1, "les_001", 1, ["w-1", "w-2", "w-3"])
        self.assertEqual(lesson["status"], "active")
        self.assertEqual(lesson["word_ids"], ["w-1", "w-2", "w-3"])
        self.assertEqual(lesson["completed_word_ids"], [])
        self.assertEqual(self.db.get_active_lesson(1)["lesson_id"], "les_001")

        # Idempotent completion of first two words
        l1 = self.db.mark_lesson_word_completed("les_001", "w-1")
        l1_dup = self.db.mark_lesson_word_completed("les_001", "w-1")
        self.assertEqual(l1["completed_word_ids"], ["w-1"])
        self.assertEqual(l1_dup["completed_word_ids"], ["w-1"])
        self.assertEqual(l1["status"], "active")

        l2 = self.db.mark_lesson_word_completed("les_001", "w-2")
        self.assertEqual(l2["status"], "active")

        # Completing last word auto-completes the lesson
        l3 = self.db.mark_lesson_word_completed("les_001", "w-3")
        self.assertEqual(l3["status"], "completed")
        self.assertIsNotNone(l3["completed_at"])
        self.assertIsNone(self.db.get_active_lesson(1))
        self.assertEqual(len(self.db.list_lessons(1)), 1)

    def test_effort_token_history_multi_day_aggregation_and_cumulative(self) -> None:
        # Empty state
        empty = self.db.get_effort_token_history(1)
        self.assertEqual(empty["total_tokens"], 0)
        self.assertEqual(empty["active_days"], 0)
        self.assertIsNone(empty["best_day"])
        self.assertEqual(empty["by_day"], [])
        self.assertEqual(empty["events"], [])

        # Record attempts across 2 distinct days (plus a 0-token attempt that must be ignored)
        d1_ts1 = _day(0.0)
        d1_ts2 = _day(0.05)
        d2_ts1 = _day(1.0)
        d1_str = local_date_from_timestamp(d1_ts1)
        d2_str = local_date_from_timestamp(d2_ts1)

        self.db.record_spelling_attempt(
            attempt_id="t1", grade_level=1, word_id="g1-sp-dog", word="dog",
            context="teaching", response_mode="typing", submitted_text="dog",
            is_correct=True, similarity_score=1.0, effort_tokens_awarded=2,
            level_before=0, level_after=1, leveled_up=True, created_at=d1_ts1, local_date=d1_str,
        )
        self.db.record_spelling_attempt(
            attempt_id="t_zero", grade_level=1, word_id="g1-sp-ship", word="ship",
            context="warmup", response_mode="typing", submitted_text="sip",
            is_correct=False, similarity_score=0.5, effort_tokens_awarded=0,
            level_before=0, level_after=0, leveled_up=False, created_at=d1_ts1 + 10, local_date=d1_str,
        )
        self.db.record_spelling_attempt(
            attempt_id="t2", grade_level=1, word_id="g1-sp-bed", word="bed",
            context="teaching", response_mode="typing", submitted_text="bed",
            is_correct=True, similarity_score=1.0, effort_tokens_awarded=3,
            level_before=0, level_after=1, leveled_up=True, created_at=d1_ts2, local_date=d1_str,
        )
        self.db.record_spelling_attempt(
            attempt_id="t3", grade_level=1, word_id="g1-sp-dog", word="dog",
            context="warmup", response_mode="typing", submitted_text="dog",
            is_correct=True, similarity_score=1.0, effort_tokens_awarded=1,
            level_before=1, level_after=1, leveled_up=False, created_at=d2_ts1, local_date=d2_str,
        )

        hist = self.db.get_effort_token_history(1)
        self.assertEqual(hist["total_tokens"], 6)
        self.assertEqual(hist["active_days"], 2)
        self.assertEqual(hist["best_day"], {"date": d1_str, "tokens": 5})
        self.assertEqual(
            hist["by_day"],
            [
                {"date": d1_str, "tokens": 5, "cumulative": 5, "attempts": 2},
                {"date": d2_str, "tokens": 1, "cumulative": 6, "attempts": 1},
            ],
        )
        self.assertEqual([e["attempt_id"] for e in hist["events"]], ["t1", "t2", "t3"])
        self.assertEqual([e["cumulative"] for e in hist["events"]], [2, 5, 6])

    def test_child_profiles_seeding_creation_and_full_data_isolation(self) -> None:
        # Default 'niklas' profile is auto-seeded
        profiles = self.db.list_profiles()
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0]["profile_id"], "niklas")
        self.assertEqual(profiles[0]["display_name"], "Niklas")
        self.assertEqual(profiles[0]["avatar"], "🦁")

        # Create second child profile (and verify duplicate-name slug uniqueness + empty validation)
        maya = self.db.create_profile("Maya", avatar="🦊", grade_level=1)
        self.assertEqual(maya["profile_id"], "maya")
        self.assertEqual(maya["avatar"], "🦊")
        maya2 = self.db.create_profile("Maya", avatar="🐼")
        self.assertNotEqual(maya2["profile_id"], "maya")
        with self.assertRaises(ValueError):
            self.db.create_profile("   ")

        # Niklas progresses 'dog' to Level 3, earns 5 tokens, and starts Lesson 1
        self.db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-dog", word="dog",
            mastery_level=3, correct_count=5, effort_tokens_earned=5, profile_id="niklas",
        )
        self.db.record_spelling_attempt(
            attempt_id="n-1", grade_level=1, word_id="g1-sp-dog", word="dog",
            context="warmup", response_mode="typing", submitted_text="dog",
            is_correct=True, similarity_score=1.0, effort_tokens_awarded=5,
            level_before=2, level_after=3, leveled_up=True, profile_id="niklas",
        )
        self.db.create_lesson(1, "les_niklas_1", 1, ["g1-sp-dog", "g1-sp-bed"], profile_id="niklas")

        # Maya starts completely fresh on the exact same word bank
        self.assertIsNone(self.db.get_spelling_progress(1, "g1-sp-dog", profile_id="maya"))
        self.assertEqual(self.db.list_spelling_progress(1, profile_id="maya"), {})
        self.assertEqual(self.db.list_spelling_attempts(1, "g1-sp-dog", profile_id="maya"), [])
        self.assertEqual(self.db.get_total_effort_tokens(1, profile_id="maya"), 0)
        self.assertEqual(self.db.get_effort_token_history(1, profile_id="maya")["total_tokens"], 0)
        self.assertIsNone(self.db.get_active_lesson(1, profile_id="maya"))

        # Maya records her own progress on 'dog' -> Level 1 without affecting Niklas
        self.db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-dog", word="dog",
            mastery_level=1, correct_count=1, effort_tokens_earned=2, profile_id="maya",
        )
        self.db.record_spelling_attempt(
            attempt_id="m-1", grade_level=1, word_id="g1-sp-dog", word="dog",
            context="teaching", response_mode="typing", submitted_text="dog",
            is_correct=True, similarity_score=1.0, effort_tokens_awarded=2,
            level_before=0, level_after=1, leveled_up=True, profile_id="maya",
        )
        self.db.create_lesson(1, "les_maya_1", 1, ["g1-sp-bed"], profile_id="maya")

        self.assertEqual(self.db.get_spelling_progress(1, "g1-sp-dog", profile_id="niklas")["mastery_level"], 3)
        self.assertEqual(self.db.get_spelling_progress(1, "g1-sp-dog", profile_id="maya")["mastery_level"], 1)
        self.assertEqual(self.db.get_effort_token_history(1, profile_id="niklas")["total_tokens"], 5)
        self.assertEqual(self.db.get_effort_token_history(1, profile_id="maya")["total_tokens"], 2)
        self.assertEqual(self.db.get_active_lesson(1, profile_id="niklas")["lesson_id"], "les_niklas_1")
        self.assertEqual(self.db.get_active_lesson(1, profile_id="maya")["lesson_id"], "les_maya_1")

        # Bulk set_profile_word_levels updates only the target profile
        count = self.db.set_profile_word_levels(
            "niklas", 1,
            [{"word_id": "g1-sp-ship", "word": "ship", "mastery_level": 4}],
            reset_existing=True,
        )
        self.assertEqual(count, 1)
        self.assertIsNone(self.db.get_spelling_progress(1, "g1-sp-dog", profile_id="niklas"))
        self.assertEqual(self.db.get_spelling_progress(1, "g1-sp-ship", profile_id="niklas")["mastery_level"], 4)
        self.assertEqual(self.db.get_spelling_progress(1, "g1-sp-dog", profile_id="maya")["mastery_level"], 1)

    def test_legacy_pre_profile_sqlite_schema_migrates_cleanly_to_niklas(self) -> None:
        legacy_path = Path(self.tmp.name) / "legacy_pre_profile.db"
        conn = sqlite3.connect(legacy_path)
        conn.executescript(
            """
            CREATE TABLE spelling_word_progress (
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
                PRIMARY KEY (grade_level, word_id)
            );
            CREATE TABLE spelling_attempts (
                attempt_id TEXT PRIMARY KEY,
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
            CREATE TABLE spelling_lessons (
                lesson_id TEXT PRIMARY KEY,
                grade_level INTEGER NOT NULL,
                lesson_number INTEGER NOT NULL,
                word_ids_json TEXT NOT NULL,
                completed_word_ids_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'active',
                created_at REAL NOT NULL,
                completed_at REAL
            );
            INSERT INTO spelling_word_progress (grade_level, word_id, word, mastery_level, correct_count, effort_tokens_earned)
            VALUES (1, 'g1-sp-their', 'their', 4, 7, 12);
            INSERT INTO spelling_attempts (
                attempt_id, grade_level, word_id, word, context, response_mode, submitted_text,
                is_correct, similarity_score, improved_over_previous, effort_tokens_awarded,
                level_before, level_after, leveled_up, diagnostics_json, created_at, local_date
            ) VALUES (
                'legacy-att-1', 1, 'g1-sp-their', 'their', 'warmup', 'typing', 'their',
                1, 1.0, 0, 2, 3, 4, 1, '{}', 1700000000.0, '2026-06-01'
            );
            INSERT INTO spelling_lessons (lesson_id, grade_level, lesson_number, word_ids_json, completed_word_ids_json, status, created_at)
            VALUES ('legacy-les-1', 1, 1, '["g1-sp-their"]', '[]', 'active', 1700000000.0);
            """
        )
        conn.commit()
        conn.close()

        # Opening with Database triggers automatic migration
        migrated_db = Database(legacy_path)
        self.assertIsNotNone(migrated_db.get_profile("niklas"))

        # Legacy rows are preserved under 'niklas'
        prog = migrated_db.get_spelling_progress(1, "g1-sp-their", profile_id="niklas")
        self.assertIsNotNone(prog)
        self.assertEqual(prog["mastery_level"], 4)
        self.assertEqual(prog["effort_tokens_earned"], 12)
        self.assertEqual(prog["profile_id"], "niklas")

        atts = migrated_db.list_spelling_attempts(1, "g1-sp-their", profile_id="niklas")
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["attempt_id"], "legacy-att-1")

        active_les = migrated_db.get_active_lesson(1, profile_id="niklas")
        self.assertIsNotNone(active_les)
        self.assertEqual(active_les["lesson_id"], "legacy-les-1")

        # New composite PK allows another child profile on the exact same (grade_level, word_id)
        migrated_db.create_profile("Emma", avatar="🦄")
        migrated_db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-their", word="their", mastery_level=1, profile_id="emma"
        )
        self.assertEqual(migrated_db.get_spelling_progress(1, "g1-sp-their", profile_id="emma")["mastery_level"], 1)
        self.assertEqual(migrated_db.get_spelling_progress(1, "g1-sp-their", profile_id="niklas")["mastery_level"], 4)

    def test_override_spelling_attempt_correct_updates_row_and_merges_diagnostics(self) -> None:
        self.db.record_spelling_attempt(
            attempt_id="ovr-1",
            grade_level=1,
            word_id="g1-sp-chop",
            word="chop",
            context="warmup",
            response_mode="paper_photo",
            submitted_text="choq",
            is_correct=False,
            similarity_score=0.75,
            effort_tokens_awarded=0,
            level_before=0,
            level_after=0,
            leveled_up=False,
            diagnostics={"evaluator_mode": "gemini"},
            profile_id="niklas",
        )
        orig = self.db.get_spelling_attempt("ovr-1")
        self.assertIsNotNone(orig)
        self.assertFalse(orig["is_correct"])

        updated = self.db.override_spelling_attempt_correct(
            "ovr-1",
            new_level_after=1,
            leveled_up=True,
            effort_tokens_awarded=2,
            diagnostics={"override_reason": "parent_photo_override"},
        )
        self.assertIsNotNone(updated)
        self.assertTrue(updated["is_correct"])
        self.assertEqual(updated["level_after"], 1)
        self.assertTrue(updated["leveled_up"])
        self.assertEqual(updated["effort_tokens_awarded"], 2)
        self.assertTrue(updated["diagnostics"]["parent_override"])
        self.assertEqual(updated["diagnostics"]["evaluator_mode"], "gemini")
        self.assertEqual(updated["diagnostics"]["override_reason"], "parent_photo_override")
        self.assertIsNone(self.db.override_spelling_attempt_correct("missing-id", new_level_after=1, leveled_up=True, effort_tokens_awarded=1))

    def test_redeem_effort_tokens_balance_validation_history_and_profile_isolation(self) -> None:
        self.db.create_profile("Maya", avatar="🦊")
        # Niklas earns 10 tokens; Maya earns 4 tokens
        self.db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-bag", word="bag",
            mastery_level=2, correct_count=3, effort_tokens_earned=10, profile_id="niklas",
        )
        self.db.upsert_spelling_progress(
            grade_level=1, word_id="g1-sp-bag", word="bag",
            mastery_level=1, correct_count=1, effort_tokens_earned=4, profile_id="maya",
        )
        self.assertEqual(self.db.get_total_effort_tokens(1, profile_id="niklas"), 10)
        self.assertEqual(self.db.get_total_effort_tokens(1, profile_id="maya"), 4)

        # Invalid <= 0 and overspend raise ValueError
        with self.assertRaises(ValueError):
            self.db.redeem_effort_tokens(1, 0, note="Zero", profile_id="niklas")
        with self.assertRaises(ValueError):
            self.db.redeem_effort_tokens(1, -3, note="Neg", profile_id="niklas")
        with self.assertRaises(ValueError):
            self.db.redeem_effort_tokens(1, 11, note="Too many", profile_id="niklas")

        # Niklas redeems 6 tokens -> balance drops to 4, Maya stays at 4
        res = self.db.redeem_effort_tokens(1, 6, note="Ice cream", profile_id="niklas")
        self.assertEqual(res["balance_before"], 10)
        self.assertEqual(res["balance_after"], 4)
        self.assertEqual(res["total_earned"], 10)
        self.assertEqual(res["total_spent"], 6)
        self.assertTrue(res["redemption"]["redemption_id"].startswith("rdm_"))
        self.assertEqual(res["redemption"]["note"], "Ice cream")
        self.assertEqual(self.db.get_total_effort_tokens(1, profile_id="niklas"), 4)
        self.assertEqual(self.db.get_total_redeemed_tokens(1, profile_id="niklas"), 6)
        self.assertEqual(self.db.get_total_effort_tokens(1, profile_id="maya"), 4)
        self.assertEqual(self.db.get_total_redeemed_tokens(1, profile_id="maya"), 0)

        # History includes total_earned, total_spent, total_tokens (spendable balance), and redemptions
        hist_n = self.db.get_effort_token_history(1, profile_id="niklas")
        self.assertEqual(hist_n["total_earned"], 10)
        self.assertEqual(hist_n["total_spent"], 6)
        self.assertEqual(hist_n["total_tokens"], 4)
        self.assertEqual(len(hist_n["redemptions"]), 1)
        self.assertEqual(hist_n["redemptions"][0]["tokens_spent"], 6)
        self.assertEqual(hist_n["redemptions"][0]["note"], "Ice cream")

        hist_m = self.db.get_effort_token_history(1, profile_id="maya")
        self.assertEqual(hist_m["total_earned"], 4)
        self.assertEqual(hist_m["total_spent"], 0)
        self.assertEqual(hist_m["total_tokens"], 4)
        self.assertEqual(hist_m["redemptions"], [])


class LessonSelectionAndRepracticeScoreTests(unittest.TestCase):
    def test_sort_words_simplest_first_and_select_next_lesson_words(self) -> None:
        words = [
            {"word_id": "w-stretch", "word": "because", "difficulty": "stretch"},
            {"word_id": "w-std-long", "word": "their", "difficulty": "standard"},
            {"word_id": "w-easy-4", "word": "ship", "difficulty": "easier"},
            {"word_id": "w-easy-3b", "word": "dog", "difficulty": "easier"},
            {"word_id": "w-easy-3a", "word": "bed", "difficulty": "easier"},
            {"word_id": "w-std-4", "word": "said", "difficulty": "standard"},
        ]
        ordered = sort_words_simplest_first(words)
        # easier (3-letter in curriculum order, then 4-letter), then standard (4 then 5), then stretch
        self.assertEqual(
            [w["word_id"] for w in ordered],
            ["w-easy-3b", "w-easy-3a", "w-easy-4", "w-std-4", "w-std-long", "w-stretch"],
        )

        # Started words (mastery_level >= 1) are skipped by select_next_lesson_words
        progress_map = {"w-easy-3b": {"word_id": "w-easy-3b", "mastery_level": 1}}
        selected = select_next_lesson_words(words, progress_map, lesson_size=3)
        self.assertEqual([w["word_id"] for w in selected], ["w-easy-3a", "w-easy-4", "w-std-4"])

        # Grade 1 curriculum selects 10 simplest unstarted words (starting with Week 2 easiest words)
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        lesson1 = select_next_lesson_words(bundle.spelling_words(), {}, lesson_size=10)
        self.assertEqual(len(lesson1), 10)
        self.assertEqual(lesson1[0]["difficulty"], "easier")
        self.assertEqual(len(lesson1[0]["word"]), 2)
        self.assertEqual(lesson1[0]["school_week"], 2)

    def test_teacher_school_week_ordering_and_curriculum_metadata(self) -> None:
        # 1. Explicit school_week ASC -> week_order ASC precedes words without school_week
        sample = [
            {"word_id": "w-extra", "word": "at", "difficulty": "easier", "school_week": None, "week_order": None},
            {"word_id": "w-w10-2", "word": "neck", "difficulty": "standard", "school_week": 10, "week_order": 2},
            {"word_id": "w-w7-1", "word": "thin", "difficulty": "standard", "school_week": 7, "week_order": 1},
            {"word_id": "w-w10-1", "word": "sick", "difficulty": "standard", "school_week": 10, "week_order": 1},
            {"word_id": "w-w2-1", "word": "go", "difficulty": "easier", "school_week": 2, "week_order": 1},
        ]
        ordered = sort_words_simplest_first(sample)
        self.assertEqual(
            [w["word_id"] for w in ordered],
            ["w-w2-1", "w-w7-1", "w-w10-1", "w-w10-2", "w-extra"],
        )

        # select_next_lesson_words respects teacher order while skipping started words
        selected = select_next_lesson_words(
            sample,
            {"w-w2-1": {"word_id": "w-w2-1", "mastery_level": 5}},
            lesson_size=3,
        )
        self.assertEqual([w["word_id"] for w in selected], ["w-w7-1", "w-w10-1", "w-w10-2"])

        # 2. All 278 Grade 1 curriculum words (Units 1-14 + upcoming Units 15-25 + 6 extras) have valid metadata
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        all_words = bundle.spelling_words()
        self.assertEqual(len(all_words), 278)
        self.assertEqual(len({w["word_id"] for w in all_words}), 278)
        dated = [w for w in all_words if w.get("school_week") is not None]
        undated = [w for w in all_words if w.get("school_week") is None]
        self.assertEqual(len(dated), 272)
        self.assertEqual(len(undated), 6)
        upcoming = [w for w in dated if w["school_week"] >= 19]
        self.assertEqual(len(upcoming), 126)
        self.assertEqual(sorted({w["school_week"] for w in upcoming}), list(range(19, 30)))
        for w in dated:
            self.assertIsInstance(w["school_week"], int)
            self.assertGreaterEqual(w["school_week"], 2)
            self.assertLessEqual(w["school_week"], 29)
            self.assertIsInstance(w["week_order"], int)
            self.assertTrue(w.get("unit_name"))
        # Confirm file is stored monotonically in (school_week, week_order) order
        keys = [(w["school_week"], w["week_order"]) for w in dated]
        self.assertEqual(keys, sorted(keys))

    def test_list_curriculum_units_and_build_target_practice_queue(self) -> None:
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        all_words = bundle.spelling_words()
        now = _day(20.0)

        # Put one Week 10 word on Level 4 and another on Level 1 (just attempted -> would be on cooldown in Daily Practice)
        progress_map = {
            "g1-sp-sick": {"word_id": "g1-sp-sick", "word": "sick", "mastery_level": 4, "last_attempted_at": now - 60},
            "g1-sp-neck": {"word_id": "g1-sp-neck", "word": "neck", "mastery_level": 1, "last_attempted_at": now - 60},
        }
        units = list_curriculum_units(all_words, progress_map)
        self.assertEqual(len(units), 26)
        self.assertEqual(units[0]["school_week"], 2)
        self.assertIsNone(units[-1]["school_week"])  # Undated Drive extras last
        for u in units:
            self.assertTrue(str(u.get("rule_summary") or "").strip(), f"Missing rule_summary on {u['unit_name']}")
            self.assertTrue(str(u.get("background") or "").strip(), f"Missing background on {u['unit_name']}")
            self.assertIsInstance(u.get("parent_steps"), list, f"parent_steps must be list on {u['unit_name']}")
            self.assertGreaterEqual(len(u["parent_steps"]), 2, f"Need >=2 parent_steps on {u['unit_name']}")
            self.assertTrue(all(str(s).strip() for s in u["parent_steps"]), f"Blank parent_step on {u['unit_name']}")
            self.assertTrue(str(u.get("watch_out_for") or "").strip(), f"Missing watch_out_for on {u['unit_name']}")

        w10_unit = next(u for u in units if u["school_week"] == 10)
        self.assertEqual(w10_unit["practiced_count"], 2)
        self.assertEqual(w10_unit["level_counts"][4], 1)
        self.assertEqual(w10_unit["level_counts"][1], 1)
        self.assertTrue(len(w10_unit["sample_words"]) >= 5)

        # Target Practice by unit_name returns all Week 10 words, ignoring cooldowns,
        # and moves the first eligible voice_spelling word (seeded L1 'neck') to index 0
        q = build_target_practice_queue(
            all_words, progress_map, {}, unit_name=w10_unit["unit_name"], now=now
        )
        self.assertEqual(q["mode"], "target_practice")
        self.assertFalse(q["all_in_cooldown"])
        self.assertEqual(q["total_words"], w10_unit["total_words"])
        self.assertEqual(q["items"][0]["word"], "neck")
        self.assertEqual(q["items"][0]["input_policy"]["recommended_mode"], "voice_spelling")
        # Level 4 word ('sick') still enforces handwriting_only
        sick_item = next(it for it in q["items"] if it["word"] == "sick")
        self.assertTrue(sick_item["input_policy"]["handwriting_only"])
        self.assertEqual(sick_item["input_policy"]["recommended_mode"], "paper_photo")

    def test_evaluate_spoken_spelling_mock_scenarios_and_rate_limit_error(self) -> None:
        bundle = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
        ev = HandwritingEvaluator(curriculum=bundle, default_mode="mock")
        fake_audio = b"RIFF\x24\x00\x00\x00WAVEfmt "

        ok = ev.evaluate_spoken_spelling(
            audio_bytes=fake_audio, mime_type="audio/webm", target_word="their", mode="mock", mock_scenario="perfect"
        )
        self.assertTrue(ok["is_answer_correct"])
        self.assertEqual(ok["spelled_letters"], "their")
        self.assertFalse(ok["said_whole_word_only"])

        bad = ev.evaluate_spoken_spelling(
            audio_bytes=fake_audio, mime_type="audio/webm", target_word="their", mode="mock", mock_scenario="incorrect"
        )
        self.assertFalse(bad["is_answer_correct"])
        self.assertNotEqual(bad["spelled_letters"], "their")

        whole = ev.evaluate_spoken_spelling(
            audio_bytes=fake_audio, mime_type="audio/webm", target_word="their", mode="mock", mock_scenario="whole_word"
        )
        self.assertTrue(whole["said_whole_word_only"])

        with self.assertRaises(VisionRateLimitError):
            ev.evaluate_spoken_spelling(
                audio_bytes=fake_audio, mime_type="audio/webm", target_word="their", mode="mock", mock_scenario="rate_limit"
            )

    def test_repractice_score_cooldown_tier_weights_overdue_struggle_and_near_level_up(self) -> None:
        now = _day(10.0)

        # Level 0 (not started) -> ineligible
        res0 = compute_repractice_score(None, compute_timeline_stats([], now=now), now=now)
        self.assertFalse(res0["eligible"])
        self.assertEqual(res0["reason"], "not_started")

        # Hard cooldown block: Level 1 has 2h cooldown; attempted 30 min ago -> blocked
        att_recent = [_mk_attempt(True, 10.0 - (0.5 / 24.0))]
        prog_cool = {
            "word_id": "w-1",
            "mastery_level": 1,
            "current_streak": 1,
            "last_attempted_at": _day(10.0 - (0.5 / 24.0)),
            "needs_reteach": False,
        }
        res_cool = compute_repractice_score(
            prog_cool, compute_timeline_stats(att_recent, now=now, mastery_level=1), now=now, recent_attempts_asc=att_recent
        )
        self.assertFalse(res_cool["eligible"])
        self.assertTrue(res_cool["blocked_by_cooldown"])
        self.assertGreater(res_cool["cooldown_remaining_seconds"], 5000)

        # After cooldown expires (3h > 2h): eligible, tier_weight=25, near_level_up=10 (needs 1 more streak for L2)
        att_ready = [_mk_attempt(True, 10.0 - (3.0 / 24.0))]
        prog_ready = {
            "word_id": "w-1",
            "mastery_level": 1,
            "current_streak": 1,
            "last_attempted_at": _day(10.0 - (3.0 / 24.0)),
            "needs_reteach": False,
        }
        res_ready = compute_repractice_score(
            prog_ready, compute_timeline_stats(att_ready, now=now, mastery_level=1), now=now, recent_attempts_asc=att_ready
        )
        self.assertTrue(res_ready["eligible"])
        self.assertFalse(res_ready["blocked_by_cooldown"])
        self.assertEqual(res_ready["score_components"]["tier_weight"], 25.0)
        self.assertEqual(res_ready["score_components"]["near_level_up"], 10.0)

        # Tier weight drops at higher levels (L1=25 > L5=6) and struggle/overdue boost score strongly
        att_struggle = [_mk_attempt(False, 5.0), _mk_attempt(False, 6.0)]
        prog_struggle = {
            "word_id": "w-str",
            "mastery_level": 1,
            "current_streak": 0,
            "last_attempted_at": _day(6.0),
            "needs_reteach": True,
        }
        res_struggle = compute_repractice_score(
            prog_struggle, compute_timeline_stats(att_struggle, now=now, mastery_level=1), now=now, recent_attempts_asc=att_struggle
        )
        att_mastered = [_mk_attempt(True, 7.0), _mk_attempt(True, 7.5)]
        prog_mastered = {
            "word_id": "w-m",
            "mastery_level": 5,
            "current_streak": 5,
            "last_attempted_at": _day(7.5),
            "needs_reteach": False,
        }
        res_mastered = compute_repractice_score(
            prog_mastered, compute_timeline_stats(att_mastered, now=now, mastery_level=5), now=now, recent_attempts_asc=att_mastered
        )
        self.assertEqual(res_mastered["score_components"]["tier_weight"], 6.0)
        self.assertGreater(res_struggle["score_components"]["struggle"], 20.0)
        self.assertGreater(res_struggle["score_components"]["overdue"], 25.0)
        self.assertGreater(res_struggle["repractice_score"], res_mastered["repractice_score"] + 40.0)

    def test_build_practice_queue_cold_start_cooldown_block_and_top_score_ordering(self) -> None:
        words = [
            {"word_id": "w-hard", "word": "because", "difficulty": "stretch"},
            {"word_id": "w-easy1", "word": "bed", "difficulty": "easier"},
            {"word_id": "w-easy2", "word": "dog", "difficulty": "easier"},
            {"word_id": "w-std", "word": "their", "difficulty": "standard"},
        ]
        now = _day(20.0)

        # 1. Cold start (0 practiced words) -> simplest Level 0 words first
        cold = build_practice_queue(words, {}, {}, config={"total_words": 2}, now=now)
        self.assertTrue(cold["cold_start_simplest"])
        self.assertFalse(cold["all_in_cooldown"])
        self.assertEqual([it["word_id"] for it in cold["items"]], ["w-easy1", "w-easy2"])

        # 2. All practiced words on cooldown -> all_in_cooldown=True, items=[], earliest next_available_at
        prog_cool = {
            "w-easy1": {"word_id": "w-easy1", "word": "bed", "mastery_level": 1, "current_streak": 1, "last_attempted_at": _day(20.0 - 0.5 / 24.0)},
            "w-easy2": {"word_id": "w-easy2", "word": "dog", "mastery_level": 2, "current_streak": 2, "last_attempted_at": _day(20.0 - 1.0 / 24.0)},
        }
        att_cool = {
            "w-easy1": [_mk_attempt(True, 20.0 - 0.5 / 24.0)],
            "w-easy2": [_mk_attempt(True, 20.0 - 1.0 / 24.0)],
        }
        blocked = build_practice_queue(words, prog_cool, att_cool, now=now)
        self.assertTrue(blocked["all_in_cooldown"])
        self.assertEqual(blocked["items"], [])
        self.assertIsNotNone(blocked["next_available_at"])
        self.assertGreater(blocked["cooldown_remaining_seconds"], 0)

        # 3. ignore_cooldown=True overrides cooldown block
        overridden = build_practice_queue(words, prog_cool, att_cool, now=now, ignore_cooldown=True)
        self.assertFalse(overridden["all_in_cooldown"])
        self.assertEqual(len(overridden["items"]), 2)

        # 4. Top-score ordering when ready (overdue struggling L1 beats fresh L5)
        prog_ready = {
            "w-easy1": {"word_id": "w-easy1", "word": "bed", "mastery_level": 5, "current_streak": 6, "last_attempted_at": _day(17.0), "needs_reteach": False},
            "w-std": {"word_id": "w-std", "word": "their", "mastery_level": 1, "current_streak": 0, "last_attempted_at": _day(15.0), "needs_reteach": True},
        }
        att_ready = {
            "w-easy1": [_mk_attempt(True, 15.0), _mk_attempt(True, 17.0)],
            "w-std": [_mk_attempt(False, 14.0), _mk_attempt(False, 15.0)],
        }
        ranked = build_practice_queue(words, prog_ready, att_ready, now=now)
        self.assertFalse(ranked["all_in_cooldown"])
        self.assertEqual(len(ranked["items"]), 2)
        scores = {it["word_id"]: it["repractice_score"] for it in ranked["items"]}
        self.assertGreater(scores["w-std"], scores["w-easy1"])
        self.assertIn("score_components", ranked["items"][0])

    def test_handwriting_first_input_policy_levels_0_to_5_and_ratio_cap(self) -> None:
        self.assertEqual(DEFAULT_INPUT_POLICY_CONFIG["handwriting_only_min_level"], 4)

        def _att(mode: str, day_off: float) -> dict:
            a = _mk_attempt(True, day_off)
            a["response_mode"] = mode
            return a

        # Level 4 and 5 are ALWAYS handwriting-only regardless of attempt history (locks BOTH typing and voice)
        for lvl in (4, 5):
            for hist in ([], [_att("paper_photo", 0.0), _att("paper_photo", 1.0)]):
                p = determine_input_policy(lvl, hist)
                self.assertTrue(p["handwriting_only"])
                self.assertFalse(p["typing_allowed"])
                self.assertFalse(p["voice_allowed"])
                self.assertEqual(p["recommended_mode"], "paper_photo")
                self.assertEqual(p["allowed_modes"], ["paper_photo"])
                self.assertEqual(p["reason"], "level_4_5_handwriting_only")

        # Level 0: brand-new word (0 paper reps) MUST start with paper_photo
        p0 = determine_input_policy(0, [])
        self.assertFalse(p0["handwriting_only"])
        self.assertFalse(p0["typing_allowed"])
        self.assertFalse(p0["voice_allowed"])
        self.assertEqual(p0["recommended_mode"], "paper_photo")

        # Seeded Levels 1-3 (0 digital attempts yet) are eligible for a voice_spelling turn
        for seeded_lvl in (1, 2, 3):
            p_seeded = determine_input_policy(seeded_lvl, [])
            self.assertFalse(p_seeded["handwriting_only"])
            self.assertFalse(p_seeded["typing_allowed"])
            self.assertTrue(p_seeded["voice_allowed"])
            self.assertEqual(p_seeded["recommended_mode"], "voice_spelling")
            self.assertEqual(p_seeded["allowed_modes"], ["paper_photo", "voice_spelling"])
            self.assertEqual(p_seeded["reason"], "voice_turn_allowed")

        # After 1 paper rep: (0+1)/(1+1) = 0.50 > 0.40 -> still paper_photo
        p1 = determine_input_policy(1, [_att("paper_photo", 0.0)])
        self.assertFalse(p1["typing_allowed"])
        self.assertFalse(p1["voice_allowed"])
        self.assertEqual(p1["recommended_mode"], "paper_photo")

        # After 2 paper reps: (0+1)/(2+1) = 0.333 <= 0.40 -> vocal spelling turn allowed (typing kept as fallback only)!
        p2 = determine_input_policy(2, [_att("paper_photo", 0.0), _att("paper_photo", 1.0)])
        self.assertFalse(p2["typing_allowed"])
        self.assertTrue(p2["voice_allowed"])
        self.assertEqual(p2["recommended_mode"], "voice_spelling")
        self.assertEqual(p2["allowed_modes"], ["paper_photo", "voice_spelling"])
        self.assertEqual(p2["reason"], "voice_turn_allowed")

        # Never allow two consecutive non-paper turns (whether typing OR voice_spelling)
        for non_paper_mode in ("typing", "voice_spelling"):
            p_consec = determine_input_policy(
                2,
                [_att("paper_photo", 0.0), _att("paper_photo", 1.0), _att("paper_photo", 2.0), _att(non_paper_mode, 3.0)],
            )
            self.assertFalse(p_consec["typing_allowed"])
            self.assertFalse(p_consec["voice_allowed"])
            self.assertEqual(p_consec["recommended_mode"], "paper_photo")

        # Typing + voice_spelling count together toward the 40% cap: 2 paper + 1 typing + 1 voice -> (2+1)/5 = 60% > 40%
        p_cap = determine_input_policy(
            2,
            [_att("paper_photo", 0.0), _att("typing", 1.0), _att("paper_photo", 2.0), _att("voice_spelling", 3.0), _att("paper_photo", 4.0)],
        )
        self.assertEqual(p_cap["non_paper_attempts"], 2)
        self.assertFalse(p_cap["typing_allowed"])
        self.assertFalse(p_cap["voice_allowed"])

        # force_paper=True forces paper_photo even when typing would be eligible
        p_forced = determine_input_policy(
            2, [_att("paper_photo", 0.0), _att("paper_photo", 1.0)], force_paper=True
        )
        self.assertFalse(p_forced["typing_allowed"])
        self.assertFalse(p_forced["voice_allowed"])
        self.assertEqual(p_forced["recommended_mode"], "paper_photo")

    def test_practice_queue_enforces_session_typing_cap_and_locks_level_4_5(self) -> None:
        now = _day(20.0)
        words = [{"word_id": f"w-{i}", "word": f"word{i}", "difficulty": "standard"} for i in range(1, 7)]
        progress_map = {}
        attempts_map = {}
        for i in range(1, 7):
            wid = f"w-{i}"
            # w-1..w-4 are Level 1-2 with 2 paper reps each (all individually eligible for typing)
            # w-5..w-6 are Level 4-5 (strictly handwriting-only)
            lvl = 2 if i <= 4 else (4 if i == 5 else 5)
            progress_map[wid] = {
                "word_id": wid,
                "word": f"word{i}",
                "mastery_level": lvl,
                "current_streak": 2,
                "last_attempted_at": _day(10.0),
                "needs_reteach": False,
            }
            a1 = _mk_attempt(True, 8.0)
            a1["response_mode"] = "paper_photo"
            a2 = _mk_attempt(True, 10.0)
            a2["response_mode"] = "paper_photo"
            attempts_map[wid] = [a1, a2]

        q = build_practice_queue(words, progress_map, attempts_map, config={"total_words": 6}, now=now)
        self.assertEqual(len(q["items"]), 6)
        voice_items = [it for it in q["items"] if it["input_policy"]["recommended_mode"] == "voice_spelling"]
        # Max round(6 * 0.35) = 2 vocal spelling items (<= 40%), 0 typing items
        self.assertLessEqual(len(voice_items), 2)
        self.assertGreaterEqual(len(voice_items), 1)
        # Practice opens with a voice_spelling word at index 0 when eligible Level 1-3 words are present
        self.assertEqual(q["items"][0]["input_policy"]["recommended_mode"], "voice_spelling")
        self.assertEqual([it for it in q["items"] if it["input_policy"]["recommended_mode"] == "typing"], [])
        # Level 4 & 5 items are NEVER assigned voice or typing
        for it in q["items"]:
            if it["mastery_level"] >= 4:
                self.assertTrue(it["input_policy"]["handwriting_only"])
                self.assertFalse(it["input_policy"]["voice_allowed"])
                self.assertEqual(it["input_policy"]["recommended_mode"], "paper_photo")

        # Seeded Level 1-3 words (0 digital attempts) also start Practice with voice_spelling at index 0,
        # while Level 4-5 stay strictly paper_photo only
        q_seeded = build_practice_queue(words, progress_map, {}, config={"total_words": 6}, now=now)
        self.assertEqual(len(q_seeded["items"]), 6)
        self.assertEqual(q_seeded["items"][0]["input_policy"]["recommended_mode"], "voice_spelling")
        self.assertLessEqual(q_seeded["items"][0]["mastery_level"], 3)
        for it in q_seeded["items"]:
            if it["mastery_level"] >= 4:
                self.assertTrue(it["input_policy"]["handwriting_only"])
                self.assertFalse(it["input_policy"]["voice_allowed"])
                self.assertEqual(it["input_policy"]["recommended_mode"], "paper_photo")


if __name__ == "__main__":
    unittest.main()
