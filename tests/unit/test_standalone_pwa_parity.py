"""Unit & build tests for the Standalone Offline-First PWA runtime and static builder."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.core import spelling_engine

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
STANDALONE_DIR = ROOT_DIR / "src" / "ui" / "static" / "standalone"
BUILD_SCRIPT = ROOT_DIR / "scripts" / "build_standalone_pwa.py"


class StandalonePwaParityAndBuildTests(unittest.TestCase):
    def test_all_standalone_js_modules_exist_and_match_python_engine_contracts(self) -> None:
        required_files = (
            "local_spelling_engine.js",
            "local_db.js",
            "gemini_browser_client.js",
            "local_api_adapter.js",
            "sw.js",
        )
        for name in required_files:
            path = STANDALONE_DIR / name
            self.assertTrue(path.is_file(), f"Missing standalone runtime file: {name}")
            text = path.read_text(encoding="utf-8")
            self.assertGreater(len(text), 200, f"Standalone file unexpectedly short: {name}")

        engine_js = (STANDALONE_DIR / "local_spelling_engine.js").read_text(encoding="utf-8")
        for fn in (
            "evaluateTypedAttempt",
            "computeTimelineStats",
            "applyProgression",
            "computeRepracticeScore",
            "determineInputPolicy",
            "sortWordsSimplestFirst",
            "selectNextLessonWords",
            "buildPracticeQueue",
            "buildTargetPracticeQueue",
            "listCurriculumUnits",
            "applyUnitOverrides",
        ):
            self.assertIn(fn, engine_js, f"Missing JS engine export: {fn}")

        # Verify key policy & reward constants align with Python spelling_engine.py
        self.assertIn("handwriting_bonus: 1", engine_js)
        self.assertIn("total_words: 12", engine_js)
        self.assertIn("level_4_5_handwriting_only", engine_js)
        self.assertIn("voice_turn_allowed", engine_js)
        for lvl in range(1, 6):
            expected_cd = int(spelling_engine.DEFAULT_TIERS[lvl]["cooldown_hours"])
            self.assertIn(f"cooldown_hours: {expected_cd}", engine_js)

        adapter_js = (STANDALONE_DIR / "local_api_adapter.js").read_text(encoding="utf-8")
        for method in (
            "init",
            "handleFetch",
            "gradePaperPhotoDirectly",
            "gradeVoiceAudioDirectly",
            "syncBackupToHomeServer",
        ):
            self.assertIn(method, adapter_js, f"Missing LocalApiAdapter method: {method}")
        for route in (
            "/api/spelling/home",
            "/api/spelling/words",
            "/api/spelling/practice",
            "/api/spelling/target-practice",
            "/api/spelling/units",
            "/api/spelling/tokens/redeem",
            "/api/spelling/backup/export",
            "/api/spelling/backup/import",
        ):
            self.assertIn(route, adapter_js, f"Missing route in LocalApiAdapter: {route}")

        gemini_js = (STANDALONE_DIR / "gemini_browser_client.js").read_text(encoding="utf-8")
        for tok in (
            "ai_tutor_byok_gemini_key",
            "evaluatePaperPhoto",
            "evaluateSpokenSpelling",
            "testApiKey",
            "gemini_rate_limited",
            "gemini_key_missing",
        ):
            self.assertIn(tok, gemini_js, f"Missing token in gemini_browser_client.js: {tok}")

        sw_js = (STANDALONE_DIR / "sw.js").read_text(encoding="utf-8")
        self.assertIn("curriculum.json", sw_js)
        self.assertIn("spelling-studio-pwa-v17", sw_js)

        # Standalone /api/bootstrap must set vision.default_mode so UI never gets stuck on mock
        bootstrap_vision_match = re.search(
            r"vision\s*:\s*\{[^}]*default_mode\s*:",
            adapter_js,
            re.DOTALL,
        )
        self.assertIsNotNone(
            bootstrap_vision_match,
            "local_api_adapter.js /api/bootstrap must set default_mode inside vision",
        )

        # spelling.html must list value="gemini" as the first option in #vision-mode-select
        spelling_html = (ROOT_DIR / "src" / "ui" / "static" / "spelling.html").read_text(encoding="utf-8")
        select_match = re.search(
            r'<select[^>]*id=["\']vision-mode-select["\'][^>]*>(.*?)</select>',
            spelling_html,
            re.DOTALL,
        )
        self.assertIsNotNone(select_match, "Missing #vision-mode-select in spelling.html")
        first_opt = re.search(r'<option[^>]*value=["\']([^"\']+)["\']', select_match.group(1))
        self.assertIsNotNone(first_opt, "No <option> found in #vision-mode-select")
        self.assertEqual(
            first_opt.group(1),
            "gemini",
            "First option in #vision-mode-select must be 'gemini'",
        )

    @unittest.skipUnless(shutil.which("node"), "Node.js not installed in this environment")
    def test_node_runtime_parity_with_python_spelling_engine(self) -> None:
        node_script = """
        const eng = require('./src/ui/static/standalone/local_spelling_engine.js');
        const assert = require('assert');

        // 1. Levels 4-5 strictly paper_photo; Levels 0-3 allow voice_spelling after 2 paper reps (<= 40%)
        const p4 = eng.determineInputPolicy(4, [{response_mode: 'paper_photo', created_at: 1}, {response_mode: 'paper_photo', created_at: 2}]);
        assert.strictEqual(p4.handwriting_only, true);
        assert.strictEqual(p4.recommended_mode, 'paper_photo');
        assert.strictEqual(p4.voice_allowed, false);
        assert.strictEqual(p4.typing_allowed, false);

        const p2 = eng.determineInputPolicy(2, [{response_mode: 'paper_photo', created_at: 1}, {response_mode: 'paper_photo', created_at: 2}]);
        assert.strictEqual(p2.voice_allowed, true);
        assert.strictEqual(p2.typing_allowed, false);
        assert.strictEqual(p2.recommended_mode, 'voice_spelling');

        // 2. Handwriting bonus (+2 base for paper_photo vs +1 for voice_spelling)
        const progL2 = {word_id: 'w1', word: 'dog', mastery_level: 2, correct_count: 2, current_streak: 2};
        const attL2 = [{is_correct: true, created_at: 1000, local_date: '2026-06-01'}];
        const ev = eng.evaluateTypedAttempt('dog', 'dog', attL2);
        const rPaper = eng.applyProgression(progL2, attL2, ev, 'warmup', 1010, {response_mode: 'paper_photo'});
        const rVoice = eng.applyProgression(progL2, attL2, ev, 'warmup', 1010, {response_mode: 'voice_spelling'});
        assert.strictEqual(rPaper.effort_tokens_awarded, 2);
        assert.strictEqual(rVoice.effort_tokens_awarded, 1);

        // 3. applyUnitOverrides preserves already-practiced words when replacing a unit's words
        const baseWords = [
          {word_id: 'g1-sp-old', word: 'old', unit_name: 'Unit X', school_week: 19, week_order: 1},
          {word_id: 'g1-sp-unstarted', word: 'unused', unit_name: 'Unit X', school_week: 19, week_order: 2},
        ];
        const progMap = {'g1-sp-old': {mastery_level: 2, correct_count: 3}};
        const merged = eng.applyUnitOverrides(baseWords, {'Unit X': ['fresh', 'new']}, progMap);
        const wordsSet = new Set(merged.map(w => w.word));
        assert.ok(wordsSet.has('old'), 'Practiced word must be preserved');
        assert.ok(wordsSet.has('fresh') && wordsSet.has('new'), 'New unit words must be added');
        assert.ok(!wordsSet.has('unused'), 'Unpracticed replaced word should be removed');
        console.log('NODE_PARITY_OK');
        """
        proc = subprocess.run(
            ["node", "-e", node_script],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node parity failed:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("NODE_PARITY_OK", proc.stdout)

    def test_build_standalone_pwa_script_produces_complete_self_contained_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "pwa_out"
            proc = subprocess.run(
                [sys.executable, str(BUILD_SCRIPT), "--output", str(out_dir)],
                cwd=str(ROOT_DIR),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Builder failed:\n{proc.stderr}\n{proc.stdout}")

            # 1. Core top-level files exist
            index_html = (out_dir / "index.html").read_text(encoding="utf-8")
            manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            sw_js = (out_dir / "sw.js").read_text(encoding="utf-8")
            curriculum = json.loads((out_dir / "curriculum.json").read_text(encoding="utf-8"))

            # 2. index.html injects standalone flag, scripts, SW registration, and has zero absolute /static/ paths
            self.assertIn("window.SPELLING_STANDALONE = true", index_html)
            self.assertIn("./sw.js", index_html)
            self.assertNotIn('"/static/', index_html)
            self.assertNotIn("'/static/", index_html)

            # Every ./static/... asset referenced in index.html must exist in out_dir (ignoring ?v= cache-buster)
            self.assertIn("./static/spelling.js?v=", index_html)
            refs = set(re.findall(r'["\'](\./static/[^"\']+)["\']', index_html))
            self.assertGreaterEqual(len(refs), 6)
            for rel in refs:
                target = out_dir / rel[2:].split("?", 1)[0]
                self.assertTrue(target.is_file(), f"Broken relative asset in index.html: {rel}")

            # 3. manifest.json has relative start_url, scope, and icons
            self.assertEqual(manifest["start_url"], "./")
            self.assertEqual(manifest["scope"], "./")
            self.assertEqual(manifest["display"], "standalone")
            for icon in manifest["icons"]:
                self.assertTrue(icon["src"].startswith("./static/"))
                self.assertTrue((out_dir / icon["src"][2:]).is_file())

            # 4. curriculum.json contains all 278 words, 26 unit guides, drills, tiers, and curriculum_version
            self.assertTrue(curriculum.get("curriculum_version"))
            self.assertEqual(len(curriculum["words"]), 278)
            self.assertGreaterEqual(len(curriculum["unit_educational_guide"]), 26)
            drills = curriculum.get("remediation_drills") or curriculum.get("drills") or []
            self.assertGreaterEqual(len(drills), 9)
            self.assertEqual(len(curriculum["tiers"]), 6)
            self.assertIn("curriculum.json", sw_js)
            self.assertIn("spelling-studio-pwa-v17", sw_js)

            # 5. Privacy guarantee: zero case-insensitive occurrences of personal name in public PWA bundle
            for check_file in [
                out_dir / "index.html",
                out_dir / "curriculum.json",
                out_dir / "static" / "spelling.js",
                *(out_dir / "static" / "standalone").glob("*.js"),
            ]:
                content_lower = check_file.read_text(encoding="utf-8").lower()
                self.assertNotIn("niklas", content_lower, f"Personal name leaked into {check_file.name}")


if __name__ == "__main__":
    unittest.main()
