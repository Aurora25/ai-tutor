"""Multimodal Vision handwriting evaluator supporting Local Ollama, Gemini Interactions API, and Mock mode."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

import requests

from src.core.curriculum_loader import CurriculumBundle


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1/interactions"

RECOMMENDED_GEMINI_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
]

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen3-vl:4b"
DEFAULT_OLLAMA_NUM_CTX = 8192
DEFAULT_OLLAMA_MAX_IMAGE_DIM = 896

RECOMMENDED_OLLAMA_MODELS = [
    "qwen3-vl:4b-instruct",
    "qwen3-vl:4b",
    "gemma4:e4b",
    "qwen2.5vl:3b",
]

# JSON Schema shared by Gemini Interactions API response_format & Ollama /api/chat format
GEMINI_RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "image_quality": {
            "type": "string",
            "enum": ["clear", "blurry", "cropped", "too_dark"],
            "description": "Whether the handwritten paper photo is readable or needs a re-scan.",
        },
        "transcribed_work": {
            "type": "string",
            "description": "Exact transcription of what the child wrote on the paper.",
        },
        "is_answer_correct": {
            "type": "boolean",
            "description": "Whether the conceptual answer matches the expected answer.",
        },
        "completeness_ok": {
            "type": "boolean",
            "description": "True if all required parts (equation, unit, capitalization, punctuation) are present.",
        },
        "missing_elements": {
            "type": "array",
            "items": {"type": "string"},
            "description": "List of missing required elements, e.g. 'unit (apples)', 'capital M', 'end period'.",
        },
        "detected_reversals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "character": {
                        "type": "string",
                        "description": "The intended character, e.g. '3', 'b', 'd', '2', '5', '6', '9', 'p', 'q'.",
                    },
                    "observed_as": {
                        "type": "string",
                        "description": "How the character looked on paper, e.g. 'mirrored 3 (looks like E)' or 'd'.",
                    },
                    "confidence": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                        "description": "Confidence from 0.0 to 1.0.",
                    },
                    "note": {
                        "type": "string",
                        "description": "Short diagnostic note on stroke/orientation.",
                    },
                },
                "required": ["character", "observed_as", "confidence", "note"],
            },
        },
        "neatness_score": {
            "type": "number",
            "minimum": 0.0,
            "maximum": 1.0,
            "description": "Legibility and formation score from 0.0 (unreadable) to 1.0 (very neat for Grade 1).",
        },
        "needs_remediation": {
            "type": "boolean",
            "description": "True if a character reversal or significant letter/number formation issue needs a drill.",
        },
        "remediation_id": {
            "type": ["string", "null"],
            "description": "Matching remediation_id from the provided drills list, or null if none needed.",
        },
        "encouraging_feedback": {
            "type": "string",
            "description": "Warm, upbeat, 1-2 sentence feedback spoken directly to a 6-7 year old child.",
        },
        "parent_notes": {
            "type": "string",
            "description": "Brief factual diagnostic summary for the parent.",
        },
    },
    "required": [
        "image_quality",
        "transcribed_work",
        "is_answer_correct",
        "completeness_ok",
        "missing_elements",
        "detected_reversals",
        "neatness_score",
        "needs_remediation",
        "remediation_id",
        "encouraging_feedback",
        "parent_notes",
    ],
}


AUDIO_SPELLING_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "audio_quality": {
            "type": "string",
            "enum": ["clear", "noisy", "inaudible"],
            "description": "Whether the child's voice recording is clear enough to hear.",
        },
        "heard_transcript": {
            "type": "string",
            "description": "What the child literally said in the audio recording.",
        },
        "spelled_letters": {
            "type": "string",
            "description": "Exact sequence of individual letter names spelled aloud (e.g. 'rabbit' if child said R-A-B-B-I-T), with NO auto-correction.",
        },
        "said_whole_word_only": {
            "type": "boolean",
            "description": "True if the child only pronounced the whole word without spelling out individual letters.",
        },
        "is_answer_correct": {
            "type": "boolean",
            "description": "True if spelled_letters exactly matches the target spelling word (case-insensitive) and said_whole_word_only is false.",
        },
        "encouraging_feedback": {
            "type": "string",
            "description": "Warm, upbeat 1-sentence feedback for a 6-7 year old child.",
        },
    },
    "required": [
        "audio_quality",
        "heard_transcript",
        "spelled_letters",
        "said_whole_word_only",
        "is_answer_correct",
        "encouraging_feedback",
    ],
}


class VisionEvaluationError(RuntimeError):
    """Raised when the vision provider fails to evaluate an image."""


class VisionRateLimitError(VisionEvaluationError):
    """Raised when the vision/audio provider hits a rate-limit or quota threshold (HTTP 429 / RESOURCE_EXHAUSTED)."""


def _is_rate_limit_response(status_code: int, detail: str) -> bool:
    if status_code == 429:
        return True
    low = (detail or "").lower()
    return any(
        needle in low
        for needle in ("resource_exhausted", "rate limit", "rate_limit", "quota", "too many requests")
    )


@dataclass
class EvaluationOutput:
    evaluation: dict[str, Any]
    evaluator_mode: str
    model_name: str
    remediation_drill: dict[str, Any] | None = None
    duration_ms: int = 0


def load_dotenv_file(dotenv_path: str | os.PathLike[str]) -> None:
    """Load simple KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    path = os.fspath(dotenv_path)
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _build_http_session(url: str) -> requests.Session:
    """Bypass system HTTP proxies for local loopback services like Ollama."""
    sess = requests.Session()
    if _is_loopback_url(url):
        sess.trust_env = False
    return sess


def prepare_image_for_vlm(
    image_bytes: bytes,
    mime_type: str,
    max_dim: int = DEFAULT_OLLAMA_MAX_IMAGE_DIM,
) -> tuple[bytes, str]:
    """Auto-orient EXIF rotation and downscale large phone photos for fast 8GB-VRAM inference."""
    # Skip external conversion on tiny test fixtures (< 8 KB) to avoid overhead
    if len(image_bytes) < 8 * 1024:
        return image_bytes, mime_type

    magick_bin = shutil.which("magick") or shutil.which("convert")
    if not magick_bin:
        return image_bytes, mime_type

    try:
        proc = subprocess.run(
            [
                magick_bin,
                "-",
                "-auto-orient",
                "-resize",
                f"{max_dim}x{max_dim}>",
                "-strip",
                "-quality",
                "86",
                "jpg:-",
            ],
            input=image_bytes,
            capture_output=True,
            timeout=10,
            check=True,
        )
        if proc.stdout and proc.stdout.startswith(b"\xff\xd8\xff"):
            return proc.stdout, "image/jpeg"
    except Exception:
        pass
    return image_bytes, mime_type


def is_spelling_exercise(exercise: dict[str, Any] | None) -> bool:
    """Return True if the exercise is a handwritten spelling paper-photo exercise."""
    if not isinstance(exercise, dict):
        return False
    mode = str(exercise.get("response_mode") or "").lower().strip()
    if mode == "spelling_paper_photo":
        return True
    if exercise.get("spelling_word_id") or str(exercise.get("subject") or "").lower() == "spelling":
        return True
    return False


def extract_transcribed_spelling_word(transcribed_work: str) -> str:
    """Extract the clean handwritten spelling word from VLM transcribed_work text."""
    text = (transcribed_work or "").strip()
    if not text:
        return ""
    # Drop parenthetical VLM annotations like "bed (letter b reversed)"
    if "(" in text:
        text = text.split("(", 1)[0].strip()
    # If the VLM returned multiple lines, prefer the first non-empty line
    for line in text.splitlines():
        cleaned_line = line.strip()
        if cleaned_line:
            text = cleaned_line
            break
    # Strip surrounding quotes/punctuation while keeping internal apostrophes/hyphens
    text = text.strip(" \t\r\n\"'`.,!?;:")
    return text


def _make_mock_misspelling(target_word: str) -> str:
    """Create a realistic Grade-1 misspelling for offline mock testing."""
    w = (target_word or "").strip()
    if len(w) <= 1:
        return "x"
    if len(w) == 2:
        return w[1] + w[0]
    # Swap two adjacent interior letters if they differ (e.g. their -> thier)
    mid = len(w) // 2
    if w[mid - 1].lower() != w[mid].lower():
        return w[: mid - 1] + w[mid] + w[mid - 1] + w[mid + 1 :]
    # Otherwise drop the penultimate letter
    return w[:-2] + w[-1]


def build_grading_prompt(
    exercise: dict[str, Any],
    curriculum: CurriculumBundle | None = None,
) -> str:
    """Build a structured, Grade-1-calibrated handwriting & correctness evaluation prompt."""
    handwriting_focus = exercise.get("handwriting_focus") or {}
    watch_reversals = handwriting_focus.get("watch_reversals") or []
    target_chars = handwriting_focus.get("target_characters") or []
    expected = exercise.get("expected_answer")
    prompt_text = exercise.get("prompt_text", "")
    layout_hint = exercise.get("paper_layout_hint", "")
    default_rem_id = exercise.get("remediation_id")
    spelling_mode = is_spelling_exercise(exercise)

    available_drills: list[dict[str, Any]] = []
    if curriculum:
        for drill in curriculum.drills_by_id.values():
            available_drills.append(
                {
                    "remediation_id": drill["remediation_id"],
                    "character": drill["character"],
                    "reversal_pair": drill.get("reversal_pair"),
                }
            )

    spelling_instructions = ""
    if spelling_mode:
        target_word = ""
        if isinstance(expected, dict):
            target_word = str(expected.get("word") or expected.get("expected") or "").strip()
        elif isinstance(expected, str):
            target_word = expected.strip()
        spelling_instructions = f"""
SPELLING PAPER-PHOTO RULES (CRITICAL):
- Target spelling word: {json.dumps(target_word, ensure_ascii=False)}
- This photo may come from a notebook page with other words nearby at the edges. Focus ONLY on the single centered, most prominent handwritten word inside the frame; ignore stray or partial letters peeking in from neighboring words at the photo edges.
- In `transcribed_work`, put ONLY the exact literal letters the child wrote on the paper (for example "thier" or "ship"), with NO auto-correction and NO extra commentary.
- Exact letter order matters for spelling (case-insensitive). If any letter is missing, extra, swapped, or wrong, set `is_answer_correct=false`.
- Still carefully inspect each letter for Grade 1 mirror reversals (especially b/d, p/q, n/u, m/w, s/z, and {json.dumps(watch_reversals)}). If a letter is visibly reversed (e.g., 'b' written facing left like 'd'), record the reversal in `detected_reversals`, set `needs_remediation=true`, and select the matching `remediation_id` from AVAILABLE REMEDIATION DRILLS.
"""

    return f"""You are a warm, attentive Grade 1 AI tutor and pediatric handwriting specialist evaluating a photo of a 6-7 year old child's handwritten work on paper.

EXERCISE CONTEXT:
- Exercise ID: {exercise.get('exercise_id', 'custom')}
- Skill: {exercise.get('skill_id', 'custom.handwriting')}
- Response mode: {exercise.get('response_mode', 'paper_photo')}
- Prompt given to child: {prompt_text}
- Paper layout hint: {layout_hint}
- Expected answer rubric: {json.dumps(expected, ensure_ascii=False)}
- Target characters to inspect closely: {json.dumps(target_chars)}
- Priority reversals to watch for: {json.dumps(watch_reversals)}
- Default remediation ID for this exercise (if formation issue matches): {json.dumps(default_rem_id)}

AVAILABLE REMEDIATION DRILLS:
{json.dumps(available_drills, ensure_ascii=False)}
{spelling_instructions}
EVALUATION INSTRUCTIONS:
1. IMAGE QUALITY FIRST:
   - Check if the handwritten work is readable. If it is too blurry, cut off/cropped, blank/not showing paper, or too dark to read reliably, set image_quality to "blurry", "cropped", or "too_dark", set is_answer_correct=false, completeness_ok=false, needs_remediation=false, remediation_id=null, and write a gentle encouraging_feedback asking to take one more clear photo in good light.
2. CORRECTNESS & RELEVANCE (Conceptual Understanding):
   - First verify the photo actually contains an attempt at the specific EXERCISE CONTEXT prompt above. If the photo shows an unrelated page, random writing/drawings that do not match the question, or a completely different problem, set is_answer_correct=false, completeness_ok=false, add "photo does not match the current question" to missing_elements, transcribe what is actually visible on the page, and write a gentle encouraging_feedback asking to snap a photo of the page with the current problem.
   - Otherwise, evaluate whether the child solved the math/ELA/writing prompt correctly according to the expected answer rubric.
   - Important: Do NOT mark a child's conceptual math answer wrong solely because a digit is reversed (for example, writing a backwards '3' for 8 + 3 = 11 shows correct math understanding; mark is_answer_correct=true AND flag the reversal in detected_reversals + needs_remediation=true!).
   - For open-ended writing prompts, verify it is a complete sentence about the topic with capital start and end punctuation.
3. COMPLETENESS:
   - Check for omitted parts (e.g., unanswered blanks, missing unit word like "apples", missing capital letters, missing end punctuation, or missing equation when requested). List specific items in missing_elements.
4. HANDWRITING MECHANICS & REVERSALS:
   - Look closely at the literal stroke geometry — do NOT auto-correct mirrored digits or letters based on what you expect the answer to be.
   - Inspect every digit and letter for mirror reversals—especially common Grade 1 pairs: b/d, p/q, n/u, m/w, s/z, 2/5, 3/E (backwards 3), 6/9, plus any characters listed in priority reversals.
   - Only flag a reversal when you actually see clear visual evidence of a flipped/mirrored stroke or wrong orientation in the photo. Do not invent reversals if the handwriting is oriented correctly.
   - Score neatness_score fairly for a typical 1st grader (0.75-1.0 is neat/legible; 0.5-0.74 is readable with minor spacing/sizing wobbles; <0.5 is difficult to decipher).
   - If a reversal is detected (or formation is severely unclear), set needs_remediation=true and pick the best matching remediation_id from AVAILABLE REMEDIATION DRILLS.
5. ENCOURAGING FEEDBACK:
   - Speak warmly and specifically to the child (1-2 short, joyful sentences). Always praise effort first, then gently state one clear next step if anything needs fixing. Never be harsh or shaming.
Return ONLY valid JSON matching the requested schema.
"""


def normalize_evaluation(
    raw: dict[str, Any],
    *,
    exercise: dict[str, Any],
    curriculum: CurriculumBundle | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Ensure the returned JSON strictly conforms to the Vision Grading Contract."""
    image_quality = str(raw.get("image_quality", "clear")).lower()
    if image_quality not in ("clear", "blurry", "cropped", "too_dark"):
        image_quality = "clear"

    detected_reversals_raw = raw.get("detected_reversals") or []
    detected_reversals: list[dict[str, Any]] = []
    if isinstance(detected_reversals_raw, list):
        for item in detected_reversals_raw:
            if isinstance(item, dict) and item.get("character"):
                conf = float(item.get("confidence", 0.8))
                detected_reversals.append(
                    {
                        "character": str(item["character"]),
                        "observed_as": str(item.get("observed_as", "reversed")),
                        "confidence": round(max(0.0, min(1.0, conf)), 2),
                        "note": str(item.get("note", "")),
                    }
                )
            elif isinstance(item, str) and item.strip():
                detected_reversals.append(
                    {
                        "character": item.strip(),
                        "observed_as": "reversed",
                        "confidence": 0.8,
                        "note": "Detected character reversal.",
                    }
                )

    missing_elements = [
        str(m) for m in (raw.get("missing_elements") or []) if str(m).strip()
    ]
    neatness_score = round(max(0.0, min(1.0, float(raw.get("neatness_score", 0.8)))), 2)
    is_answer_correct = bool(raw.get("is_answer_correct", False))
    completeness_ok = bool(raw.get("completeness_ok", len(missing_elements) == 0))
    needs_remediation = bool(raw.get("needs_remediation", False)) or len(detected_reversals) > 0

    if image_quality != "clear":
        needs_remediation = False

    remediation_id = raw.get("remediation_id")
    if remediation_id in ("", "null", "None"):
        remediation_id = None

    drill: dict[str, Any] | None = None
    if needs_remediation and curriculum:
        if remediation_id and remediation_id in curriculum.drills_by_id:
            drill = curriculum.drills_by_id[remediation_id]
        else:
            for rev in detected_reversals:
                matched = curriculum.get_drill_for_character(rev["character"])
                if matched:
                    drill = matched
                    remediation_id = matched["remediation_id"]
                    break
            if not drill:
                fallback_id = exercise.get("remediation_id")
                if fallback_id and fallback_id in curriculum.drills_by_id:
                    drill = curriculum.drills_by_id[fallback_id]
                    remediation_id = fallback_id
    elif not needs_remediation:
        remediation_id = None

    transcribed_work = str(raw.get("transcribed_work", "")).strip()
    if is_spelling_exercise(exercise) and image_quality == "clear":
        expected = exercise.get("expected_answer")
        target_word = ""
        if isinstance(expected, dict):
            target_word = str(expected.get("word") or expected.get("expected") or "").strip()
        elif isinstance(expected, str):
            target_word = expected.strip()
        extracted_word = extract_transcribed_spelling_word(transcribed_work)
        if target_word and extracted_word:
            # Enforce deterministic case-insensitive exact spelling match when a clean word is transcribed
            is_answer_correct = extracted_word.lower() == target_word.lower()
            if not is_answer_correct:
                completeness_ok = False if len(extracted_word) < len(target_word) else completeness_ok

    normalized = {
        "image_quality": image_quality,
        "transcribed_work": transcribed_work,
        "is_answer_correct": is_answer_correct,
        "completeness_ok": completeness_ok,
        "missing_elements": missing_elements,
        "detected_reversals": detected_reversals,
        "neatness_score": neatness_score,
        "needs_remediation": needs_remediation,
        "remediation_id": remediation_id,
        "encouraging_feedback": str(
            raw.get("encouraging_feedback", "Great effort working on paper today!")
        ).strip(),
        "parent_notes": str(raw.get("parent_notes", "")).strip(),
    }
    return normalized, drill


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


class HandwritingEvaluator:
    """Evaluates handwritten paper photos via Local Ollama, Gemini Interactions API, or Mock mode."""

    def __init__(
        self,
        *,
        curriculum: CurriculumBundle | None = None,
        api_key: str | None = None,
        model_name: str | None = None,
        ollama_base_url: str | None = None,
        ollama_model: str | None = None,
        ollama_num_ctx: int | None = None,
        default_mode: str | None = None,
        timeout_seconds: int = 45,
        ollama_timeout_seconds: int = 120,
    ) -> None:
        self.curriculum = curriculum
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "").strip()
        self.model_name = (model_name or os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        self.ollama_base_url = (
            ollama_base_url or os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL
        ).strip().rstrip("/")
        self.ollama_model = (
            ollama_model or os.environ.get("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL
        ).strip()
        raw_ctx = ollama_num_ctx or os.environ.get("OLLAMA_NUM_CTX") or DEFAULT_OLLAMA_NUM_CTX
        self.ollama_num_ctx = max(1024, int(raw_ctx))
        self.timeout_seconds = timeout_seconds
        self.ollama_timeout_seconds = int(
            os.environ.get("OLLAMA_TIMEOUT_SECONDS") or ollama_timeout_seconds
        )

        env_mode = (default_mode or os.environ.get("VISION_MODE") or "").strip().lower()
        self._forced_mode: str | None = (
            env_mode if env_mode in ("local_ollama", "gemini", "mock") else None
        )

    @property
    def default_mode(self) -> str:
        if self._forced_mode:
            return self._forced_mode
        if self.api_key:
            return "gemini"
        return "mock"

    @property
    def gemini_configured(self) -> bool:
        return bool(self.api_key)

    def check_ollama_status(self, timeout: float = 1.5) -> dict[str, Any]:
        """Probe local Ollama daemon for availability and installed models."""
        url = f"{self.ollama_base_url}/api/tags"
        session = _build_http_session(url)
        try:
            resp = session.get(url, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            installed = [
                str(m.get("name"))
                for m in (data.get("models") or [])
                if m.get("name")
            ]
            default_installed = any(
                m == self.ollama_model or m.split(":")[0] == self.ollama_model
                for m in installed
            )
            return {
                "reachable": True,
                "base_url": self.ollama_base_url,
                "default_model": self.ollama_model,
                "installed_models": installed,
                "recommended_models": list(RECOMMENDED_OLLAMA_MODELS),
                "default_model_installed": default_installed,
                "error": None,
            }
        except Exception as exc:
            return {
                "reachable": False,
                "base_url": self.ollama_base_url,
                "default_model": self.ollama_model,
                "installed_models": [],
                "recommended_models": list(RECOMMENDED_OLLAMA_MODELS),
                "default_model_installed": False,
                "error": str(exc),
            }
        finally:
            session.close()

    def status_summary(self) -> dict[str, Any]:
        resolved_mode = self.default_mode
        return {
            "default_mode": resolved_mode,
            "gemini_configured": self.gemini_configured,
            "model_name": self.model_name,
            "recommended_gemini_models": list(RECOMMENDED_GEMINI_MODELS),
            "mock_scenarios": [
                "auto",
                "perfect",
                "reversal_3",
                "reversal_b",
                "missing_elements",
                "incorrect",
                "blurry",
            ],
        }

    def evaluate(
        self,
        *,
        image_bytes: bytes,
        mime_type: str,
        exercise: dict[str, Any],
        mode: str | None = None,
        model_override: str | None = None,
        mock_scenario: str = "auto",
    ) -> EvaluationOutput:
        chosen_mode = (mode or self.default_mode).lower().strip()
        started = time.monotonic()

        if chosen_mode == "local_ollama":
            chosen_model = (model_override or self.ollama_model).strip()
            raw = self._call_ollama_api(
                image_bytes=image_bytes,
                mime_type=mime_type,
                exercise=exercise,
                model_name=chosen_model,
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            normalized, drill = normalize_evaluation(raw, exercise=exercise, curriculum=self.curriculum)
            return EvaluationOutput(
                evaluation=normalized,
                evaluator_mode="local_ollama",
                model_name=chosen_model,
                remediation_drill=drill,
                duration_ms=elapsed_ms,
            )

        if chosen_mode == "gemini":
            if not self.api_key:
                raise VisionEvaluationError(
                    "GEMINI_API_KEY is not set. Set GEMINI_API_KEY in your environment or .env file, "
                    "or switch to Local Ollama / Mock Test Mode."
                )
            chosen_model = (model_override or self.model_name).strip()
            raw = self._call_gemini_api(
                image_bytes=image_bytes,
                mime_type=mime_type,
                exercise=exercise,
                model_name=chosen_model,
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            normalized, drill = normalize_evaluation(raw, exercise=exercise, curriculum=self.curriculum)
            return EvaluationOutput(
                evaluation=normalized,
                evaluator_mode="gemini",
                model_name=chosen_model,
                remediation_drill=drill,
                duration_ms=elapsed_ms,
            )

        raw = self._evaluate_mock(exercise=exercise, scenario=mock_scenario)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        normalized, drill = normalize_evaluation(raw, exercise=exercise, curriculum=self.curriculum)
        return EvaluationOutput(
            evaluation=normalized,
            evaluator_mode="mock",
            model_name=f"mock-evaluator ({mock_scenario})",
            remediation_drill=drill,
            duration_ms=elapsed_ms,
        )

    def _call_ollama_api(
        self,
        *,
        image_bytes: bytes,
        mime_type: str,
        exercise: dict[str, Any],
        model_name: str,
    ) -> dict[str, Any]:
        prompt = build_grading_prompt(exercise, self.curriculum)
        prepared_bytes, _ = prepare_image_for_vlm(
            image_bytes, mime_type, max_dim=DEFAULT_OLLAMA_MAX_IMAGE_DIM
        )
        b64_image = base64.b64encode(prepared_bytes).decode("ascii")
        url = f"{self.ollama_base_url}/api/chat"

        # Append /no_think for Qwen3-family models whose template ignores top-level think=false
        ollama_prompt = f"{prompt}\n/no_think" if "qwen3" in model_name.lower() else prompt

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a concise Grade 1 handwriting evaluator. Output ONLY the final JSON object matching the schema with no chain-of-thought.",
                },
                {
                    "role": "user",
                    "content": ollama_prompt,
                    "images": [b64_image],
                },
            ],
            "format": GEMINI_RESPONSE_JSON_SCHEMA,
            "think": False,  # Top-level field required to disable thinking on qwen3-vl / gemma4
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.1,
                "num_ctx": self.ollama_num_ctx,
            },
        }

        session = _build_http_session(url)
        try:
            try:
                resp = session.post(url, json=payload, timeout=self.ollama_timeout_seconds)
            except requests.RequestException as exc:
                raise VisionEvaluationError(
                    f"Could not reach local Ollama at {self.ollama_base_url}. "
                    f"Make sure Ollama is installed and running (`sudo systemctl start ollama`). Details: {exc}"
                ) from exc

            # Graceful retry if an older Ollama model rejects the top-level "think" flag
            if resp.status_code == 400 and "think" in resp.text.lower():
                fallback_payload = dict(payload)
                fallback_payload.pop("think", None)
                try:
                    resp = session.post(url, json=fallback_payload, timeout=self.ollama_timeout_seconds)
                except requests.RequestException as exc:
                    raise VisionEvaluationError(f"Could not reach local Ollama: {exc}") from exc

            if resp.status_code >= 400:
                detail = ""
                try:
                    detail = str(resp.json().get("error") or resp.text[:300])
                except Exception:
                    detail = resp.text[:300]
                if resp.status_code == 404 or "not found" in detail.lower():
                    raise VisionEvaluationError(
                        f"Ollama model '{model_name}' is not installed yet. "
                        f"Run `ollama pull {model_name}` in your terminal and try again."
                    )
                raise VisionEvaluationError(f"Ollama error ({resp.status_code}): {detail}")

            try:
                data = resp.json()
                message = data.get("message") or {}
                text_payload = _strip_json_fences(str(message.get("content") or ""))
                if not text_payload:
                    done_reason = data.get("done_reason")
                    has_thinking = bool(message.get("thinking"))
                    if done_reason == "length" and has_thinking:
                        raise ValueError(
                            f"Model exhausted num_ctx={self.ollama_num_ctx} in thinking tokens before outputting JSON. "
                            "Try increasing OLLAMA_NUM_CTX or pulling a non-thinking tag like 'qwen3-vl:4b-instruct'."
                        )
                    raise ValueError(f"Empty content returned by Ollama (done_reason={done_reason}).")
                return json.loads(text_payload)
            except Exception as exc:
                raise VisionEvaluationError(
                    f"Failed to parse structured JSON from Ollama ({model_name}): {exc}"
                ) from exc
        finally:
            session.close()

    def _call_gemini_api(
        self,
        *,
        image_bytes: bytes,
        mime_type: str,
        exercise: dict[str, Any],
        model_name: str,
    ) -> dict[str, Any]:
        prompt = build_grading_prompt(exercise, self.curriculum)
        prepared_bytes, prepared_mime = prepare_image_for_vlm(
            image_bytes, mime_type, max_dim=1600
        )
        b64_image = base64.b64encode(prepared_bytes).decode("ascii")

        body: dict[str, Any] = {
            "model": model_name,
            "store": False,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "data": b64_image,
                    "mime_type": prepared_mime,
                },
            ],
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": GEMINI_RESPONSE_JSON_SCHEMA,
            },
        }
        # Omit temperature for gemini-3.5-flash-lite / gemini-3.6-flash per Gemini API docs
        if not model_name.startswith(("gemini-3.5-", "gemini-3.6-")):
            body["generation_config"] = {"temperature": 0.1}

        try:
            resp = requests.post(
                GEMINI_INTERACTIONS_URL,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key,
                },
                json=body,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise VisionEvaluationError(f"Could not reach Gemini API: {exc}") from exc

        if resp.status_code >= 400:
            detail = ""
            try:
                err_json = resp.json()
                detail = err_json.get("error", {}).get("message", resp.text[:300])
            except Exception:
                detail = resp.text[:300]
            if _is_rate_limit_response(resp.status_code, detail):
                raise VisionRateLimitError(f"Gemini API rate limited ({resp.status_code}): {detail}")
            raise VisionEvaluationError(f"Gemini API error ({resp.status_code}): {detail}")

        try:
            data = resp.json()
            text_chunks: list[str] = []
            for step in data.get("steps") or []:
                if step.get("type") == "model_output":
                    for block in step.get("content") or []:
                        if block.get("type") == "text" and isinstance(block.get("text"), str):
                            text_chunks.append(block["text"])
            if not text_chunks and isinstance(data.get("output_text"), str):
                text_chunks.append(data["output_text"])

            text_payload = _strip_json_fences("".join(text_chunks))
            if not text_payload:
                raise ValueError("No text output returned in Gemini Interaction response.")
            return json.loads(text_payload)
        except Exception as exc:
            raise VisionEvaluationError(
                f"Failed to parse structured JSON from Gemini API response: {exc}"
            ) from exc

    def _evaluate_mock(self, *, exercise: dict[str, Any], scenario: str = "auto") -> dict[str, Any]:
        """Deterministic offline evaluator for testing the full QR -> Grading -> Remediation pipeline."""
        sc = (scenario or "auto").lower().strip()
        ex_id = exercise.get("exercise_id", "")
        watch = (exercise.get("handwriting_focus") or {}).get("watch_reversals") or []
        expected = exercise.get("expected_answer") or {}

        if sc == "auto":
            if "3" in watch and ex_id == "g1-math-ops-003":
                sc = "reversal_3"
            elif "b" in watch and ex_id == "g1-wr-001":
                sc = "reversal_b"
            else:
                sc = "perfect"

        if sc == "rate_limit":
            raise VisionRateLimitError("Mock Gemini rate limit reached.")

        if sc == "blurry":
            return {
                "image_quality": "blurry",
                "transcribed_work": "",
                "is_answer_correct": False,
                "completeness_ok": False,
                "missing_elements": ["clear photo of handwritten work"],
                "detected_reversals": [],
                "neatness_score": 0.0,
                "needs_remediation": False,
                "remediation_id": None,
                "encouraging_feedback": "Oops, this photo came out a little blurry! Hold the phone steady over the paper and snap one more picture.",
                "parent_notes": "Image too blurry to verify digits/letters reliably; automatic re-scan requested.",
            }

        if sc == "reversal_3":
            return {
                "image_quality": "clear",
                "transcribed_work": "8 + 3 = 11 (digit '3' written backwards)",
                "is_answer_correct": True,
                "completeness_ok": True,
                "missing_elements": [],
                "detected_reversals": [
                    {
                        "character": "3",
                        "observed_as": "mirrored 3 (curves facing left like E)",
                        "confidence": 0.94,
                        "note": "Both curves open to the right instead of left; math reasoning is correct.",
                    }
                ],
                "neatness_score": 0.82,
                "needs_remediation": True,
                "remediation_id": "rem-digit-3",
                "encouraging_feedback": "Awesome math thinking — 8 + 3 really does equal 11! Let's do a quick fun practice on writing the number 3 facing the right way.",
                "parent_notes": "Concept mastered (missing addend = 3). Flagged reversed digit '3'; queued rem-digit-3 isolation drill.",
            }

        if sc == "reversal_b":
            if is_spelling_exercise(exercise):
                target_word = str(expected.get("word") or expected.get("expected") or "bed").strip()
                return {
                    "image_quality": "clear",
                    "transcribed_work": f"{target_word} (letter 'b' written facing left like 'd')",
                    "is_answer_correct": True,
                    "completeness_ok": True,
                    "missing_elements": [],
                    "detected_reversals": [
                        {
                            "character": "b",
                            "observed_as": "d",
                            "confidence": 0.91,
                            "note": f"Lowercase 'b' in '{target_word}' was written facing left like 'd'.",
                        }
                    ],
                    "neatness_score": 0.8,
                    "needs_remediation": True,
                    "remediation_id": "rem-letter-b",
                    "encouraging_feedback": f"Awesome spelling of '{target_word}'! Let's practice our 'bat then ball' trick for the letter b next.",
                    "parent_notes": f"Spelling photo for '{target_word}': spelling understood, detected b/d reversal; queued rem-letter-b.",
                }
            return {
                "image_quality": "clear",
                "transcribed_work": "My favorite animal is a dog because it is dig.",
                "is_answer_correct": True,
                "completeness_ok": True,
                "missing_elements": [],
                "detected_reversals": [
                    {
                        "character": "b",
                        "observed_as": "d",
                        "confidence": 0.91,
                        "note": "Lowercase 'b' in 'big' was written with the circle on the left ('dig').",
                    }
                ],
                "neatness_score": 0.8,
                "needs_remediation": True,
                "remediation_id": "rem-letter-b",
                "encouraging_feedback": "What a wonderful complete sentence with a capital letter and a period! Let's practice our 'bat then ball' trick for the letter b next.",
                "parent_notes": "Complete declarative sentence with capitalization and end punctuation. Detected b/d reversal; queued rem-letter-b.",
            }

        if sc == "missing_elements":
            if is_spelling_exercise(exercise):
                target_word = str(expected.get("word") or expected.get("expected") or "ship").strip()
                partial = target_word[:-1] if len(target_word) > 1 else ""
                return {
                    "image_quality": "clear",
                    "transcribed_work": partial,
                    "is_answer_correct": False,
                    "completeness_ok": False,
                    "missing_elements": [f"missing ending letter in '{target_word}'"],
                    "detected_reversals": [],
                    "neatness_score": 0.85,
                    "needs_remediation": False,
                    "remediation_id": None,
                    "encouraging_feedback": f"Nice neat letters! You almost finished '{target_word}' — check the ending sound and try once more.",
                    "parent_notes": f"Transcribed '{partial}' for target word '{target_word}'; missing final letter.",
                }
            return {
                "image_quality": "clear",
                "transcribed_work": "10",
                "is_answer_correct": True,
                "completeness_ok": False,
                "missing_elements": ["equation (e.g. 6 + 4 = 10)", "unit label ('apples')"],
                "detected_reversals": [],
                "neatness_score": 0.86,
                "needs_remediation": False,
                "remediation_id": None,
                "encouraging_feedback": "Spot-on answer of 10! Can you also write the number sentence and the word 'apples' on your paper so it's 100% complete?",
                "parent_notes": "Final numerical answer correct, but missing the requested equation and unit label.",
            }

        if sc == "incorrect":
            if is_spelling_exercise(exercise):
                target_word = str(expected.get("word") or expected.get("expected") or "their").strip()
                misspelled = _make_mock_misspelling(target_word)
                return {
                    "image_quality": "clear",
                    "transcribed_work": misspelled,
                    "is_answer_correct": False,
                    "completeness_ok": True,
                    "missing_elements": [],
                    "detected_reversals": [],
                    "neatness_score": 0.88,
                    "needs_remediation": False,
                    "remediation_id": None,
                    "encouraging_feedback": f"Super neat writing and so close! Take a peek at the middle letters of '{target_word}' and give it one more try.",
                    "parent_notes": f"Handwritten spelling transcribed as '{misspelled}' instead of '{target_word}'. Formation looks clean.",
                }
            return {
                "image_quality": "clear",
                "transcribed_work": "7 + 5 = 11",
                "is_answer_correct": False,
                "completeness_ok": True,
                "missing_elements": [],
                "detected_reversals": [],
                "neatness_score": 0.88,
                "needs_remediation": False,
                "remediation_id": None,
                "encouraging_feedback": "Super neat writing and so close! Try starting at 7 and counting up 5 more fingers to double-check your sum.",
                "parent_notes": "Off-by-one addition error (wrote 11 instead of 12). Handwriting formation and spacing look clean.",
            }

        answer_preview = (
            expected.get("sentence")
            or expected.get("equation")
            or expected.get("digital")
            or expected.get("word")
            or expected.get("symbol")
            or expected.get("value")
            or "Completed neatly on paper"
        )
        return {
            "image_quality": "clear",
            "transcribed_work": str(answer_preview),
            "is_answer_correct": True,
            "completeness_ok": True,
            "missing_elements": [],
            "detected_reversals": [],
            "neatness_score": 0.94,
            "needs_remediation": False,
            "remediation_id": None,
            "encouraging_feedback": "Fantastic work! Your answer is right and your handwriting is super clear and neat!",
            "parent_notes": "100% accurate and complete with clean character formation and zero reversals detected.",
        }

    def evaluate_spoken_spelling(
        self,
        *,
        audio_bytes: bytes,
        mime_type: str,
        target_word: str,
        mode: str | None = None,
        model_override: str | None = None,
        mock_scenario: str = "auto",
    ) -> dict[str, Any]:
        """Evaluate a child spelling a word aloud via Gemini multimodal audio or Mock mode."""
        chosen_mode = (mode or self.default_mode).lower().strip()
        started = time.monotonic()
        clean_target = (target_word or "").strip()

        if chosen_mode == "local_ollama":
            # Local Ollama VLMs do not process audio; use Gemini if configured, else Mock if no key
            if self.api_key:
                chosen_mode = "gemini"
            else:
                raise VisionEvaluationError(
                    "Spoken spelling requires Gemini API (set GEMINI_API_KEY) or Mock mode."
                )

        if chosen_mode == "gemini":
            if not self.api_key:
                raise VisionEvaluationError(
                    "GEMINI_API_KEY is not set. Set GEMINI_API_KEY in your environment or .env file, "
                    "or switch to Mock Test Mode."
                )
            chosen_model = (model_override or self.model_name).strip()
            raw = self._call_gemini_audio_api(
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                target_word=clean_target,
                model_name=chosen_model,
            )
            evaluator_mode = "gemini"
            model_name = chosen_model
        else:
            raw = self._evaluate_spoken_mock(target_word=clean_target, scenario=mock_scenario)
            evaluator_mode = "mock"
            model_name = f"mock-audio ({mock_scenario})"

        elapsed_ms = int((time.monotonic() - started) * 1000)
        return self._normalize_spoken_evaluation(
            raw,
            target_word=clean_target,
            evaluator_mode=evaluator_mode,
            model_name=model_name,
            duration_ms=elapsed_ms,
        )

    def _call_gemini_audio_api(
        self,
        *,
        audio_bytes: bytes,
        mime_type: str,
        target_word: str,
        model_name: str,
    ) -> dict[str, Any]:
        clean_mime = (mime_type or "audio/webm").split(";", 1)[0].strip().lower()
        if not clean_mime.startswith("audio/"):
            clean_mime = "audio/webm"
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
        prompt = (
            "You are a warm Grade 1 spelling tutor listening to a 6-7 year old child spell a word out loud.\n"
            f"Target word: {json.dumps(target_word, ensure_ascii=False)}\n"
            "INSTRUCTIONS:\n"
            "1. Transcribe ONLY the individual letter names the child spelled aloud "
            "(for example, if the child says 'R - A - B - B - I - T', set spelled_letters='rabbit').\n"
            "2. Do NOT autocorrect! If the child says 'T - H - I - E - R' for 'their', set spelled_letters='thier' and is_answer_correct=false.\n"
            "3. If the child only pronounced the whole word without spelling individual letters, set said_whole_word_only=true, spelled_letters='', is_answer_correct=false.\n"
            "4. If the audio is silent or impossible to understand, set audio_quality='inaudible', spelled_letters='', is_answer_correct=false.\n"
            "Return ONLY valid JSON matching the requested schema."
        )

        body: dict[str, Any] = {
            "model": model_name,
            "store": False,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "audio",
                    "data": b64_audio,
                    "mime_type": clean_mime,
                },
            ],
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": AUDIO_SPELLING_JSON_SCHEMA,
            },
        }
        if not model_name.startswith(("gemini-3.5-", "gemini-3.6-")):
            body["generation_config"] = {"temperature": 0.1}

        try:
            resp = requests.post(
                GEMINI_INTERACTIONS_URL,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key,
                },
                json=body,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise VisionEvaluationError(f"Could not reach Gemini API: {exc}") from exc

        if resp.status_code >= 400:
            detail = ""
            try:
                err_json = resp.json()
                detail = err_json.get("error", {}).get("message", resp.text[:300])
            except Exception:
                detail = resp.text[:300]
            if _is_rate_limit_response(resp.status_code, detail):
                raise VisionRateLimitError(f"Gemini API rate limited ({resp.status_code}): {detail}")
            raise VisionEvaluationError(f"Gemini API error ({resp.status_code}): {detail}")

        try:
            data = resp.json()
            text_chunks: list[str] = []
            for step in data.get("steps") or []:
                if step.get("type") == "model_output":
                    for block in step.get("content") or []:
                        if block.get("type") == "text" and isinstance(block.get("text"), str):
                            text_chunks.append(block["text"])
            if not text_chunks and isinstance(data.get("output_text"), str):
                text_chunks.append(data["output_text"])

            text_payload = _strip_json_fences("".join(text_chunks))
            if not text_payload:
                raise ValueError("No text output returned in Gemini Interaction response.")
            return json.loads(text_payload)
        except Exception as exc:
            raise VisionEvaluationError(
                f"Failed to parse structured JSON from Gemini Audio API response: {exc}"
            ) from exc

    def _evaluate_spoken_mock(self, *, target_word: str, scenario: str = "auto") -> dict[str, Any]:
        sc = (scenario or "auto").lower().strip()
        if sc == "rate_limit":
            raise VisionRateLimitError("Mock Gemini rate limit reached.")
        if sc == "whole_word":
            return {
                "audio_quality": "clear",
                "heard_transcript": target_word,
                "spelled_letters": "",
                "said_whole_word_only": True,
                "is_answer_correct": False,
                "encouraging_feedback": "I heard you say the whole word! Try saying each letter one by one.",
            }
        if sc == "inaudible":
            return {
                "audio_quality": "inaudible",
                "heard_transcript": "",
                "spelled_letters": "",
                "said_whole_word_only": False,
                "is_answer_correct": False,
                "encouraging_feedback": "I couldn't quite hear you! Try speaking a little louder and closer to the mic.",
            }
        if sc == "incorrect":
            misspelled = _make_mock_misspelling(target_word)
            return {
                "audio_quality": "clear",
                "heard_transcript": " - ".join(misspelled.upper()),
                "spelled_letters": misspelled,
                "said_whole_word_only": False,
                "is_answer_correct": False,
                "encouraging_feedback": f"So close! Let's check the letters in '{target_word}' together.",
            }
        return {
            "audio_quality": "clear",
            "heard_transcript": " - ".join(target_word.upper()),
            "spelled_letters": target_word.lower(),
            "said_whole_word_only": False,
            "is_answer_correct": True,
            "encouraging_feedback": f"Awesome out-loud spelling of '{target_word}'!",
        }

    @staticmethod
    def _normalize_spoken_evaluation(
        raw: dict[str, Any],
        *,
        target_word: str,
        evaluator_mode: str,
        model_name: str,
        duration_ms: int,
    ) -> dict[str, Any]:
        audio_quality = str(raw.get("audio_quality", "clear")).lower().strip()
        if audio_quality not in ("clear", "noisy", "inaudible"):
            audio_quality = "clear"
        said_whole_word_only = bool(raw.get("said_whole_word_only", False))
        raw_spelled = str(raw.get("spelled_letters", "") or "").strip()
        # Strip spaces/dashes/punctuation between spoken letter names (e.g. "r - a - b - b - i - t" -> "rabbit")
        cleaned_spelled = "".join(ch for ch in raw_spelled if ch.isalpha() or ch in ("'", "-")).replace("-", "").lower()
        target_clean = target_word.strip().lower()
        is_correct = bool(
            audio_quality != "inaudible"
            and not said_whole_word_only
            and bool(target_clean)
            and cleaned_spelled == target_clean
        )
        return {
            "audio_quality": audio_quality,
            "heard_transcript": str(raw.get("heard_transcript", "")).strip(),
            "spelled_letters": cleaned_spelled,
            "said_whole_word_only": said_whole_word_only,
            "is_answer_correct": is_correct,
            "encouraging_feedback": str(
                raw.get("encouraging_feedback", "Great job spelling out loud!")
            ).strip(),
            "evaluator_mode": evaluator_mode,
            "model_name": model_name,
            "duration_ms": duration_ms,
        }
