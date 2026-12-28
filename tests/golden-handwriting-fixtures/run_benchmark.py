"""Golden Handwriting Benchmark Runner — compares Local Ollama and/or Gemini Vision on real Grade 1 photos."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.core.curriculum_loader import CurriculumBundle, load_curriculum
from src.vision.handwriting_evaluator import (
    HandwritingEvaluator,
    VisionEvaluationError,
    load_dotenv_file,
)


FIXTURES_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"


@dataclass
class CaseOutcome:
    case_id: str
    passed: bool
    failures: list[str]
    duration_ms: int
    model_name: str
    mode: str
    evaluation: dict[str, Any] | None = None
    error: str | None = None


def load_manifest(manifest_path: Path = MANIFEST_PATH) -> dict[str, Any]:
    with manifest_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_case_exercise(case: dict[str, Any], curriculum: CurriculumBundle) -> dict[str, Any]:
    if "custom_exercise" in case:
        return case["custom_exercise"]
    ex_id = case["exercise_id"]
    if ex_id not in curriculum.exercises_by_id:
        raise KeyError(f"Golden case '{case['case_id']}' references unknown exercise_id '{ex_id}'")
    return curriculum.exercises_by_id[ex_id]


def evaluate_assertions(assertions: dict[str, Any], evaluation: dict[str, Any]) -> list[str]:
    """Return a list of assertion failure strings (empty list means PASS)."""
    failures: list[str] = []

    if "image_quality" in assertions:
        if evaluation.get("image_quality") != assertions["image_quality"]:
            failures.append(
                f"image_quality: expected {assertions['image_quality']!r}, got {evaluation.get('image_quality')!r}"
            )

    if "is_answer_correct" in assertions:
        if bool(evaluation.get("is_answer_correct")) is not bool(assertions["is_answer_correct"]):
            failures.append(
                f"is_answer_correct: expected {assertions['is_answer_correct']}, got {evaluation.get('is_answer_correct')}"
            )

    if "completeness_ok" in assertions:
        if bool(evaluation.get("completeness_ok")) is not bool(assertions["completeness_ok"]):
            failures.append(
                f"completeness_ok: expected {assertions['completeness_ok']}, got {evaluation.get('completeness_ok')}"
            )

    if "needs_remediation" in assertions:
        if bool(evaluation.get("needs_remediation")) is not bool(assertions["needs_remediation"]):
            failures.append(
                f"needs_remediation: expected {assertions['needs_remediation']}, got {evaluation.get('needs_remediation')}"
            )

    transcript_lower = str(evaluation.get("transcribed_work") or "").lower()
    for needle in assertions.get("transcript_contains") or []:
        if needle.lower() not in transcript_lower:
            failures.append(
                f"transcribed_work missing {needle!r} (got: {evaluation.get('transcribed_work')!r})"
            )

    detected_chars = {
        str(r.get("character", "")).lower()
        for r in (evaluation.get("detected_reversals") or [])
        if isinstance(r, dict)
    }
    for req_char in assertions.get("expected_reversals") or []:
        if req_char.lower() not in detected_chars:
            failures.append(
                f"expected reversal {req_char!r} not detected (detected: {sorted(detected_chars)})"
            )
    for bad_char in assertions.get("forbid_reversals") or []:
        if bad_char.lower() in detected_chars:
            failures.append(
                f"false-positive reversal {bad_char!r} flagged (detected: {sorted(detected_chars)})"
            )

    return failures


def run_benchmark(
    *,
    mode: str,
    model_override: str | None = None,
    case_filter: str | None = None,
    manifest_path: Path = MANIFEST_PATH,
) -> list[CaseOutcome]:
    load_dotenv_file(ROOT_DIR / ".env")
    curriculum = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)
    evaluator = HandwritingEvaluator(curriculum=curriculum, default_mode=mode)
    manifest = load_manifest(manifest_path)

    outcomes: list[CaseOutcome] = []
    for case in manifest.get("cases", []):
        if case_filter and case_filter not in case["case_id"]:
            continue

        img_path = manifest_path.parent / case["image_file"]
        mime_type, _ = mimetypes.guess_type(str(img_path))
        exercise = resolve_case_exercise(case, curriculum)

        try:
            res = evaluator.evaluate(
                image_bytes=img_path.read_bytes(),
                mime_type=mime_type or "image/jpeg",
                exercise=exercise,
                mode=mode,
                model_override=model_override,
            )
            failures = evaluate_assertions(case.get("assertions") or {}, res.evaluation)
            outcomes.append(
                CaseOutcome(
                    case_id=case["case_id"],
                    passed=len(failures) == 0,
                    failures=failures,
                    duration_ms=res.duration_ms,
                    model_name=res.model_name,
                    mode=res.evaluator_mode,
                    evaluation=res.evaluation,
                )
            )
        except VisionEvaluationError as exc:
            outcomes.append(
                CaseOutcome(
                    case_id=case["case_id"],
                    passed=False,
                    failures=[str(exc)],
                    duration_ms=0,
                    model_name=model_override or mode,
                    mode=mode,
                    error=str(exc),
                )
            )

    return outcomes


def print_report(outcomes: list[CaseOutcome]) -> int:
    passed = sum(1 for o in outcomes if o.passed)
    total = len(outcomes)
    print("=" * 72)
    print(f" Golden Handwriting Benchmark Results: {passed}/{total} PASSED")
    print("=" * 72)
    for o in outcomes:
        badge = "PASS" if o.passed else "FAIL"
        secs = f"{o.duration_ms / 1000:.2f}s" if o.duration_ms else "--"
        print(f"[{badge}] {o.case_id} ({o.mode} / {o.model_name}, {secs})")
        if o.evaluation:
            ev = o.evaluation
            print(
                f"       correct={ev['is_answer_correct']} complete={ev['completeness_ok']} "
                f"quality={ev['image_quality']} reversals={[r['character'] for r in ev['detected_reversals']]}"
            )
            print(f"       transcribed: {ev['transcribed_work'][:110]}")
            print(f"       feedback   : {ev['encouraging_feedback'][:110]}")
        for f in o.failures:
            print(f"       -> FAILURE: {f}")
    print("=" * 72)
    return 0 if passed == total and total > 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Golden Handwriting Benchmark against Local Ollama or Gemini.")
    parser.add_argument(
        "--mode",
        choices=["gemini", "local_ollama", "mock"],
        default="gemini",
        help="Evaluator backend to benchmark (default: gemini)",
    )
    parser.add_argument("--model", default=None, help="Optional model override (e.g. gemini-3.1-flash-lite, gemini-3.5-flash-lite, gemini-4-hydrogen)")
    parser.add_argument("--filter", default=None, help="Substring filter on case_id")
    args = parser.parse_args()

    outcomes = run_benchmark(mode=args.mode, model_override=args.model, case_filter=args.filter)
    return print_report(outcomes)


if __name__ == "__main__":
    raise SystemExit(main())
