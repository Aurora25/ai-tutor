/* In-browser Local API Adapter routing /api/spelling/* through IndexedDB + LocalSpellingEngine + GeminiBrowserClient. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory(
      require("./local_spelling_engine.js"),
      require("./local_db.js"),
      require("./gemini_browser_client.js")
    );
  } else {
    root.LocalApiAdapter = factory(
      root.LocalSpellingEngine,
      root.LocalSpellingDB,
      root.GeminiBrowserClient
    );
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (Engine, DBMod, Gemini) {
  "use strict";

  const db = new DBMod.SpellingStudioDB();
  let curriculumCache = null;
  let initPromise = null;

  const DEFAULT_THEME = {
    theme_id: "blank",
    name: "Calm Studio",
    tokens: {
      background_primary: "#FFFFFF",
      surface_card: "#F8FAFC",
      accent_primary: "#2563EB",
    },
    labels: { points_name: "Treasure" },
    assets: {},
  };

  function makeResponse(status, data) {
    const ok = status >= 200 && status < 300;
    return {
      ok,
      status,
      statusText: ok ? "OK" : "Error",
      headers: {
        get: (name) => (String(name).toLowerCase() === "content-type" ? "application/json" : null),
      },
      async json() {
        return data;
      },
      async text() {
        return JSON.stringify(data);
      },
    };
  }

  async function init() {
    if (initPromise) return initPromise;
    initPromise = (async () => {
      await db.open();
      if (!curriculumCache) {
        const resp = await fetch("./curriculum.json");
        if (!resp.ok) {
          throw new Error(`Failed to load ./curriculum.json (${resp.status})`);
        }
        curriculumCache = await resp.json();
        if (curriculumCache.curriculum_version) {
          await db.setMeta("curriculum_version", curriculumCache.curriculum_version);
        }
      }
      return curriculumCache;
    })();
    return initPromise;
  }

  function getDrillsByChar() {
    const map = {};
    const drills =
      (curriculumCache && (curriculumCache.remediation_drills || curriculumCache.drills)) || [];
    for (const d of drills) {
      if (d && d.character) map[String(d.character).toLowerCase()] = d;
    }
    return map;
  }

  function getUnitGuideMap() {
    return (curriculumCache && curriculumCache.unit_educational_guide) || {};
  }

  function getWarmupConfig() {
    const fromCurriculum =
      (curriculumCache &&
        (curriculumCache.spelling_warmup ||
          (curriculumCache.session_defaults && curriculumCache.session_defaults.spelling_warmup))) ||
      {};
    return Object.assign({}, Engine.DEFAULT_WARMUP_CONFIG, fromCurriculum);
  }

  async function resolveProfile(reqHeaders, queryParams, bodyObj) {
    const profiles = await db.listProfiles();
    const defaultId = (profiles[0] && profiles[0].profile_id) || DBMod.DEFAULT_PROFILE_ID;
    const requested =
      (bodyObj && bodyObj.profile_id) ||
      (queryParams && queryParams.get("profile_id")) ||
      (reqHeaders && (reqHeaders["x-profile-id"] || reqHeaders["X-Profile-Id"])) ||
      null;

    if (!requested) {
      const p = await db.getProfile(defaultId);
      return { ok: true, profile: p || profiles[0] };
    }
    const found = await db.getProfile(String(requested));
    if (!found) {
      // Fall back gracefully to the first local profile if a stale header ID was cached
      if (profiles.length > 0 && !(bodyObj && bodyObj.profile_id) && !(queryParams && queryParams.get("profile_id"))) {
        return { ok: true, profile: profiles[0] };
      }
      return { ok: false, error: `Unknown profile_id '${requested}'` };
    }
    return { ok: true, profile: found };
  }

  async function getAllWordsForProfile(profileId) {
    await init();
    const baseWords = (curriculumCache && curriculumCache.words) || [];
    const customWords = await db.listCustomWords();
    const unitOverrides = await db.listUnitOverrides();
    const progressMap = await db.listProgress(profileId);

    // Merge base + custom words
    const byKey = new Map();
    for (const w of baseWords) {
      byKey.set(DBMod.normalizeWordKey(w.word), Object.assign({}, w));
    }
    for (const cw of customWords) {
      const k = DBMod.normalizeWordKey(cw.word);
      if (!byKey.has(k)) {
        byKey.set(k, Object.assign({ unit_name: "Parent Custom Words", school_week: null }, cw));
      }
    }

    const merged = Engine.applyUnitOverrides(
      Array.from(byKey.values()),
      unitOverrides,
      progressMap
    );
    return { words: merged.words, progressMap };
  }

  function findWord(words, wordIdOrWord) {
    const needle = String(wordIdOrWord || "").trim().toLowerCase();
    return (
      words.find((w) => String(w.word_id).toLowerCase() === needle) ||
      words.find((w) => String(w.word).toLowerCase() === needle) ||
      null
    );
  }

  function enrichWord(wordMeta, progressMap, attemptsMap, warmupCfg, now) {
    const wid = String(wordMeta.word_id);
    const wkey = DBMod.normalizeWordKey(wordMeta.word);
    const prog = progressMap[wid] || progressMap[wkey] || null;
    const attempts = attemptsMap[wid] || attemptsMap[wkey] || [];
    const level = prog ? Number(prog.mastery_level || 0) : 0;
    const stats = Engine.computeTimelineStats(attempts, now, {
      mastery_level: level,
      level_changed_at: prog ? prog.level_changed_at : null,
    });
    const scoreInfo = Engine.computeRepracticeScore(prog, stats, now, {
      recent_attempts_asc: attempts.slice().reverse(),
    });
    const policy = Engine.determineInputPolicy(level, attempts, {
      config: warmupCfg.input_policy || null,
    });
    const tier = Engine.getTierInfo(level);

    return Object.assign({}, wordMeta, {
      mastery_level: level,
      level_label: tier.label,
      correct_count: prog ? Number(prog.correct_count || 0) : 0,
      incorrect_count: prog ? Number(prog.incorrect_count || 0) : 0,
      current_streak: prog ? Number(prog.current_streak || 0) : 0,
      best_streak: prog ? Number(prog.best_streak || 0) : 0,
      effort_tokens_earned: prog ? Number(prog.effort_tokens_earned || 0) : 0,
      needs_reteach: Boolean(prog && prog.needs_reteach),
      custom_mnemonic_text: prog ? prog.custom_mnemonic_text || null : null,
      introduced_at: prog ? prog.introduced_at : null,
      last_attempted_at: prog ? prog.last_attempted_at : null,
      next_review_at: prog ? prog.next_review_at : null,
      timeline_stats: stats,
      repractice_score: scoreInfo.repractice_score,
      repractice_components: scoreInfo.score_components,
      eligible_for_practice: scoreInfo.eligible,
      blocked_by_cooldown: scoreInfo.blocked_by_cooldown,
      cooldown_until: scoreInfo.cooldown_until,
      input_policy: policy,
    });
  }

  async function recordAttemptAndProgress({
    profileId,
    wordMeta,
    submittedText,
    evalResult,
    context = "practice",
    responseMode = "typing",
    usedMnemonic = false,
    isRetry = false,
    bucket = null,
    extraDiagnostics = null,
  }) {
    const now = Date.now() / 1000;
    const wkey = DBMod.normalizeWordKey(wordMeta.word);
    const prevProg = await db.getProgress(profileId, wkey);
    const prevAttempts = await db.listAttempts(profileId, wkey, 50);

    const progression = Engine.applyProgression(prevProg, prevAttempts, evalResult, context, now, {
      word_meta: wordMeta,
      bucket,
      used_mnemonic: usedMnemonic,
      is_retry: isRetry,
      response_mode: responseMode,
    });

    const savedProgress = await db.upsertProgress(profileId, progression.updated_progress);
    const savedAttempt = await db.recordAttempt(profileId, {
      word_id: wordMeta.word_id,
      word: wordMeta.word,
      context,
      response_mode: responseMode,
      submitted_text: submittedText,
      is_correct: evalResult.is_correct,
      similarity_score: evalResult.similarity_score,
      improved_over_previous: evalResult.improved_over_previous,
      effort_tokens_awarded: progression.effort_tokens_awarded,
      level_before: progression.level_before,
      level_after: progression.level_after,
      leveled_up: progression.leveled_up,
      diagnostics: Object.assign(
        {
          letter_diff: evalResult.letter_diff,
          hints: evalResult.hints,
          effort_token_reasons: progression.effort_token_reasons,
        },
        extraDiagnostics || {}
      ),
      created_at: now,
    });

    const updatedAttempts = [savedAttempt].concat(prevAttempts);
    const warmupCfg = getWarmupConfig();
    const enrichedWord = enrichWord(
      wordMeta,
      { [wordMeta.word_id]: savedProgress, [wkey]: savedProgress },
      { [wordMeta.word_id]: updatedAttempts, [wkey]: updatedAttempts },
      warmupCfg,
      now
    );

    const improvementMsg =
      evalResult.closer_than_last_time && evalResult.hints && evalResult.hints.length
        ? evalResult.hints[0]
        : null;

    return {
      profile_id: profileId,
      attempt: savedAttempt,
      progress: savedProgress,
      timeline_stats: progression.timeline_stats,
      evaluation: Object.assign({}, evalResult, { improvement_message: improvementMsg }),
      progression: Object.assign({}, progression, {
        celebration: progression.level_up_celebration,
        micro_celebration:
          progression.micro_celebrations.length > 0 ? progression.micro_celebrations[0] : null,
      }),
      word: enrichedWord,
    };
  }

  async function gradePaperPhotoDirectly({
    wordId,
    imageBlob,
    context = "practice",
    profileId = null,
    mode = "gemini",
    model = Gemini.DEFAULT_MODEL,
    mockScenario = "perfect",
  }) {
    await init();
    const resolved = await resolveProfile(
      profileId ? { "x-profile-id": profileId } : {},
      null,
      null
    );
    if (!resolved.ok) return { ok: false, status: 404, error: resolved.error };
    const pid = resolved.profile.profile_id;
    const { words } = await getAllWordsForProfile(pid);
    const wordMeta = findWord(words, wordId);
    if (!wordMeta) return { ok: false, status: 404, error: `Word '${wordId}' not found` };

    const resolvedMode =
      !mode || mode === "auto" ? (Gemini.hasApiKey() ? "gemini" : "mock") : mode;
    const gRes = await Gemini.evaluatePaperPhoto({
      imageBlob,
      targetWord: wordMeta.word,
      watchReversals: wordMeta.watch_reversals || [],
      drillsByChar: getDrillsByChar(),
      model,
      mode: resolvedMode,
      mockScenario,
    });

    if (!gRes.ok) {
      return Object.assign({ status: gRes.rateLimited ? 429 : 400 }, gRes);
    }

    const hwEval = gRes.evaluation;
    const transcribedWord = hwEval.extracted_word || hwEval.transcribed_work || "";
    const prevAttempts = await db.listAttempts(pid, wordMeta.word, 50);
    const typedEval = Engine.evaluateTypedAttempt(wordMeta.word, transcribedWord, prevAttempts, {
      word_meta: wordMeta,
    });
    // Respect Vision's blurry/unreadable quality check
    if (hwEval.image_quality !== "clear") {
      typedEval.is_correct = false;
    } else {
      typedEval.is_correct = Boolean(hwEval.is_answer_correct);
    }

    const submission = {
      submission_id: DBMod.genId("sub"),
      evaluator_mode: gRes.evaluator_mode,
      model_name: gRes.model_name,
      image_quality: hwEval.image_quality,
      is_answer_correct: hwEval.is_answer_correct,
      neatness_score: hwEval.neatness_score,
      needs_remediation: hwEval.needs_remediation,
      remediation_id: hwEval.remediation_id,
      remediation_drill: gRes.remediation_drill,
      evaluation: hwEval,
    };

    if (context === "guided_copy") {
      return {
        ok: true,
        status: 200,
        submission,
        spelling_result: {
          context: "guided_copy",
          is_correct: typedEval.is_correct,
          evaluation: typedEval,
          word: wordMeta,
        },
      };
    }

    const spellingResult = await recordAttemptAndProgress({
      profileId: pid,
      wordMeta,
      submittedText: transcribedWord,
      evalResult: typedEval,
      context,
      responseMode: "paper_photo",
      extraDiagnostics: {
        transcribed_work: hwEval.transcribed_work,
        detected_reversals: hwEval.detected_reversals,
        remediation_id: hwEval.remediation_id,
        neatness_score: hwEval.neatness_score,
      },
    });
    spellingResult.handwriting_evaluation = hwEval;
    spellingResult.remediation_drill = gRes.remediation_drill;
    submission.spelling_result = spellingResult;

    return {
      ok: true,
      status: 200,
      submission,
      spelling_result: spellingResult,
    };
  }

  async function gradeVoiceAudioDirectly({
    wordId,
    audioBlob,
    mimeType = "audio/webm",
    context = "practice",
    profileId = null,
    mode = "gemini",
    model = Gemini.DEFAULT_MODEL,
    mockScenario = "perfect",
    parentOverride = false,
  }) {
    await init();
    const resolved = await resolveProfile(
      profileId ? { "x-profile-id": profileId } : {},
      null,
      null
    );
    if (!resolved.ok) return { ok: false, status: 404, error: resolved.error };
    const pid = resolved.profile.profile_id;
    const { words, progressMap } = await getAllWordsForProfile(pid);
    const wordMeta = findWord(words, wordId);
    if (!wordMeta) return { ok: false, status: 404, error: `Word '${wordId}' not found` };

    const prog = progressMap[wordMeta.word_id] || progressMap[DBMod.normalizeWordKey(wordMeta.word)];
    const level = prog ? Number(prog.mastery_level || 0) : 0;
    const prevAttempts = await db.listAttempts(pid, wordMeta.word, 50);

    if (context !== "guided_spell" && level >= 4 && !parentOverride) {
      const policy = Engine.determineInputPolicy(level, prevAttempts);
      return {
        ok: false,
        status: 400,
        code: "handwriting_only",
        error: "Level 4 and 5 words require handwriting (Paper Photo).",
        input_policy: policy,
      };
    }

    const resolvedMode =
      !mode || mode === "auto" ? (Gemini.hasApiKey() ? "gemini" : "mock") : mode;
    const gRes = await Gemini.evaluateSpokenSpelling({
      audioBlob,
      mimeType,
      targetWord: wordMeta.word,
      model,
      mode: resolvedMode,
      mockScenario,
    });
    if (!gRes.ok) {
      return Object.assign({ status: gRes.rateLimited ? 429 : 400 }, gRes);
    }

    const audioEval = gRes.audio_evaluation;
    const retrySpellLetters = Boolean(
      audioEval.said_whole_word_only ||
        audioEval.audio_quality === "silent" ||
        !audioEval.spelled_word
    );

    if (retrySpellLetters) {
      return {
        ok: true,
        status: 200,
        profile_id: pid,
        context,
        retry_spell_letters: true,
        audio_evaluation: audioEval,
        is_correct: false,
        word: wordMeta,
      };
    }

    const typedEval = Engine.evaluateTypedAttempt(
      wordMeta.word,
      audioEval.spelled_word,
      prevAttempts,
      { word_meta: wordMeta }
    );

    if (context === "guided_spell") {
      return {
        ok: true,
        status: 200,
        profile_id: pid,
        context: "guided_spell",
        retry_spell_letters: false,
        audio_evaluation: audioEval,
        is_correct: typedEval.is_correct,
        evaluation: typedEval,
        word: wordMeta,
      };
    }

    const result = await recordAttemptAndProgress({
      profileId: pid,
      wordMeta,
      submittedText: audioEval.spelled_word,
      evalResult: typedEval,
      context,
      responseMode: "voice_spelling",
      extraDiagnostics: {
        transcribed_letters: audioEval.transcribed_letters,
        audio_confidence: audioEval.confidence,
      },
    });
    return Object.assign(
      {
        ok: true,
        status: 200,
        retry_spell_letters: false,
        audio_evaluation: audioEval,
      },
      result
    );
  }

  async function syncBackupToHomeServer(backupUrl, profileId = null) {
    const base = String(backupUrl || "").trim().replace(/\/+$/, "");
    if (!base) throw new Error("Please enter your Home PC Backup URL first.");
    const payload = await db.exportFullBackup(profileId);
    const resp = await fetch(`${base}/api/spelling/backup/sync`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(profileId ? { "X-Profile-Id": String(profileId) } : {}),
      },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Sync failed (HTTP ${resp.status})`);
    }
    await db.setMeta("last_sync_at", new Date().toISOString());
    return data;
  }

  function normalizeHeaders(headersInit) {
    const out = {};
    if (!headersInit) return out;
    if (typeof Headers !== "undefined" && headersInit instanceof Headers) {
      headersInit.forEach((v, k) => {
        out[k.toLowerCase()] = v;
      });
    } else if (Array.isArray(headersInit)) {
      for (const [k, v] of headersInit) out[String(k).toLowerCase()] = v;
    } else if (typeof headersInit === "object") {
      for (const [k, v] of Object.entries(headersInit)) out[k.toLowerCase()] = v;
    }
    return out;
  }

  async function handleFetch(rawUrl, options = {}) {
    await init();
    const method = String((options && options.method) || "GET").toUpperCase();
    const reqHeaders = normalizeHeaders(options && options.headers);
    const parsedUrl = new URL(rawUrl, "http://standalone.local");
    const path = parsedUrl.pathname;
    const query = parsedUrl.searchParams;

    let bodyObj = null;
    let formData = null;
    if (options && options.body != null) {
      if (typeof FormData !== "undefined" && options.body instanceof FormData) {
        formData = options.body;
      } else if (typeof options.body === "string") {
        try {
          bodyObj = JSON.parse(options.body);
        } catch (_) {
          bodyObj = {};
        }
      } else if (typeof options.body === "object") {
        bodyObj = options.body;
      }
    }

    // ---- Bootstrap ----
    if (method === "GET" && path === "/api/bootstrap") {
      return makeResponse(200, {
        grade_level: 1,
        standalone: true,
        curriculum_version: curriculumCache.curriculum_version || null,
        theme: (curriculumCache && curriculumCache.theme) || DEFAULT_THEME,
        vision: {
          mode: Gemini.hasApiKey() ? "gemini" : "mock",
          default_mode: Gemini.hasApiKey() ? "gemini" : "mock",
          gemini_configured: Gemini.hasApiKey(),
          gemini_model: Gemini.DEFAULT_MODEL,
          ollama_available: false,
        },
        evaluator: {
          default_mode: Gemini.hasApiKey() ? "gemini" : "mock",
          gemini_model: Gemini.DEFAULT_MODEL,
        },
        ollama_models: [],
        candidate_base_urls: [],
        base_urls: [],
      });
    }

    // ---- Profiles ----
    if (method === "GET" && path === "/api/spelling/profiles") {
      const profiles = await db.listProfiles();
      return makeResponse(200, {
        profiles,
        default_profile_id: (profiles[0] && profiles[0].profile_id) || DBMod.DEFAULT_PROFILE_ID,
      });
    }
    if (method === "POST" && path === "/api/spelling/profiles") {
      try {
        const profile = await db.createProfile(bodyObj || {});
        return makeResponse(201, { profile });
      } catch (err) {
        return makeResponse(400, { error: err.message });
      }
    }

    // ---- Backup Export / Import ----
    if (method === "GET" && path === "/api/spelling/backup/export") {
      const allFlag = query.get("all_profiles") === "1";
      const pid = allFlag ? null : reqHeaders["x-profile-id"] || query.get("profile_id") || null;
      const backup = await db.exportFullBackup(pid);
      return makeResponse(200, backup);
    }
    if (method === "POST" && path === "/api/spelling/backup/import") {
      try {
        const result = await db.importFullBackup(bodyObj);
        return makeResponse(200, Object.assign({ ok: true }, result));
      } catch (err) {
        return makeResponse(400, { error: err.message });
      }
    }

    // Resolve active child profile for all remaining routes
    const resolved = await resolveProfile(reqHeaders, query, bodyObj);
    if (!resolved.ok) return makeResponse(404, { error: resolved.error });
    const profile = resolved.profile;
    const pid = profile.profile_id;
    const warmupCfg = getWarmupConfig();
    const now = Date.now() / 1000;

    // ---- Home Summary ----
    if (method === "GET" && path === "/api/spelling/home") {
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const attemptsMap = await db.listAllAttempts(pid);
      const activeLesson = await db.getActiveLesson(pid);
      const allLessons = await db.listLessons(pid);
      const completedLessonsCount = allLessons.filter((l) => l.status === "completed").length;

      let unstartedCount = 0;
      let practicedCount = 0;
      let masteredCount = 0;
      for (const w of words) {
        const p = progressMap[w.word_id] || progressMap[DBMod.normalizeWordKey(w.word)];
        const lvl = p ? Number(p.mastery_level || 0) : 0;
        if (lvl === 0) unstartedCount++;
        else practicedCount++;
        if (lvl === 5) masteredCount++;
      }

      const pq = Engine.buildPracticeQueue(words, progressMap, attemptsMap, warmupCfg, now);
      const totalTokens = await db.getTotalEffortTokens(pid);

      return makeResponse(200, {
        grade_level: 1,
        profile_id: pid,
        profile,
        active_lesson: activeLesson,
        completed_lessons_count: completedLessonsCount,
        total_words: words.length,
        unstarted_count: unstartedCount,
        practiced_count: practicedCount,
        ready_to_practice_count: pq.cold_start_simplest ? 0 : pq.ready_count,
        all_in_cooldown: pq.all_in_cooldown,
        next_practice_available_at: pq.next_available_at,
        cooldown_remaining_seconds: pq.cooldown_remaining_seconds,
        total_effort_tokens: totalTokens,
        mastered_count: masteredCount,
      });
    }

    // ---- Words List & Custom Word Add ----
    if (method === "GET" && path === "/api/spelling/words") {
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const attemptsMap = await db.listAllAttempts(pid);
      const enriched = words.map((w) => enrichWord(w, progressMap, attemptsMap, warmupCfg, now));
      const totalTokens = await db.getTotalEffortTokens(pid);
      const masteredCount = enriched.filter((w) => w.mastery_level === 5).length;

      return makeResponse(200, {
        grade_level: 1,
        profile_id: pid,
        profile,
        tiers: Engine.getAllTiers(),
        summary: {
          total_words: enriched.length,
          effort_tokens: totalTokens,
          mastered_count: masteredCount,
        },
        words: enriched,
      });
    }

    if (method === "POST" && path === "/api/spelling/words") {
      const rawWord = String((bodyObj && bodyObj.word) || "").trim().toLowerCase();
      if (!rawWord) return makeResponse(400, { error: "word is required" });
      const entry = Engine.makeFallbackWordEntry(rawWord, "Parent Custom Words", null, null);
      entry.source = (bodyObj && bodyObj.source) || "parent_custom";
      if (bodyObj && bodyObj.example_sentence) entry.example_sentence = bodyObj.example_sentence;
      if (bodyObj && bodyObj.teaching_tip) entry.teaching_tip = bodyObj.teaching_tip;
      if (bodyObj && bodyObj.is_rule_exception != null) {
        entry.is_rule_exception = Boolean(bodyObj.is_rule_exception);
      }
      if (bodyObj && bodyObj.mnemonic_text) {
        entry.mnemonic = {
          trick_text: String(bodyObj.mnemonic_text).trim(),
          highlight_chars: [],
          contrast_word: bodyObj.contrast_word || null,
          contrast_note: bodyObj.contrast_note || null,
        };
      }
      const saved = await db.upsertCustomWord(entry);
      return makeResponse(201, { word: saved });
    }

    // ---- PATCH /api/spelling/words/<word_id>/mnemonic ----
    const mnMatch = path.match(/^\/api\/spelling\/words\/([^/]+)\/mnemonic$/);
    if (method === "PATCH" && mnMatch) {
      const wid = decodeURIComponent(mnMatch[1]);
      const { words } = await getAllWordsForProfile(pid);
      const wordMeta = findWord(words, wid);
      if (!wordMeta) return makeResponse(404, { error: `Word '${wid}' not found` });
      const prog = await db.updateCustomMnemonic(
        pid,
        wordMeta.word_id,
        wordMeta.word,
        bodyObj ? bodyObj.custom_mnemonic_text : null
      );
      return makeResponse(200, { word: Object.assign({}, wordMeta, { custom_mnemonic_text: prog.custom_mnemonic_text }), progress: prog });
    }

    // ---- GET /api/spelling/words/<word_id>/timeline ----
    const tlMatch = path.match(/^\/api\/spelling\/words\/([^/]+)\/timeline$/);
    if (method === "GET" && tlMatch) {
      const wid = decodeURIComponent(tlMatch[1]);
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const wordMeta = findWord(words, wid);
      if (!wordMeta) return makeResponse(404, { error: `Word '${wid}' not found` });
      const prog = progressMap[wordMeta.word_id] || progressMap[DBMod.normalizeWordKey(wordMeta.word)] || null;
      const attempts = await db.listAttempts(pid, wordMeta.word, 50);
      const stats = Engine.computeTimelineStats(attempts, now, {
        mastery_level: prog ? prog.mastery_level : 0,
        level_changed_at: prog ? prog.level_changed_at : null,
      });
      return makeResponse(200, { word: wordMeta, progress: prog, timeline_stats: stats, attempts });
    }

    // ---- GET /api/spelling/teach/<word_id> ----
    const teachMatch = path.match(/^\/api\/spelling\/teach\/([^/]+)$/);
    if (method === "GET" && teachMatch) {
      const wid = decodeURIComponent(teachMatch[1]);
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const wordMeta = findWord(words, wid);
      if (!wordMeta) return makeResponse(404, { error: `Word '${wid}' not found` });
      const prog = progressMap[wordMeta.word_id] || progressMap[DBMod.normalizeWordKey(wordMeta.word)] || null;
      const attempts = await db.listAttempts(pid, wordMeta.word, 50);
      const level = prog ? Number(prog.mastery_level || 0) : 0;
      const stats = Engine.computeTimelineStats(attempts, now, { mastery_level: level });
      const card = Engine.buildTeachingCard(wordMeta, prog);
      const policy = Engine.determineInputPolicy(level, attempts, {
        config: warmupCfg.input_policy || null,
      });
      return makeResponse(200, {
        word: Object.assign({}, wordMeta, { mastery_level: level, input_policy: policy }),
        teaching_card: card,
        progress: prog,
        timeline_stats: stats,
        show_mnemonic_workshop: card.show_mnemonic_proactively,
        input_policy: policy,
      });
    }

    // ---- 10-Word Lessons ----
    if (method === "POST" && path === "/api/spelling/lesson/start") {
      const lessonSize = Number((bodyObj && bodyObj.lesson_size) || warmupCfg.lesson_size || 10);
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const attemptsMap = await db.listAllAttempts(pid);
      let lesson = await db.getActiveLesson(pid);

      if (!lesson) {
        const nextWords = Engine.selectNextLessonWords(words, progressMap, {
          lesson_size: lessonSize,
        });
        if (nextWords.length === 0) {
          return makeResponse(200, {
            lesson: null,
            words: [],
            remaining_word_ids: [],
            all_words_started: true,
          });
        }
        const allLessons = await db.listLessons(pid);
        lesson = await db.createLesson(pid, {
          lesson_number: allLessons.length + 1,
          word_ids: nextWords.map((w) => w.word_id),
        });
      }

      const completedSet = new Set(lesson.completed_word_ids || []);
      const remainingIds = (lesson.word_ids || []).filter((wid) => !completedSet.has(wid));
      const lessonWords = (lesson.word_ids || [])
        .map((wid) => findWord(words, wid))
        .filter(Boolean)
        .map((w) => {
          const enr = enrichWord(w, progressMap, attemptsMap, warmupCfg, now);
          enr.teaching_card = Engine.buildTeachingCard(
            w,
            progressMap[w.word_id] || progressMap[DBMod.normalizeWordKey(w.word)]
          );
          return enr;
        });

      return makeResponse(200, {
        lesson,
        words: lessonWords,
        remaining_word_ids: remainingIds,
        all_words_started: false,
      });
    }

    if (method === "POST" && path === "/api/spelling/lesson/complete-word") {
      const lessonId = bodyObj && bodyObj.lesson_id;
      const wordId = bodyObj && bodyObj.word_id;
      if (!lessonId || !wordId) {
        return makeResponse(400, { error: "lesson_id and word_id are required" });
      }
      const updated = await db.markLessonWordCompleted(lessonId, wordId);
      if (!updated) return makeResponse(404, { error: `Lesson '${lessonId}' not found` });
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const placements = (updated.word_ids || [])
        .map((wid) => {
          const w = findWord(words, wid);
          if (!w) return null;
          const prog = progressMap[w.word_id] || progressMap[DBMod.normalizeWordKey(w.word)];
          const lvl = prog ? Number(prog.mastery_level || 0) : 0;
          return {
            word_id: w.word_id,
            word: w.word,
            mastery_level: lvl,
            level_label: Engine.getTierInfo(lvl).label,
          };
        })
        .filter(Boolean);
      return makeResponse(200, {
        lesson: updated,
        lesson_completed: updated.status === "completed",
        word_placements: placements,
      });
    }

    // ---- Practice & Warmup Queues ----
    if (method === "POST" && (path === "/api/spelling/practice" || path === "/api/spelling/warmup")) {
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const attemptsMap = await db.listAllAttempts(pid);
      const cfg = Object.assign({}, warmupCfg);
      if (bodyObj && bodyObj.total_words != null) cfg.total_words = Number(bodyObj.total_words);
      if (bodyObj && bodyObj.input_mode) cfg.default_input_mode = String(bodyObj.input_mode);
      const ignoreCooldown = Boolean(bodyObj && bodyObj.ignore_cooldown);

      const q = Engine.buildPracticeQueue(words, progressMap, attemptsMap, cfg, now, {
        ignore_cooldown: ignoreCooldown,
      });
      const idKey = path.endsWith("/practice") ? "practice_id" : "warmup_id";
      return makeResponse(200, Object.assign({ [idKey]: DBMod.genId("prac") }, q));
    }

    // ---- Units List, Target Practice & Parent Unit Editor ----
    if (method === "GET" && path === "/api/spelling/units") {
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const units = Engine.listCurriculumUnits(words, progressMap, getUnitGuideMap());
      return makeResponse(200, { grade_level: 1, profile_id: pid, units });
    }

    const unitPutMatch = path.match(/^\/api\/spelling\/units\/([^/]+)$/);
    if (method === "PUT" && unitPutMatch) {
      const unitKey = decodeURIComponent(unitPutMatch[1]);
      const rawWords = (bodyObj && bodyObj.words) || [];
      if (!Array.isArray(rawWords) || rawWords.length === 0) {
        return makeResponse(400, { error: "words array must be non-empty" });
      }
      await db.upsertUnitOverride({
        unit_key: unitKey,
        unit_name: (bodyObj && bodyObj.unit_name) || null,
        school_week: bodyObj && bodyObj.school_week != null ? Number(bodyObj.school_week) : null,
        words: rawWords,
      });
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const units = Engine.listCurriculumUnits(words, progressMap, getUnitGuideMap());
      return makeResponse(200, { ok: true, unit_key: unitKey, units });
    }

    if (method === "POST" && path === "/api/spelling/target-practice") {
      const { words, progressMap } = await getAllWordsForProfile(pid);
      const attemptsMap = await db.listAllAttempts(pid);
      const q = Engine.buildTargetPracticeQueue(words, progressMap, attemptsMap, {
        unit_name: bodyObj ? bodyObj.unit_name : null,
        school_week: bodyObj ? bodyObj.school_week : null,
        word_ids: bodyObj ? bodyObj.word_ids : null,
        config: warmupCfg,
        now,
      });
      return makeResponse(200, Object.assign({ practice_id: DBMod.genId("tgt") }, q));
    }

    // ---- Typed Attempt ----
    if (method === "POST" && path === "/api/spelling/attempt") {
      const wid = bodyObj && bodyObj.word_id;
      const submittedText = String((bodyObj && bodyObj.submitted_text) || "");
      const context = String((bodyObj && bodyObj.context) || "practice");
      const usedMnemonic = Boolean(bodyObj && bodyObj.used_mnemonic);
      const isRetry = Boolean(bodyObj && bodyObj.is_retry);
      const parentOverride = Boolean(bodyObj && bodyObj.parent_override);

      const { words, progressMap } = await getAllWordsForProfile(pid);
      const wordMeta = findWord(words, wid);
      if (!wordMeta) return makeResponse(404, { error: `Word '${wid}' not found` });

      const prog = progressMap[wordMeta.word_id] || progressMap[DBMod.normalizeWordKey(wordMeta.word)];
      const level = prog ? Number(prog.mastery_level || 0) : 0;
      const prevAttempts = await db.listAttempts(pid, wordMeta.word, 50);

      if (level >= 4 && !parentOverride && Gemini.hasApiKey()) {
        const policy = Engine.determineInputPolicy(level, prevAttempts);
        return makeResponse(400, {
          error: "Level 4 and 5 words require handwriting (Paper Photo).",
          code: "handwriting_only",
          input_policy: policy,
        });
      }

      const evalResult = Engine.evaluateTypedAttempt(wordMeta.word, submittedText, prevAttempts, {
        word_meta: wordMeta,
      });
      const res = await recordAttemptAndProgress({
        profileId: pid,
        wordMeta,
        submittedText,
        evalResult,
        context,
        responseMode: "typing",
        usedMnemonic,
        isRetry,
      });
      return makeResponse(200, res);
    }

    // ---- Parent Photo Grader Override ----
    if (method === "POST" && path === "/api/spelling/attempt/override") {
      const attemptId = bodyObj && bodyObj.attempt_id;
      if (!attemptId) return makeResponse(400, { error: "attempt_id is required" });
      const orig = await db.getAttempt(attemptId);
      if (!orig || orig.profile_id !== pid) {
        return makeResponse(404, { error: `Attempt '${attemptId}' not found` });
      }
      const { words } = await getAllWordsForProfile(pid);
      const wordMeta = findWord(words, orig.word_id || orig.word);
      if (!wordMeta) return makeResponse(404, { error: "Word not found" });

      const allAtts = await db.listAttempts(pid, wordMeta.word, 50);
      const priorAttempts = allAtts.filter((a) => a.attempt_id !== attemptId);
      const curProg = await db.getProgress(pid, wordMeta.word);
      const preProg = Object.assign({}, curProg || {}, {
        mastery_level: orig.level_before,
        incorrect_count: Math.max(0, Number((curProg && curProg.incorrect_count) || 1) - 1),
        effort_tokens_earned: Math.max(
          0,
          Number((curProg && curProg.effort_tokens_earned) || 0) - Number(orig.effort_tokens_awarded || 0)
        ),
      });

      const evalResult = Engine.evaluateTypedAttempt(wordMeta.word, wordMeta.word, priorAttempts, {
        word_meta: wordMeta,
      });
      const progression = Engine.applyProgression(
        preProg,
        priorAttempts,
        evalResult,
        orig.context,
        orig.created_at,
        {
          word_meta: wordMeta,
          response_mode: orig.response_mode || "paper_photo",
        }
      );

      if (curProg && Number(curProg.mastery_level || 0) > Number(progression.updated_progress.mastery_level || 0)) {
        progression.updated_progress.mastery_level = Number(curProg.mastery_level);
        progression.level_after = Number(curProg.mastery_level);
      }

      const savedAttempt = await db.overrideAttemptCorrect(attemptId, {
        new_level_after: progression.level_after,
        leveled_up: progression.leveled_up,
        effort_tokens_awarded: progression.effort_tokens_awarded,
        diagnostics: { override_reason: (bodyObj && bodyObj.reason) || "parent_photo_override" },
      });
      const savedProgress = await db.upsertProgress(pid, progression.updated_progress);
      const enrichedWord = enrichWord(
        wordMeta,
        { [wordMeta.word_id]: savedProgress, [DBMod.normalizeWordKey(wordMeta.word)]: savedProgress },
        { [wordMeta.word_id]: [savedAttempt].concat(priorAttempts) },
        warmupCfg,
        now
      );

      return makeResponse(200, {
        attempt: savedAttempt,
        progress: savedProgress,
        timeline_stats: progression.timeline_stats,
        evaluation: Object.assign({}, evalResult, { is_correct: true, parent_override: true }),
        progression: Object.assign({}, progression, {
          celebration: progression.level_up_celebration,
          micro_celebration:
            progression.micro_celebrations.length > 0 ? progression.micro_celebrations[0] : null,
        }),
        word: enrichedWord,
      });
    }

    // ---- Voice Audio Attempt ----
    if (method === "POST" && path === "/api/spelling/audio-attempt") {
      let wordId, audioBlob, mimeType, context, mode, model, mockScenario, parentOverride;
      if (formData) {
        wordId = formData.get("word_id");
        audioBlob = formData.get("audio") || formData.get("file");
        mimeType = (audioBlob && audioBlob.type) || formData.get("mime_type") || "audio/webm";
        context = String(formData.get("context") || "practice");
        mode = String(formData.get("mode") || (Gemini.hasApiKey() ? "gemini" : "mock"));
        model = String(formData.get("model") || Gemini.DEFAULT_MODEL);
        mockScenario = String(formData.get("mock_scenario") || "perfect");
        parentOverride = String(formData.get("parent_override") || "") === "true";
      } else {
        wordId = bodyObj && bodyObj.word_id;
        context = String((bodyObj && bodyObj.context) || "practice");
        mode = String((bodyObj && bodyObj.mode) || (Gemini.hasApiKey() ? "gemini" : "mock"));
        model = String((bodyObj && bodyObj.model) || Gemini.DEFAULT_MODEL);
        mockScenario = String((bodyObj && bodyObj.mock_scenario) || "perfect");
        parentOverride = Boolean(bodyObj && bodyObj.parent_override);
        audioBlob = (bodyObj && bodyObj.audioBlob) || new Blob([], { type: "audio/webm" });
        mimeType = (bodyObj && bodyObj.mime_type) || "audio/webm";
      }

      const res = await gradeVoiceAudioDirectly({
        wordId,
        audioBlob,
        mimeType,
        context,
        profileId: pid,
        mode,
        model,
        mockScenario,
        parentOverride,
      });
      return makeResponse(res.status || (res.ok ? 200 : 400), res);
    }

    // ---- Treasure Tokens History & Redeem ----
    if (method === "GET" && path === "/api/spelling/tokens/history") {
      const history = await db.getEffortTokenHistory(pid, 50);
      return makeResponse(200, history);
    }

    if (method === "POST" && path === "/api/spelling/tokens/redeem") {
      const tokens = bodyObj ? bodyObj.tokens : null;
      const note = (bodyObj && bodyObj.note) || "";
      try {
        const res = await db.redeemEffortTokens(pid, tokens, note);
        const history = await db.getEffortTokenHistory(pid, 50);
        return makeResponse(200, Object.assign({ profile_id: pid }, res, { history }));
      } catch (err) {
        return makeResponse(400, { error: err.message });
      }
    }

    return makeResponse(404, { error: `Standalone route not found: ${method} ${path}` });
  }

  return {
    db,
    init,
    handleFetch,
    gradePaperPhotoDirectly,
    gradeVoiceAudioDirectly,
    syncBackupToHomeServer,
  };
});
