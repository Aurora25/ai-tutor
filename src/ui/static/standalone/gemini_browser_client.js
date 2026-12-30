/* Direct browser BYOK Gemini Vision & Audio client for Standalone PWA. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.GeminiBrowserClient = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const API_KEY_STORAGE_KEY = "ai_tutor_byok_gemini_key";
  const DEFAULT_MODEL = "gemini-3.1-flash-lite";
  const GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models";

  const HANDWRITING_RESPONSE_SCHEMA = {
    type: "OBJECT",
    properties: {
      image_quality: { type: "STRING", enum: ["clear", "blurry", "unreadable"] },
      transcribed_work: { type: "STRING" },
      is_answer_correct: { type: "BOOLEAN" },
      completeness_ok: { type: "BOOLEAN" },
      missing_elements: { type: "ARRAY", items: { type: "STRING" } },
      detected_reversals: {
        type: "ARRAY",
        items: {
          type: "OBJECT",
          properties: {
            character: { type: "STRING" },
            observed_as: { type: "STRING" },
            confidence: { type: "NUMBER" },
            note: { type: "STRING" },
          },
          required: ["character", "observed_as", "confidence", "note"],
        },
      },
      neatness_score: { type: "NUMBER" },
      needs_remediation: { type: "BOOLEAN" },
      remediation_id: { type: "STRING", nullable: true },
      encouraging_feedback: { type: "STRING" },
      parent_notes: { type: "STRING" },
    },
    required: [
      "image_quality",
      "transcribed_work",
      "is_answer_correct",
      "completeness_ok",
      "missing_elements",
      "detected_reversals",
      "neatness_score",
      "needs_remediation",
      "encouraging_feedback",
      "parent_notes",
    ],
  };

  const AUDIO_SPELLING_RESPONSE_SCHEMA = {
    type: "OBJECT",
    properties: {
      audio_quality: { type: "STRING", enum: ["clear", "unclear", "silent"] },
      transcribed_letters: { type: "ARRAY", items: { type: "STRING" } },
      spelled_word: { type: "STRING" },
      said_whole_word_only: { type: "BOOLEAN" },
      confidence: { type: "NUMBER" },
      encouraging_feedback: { type: "STRING" },
    },
    required: [
      "audio_quality",
      "transcribed_letters",
      "spelled_word",
      "said_whole_word_only",
      "confidence",
      "encouraging_feedback",
    ],
  };

  function getApiKey() {
    try {
      return (localStorage.getItem(API_KEY_STORAGE_KEY) || "").trim();
    } catch (_) {
      return "";
    }
  }

  function setApiKey(key) {
    try {
      const clean = String(key || "").trim();
      if (clean) localStorage.setItem(API_KEY_STORAGE_KEY, clean);
      else localStorage.removeItem(API_KEY_STORAGE_KEY);
    } catch (_) {}
  }

  function hasApiKey() {
    return getApiKey().length > 0;
  }

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onloadend = () => {
        const result = String(reader.result || "");
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = () => reject(reader.error || new Error("Failed to read blob"));
      reader.readAsDataURL(blob);
    });
  }

  async function downscaleImageBlob(imageBlob, maxDim = 1024, quality = 0.85) {
    try {
      if (typeof createImageBitmap !== "function" || typeof document === "undefined") {
        return {
          base64: await blobToBase64(imageBlob),
          mimeType: imageBlob.type || "image/jpeg",
        };
      }
      const bitmap = await createImageBitmap(imageBlob);
      const scale = Math.min(1, maxDim / Math.max(bitmap.width, bitmap.height));
      const w = Math.max(1, Math.round(bitmap.width * scale));
      const h = Math.max(1, Math.round(bitmap.height * scale));
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(bitmap, 0, 0, w, h);
      if (typeof bitmap.close === "function") bitmap.close();
      const dataUrl = canvas.toDataURL("image/jpeg", quality);
      const comma = dataUrl.indexOf(",");
      return {
        base64: comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl,
        mimeType: "image/jpeg",
      };
    } catch (_) {
      return {
        base64: await blobToBase64(imageBlob),
        mimeType: imageBlob.type || "image/jpeg",
      };
    }
  }

  function extractTranscribedWord(transcribed) {
    const text = String(transcribed || "").trim();
    if (!text) return "";
    const withoutNotes = text.replace(/\([^)]*\)/g, " ").trim();
    const tokens = withoutNotes.match(/[A-Za-z]+/g);
    if (!tokens || tokens.length === 0) return "";
    if (tokens.length === 1) return tokens[0].toLowerCase();
    // If spaced letters like "s h i p", join them
    if (tokens.every((t) => t.length === 1)) return tokens.join("").toLowerCase();
    return tokens[tokens.length - 1].toLowerCase();
  }

  function normalizeHandwritingEvaluation(raw, targetWord, drillsByChar) {
    const cleanTarget = String(targetWord || "").trim().toLowerCase();
    const transcribed = String(raw.transcribed_work || "").trim();
    const extracted = extractTranscribedWord(transcribed);
    const quality = ["clear", "blurry", "unreadable"].includes(raw.image_quality)
      ? raw.image_quality
      : "clear";

    let isCorrect = Boolean(raw.is_answer_correct);
    if (quality === "clear" && extracted) {
      isCorrect = extracted === cleanTarget;
    }

    const reversals = Array.isArray(raw.detected_reversals) ? raw.detected_reversals : [];
    let remediationId = raw.remediation_id || null;
    let remediationDrill = null;
    if (!remediationId && reversals.length > 0 && drillsByChar) {
      for (const rev of reversals) {
        const ch = String(rev.character || "").toLowerCase();
        if (drillsByChar[ch]) {
          remediationId = drillsByChar[ch].remediation_id;
          remediationDrill = drillsByChar[ch];
          break;
        }
      }
    } else if (remediationId && drillsByChar) {
      for (const d of Object.values(drillsByChar)) {
        if (d.remediation_id === remediationId) {
          remediationDrill = d;
          break;
        }
      }
    }

    return {
      evaluation: {
        image_quality: quality,
        transcribed_work: transcribed,
        extracted_word: extracted || transcribed.toLowerCase(),
        is_answer_correct: isCorrect,
        completeness_ok: raw.completeness_ok !== false,
        missing_elements: Array.isArray(raw.missing_elements) ? raw.missing_elements : [],
        detected_reversals: reversals,
        neatness_score: Math.max(0, Math.min(1, Number(raw.neatness_score ?? 0.85))),
        needs_remediation: Boolean(raw.needs_remediation || reversals.length > 0),
        remediation_id: remediationId,
        encouraging_feedback:
          raw.encouraging_feedback ||
          (isCorrect
            ? `Awesome handwriting! You spelled '${cleanTarget}' right!`
            : `Nice effort! Let's check the letters in '${cleanTarget}'.`),
        parent_notes: raw.parent_notes || "",
      },
      remediation_drill: remediationDrill,
    };
  }

  function buildPaperMock(targetWord, scenario, drillsByChar) {
    const target = String(targetWord || "").trim().toLowerCase();
    if (scenario === "blurry") {
      return normalizeHandwritingEvaluation(
        {
          image_quality: "blurry",
          transcribed_work: "",
          is_answer_correct: false,
          completeness_ok: false,
          missing_elements: ["clear photo"],
          detected_reversals: [],
          neatness_score: 0.0,
          needs_remediation: false,
          encouraging_feedback: "The photo is a bit blurry—let's hold steady and snap one more!",
          parent_notes: "Mock blurry scenario.",
        },
        target,
        drillsByChar
      );
    }
    if (scenario === "incorrect") {
      const wrong = target.length > 2 ? target.slice(0, -1) + "a" : target + "x";
      return normalizeHandwritingEvaluation(
        {
          image_quality: "clear",
          transcribed_work: wrong,
          is_answer_correct: false,
          completeness_ok: true,
          missing_elements: [],
          detected_reversals: [],
          neatness_score: 0.82,
          needs_remediation: false,
          encouraging_feedback: `Good try! I read '${wrong}'. Let's check the letters!`,
          parent_notes: `Mock incorrect scenario (read '${wrong}').`,
        },
        target,
        drillsByChar
      );
    }
    if (scenario === "reversal_b") {
      return normalizeHandwritingEvaluation(
        {
          image_quality: "clear",
          transcribed_work: `${target} (letter 'b' written facing left like 'd')`,
          is_answer_correct: true,
          completeness_ok: true,
          missing_elements: [],
          detected_reversals: [
            {
              character: "b",
              observed_as: "d",
              confidence: 0.91,
              note: "Lowercase 'b' faces left.",
            },
          ],
          neatness_score: 0.84,
          needs_remediation: true,
          remediation_id: "rem-letter-b",
          encouraging_feedback: `Great spelling of '${target}'! Let's check which way 'b' faces.`,
          parent_notes: "Mock b/d reversal scenario.",
        },
        target,
        drillsByChar
      );
    }
    return normalizeHandwritingEvaluation(
      {
        image_quality: "clear",
        transcribed_work: target,
        is_answer_correct: true,
        completeness_ok: true,
        missing_elements: [],
        detected_reversals: [],
        neatness_score: 0.94,
        needs_remediation: false,
        encouraging_feedback: `Awesome handwriting! You spelled '${target}' clearly!`,
        parent_notes: "Mock perfect scenario.",
      },
      target,
      drillsByChar
    );
  }

  function isRateLimitResponse(status, bodyText) {
    if (status === 429) return true;
    const low = String(bodyText || "").toLowerCase();
    return low.includes("resource_exhausted") || low.includes("quota") || low.includes("rate limit");
  }

  async function callGeminiGenerateContent({ apiKey, model, parts, responseSchema }) {
    const cleanModel = String(model || DEFAULT_MODEL).replace(/^models\//, "");
    const url = `${GEMINI_API_BASE}/${encodeURIComponent(cleanModel)}:generateContent`;
    const body = {
      contents: [{ role: "user", parts }],
      generationConfig: {
        temperature: 0.1,
        responseMimeType: "application/json",
        responseSchema,
      },
    };
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": apiKey,
      },
      body: JSON.stringify(body),
    });
    const text = await resp.text();
    if (!resp.ok) {
      if (isRateLimitResponse(resp.status, text)) {
        return {
          ok: false,
          rateLimited: true,
          code: "gemini_rate_limited",
          fallback_to_typing: true,
          error: "Gemini free tier is taking a quick breather — let's type this word!",
        };
      }
      return {
        ok: false,
        code: "gemini_error",
        status: resp.status,
        error: `Gemini API error (${resp.status}): ${text.slice(0, 200)}`,
      };
    }

    let parsedJson;
    try {
      const envelope = JSON.parse(text);
      const rawText =
        envelope?.candidates?.[0]?.content?.parts
          ?.map((p) => p.text || "")
          .join("")
          .trim() || "";
      parsedJson = JSON.parse(rawText);
    } catch (err) {
      return {
        ok: false,
        code: "gemini_parse_error",
        error: `Could not parse Gemini JSON response: ${err.message}`,
      };
    }
    return { ok: true, data: parsedJson, model: cleanModel };
  }

  async function evaluatePaperPhoto({
    imageBlob,
    targetWord,
    watchReversals = [],
    drillsByChar = {},
    model = DEFAULT_MODEL,
    mode = "gemini",
    mockScenario = "perfect",
  }) {
    if (mode === "mock") {
      const norm = buildPaperMock(targetWord, mockScenario, drillsByChar);
      return {
        ok: true,
        evaluator_mode: "mock",
        model_name: "mock-local",
        evaluation: norm.evaluation,
        remediation_drill: norm.remediation_drill,
      };
    }

    const apiKey = getApiKey();
    if (!apiKey) {
      return {
        ok: false,
        keyMissing: true,
        code: "gemini_key_missing",
        fallback_to_typing: true,
        error: "Add a free Gemini API key in Parental Controls to grade handwritten photos.",
      };
    }

    const img = await downscaleImageBlob(imageBlob, 1024, 0.85);
    const revList = (watchReversals || []).join(", ") || "b, d, p, q";
    const prompt = [
      "You are a warm, encouraging Grade 1 spelling & handwriting tutor evaluating a child's handwritten word on paper.",
      `Target spelling word: "${String(targetWord || "").trim().toLowerCase()}"`,
      `Priority reversal letters to check: ${revList}`,
      "CRITICAL RULES:",
      "1. This photo may come from a notebook page with other words nearby at the edges. Focus ONLY on the single centered, most prominent handwritten word inside the frame; ignore stray or partial letters peeking in from neighboring words at the photo edges.",
      "2. Transcribe the EXACT literal letters written by the child into `transcribed_work` (never auto-correct a misspelled word!).",
      "3. Set `is_answer_correct` to true ONLY if the exact letters match the target word (case-insensitive).",
      "4. Check for Grade 1 mirror reversals (b/d, p/q, n/u, s/z) and report any in `detected_reversals`.",
      "5. Keep `encouraging_feedback` short, warm, and Grade-1 friendly (1 sentence).",
    ].join("\n");

    const res = await callGeminiGenerateContent({
      apiKey,
      model,
      parts: [
        { text: prompt },
        { inline_data: { mime_type: img.mimeType, data: img.base64 } },
      ],
      responseSchema: HANDWRITING_RESPONSE_SCHEMA,
    });

    if (!res.ok) return res;
    const norm = normalizeHandwritingEvaluation(res.data, targetWord, drillsByChar);
    return {
      ok: true,
      evaluator_mode: "gemini_browser",
      model_name: res.model,
      evaluation: norm.evaluation,
      remediation_drill: norm.remediation_drill,
    };
  }

  async function evaluateSpokenSpelling({
    audioBlob,
    mimeType,
    targetWord,
    model = DEFAULT_MODEL,
    mode = "gemini",
    mockScenario = "perfect",
  }) {
    const cleanTarget = String(targetWord || "").trim().toLowerCase();
    if (mode === "mock") {
      if (mockScenario === "incorrect") {
        const wrong = cleanTarget.length > 2 ? cleanTarget.slice(0, -1) + "a" : cleanTarget + "x";
        return {
          ok: true,
          evaluator_mode: "mock",
          model_name: "mock-local",
          audio_evaluation: {
            audio_quality: "clear",
            transcribed_letters: wrong.split(""),
            spelled_word: wrong,
            said_whole_word_only: false,
            confidence: 0.95,
            encouraging_feedback: `Nice try! I heard ${wrong.toUpperCase().split("").join("-")}.`,
          },
        };
      }
      return {
        ok: true,
        evaluator_mode: "mock",
        model_name: "mock-local",
        audio_evaluation: {
          audio_quality: "clear",
          transcribed_letters: cleanTarget.split(""),
          spelled_word: cleanTarget,
          said_whole_word_only: false,
          confidence: 0.98,
          encouraging_feedback: `Awesome spelling out loud! ${cleanTarget.toUpperCase().split("").join("-")}!`,
        },
      };
    }

    const apiKey = getApiKey();
    if (!apiKey) {
      return {
        ok: false,
        keyMissing: true,
        code: "gemini_key_missing",
        fallback_to_typing: true,
        error: "Add a free Gemini API key in Parental Controls to grade spoken spelling.",
      };
    }

    const base64Audio = await blobToBase64(audioBlob);
    const cleanMime = String(mimeType || audioBlob.type || "audio/webm").split(";")[0].trim();
    const prompt = [
      "You are listening to a Grade 1 child (age 6-7) spelling an English word OUT LOUD letter by letter.",
      `Target word: "${cleanTarget}"`,
      "RULES:",
      "1. Transcribe the EXACT individual letter names spoken by the child in order into `transcribed_letters` (lowercase single letters) and join them into `spelled_word`.",
      "2. NEVER auto-correct mistakes — if they say T-H-E-R-E instead of T-H-E-I-R, return `spelled_word: \"there\"`.",
      "3. If the child only said the whole word (e.g. 'their') without spelling individual letters, set `said_whole_word_only: true` and `spelled_word: \"\"`.",
      "4. Keep `encouraging_feedback` warm and 1 short sentence.",
    ].join("\n");

    const res = await callGeminiGenerateContent({
      apiKey,
      model,
      parts: [
        { text: prompt },
        { inline_data: { mime_type: cleanMime, data: base64Audio } },
      ],
      responseSchema: AUDIO_SPELLING_RESPONSE_SCHEMA,
    });

    if (!res.ok) return res;
    const d = res.data || {};
    const letters = Array.isArray(d.transcribed_letters)
      ? d.transcribed_letters
          .map((ch) => String(ch || "").trim().toLowerCase().replace(/[^a-z]/g, ""))
          .filter((ch) => ch.length === 1)
      : [];
    const spelled = String(d.spelled_word || letters.join(""))
      .trim()
      .toLowerCase()
      .replace(/[^a-z]/g, "");

    return {
      ok: true,
      evaluator_mode: "gemini_browser",
      model_name: res.model,
      audio_evaluation: {
        audio_quality: d.audio_quality || "clear",
        transcribed_letters: letters,
        spelled_word: spelled,
        said_whole_word_only: Boolean(d.said_whole_word_only),
        confidence: Number(d.confidence ?? 0.9),
        encouraging_feedback: d.encouraging_feedback || "",
      },
    };
  }

  async function testApiKey(apiKey, model = DEFAULT_MODEL) {
    const cleanKey = String(apiKey || "").trim();
    if (!cleanKey) return { ok: false, error: "Please paste a Gemini API key first." };
    const cleanModel = String(model || DEFAULT_MODEL).replace(/^models\//, "");
    const url = `${GEMINI_API_BASE}/${encodeURIComponent(cleanModel)}:generateContent`;
    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": cleanKey,
        },
        body: JSON.stringify({
          contents: [{ role: "user", parts: [{ text: "Reply with OK" }] }],
          generationConfig: { maxOutputTokens: 8 },
        }),
      });
      const text = await resp.text();
      if (resp.ok) return { ok: true, model: cleanModel };
      if (isRateLimitResponse(resp.status, text)) {
        return { ok: true, model: cleanModel, rateLimited: true, warning: "Key valid (currently rate-limited)." };
      }
      return { ok: false, error: `Key check failed (${resp.status}). Double-check your key.` };
    } catch (err) {
      return { ok: false, error: `Network error: ${err.message}` };
    }
  }

  return {
    API_KEY_STORAGE_KEY,
    DEFAULT_MODEL,
    getApiKey,
    setApiKey,
    hasApiKey,
    downscaleImageBlob,
    blobToBase64,
    evaluatePaperPhoto,
    evaluateSpokenSpelling,
    testApiKey,
  };
});
