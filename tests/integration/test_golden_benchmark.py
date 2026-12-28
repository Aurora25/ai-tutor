"""Validates golden handwriting fixtures and runs live vision assertions when RUN_LIVE_VISION_BENCHMARK=1."""

from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

from src.core.curriculum_loader import load_curriculum


ROOT_DIR = Path(__file__).resolve().parent.parent.parent
BENCHMARK_SCRIPT = ROOT_DIR / "tests" / "golden-handwriting-fixtures" / "run_benchmark.py"


def _load_benchmark_module():
    spec = importlib.util.spec_from_file_location("golden_benchmark_runner", BENCHMARK_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class GoldenHandwritingFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bench = _load_benchmark_module()
        self.manifest = self.bench.load_manifest()
        self.curriculum = load_curriculum(ROOT_DIR / "curriculum", grade_level=1)

    def test_all_golden_fixture_images_and_exercises_exist(self) -> None:
        cases = self.manifest.get("cases") or []
        self.assertGreaterEqual(len(cases), 4)
        for case in cases:
            img_path = BENCHMARK_SCRIPT.parent / case["image_file"]
            self.assertTrue(img_path.is_file(), f"Missing golden fixture image: {img_path}")
            self.assertGreater(img_path.stat().st_size, 1000, f"Image too small: {img_path}")
            exercise = self.bench.resolve_case_exercise(case, self.curriculum)
            self.assertIn("prompt_text", exercise)

    def test_assertion_evaluator_catches_offtopic_false_positive_and_reversals(self) -> None:
        # Off-topic math case must FAIL if model marks it correct
        offtopic_case = self.manifest["cases"][0]
        bad_eval = {
            "image_quality": "clear",
            "transcribed_work": "12",
            "is_answer_correct": True,
            "completeness_ok": True,
            "detected_reversals": [],
        }
        failures = self.bench.evaluate_assertions(offtopic_case["assertions"], bad_eval)
        self.assertEqual(len(failures), 2)

        good_eval = {
            "image_quality": "clear",
            "transcribed_work": "This sick neck pick...",
            "is_answer_correct": False,
            "completeness_ok": False,
            "detected_reversals": [],
        }
        self.assertEqual(self.bench.evaluate_assertions(offtopic_case["assertions"], good_eval), [])

    @unittest.skipUnless(
        os.environ.get("RUN_LIVE_VISION_BENCHMARK") == "1",
        "Set RUN_LIVE_VISION_BENCHMARK=1 (and optionally BENCHMARK_MODE=local_ollama|gemini) to run live Vision AI assertions.",
    )
    def test_live_vision_benchmark_passes_all_golden_cases(self) -> None:
        mode = os.environ.get("BENCHMARK_MODE", "local_ollama")
        model = os.environ.get("BENCHMARK_MODEL") or None
        outcomes = self.bench.run_benchmark(mode=mode, model_override=model)
        self.bench.print_report(outcomes)
        failed = [o for o in outcomes if not o.passed]
        self.assertEqual(
            failed,
            [],
            f"{len(failed)}/{len(outcomes)} golden handwriting cases failed under {mode} ({model or 'default'}).",
        )


if __name__ == "__main__":
    unittest.main()
