/* Pure JavaScript port of src/core/spelling_engine.py (Browser + Node UMD). */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.LocalSpellingEngine = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const SECONDS_PER_DAY = 86400.0;

  const DEFAULT_TIERS = {
    0: {
      level: 0,
      key: "not_started",
      label: "Not Started",
      short_label: "New",
      review_interval_days: 0.0,
      cooldown_hours: 0.0,
      tier_weight: 0.0,
      celebration_tier: "none",
      promote_rule: {
        min_streak: 1,
        recent_window: 1,
        min_recent_correct: 1,
        min_distinct_days: 0,
        distinct_days_since_level_change: false,
        min_recent_days_window: 0,
      },
    },
    1: {
      level: 1,
      key: "tier_1",
      label: "Tier 1 (Starting)",
      short_label: "Starting",
      review_interval_days: 1.0,
      cooldown_hours: 2.0,
      tier_weight: 25.0,
      celebration_tier: "first_step",
      promote_rule: {
        min_streak: 2,
        recent_window: 3,
        min_recent_correct: 2,
        min_distinct_days: 0,
        distinct_days_since_level_change: false,
        min_recent_days_window: 0,
      },
    },
    2: {
      level: 2,
      key: "tier_2",
      label: "Tier 2 (Building)",
      short_label: "Building",
      review_interval_days: 2.5,
      cooldown_hours: 6.0,
      tier_weight: 22.0,
      celebration_tier: "bronze",
      promote_rule: {
        min_streak: 2,
        recent_window: 4,
        min_recent_correct: 3,
        min_distinct_days: 2,
        distinct_days_since_level_change: false,
        min_recent_days_window: 0,
      },
    },
    3: {
      level: 3,
      key: "tier_3",
      label: "Tier 3 (Getting Strong)",
      short_label: "Strong",
      review_interval_days: 6.0,
      cooldown_hours: 12.0,
      tier_weight: 16.0,
      celebration_tier: "silver",
      promote_rule: {
        min_streak: 2,
        recent_window: 4,
        min_recent_correct: 3,
        min_distinct_days: 2,
        distinct_days_since_level_change: true,
        min_recent_days_window: 0,
      },
    },
    4: {
      level: 4,
      key: "tier_4",
      label: "Tier 4 (Almost Mastered)",
      short_label: "Almost",
      review_interval_days: 12.0,
      cooldown_hours: 24.0,
      tier_weight: 10.0,
      celebration_tier: "gold",
      promote_rule: {
        min_streak: 3,
        recent_window: 5,
        min_recent_correct: 4,
        min_distinct_days: 3,
        distinct_days_since_level_change: false,
        min_recent_days_window: 14,
      },
    },
    5: {
      level: 5,
      key: "tier_5",
      label: "Tier 5 (Mastered)",
      short_label: "Mastered",
      review_interval_days: 25.0,
      cooldown_hours: 48.0,
      tier_weight: 6.0,
      celebration_tier: "mastered",
      promote_rule: null,
    },
  };

  const EFFORT_TOKEN_REWARDS = {
    correct_word: 1,
    handwriting_bonus: 1,
    level_up: 1,
    word_mastered: 2,
    challenging_word: 1,
    bounce_back_retry: 1,
    breakthrough: 1,
    closer_than_last_time: 1,
    mnemonic_exploration: 1,
    warmup_completion: 2,
  };

  const DEFAULT_WARMUP_CONFIG = {
    total_words: 12,
    lesson_size: 10,
    mix: { challenging: 4, developing: 4, confident: 4 },
    default_input_mode: "paper_photo",
  };

  const DEFAULT_INPUT_POLICY_CONFIG = {
    target_typing_ratio: 0.3,
    max_typing_ratio: 0.4,
    handwriting_only_min_level: 4,
  };

  const DIFFICULTY_ORDER = { easier: 0, standard: 1, stretch: 2 };

  const REVERSAL_PAIRS = {
    b: "d",
    d: "b",
    p: "q",
    q: "p",
    n: "u",
    u: "n",
    m: "w",
    w: "m",
  };

  const REVERSAL_REMEDIATION_MAP = {
    b: "rem-letter-b",
    d: "rem-letter-d",
    p: "rem-letter-p",
    q: "rem-letter-q",
  };

  function nowSec(now) {
    return now == null ? Date.now() / 1000 : Number(now);
  }

  function roundTo(val, digits) {
    const f = Math.pow(10, digits);
    return Math.round(val * f) / f;
  }

  function slugify(str) {
    return (
      String(str || "")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "") || "unit"
    );
  }

  function getTierInfo(level, tiers) {
    const table = tiers || DEFAULT_TIERS;
    const clamped = Math.max(0, Math.min(5, Math.trunc(Number(level) || 0)));
    return Object.assign({}, table[clamped]);
  }

  function getAllTiers(tiers) {
    const table = tiers || DEFAULT_TIERS;
    return Object.keys(table)
      .map(Number)
      .sort((a, b) => a - b)
      .map((lvl) => Object.assign({}, table[lvl]));
  }

  function localDateFromTimestamp(ts) {
    const d = new Date(Number(ts) * 1000);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function sortAttemptsAsc(attempts) {
    if (!Array.isArray(attempts) || attempts.length === 0) return [];
    return attempts
      .slice()
      .sort((a, b) => Number(a.created_at || 0) - Number(b.created_at || 0));
  }

  function damerauLevenshteinDistance(a, b) {
    const lenA = a.length;
    const lenB = b.length;
    if (lenA === 0) return lenB;
    if (lenB === 0) return lenA;
    const dp = Array.from({ length: lenA + 1 }, () => new Array(lenB + 1).fill(0));
    for (let i = 0; i <= lenA; i++) dp[i][0] = i;
    for (let j = 0; j <= lenB; j++) dp[0][j] = j;
    for (let i = 1; i <= lenA; i++) {
      for (let j = 1; j <= lenB; j++) {
        const cost = a[i - 1] === b[j - 1] ? 0 : 1;
        dp[i][j] = Math.min(
          dp[i - 1][j] + 1,
          dp[i][j - 1] + 1,
          dp[i - 1][j - 1] + cost
        );
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          dp[i][j] = Math.min(dp[i][j], dp[i - 2][j - 2] + 1);
        }
      }
    }
    return dp[lenA][lenB];
  }

  function computeSimilarityScore(targetWord, submittedText) {
    const target = String(targetWord || "").trim().toLowerCase();
    const submitted = String(submittedText || "").trim().toLowerCase();
    if (!target && !submitted) return 1.0;
    if (!target || !submitted) return 0.0;
    if (target === submitted) return 1.0;

    const maxLen = Math.max(target.length, submitted.length);
    const editDist = damerauLevenshteinDistance(target, submitted);
    const editSim = Math.max(0.0, 1.0 - editDist / maxLen);
    const minLen = Math.min(target.length, submitted.length);
    let posMatches = 0;
    for (let i = 0; i < minLen; i++) {
      if (target[i] === submitted[i]) posMatches++;
    }
    const posSim = posMatches / maxLen;
    const blended = 0.65 * editSim + 0.35 * posSim;
    return roundTo(Math.max(0.0, Math.min(1.0, blended)), 4);
  }

  function computeLetterDiff(targetWord, submittedText) {
    const target = String(targetWord || "").trim().toLowerCase();
    const submitted = String(submittedText || "").trim().toLowerCase();
    const maxLen = Math.max(target.length, submitted.length);
    const diff = [];
    for (let i = 0; i < maxLen; i++) {
      const tCh = i < target.length ? target[i] : null;
      const sCh = i < submitted.length ? submitted[i] : null;
      let status = "match";
      if (tCh === null) status = "extra";
      else if (sCh === null) status = "missing";
      else if (tCh !== sCh) status = "replace";
      diff.push({ target: tCh, submitted: sCh, status });
    }
    return diff;
  }

  function detectAdjacentTransposition(target, submitted) {
    if (target.length !== submitted.length) return null;
    const diffs = [];
    for (let i = 0; i < target.length; i++) {
      if (target[i] !== submitted[i]) diffs.push(i);
    }
    if (diffs.length === 2 && diffs[1] === diffs[0] + 1) {
      const [i, j] = diffs;
      if (target[i] === submitted[j] && target[j] === submitted[i]) {
        return [target[i], target[j]];
      }
    }
    return null;
  }

  function evaluateTypedAttempt(targetWord, submittedText, previousAttempts, options) {
    const opts = options || {};
    const wordMeta = opts.word_meta || opts.wordMeta || null;
    const cleanTarget = String(targetWord || "").trim().toLowerCase();
    const cleanSubmitted = String(submittedText || "").trim();
    const normSubmitted = cleanSubmitted.toLowerCase();
    const isCorrect = normSubmitted === cleanTarget && cleanTarget.length > 0;
    const similarity = computeSimilarityScore(cleanTarget, normSubmitted);
    const letterDiff = computeLetterDiff(cleanTarget, normSubmitted);
    const matchedLetters = letterDiff.filter((item) => item.status === "match").length;

    const sortedPrev = sortAttemptsAsc(previousAttempts);
    const lastPrev = sortedPrev.length > 0 ? sortedPrev[sortedPrev.length - 1] : null;
    let prevSim = null;
    if (lastPrev) {
      if (lastPrev.similarity_score != null) {
        prevSim = Number(lastPrev.similarity_score);
      } else {
        prevSim = computeSimilarityScore(cleanTarget, String(lastPrev.submitted_text || ""));
      }
    }

    const prevWasMiss = Boolean(lastPrev && !lastPrev.is_correct);
    const closerThanLastTime = Boolean(
      !isCorrect && prevWasMiss && prevSim != null && similarity > prevSim + 0.01
    );
    const improvedOverPrevious = closerThanLastTime;

    const mnemonic = (wordMeta && wordMeta.mnemonic) || {};
    const highlightChars = (mnemonic.highlight_chars || [])
      .filter(Boolean)
      .map((c) => String(c).toLowerCase());
    const rememberedHighlightChars = highlightChars.filter((ch) =>
      normSubmitted.includes(ch)
    );

    const hints = [];
    if (!isCorrect) {
      const swap = detectAdjacentTransposition(cleanTarget, normSubmitted);
      if (swap) {
        hints.push(
          `So close! Swap '${swap[1]}' and '${swap[0]}' so it goes '${swap[0]}${swap[1]}'.`
        );
      }
      for (const item of letterDiff) {
        if (item.target && item.submitted && REVERSAL_PAIRS[item.target] === item.submitted) {
          hints.push(
            `Watch out for '${item.target}' vs '${item.submitted}' — check which way '${item.target}' faces!`
          );
          break;
        }
      }
      if (closerThanLastTime) {
        let msg = `Getting closer! You matched ${matchedLetters} of ${cleanTarget.length} letters — better than last time!`;
        if (rememberedHighlightChars.length > 0) {
          msg += ` And you remembered ${rememberedHighlightChars.map((c) => `'${c}'`).join(", ")}!`;
        }
        hints.unshift(msg);
      }
    }

    return {
      target_word: cleanTarget,
      submitted_text: cleanSubmitted,
      is_correct: isCorrect,
      similarity_score: similarity,
      matched_letters: matchedLetters,
      total_letters: cleanTarget.length,
      previous_similarity_score: prevSim,
      closer_than_last_time: closerThanLastTime,
      improved_over_previous: improvedOverPrevious,
      letter_diff: letterDiff,
      remembered_highlight_chars: rememberedHighlightChars,
      hints,
    };
  }

  function computeTimelineStats(attempts, now, options) {
    const opts = options || {};
    const currentTs = nowSec(now);
    const masteryLevel = Number(opts.mastery_level ?? opts.masteryLevel ?? 0);
    const levelChangedAt = opts.level_changed_at ?? opts.levelChangedAt ?? null;
    const tiers = opts.tiers || null;

    const ordered = sortAttemptsAsc(attempts);
    const total = ordered.length;
    const correctCount = ordered.filter((a) => Boolean(a.is_correct)).length;
    const incorrectCount = total - correctCount;
    const lifetimeAccuracy = total ? roundTo(correctCount / total, 4) : 0.0;

    const last5 = ordered.slice(-5);
    const last5Correct = last5.filter((a) => Boolean(a.is_correct)).length;
    const last5Accuracy = last5.length ? roundTo(last5Correct / last5.length, 4) : 0.0;

    const cutoff14d = currentTs - 14.0 * SECONDS_PER_DAY;
    const last14d = ordered.filter((a) => Number(a.created_at || 0) >= cutoff14d);
    const last14dCorrect = last14d.filter((a) => Boolean(a.is_correct)).length;
    const last14dAccuracy = last14d.length ? roundTo(last14dCorrect / last14d.length, 4) : 0.0;

    let recencyScore = 0.0;
    if (total > 0) {
      let weightedHits = 0.0;
      let weightedTotal = 0.0;
      for (let idx = 0; idx < ordered.length; idx++) {
        const attempt = ordered[ordered.length - 1 - idx];
        const orderWeight = Math.pow(0.72, idx);
        const ageDays = Math.max(
          0.0,
          (currentTs - Number(attempt.created_at ?? currentTs)) / SECONDS_PER_DAY
        );
        const timeWeight = Math.pow(0.96, Math.min(ageDays, 60.0));
        const w = orderWeight * timeWeight;
        weightedTotal += w;
        if (attempt.is_correct) weightedHits += w;
      }
      recencyScore = weightedTotal > 0 ? roundTo(weightedHits / weightedTotal, 4) : 0.0;
    }

    const correctDays = new Set();
    const correctDaysSinceLevel = new Set();
    const correctDays14d = new Set();
    for (const a of ordered) {
      if (!a.is_correct) continue;
      const ts = Number(a.created_at ?? currentTs);
      const dayStr = String(a.local_date || localDateFromTimestamp(ts));
      correctDays.add(dayStr);
      if (levelChangedAt == null || ts > Number(levelChangedAt)) {
        correctDaysSinceLevel.add(dayStr);
      }
      if (ts >= cutoff14d) {
        correctDays14d.add(dayStr);
      }
    }

    const tier = getTierInfo(masteryLevel, tiers);
    const targetInterval = Number(tier.review_interval_days || 0.0);
    let trend = "steady";
    if (total > 0) {
      const lastTs = Number(ordered[ordered.length - 1].created_at ?? currentTs);
      const ageSinceLastDays = Math.max(0.0, (currentTs - lastTs) / SECONDS_PER_DAY);
      const recentSlice = ordered.slice(-3);
      const olderSlice = ordered.slice(0, Math.max(0, ordered.length - 3));
      const recentAcc =
        recentSlice.filter((a) => Boolean(a.is_correct)).length / recentSlice.length;
      const olderAcc =
        olderSlice.length > 0
          ? olderSlice.filter((a) => Boolean(a.is_correct)).length / olderSlice.length
          : null;
      const latestIsMiss = !ordered[ordered.length - 1].is_correct;

      if (masteryLevel >= 1 && targetInterval > 0 && ageSinceLastDays > 2.0 * targetInterval) {
        trend = "slipping";
      } else if (
        latestIsMiss &&
        ((olderAcc !== null && recentAcc < olderAcc - 0.05) ||
          masteryLevel >= 2 ||
          correctCount >= 2)
      ) {
        trend = "slipping";
      } else if (olderAcc !== null && recentAcc < olderAcc - 0.15) {
        trend = "slipping";
      } else if (olderAcc !== null && recentAcc > olderAcc + 0.05) {
        trend = "rising";
      } else if (
        total >= 2 &&
        ordered.slice(-2).every((a) => Boolean(a.is_correct)) &&
        incorrectCount > 0
      ) {
        trend = "rising";
      } else {
        trend = "steady";
      }
    }

    const dotWindow = ordered.slice(-8);
    const timelineDots = dotWindow.map((a) => {
      const ts = Number(a.created_at ?? currentTs);
      return {
        attempt_id: a.attempt_id || null,
        is_correct: Boolean(a.is_correct),
        symbol: a.is_correct ? "●" : "○",
        local_date: String(a.local_date || localDateFromTimestamp(ts)),
        created_at: ts,
        similarity_score: Number(a.similarity_score ?? (a.is_correct ? 1.0 : 0.0)),
        submitted_text: String(a.submitted_text || ""),
      };
    });

    return {
      correct_count: correctCount,
      incorrect_count: incorrectCount,
      total_attempts: total,
      lifetime_accuracy: lifetimeAccuracy,
      last_5_attempts: last5.length,
      last_5_correct: last5Correct,
      last_5_accuracy: last5Accuracy,
      last_14d_attempts: last14d.length,
      last_14d_correct: last14dCorrect,
      last_14d_accuracy: last14dAccuracy,
      recency_score: recencyScore,
      trend,
      distinct_correct_days: correctDays.size,
      distinct_correct_days_since_level_change: correctDaysSinceLevel.size,
      distinct_correct_days_last_14d: correctDays14d.size,
      timeline_dots: timelineDots,
      timeline_strip: timelineDots.map((d) => d.symbol).join(" "),
    };
  }

  function computeProgressToNextLevel(
    masteryLevel,
    currentStreak,
    timelineStats,
    recentAttemptsAsc,
    tiers
  ) {
    const tier = getTierInfo(masteryLevel, tiers);
    const rule = tier.promote_rule;
    if (!rule || masteryLevel >= 5) {
      return {
        current_level: masteryLevel,
        next_level: null,
        next_level_label: null,
        is_max_level: true,
        hits_current: 1,
        hits_required: 1,
        streak_current: currentStreak,
        streak_required: 0,
        days_current: Number(timelineStats.distinct_correct_days || 0),
        days_required: 0,
        percent: 100,
        summary_text: "Mastered! Keep refreshing for Gold Star bonuses!",
      };
    }

    const nextLevel = masteryLevel + 1;
    const nextTier = getTierInfo(nextLevel, tiers);
    const nextLabel = nextTier.label;

    const recentWindow = Number(rule.recent_window);
    const minRecentCorrect = Number(rule.min_recent_correct);
    const minStreak = Number(rule.min_streak);
    const minDays = Number(rule.min_distinct_days || 0);
    const useSinceLevel = Boolean(rule.distinct_days_since_level_change);

    const windowSlice =
      recentWindow > 0 ? (recentAttemptsAsc || []).slice(-recentWindow) : [];
    const recentHits = windowSlice.filter((a) => Boolean(a.is_correct)).length;
    const daysCurrent = Number(
      useSinceLevel
        ? timelineStats.distinct_correct_days_since_level_change
        : timelineStats.distinct_correct_days
    );

    const parts = [];
    if (minRecentCorrect > 0) parts.push(Math.min(1.0, recentHits / minRecentCorrect));
    if (minStreak > 0) parts.push(Math.min(1.0, currentStreak / minStreak));
    if (minDays > 0) parts.push(Math.min(1.0, daysCurrent / minDays));
    let percent = parts.length
      ? Math.round((parts.reduce((s, v) => s + v, 0) / parts.length) * 100)
      : 0;
    percent = Math.min(99, percent);

    const hitsNeeded = Math.max(0, minRecentCorrect - recentHits);
    const streakNeeded = Math.max(0, minStreak - currentStreak);
    const daysNeeded = Math.max(0, minDays - daysCurrent);

    let summary;
    if (hitsNeeded === 0 && streakNeeded === 0 && daysNeeded > 0) {
      const dayWord = daysNeeded === 1 ? "day" : "days";
      summary = `Nailed it! Spell it right on ${daysNeeded} more ${dayWord} to jump to ${nextLabel}!`;
    } else if (streakNeeded > 0 && hitsNeeded === 0) {
      summary = `Almost there! ${streakNeeded} more in a row toward ${nextLabel}!`;
    } else {
      const shownHits = Math.min(recentHits, minRecentCorrect);
      summary = `Awesome! ${shownHits} of ${minRecentCorrect} hits toward ${nextLabel}!`;
    }

    return {
      current_level: masteryLevel,
      next_level: nextLevel,
      next_level_label: nextLabel,
      is_max_level: false,
      hits_current: Math.min(recentHits, minRecentCorrect),
      hits_required: minRecentCorrect,
      streak_current: Math.min(currentStreak, minStreak),
      streak_required: minStreak,
      days_current: minDays > 0 ? Math.min(daysCurrent, minDays) : daysCurrent,
      days_required: minDays,
      percent,
      summary_text: summary,
    };
  }

  function checkPromotion(level, currentStreak, timelineStats, attemptsAsc, tiers) {
    const tier = getTierInfo(level, tiers);
    const rule = tier.promote_rule;
    if (!rule || level >= 5) return false;
    if (currentStreak < Number(rule.min_streak)) return false;

    const recentWindow = Number(rule.recent_window);
    const minRecentCorrect = Number(rule.min_recent_correct);
    const recentSlice = recentWindow > 0 ? attemptsAsc.slice(-recentWindow) : [];
    const recentCorrect = recentSlice.filter((a) => Boolean(a.is_correct)).length;
    if (recentCorrect < minRecentCorrect) return false;

    const minDays = Number(rule.min_distinct_days || 0);
    if (minDays > 0) {
      const days = Number(
        rule.distinct_days_since_level_change
          ? timelineStats.distinct_correct_days_since_level_change
          : timelineStats.distinct_correct_days
      );
      if (days < minDays) return false;
    }

    const minRecentDaysWindow = Number(rule.min_recent_days_window || 0);
    if (
      minRecentDaysWindow > 0 &&
      Number(timelineStats.distinct_correct_days_last_14d || 0) < 1
    ) {
      return false;
    }

    return true;
  }

  function applyProgression(progress, attempts, evalResult, context, now, options) {
    const opts = options || {};
    const ctx = context || "warmup";
    const currentTs = nowSec(now);
    const localDate = localDateFromTimestamp(currentTs);
    const priorAttempts = sortAttemptsAsc(attempts);
    const wordMeta = opts.word_meta || opts.wordMeta || null;
    const bucket = opts.bucket || null;
    const usedMnemonic = Boolean(opts.used_mnemonic ?? opts.usedMnemonic ?? false);
    const isRetry = Boolean(opts.is_retry ?? opts.isRetry ?? false);
    const responseMode = String(opts.response_mode ?? opts.responseMode ?? "typing");
    const tiers = opts.tiers || null;

    const p = progress || {};
    const gradeLevel = Number(p.grade_level || (wordMeta && wordMeta.grade_level) || 1);
    const wordId = String(p.word_id || (wordMeta && wordMeta.word_id) || "");
    const word = String(
      p.word || (wordMeta && wordMeta.word) || evalResult.target_word || ""
    ).trim();

    const levelBefore = Number(p.mastery_level || 0);
    const prevCorrect = Number(p.correct_count || 0);
    const prevIncorrect = Number(p.incorrect_count || 0);
    const prevStreak = Number(p.current_streak || 0);
    let bestStreak = Number(p.best_streak || 0);
    const prevEffortTokens = Number(p.effort_tokens_earned || 0);
    const prevNeedsReteach = Boolean(p.needs_reteach);
    const customMnemonicText = p.custom_mnemonic_text ?? null;
    let introducedAt = p.introduced_at ?? null;
    let lastCorrectAt = p.last_correct_at ?? null;
    let lastIncorrectAt = p.last_incorrect_at ?? null;
    let levelChangedAt = p.level_changed_at ?? null;

    const isCorrect = Boolean(evalResult.is_correct);
    const similarityScore = Number(
      evalResult.similarity_score ?? (isCorrect ? 1.0 : 0.0)
    );

    const syntheticAttempt = {
      is_correct: isCorrect,
      similarity_score: similarityScore,
      submitted_text: String(evalResult.submitted_text || ""),
      created_at: currentTs,
      local_date: localDate,
      context: ctx,
      response_mode: responseMode,
    };
    const allAttemptsAsc = priorAttempts.concat([syntheticAttempt]);

    const statsForCheck = computeTimelineStats(allAttemptsAsc, currentTs, {
      mastery_level: levelBefore,
      level_changed_at: levelChangedAt,
      tiers,
    });

    let levelAfter = levelBefore;
    let needsReteach = prevNeedsReteach;
    let reviewSoon = false;
    let maintenanceRefresh = false;
    let correctCount = prevCorrect;
    let incorrectCount = prevIncorrect;
    let currentStreak = prevStreak;
    let nextReviewAt = currentTs;

    if (isCorrect) {
      correctCount = prevCorrect + 1;
      currentStreak = prevStreak + 1;
      bestStreak = Math.max(bestStreak, currentStreak);
      lastCorrectAt = currentTs;
      needsReteach = false;

      if (levelBefore === 5) {
        levelAfter = 5;
        maintenanceRefresh = true;
      } else if (
        checkPromotion(levelBefore, currentStreak, statsForCheck, allAttemptsAsc, tiers)
      ) {
        levelAfter = Math.min(5, levelBefore + 1);
      }

      if (introducedAt == null && levelAfter >= 1) introducedAt = currentTs;
      if (levelAfter !== levelBefore) levelChangedAt = currentTs;

      const nextTier = getTierInfo(levelAfter, tiers);
      nextReviewAt = currentTs + Number(nextTier.review_interval_days) * SECONDS_PER_DAY;
    } else {
      incorrectCount = prevIncorrect + 1;
      currentStreak = 0;
      lastIncorrectAt = currentTs;

      const last2Misses =
        allAttemptsAsc.length >= 2 &&
        !allAttemptsAsc[allAttemptsAsc.length - 1].is_correct &&
        !allAttemptsAsc[allAttemptsAsc.length - 2].is_correct;
      const last3 = allAttemptsAsc.slice(-3);
      const missesInLast3 = last3.filter((a) => !a.is_correct).length;

      if (levelBefore === 0) {
        levelAfter = 0;
        nextReviewAt = currentTs;
      } else if (levelBefore === 1) {
        levelAfter = 1;
        nextReviewAt = currentTs + 1.0 * SECONDS_PER_DAY;
        if (last2Misses) needsReteach = true;
      } else if (levelBefore === 2) {
        if (missesInLast3 >= 2) {
          levelAfter = 1;
          needsReteach = true;
          nextReviewAt = currentTs + 1.0 * SECONDS_PER_DAY;
        } else {
          levelAfter = 2;
          reviewSoon = true;
          nextReviewAt = currentTs + 1.0 * SECONDS_PER_DAY;
        }
      } else if (levelBefore === 3) {
        if (missesInLast3 >= 2) {
          levelAfter = 2;
          needsReteach = true;
          nextReviewAt = currentTs + 1.0 * SECONDS_PER_DAY;
        } else {
          levelAfter = 3;
          reviewSoon = true;
          nextReviewAt = currentTs + 2.0 * SECONDS_PER_DAY;
        }
      } else if (levelBefore === 4) {
        levelAfter = 3;
        reviewSoon = true;
        nextReviewAt = currentTs + 2.0 * SECONDS_PER_DAY;
      } else {
        if (last2Misses) {
          levelAfter = 4;
          nextReviewAt = currentTs + 2.0 * SECONDS_PER_DAY;
        } else {
          levelAfter = 5;
          reviewSoon = true;
          nextReviewAt = currentTs + 2.0 * SECONDS_PER_DAY;
        }
      }

      if (levelAfter !== levelBefore) levelChangedAt = currentTs;
    }

    const leveledUp = levelAfter > levelBefore;
    const steppedBack = levelAfter < levelBefore;

    const lastPrior = priorAttempts.length > 0 ? priorAttempts[priorAttempts.length - 1] : null;
    const isBreakthrough = Boolean(isCorrect && prevIncorrect >= 2 && prevCorrect === 0);
    const isBounceBack = Boolean(
      isCorrect &&
        (isRetry ||
          (lastPrior &&
            !lastPrior.is_correct &&
            (String(lastPrior.local_date || "") === localDate ||
              currentTs - Number(lastPrior.created_at || 0) <= 3600.0)))
    );

    const wasChallenging =
      bucket === "challenging" ||
      prevNeedsReteach ||
      (prevIncorrect >= 2 && levelBefore <= 2);

    const closerMiss = Boolean(!isCorrect && evalResult.closer_than_last_time);
    const mnemonicBonusEligible = Boolean(
      usedMnemonic && (ctx === "reteach" || prevNeedsReteach || prevIncorrect > 0)
    );

    let effortTokensAwarded = 0;
    const effortTokenReasons = [];
    const earnedHandwritingBonus = Boolean(isCorrect && responseMode === "paper_photo");
    if (isCorrect) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.correct_word;
      effortTokenReasons.push("correct_word");
      if (earnedHandwritingBonus) {
        effortTokensAwarded += EFFORT_TOKEN_REWARDS.handwriting_bonus;
        effortTokenReasons.push("handwriting_bonus");
      }
      if (leveledUp && levelAfter === 5) {
        effortTokensAwarded += EFFORT_TOKEN_REWARDS.word_mastered;
        effortTokenReasons.push("word_mastered");
      } else if (leveledUp) {
        effortTokensAwarded += EFFORT_TOKEN_REWARDS.level_up;
        effortTokenReasons.push("level_up");
      }
    }
    if (wasChallenging) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.challenging_word;
      effortTokenReasons.push("challenging_word");
    }
    if (isBounceBack) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.bounce_back_retry;
      effortTokenReasons.push("bounce_back_retry");
    }
    if (isBreakthrough) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.breakthrough;
      effortTokenReasons.push("breakthrough");
    }
    if (closerMiss) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.closer_than_last_time;
      effortTokenReasons.push("closer_than_last_time");
    }
    if (mnemonicBonusEligible) {
      effortTokensAwarded += EFFORT_TOKEN_REWARDS.mnemonic_exploration;
      effortTokenReasons.push("mnemonic_exploration");
    }

    const microCelebrations = [];
    if (earnedHandwritingBonus) {
      microCelebrations.push({
        type: "handwriting_bonus",
        title: "Writing Bonus!",
        message: `+1 extra Treasure Token for writing '${word}' on paper!`,
        tokens: EFFORT_TOKEN_REWARDS.handwriting_bonus,
      });
    }
    if (isBreakthrough) {
      microCelebrations.push({
        type: "breakthrough",
        title: "Breakthrough!",
        message: `You conquered '${word}' after sticking with it!`,
        tokens: EFFORT_TOKEN_REWARDS.breakthrough,
      });
    }
    if (isBounceBack) {
      microCelebrations.push({
        type: "bounce_back",
        title: "Bounce-Back Star!",
        message: `You used the hint and nailed '${word}' on the retry! +1 Brain-Builder Token.`,
        tokens: EFFORT_TOKEN_REWARDS.bounce_back_retry,
      });
    }
    if (closerMiss) {
      const matched = evalResult.matched_letters || 0;
      const totalL = evalResult.total_letters || word.length;
      microCelebrations.push({
        type: "closer_than_last_time",
        title: "Closer Than Last Time!",
        message: `You got ${matched} of ${totalL} letters right — even closer than before!`,
        tokens: EFFORT_TOKEN_REWARDS.closer_than_last_time,
      });
    }
    if (wasChallenging) {
      microCelebrations.push({
        type: "effort_token",
        title: "Brain-Builder Effort!",
        message: `+1 Effort Token for tackling a challenging word ('${word}')!`,
        tokens: EFFORT_TOKEN_REWARDS.challenging_word,
      });
    }
    if (mnemonicBonusEligible) {
      microCelebrations.push({
        type: "mnemonic_exploration",
        title: "Memory-Trick Explorer!",
        message: `+1 Effort Token for using a memory trick on '${word}'!`,
        tokens: EFFORT_TOKEN_REWARDS.mnemonic_exploration,
      });
    }
    if (maintenanceRefresh) {
      microCelebrations.push({
        type: "maintenance_refresh",
        title: "Gold Star Refresh!",
        message: `'${word}' is still rock-solid at Mastered!`,
        tokens: 0,
      });
    }

    const tierAfter = getTierInfo(levelAfter, tiers);
    let levelUpCelebration = null;
    if (leveledUp) {
      const isMastered = levelAfter === 5;
      levelUpCelebration = {
        level_before: levelBefore,
        level_after: levelAfter,
        level_label: tierAfter.label,
        celebration_tier: tierAfter.celebration_tier,
        is_mastered: isMastered,
        title: isMastered ? "Word Mastered!" : "Level Up!",
        message: isMastered
          ? `Amazing! '${word}' reached ${tierAfter.label}!`
          : `Level Up! '${word}' climbed from Level ${levelBefore} to Level ${levelAfter} (${tierAfter.label})!`,
      };
    }

    const isRuleException = Boolean(wordMeta && wordMeta.is_rule_exception);
    const recentMisses = allAttemptsAsc.slice(-3).filter((a) => !a.is_correct).length;
    const showMnemonicWorkshop = Boolean(
      needsReteach || (!isCorrect && (isRuleException || recentMisses >= 2))
    );

    const finalStats = computeTimelineStats(allAttemptsAsc, currentTs, {
      mastery_level: levelAfter,
      level_changed_at: levelChangedAt,
      tiers,
    });
    const progressToNext = computeProgressToNextLevel(
      levelAfter,
      currentStreak,
      finalStats,
      allAttemptsAsc,
      tiers
    );

    const updatedProgress = {
      grade_level: gradeLevel,
      word_id: wordId,
      word,
      mastery_level: levelAfter,
      correct_count: correctCount,
      incorrect_count: incorrectCount,
      current_streak: currentStreak,
      best_streak: bestStreak,
      effort_tokens_earned: prevEffortTokens + effortTokensAwarded,
      needs_reteach: needsReteach,
      custom_mnemonic_text: customMnemonicText,
      introduced_at: introducedAt,
      last_attempted_at: currentTs,
      last_correct_at: lastCorrectAt,
      last_incorrect_at: lastIncorrectAt,
      next_review_at: nextReviewAt,
      level_changed_at: levelChangedAt,
    };

    return {
      level_before: levelBefore,
      level_after: levelAfter,
      level_label: tierAfter.label,
      leveled_up: leveledUp,
      stepped_back: steppedBack,
      needs_reteach: needsReteach,
      review_soon: reviewSoon,
      is_breakthrough: isBreakthrough,
      is_bounce_back: isBounceBack,
      show_mnemonic_workshop: showMnemonicWorkshop,
      next_review_at: nextReviewAt,
      effort_tokens_awarded: effortTokensAwarded,
      effort_token_reasons: effortTokenReasons,
      level_up_celebration: levelUpCelebration,
      micro_celebrations: microCelebrations,
      progress_to_next_level: progressToNext,
      timeline_stats: finalStats,
      updated_progress: updatedProgress,
    };
  }

  function classifyWordBucket(progress, timelineStats) {
    const totalAttempts = Number(timelineStats.total_attempts || 0);
    if (!progress || (Number(progress.mastery_level || 0) === 0 && totalAttempts === 0)) {
      return "new";
    }
    const masteryLevel = Number(progress.mastery_level || 0);
    const needsReteach = Boolean(progress.needs_reteach);
    const correctCount = Number(progress.correct_count ?? timelineStats.correct_count ?? 0);
    const incorrectCount = Number(
      progress.incorrect_count ?? timelineStats.incorrect_count ?? 0
    );
    const last5Acc = Number(timelineStats.last_5_accuracy || 0.0);
    const trend = String(timelineStats.trend || "steady");

    if (
      needsReteach ||
      (totalAttempts > 0 && last5Acc < 0.6) ||
      (incorrectCount >= 1 && incorrectCount >= correctCount) ||
      (trend === "slipping" && last5Acc < 0.8)
    ) {
      return "challenging";
    }
    if (masteryLevel >= 4 && last5Acc >= 0.75) {
      return "confident";
    }
    return "developing";
  }

  function determineInputPolicy(masteryLevel, attempts, options) {
    const opts = options || {};
    const cfg = Object.assign({}, DEFAULT_INPUT_POLICY_CONFIG, opts.config || {});
    const forcePaper = Boolean(opts.force_paper ?? opts.forcePaper ?? false);
    const hwMinLevel = Number(cfg.handwriting_only_min_level ?? 4);
    const maxTypingRatio = Number(cfg.max_typing_ratio ?? 0.4);

    const ordered = sortAttemptsAsc(attempts);
    const paperAttempts = ordered.filter((a) => a.response_mode === "paper_photo").length;
    const typingAttempts = ordered.filter((a) => a.response_mode === "typing").length;
    const voiceAttempts = ordered.filter((a) => a.response_mode === "voice_spelling").length;
    const nonPaperAttempts = typingAttempts + voiceAttempts;
    const total = paperAttempts + nonPaperAttempts;
    const typingRatio = total > 0 ? roundTo(nonPaperAttempts / total, 4) : 0.0;
    const lastMode = ordered.length > 0 ? String(ordered[ordered.length - 1].response_mode || "") : null;

    if (Number(masteryLevel) >= hwMinLevel) {
      return {
        handwriting_only: true,
        typing_allowed: false,
        voice_allowed: false,
        recommended_mode: "paper_photo",
        allowed_modes: ["paper_photo"],
        reason: "level_4_5_handwriting_only",
        paper_attempts: paperAttempts,
        typing_attempts: typingAttempts,
        voice_attempts: voiceAttempts,
        non_paper_attempts: nonPaperAttempts,
        typing_ratio: typingRatio,
      };
    }

    const seededEligible = Number(masteryLevel) >= 1 && total === 0;
    const canNonPaper =
      !forcePaper &&
      (seededEligible ||
        (paperAttempts >= 1 &&
          lastMode === "paper_photo" &&
          (nonPaperAttempts + 1) / (total + 1) <= maxTypingRatio + 1e-9));

    if (canNonPaper) {
      return {
        handwriting_only: false,
        typing_allowed: false,
        voice_allowed: true,
        recommended_mode: "voice_spelling",
        allowed_modes: ["paper_photo", "voice_spelling"],
        reason: "voice_turn_allowed",
        paper_attempts: paperAttempts,
        typing_attempts: typingAttempts,
        voice_attempts: voiceAttempts,
        non_paper_attempts: nonPaperAttempts,
        typing_ratio: typingRatio,
      };
    }

    return {
      handwriting_only: false,
      typing_allowed: false,
      voice_allowed: false,
      recommended_mode: "paper_photo",
      allowed_modes: ["paper_photo"],
      reason: "handwriting_practice_turn",
      paper_attempts: paperAttempts,
      typing_attempts: typingAttempts,
      voice_attempts: voiceAttempts,
      non_paper_attempts: nonPaperAttempts,
      typing_ratio: typingRatio,
    };
  }

  function sortWordsSimplestFirst(words) {
    return (words || [])
      .map((w, idx) => ({ w, idx }))
      .sort((a, b) => {
        const swA = a.w.school_week;
        const swB = b.w.school_week;
        const hasA = swA != null ? 0 : 1;
        const hasB = swB != null ? 0 : 1;
        if (hasA !== hasB) return hasA - hasB;
        if (hasA === 0) {
          if (Number(swA) !== Number(swB)) return Number(swA) - Number(swB);
          const woA = a.w.week_order != null ? Number(a.w.week_order) : 9999;
          const woB = b.w.week_order != null ? Number(b.w.week_order) : 9999;
          if (woA !== woB) return woA - woB;
        }
        const dA = DIFFICULTY_ORDER[String(a.w.difficulty || "standard").toLowerCase()] ?? 1;
        const dB = DIFFICULTY_ORDER[String(b.w.difficulty || "standard").toLowerCase()] ?? 1;
        if (dA !== dB) return dA - dB;
        const lA = String(a.w.word || "").trim().length;
        const lB = String(b.w.word || "").trim().length;
        if (lA !== lB) return lA - lB;
        return a.idx - b.idx;
      })
      .map((pair) => pair.w);
  }

  function getProgressForWord(progressMap, wordMeta) {
    if (!progressMap) return null;
    const wid = String(wordMeta.word_id || "");
    const wkey = String(wordMeta.word || "").trim().toLowerCase();
    return progressMap[wid] || progressMap[wkey] || null;
  }

  function getAttemptsForWord(attemptsMap, wordMeta) {
    if (!attemptsMap) return [];
    const wid = String(wordMeta.word_id || "");
    const wkey = String(wordMeta.word || "").trim().toLowerCase();
    return attemptsMap[wid] || attemptsMap[wkey] || [];
  }

  function selectNextLessonWords(allWords, progressMap, options) {
    const opts = options || {};
    const limit = Math.max(1, Number(opts.lesson_size ?? opts.lessonSize ?? 10));
    const unstarted = (allWords || []).filter((w) => {
      const prog = getProgressForWord(progressMap, w);
      return Number((prog && prog.mastery_level) || 0) === 0;
    });
    return sortWordsSimplestFirst(unstarted).slice(0, limit);
  }

  function computeRepracticeScore(progress, timelineStats, now, options) {
    const opts = options || {};
    const currentTs = nowSec(now);
    const tiers = opts.tiers || null;
    const cooldownOverride = opts.cooldown_override_seconds ?? opts.cooldownOverrideSeconds ?? null;
    const recentAttemptsAsc = opts.recent_attempts_asc ?? opts.recentAttemptsAsc ?? null;
    const emptyComponents = { overdue: 0.0, tier_weight: 0.0, struggle: 0.0, near_level_up: 0.0 };

    if (!progress || Number(progress.mastery_level || 0) === 0) {
      return {
        eligible: false,
        blocked_by_cooldown: false,
        repractice_score: 0.0,
        reason: "not_started",
        cooldown_until: null,
        cooldown_remaining_seconds: 0.0,
        score_components: emptyComponents,
      };
    }

    const level = Math.max(1, Math.min(5, Number(progress.mastery_level || 1)));
    const tier = getTierInfo(level, tiers);
    const lastAttempted = progress.last_attempted_at ?? null;
    const cooldownSec =
      cooldownOverride != null
        ? Math.max(0.0, Number(cooldownOverride))
        : Math.max(0.0, Number(tier.cooldown_hours || 0.0) * 3600.0);

    let cooldownUntil = null;
    if (lastAttempted != null && cooldownSec > 0.0) {
      cooldownUntil = Number(lastAttempted) + cooldownSec;
      if (currentTs < cooldownUntil) {
        return {
          eligible: false,
          blocked_by_cooldown: true,
          repractice_score: 0.0,
          reason: "cooldown",
          cooldown_until: cooldownUntil,
          cooldown_remaining_seconds: roundTo(Math.max(0.0, cooldownUntil - currentTs), 2),
          score_components: emptyComponents,
        };
      }
    }

    const targetIntervalDays = Math.max(0.1, Number(tier.review_interval_days || 1.0));
    const targetIntervalSec = targetIntervalDays * SECONDS_PER_DAY;
    const elapsedSec =
      lastAttempted != null ? Math.max(0.0, currentTs - Number(lastAttempted)) : targetIntervalSec;
    const ratio = elapsedSec / targetIntervalSec;
    const overduePts =
      ratio <= 1.0
        ? 25.0 * ratio
        : Math.min(40.0, 25.0 + 15.0 * Math.min(1.0, (ratio - 1.0) / 2.0));

    const defaultWeights = { 1: 25.0, 2: 22.0, 3: 16.0, 4: 10.0, 5: 6.0 };
    const tierWeightPts = Math.max(
      0.0,
      Math.min(25.0, Number(tier.tier_weight ?? defaultWeights[level] ?? 10.0))
    );

    const needsReteach = Boolean(progress.needs_reteach);
    const trend = String(timelineStats.trend || "steady");
    const recencyScore = Math.max(0.0, Math.min(1.0, Number(timelineStats.recency_score || 0.0)));
    const rawStruggle =
      (needsReteach ? 15.0 : 0.0) + (trend === "slipping" ? 8.0 : 0.0) + (1.0 - recencyScore) * 12.0;
    const strugglePts = Math.max(0.0, Math.min(25.0, rawStruggle));

    let nearLevelUpPts = 0.0;
    const rule = tier.promote_rule;
    if (rule && level < 5) {
      const currentStreak = Number(progress.current_streak || 0);
      const minStreak = Number(rule.min_streak);
      const minRecentCorrect = Number(rule.min_recent_correct);
      const recentWindow = Number(rule.recent_window);
      const minDays = Number(rule.min_distinct_days || 0);
      const useSinceLevel = Boolean(rule.distinct_days_since_level_change);

      const recentHits =
        recentAttemptsAsc != null
          ? recentAttemptsAsc.slice(-recentWindow).filter((a) => Boolean(a.is_correct)).length
          : Math.min(minRecentCorrect, Number(timelineStats.last_5_correct || 0));

      const daysCurrent = Number(
        useSinceLevel
          ? timelineStats.distinct_correct_days_since_level_change || 0
          : timelineStats.distinct_correct_days || 0
      );
      const hitsNeeded = Math.max(0, minRecentCorrect - recentHits);
      const streakNeeded = Math.max(0, minStreak - currentStreak);
      const daysNeeded = Math.max(0, minDays - daysCurrent);
      if (
        Math.max(hitsNeeded, streakNeeded) <= 1 &&
        daysNeeded <= 1 &&
        hitsNeeded + streakNeeded + daysNeeded >= 1
      ) {
        nearLevelUpPts = 10.0;
      }
    }

    const totalScore = roundTo(
      Math.min(100.0, overduePts + tierWeightPts + strugglePts + nearLevelUpPts),
      2
    );

    return {
      eligible: true,
      blocked_by_cooldown: false,
      repractice_score: totalScore,
      reason: "ready",
      cooldown_until: cooldownUntil,
      cooldown_remaining_seconds: 0.0,
      score_components: {
        overdue: roundTo(overduePts, 2),
        tier_weight: roundTo(tierWeightPts, 2),
        struggle: roundTo(strugglePts, 2),
        near_level_up: roundTo(nearLevelUpPts, 2),
      },
    };
  }

  function buildPracticeQueue(allWords, progressMap, attemptsMap, config, now, options) {
    const opts = options || {};
    const currentTs = nowSec(now);
    const ignoreCooldown = Boolean(opts.ignore_cooldown ?? opts.ignoreCooldown ?? false);
    const tiers = opts.tiers || null;
    const cfg = Object.assign({}, DEFAULT_WARMUP_CONFIG, config || {});
    const totalTarget = Math.max(1, Number(cfg.total_words || 12));
    const defaultInputMode = String(cfg.default_input_mode || "paper_photo");
    const cooldownOverride = cfg.cooldown_override_seconds ?? null;
    const inputPolicyCfg = cfg.input_policy || null;

    const practicedEntries = [];
    (allWords || []).forEach((wordMeta, idx) => {
      const prog = getProgressForWord(progressMap, wordMeta);
      if (prog && Number(prog.mastery_level || 0) >= 1) {
        practicedEntries.push({ idx, wordMeta, prog });
      }
    });

    if (practicedEntries.length === 0) {
      const simplest = sortWordsSimplestFirst(allWords).slice(0, totalTarget);
      const items = simplest.map((wordMeta, i) => {
        const att = getAttemptsForWord(attemptsMap, wordMeta);
        const stats = computeTimelineStats(att, currentTs, { mastery_level: 0, tiers });
        const policy = determineInputPolicy(0, att, { config: inputPolicyCfg });
        return {
          position: i + 1,
          word_id: String(wordMeta.word_id),
          word: String(wordMeta.word),
          bucket: "new",
          slot_bucket: "new",
          needs_teach: true,
          mastery_level: 0,
          tier_label: getTierInfo(0, tiers).label,
          repractice_score: 0.0,
          score_components: { overdue: 0.0, tier_weight: 0.0, struggle: 0.0, near_level_up: 0.0 },
          eligible: true,
          blocked_by_cooldown: false,
          cooldown_until: null,
          input_policy: policy,
          word_meta: wordMeta,
          progress: getProgressForWord(progressMap, wordMeta),
          timeline_stats: stats,
        };
      });
      return {
        total_words: items.length,
        default_input_mode: defaultInputMode,
        cold_start_simplest: true,
        all_in_cooldown: false,
        next_available_at: null,
        cooldown_remaining_seconds: 0.0,
        ready_count: items.length,
        cooldown_count: 0,
        bucket_counts: { challenging: 0, developing: 0, confident: 0, new: items.length },
        items,
      };
    }

    const eligibleCandidates = [];
    const cooldownUntils = [];
    let cooldownCount = 0;

    for (const { idx, wordMeta, prog } of practicedEntries) {
      const attAsc = sortAttemptsAsc(getAttemptsForWord(attemptsMap, wordMeta));
      const level = Number(prog.mastery_level || 1);
      const stats = computeTimelineStats(attAsc, currentTs, {
        mastery_level: level,
        level_changed_at: prog.level_changed_at ?? null,
        tiers,
      });
      const scoreInfo = computeRepracticeScore(prog, stats, currentTs, {
        tiers,
        cooldown_override_seconds: ignoreCooldown ? 0.0 : cooldownOverride,
        recent_attempts_asc: attAsc,
      });

      if (scoreInfo.blocked_by_cooldown) {
        cooldownCount++;
        if (scoreInfo.cooldown_until != null) cooldownUntils.push(Number(scoreInfo.cooldown_until));
        continue;
      }

      if (scoreInfo.eligible) {
        const bucket = classifyWordBucket(prog, stats);
        eligibleCandidates.push({
          word_id: String(wordMeta.word_id),
          word: String(wordMeta.word),
          bucket,
          slot_bucket: bucket,
          needs_teach: Boolean(prog.needs_reteach),
          mastery_level: level,
          tier_label: getTierInfo(level, tiers).label,
          repractice_score: scoreInfo.repractice_score,
          score_components: scoreInfo.score_components,
          eligible: true,
          blocked_by_cooldown: false,
          cooldown_until: scoreInfo.cooldown_until,
          last_attempted_at: Number(prog.last_attempted_at || 0.0),
          source_index: idx,
          word_meta: wordMeta,
          progress: prog,
          timeline_stats: stats,
          attAsc,
        });
      }
    }

    if (eligibleCandidates.length === 0) {
      const earliest = cooldownUntils.length ? Math.min(...cooldownUntils) : null;
      const remaining = earliest != null ? roundTo(Math.max(0.0, earliest - currentTs), 2) : 0.0;
      return {
        total_words: 0,
        default_input_mode: defaultInputMode,
        cold_start_simplest: false,
        all_in_cooldown: true,
        next_available_at: earliest,
        cooldown_remaining_seconds: remaining,
        ready_count: 0,
        cooldown_count: cooldownCount,
        bucket_counts: { challenging: 0, developing: 0, confident: 0, new: 0 },
        items: [],
      };
    }

    eligibleCandidates.sort((a, b) => {
      if (b.repractice_score !== a.repractice_score) {
        return b.repractice_score - a.repractice_score;
      }
      if (a.last_attempted_at !== b.last_attempted_at) {
        return a.last_attempted_at - b.last_attempted_at;
      }
      return a.source_index - b.source_index;
    });

    const selected = eligibleCandidates.slice(0, totalTarget);
    const maxNonPaper = selected.length > 0 ? Math.max(1, Math.round(selected.length * 0.35)) : 0;
    let nonPaperAssigned = 0;
    const bucketCounts = { challenging: 0, developing: 0, confident: 0, new: 0 };

    const items = selected.map((item, i) => {
      bucketCounts[item.bucket] = (bucketCounts[item.bucket] || 0) + 1;
      const forcePaper = nonPaperAssigned >= maxNonPaper;
      const policy = determineInputPolicy(item.mastery_level, item.attAsc, {
        config: inputPolicyCfg,
        force_paper: forcePaper,
      });
      if (policy.recommended_mode === "voice_spelling") nonPaperAssigned++;
      return {
        position: i + 1,
        word_id: item.word_id,
        word: item.word,
        bucket: item.bucket,
        slot_bucket: item.slot_bucket,
        needs_teach: item.needs_teach,
        mastery_level: item.mastery_level,
        tier_label: item.tier_label,
        repractice_score: item.repractice_score,
        score_components: item.score_components,
        eligible: true,
        blocked_by_cooldown: false,
        cooldown_until: item.cooldown_until,
        input_policy: policy,
        word_meta: item.word_meta,
        progress: item.progress,
        timeline_stats: item.timeline_stats,
      };
    });

    // Start Practice on Word #1 with a voice_spelling word whenever one is in the set
    const firstVoiceIdx = items.findIndex(
      (it) => it.input_policy && it.input_policy.recommended_mode === "voice_spelling"
    );
    if (firstVoiceIdx > 0) {
      const [voiceFirst] = items.splice(firstVoiceIdx, 1);
      items.unshift(voiceFirst);
      items.forEach((it, idx) => {
        it.position = idx + 1;
      });
    }

    return {
      total_words: items.length,
      default_input_mode: defaultInputMode,
      cold_start_simplest: false,
      all_in_cooldown: false,
      next_available_at: null,
      cooldown_remaining_seconds: 0.0,
      ready_count: eligibleCandidates.length,
      cooldown_count: cooldownCount,
      bucket_counts: bucketCounts,
      items,
    };
  }

  function listCurriculumUnits(allWords, progressMap, unitGuideMap) {
    const guides = unitGuideMap || {};
    const grouped = new Map();
    (allWords || []).forEach((w, idx) => {
      const uName = String(w.unit_name || "Other Words").trim() || "Other Words";
      const swInt = w.school_week != null ? Number(w.school_week) : null;
      if (!grouped.has(uName)) {
        grouped.set(uName, {
          unit_name: uName,
          school_week: swInt,
          first_idx: idx,
          words: [],
        });
      } else {
        const g = grouped.get(uName);
        if (swInt != null && (g.school_week == null || swInt < g.school_week)) {
          g.school_week = swInt;
        }
      }
      grouped.get(uName).words.push({ idx, w });
    });

    const orderedGroups = Array.from(grouped.values()).sort((a, b) => {
      const hA = a.school_week != null ? 0 : 1;
      const hB = b.school_week != null ? 0 : 1;
      if (hA !== hB) return hA - hB;
      if (hA === 0 && a.school_week !== b.school_week) return a.school_week - b.school_week;
      return a.first_idx - b.first_idx;
    });

    return orderedGroups.map((g) => {
      const unitWords = g.words
        .slice()
        .sort((a, b) => {
          const woA = a.w.week_order != null ? Number(a.w.week_order) : 9999;
          const woB = b.w.week_order != null ? Number(b.w.week_order) : 9999;
          return woA !== woB ? woA - woB : a.idx - b.idx;
        })
        .map((pair) => pair.w);

      const levelCounts = { 0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
      let practicedCount = 0;
      let masteredCount = 0;
      for (const w of unitWords) {
        const prog = getProgressForWord(progressMap, w);
        const lvl = prog ? Math.max(0, Math.min(5, Number(prog.mastery_level || 0))) : 0;
        levelCounts[lvl] += 1;
        if (lvl >= 1) practicedCount += 1;
        if (lvl === 5) masteredCount += 1;
      }

      const unitKey = slugify(g.unit_name);
      const guide = guides[g.unit_name] || {
        rule_summary: "Targeted Grade 1 spelling & phonics practice",
        background: `Focused spelling practice for ${g.unit_name}, building automatic letter-sound mapping through see, spell aloud, and handwritten recall.`,
        parent_steps: [
          "Say the word slowly together and break it into clear sound chunks.",
          "Have your child spell it out loud while looking, then write it from memory.",
        ],
        watch_out_for: "Rushing through middle vowel sounds or reversing b/d and p/q.",
      };

      return {
        unit_key: unitKey,
        school_week: g.school_week,
        unit_name: g.unit_name,
        rule_summary: guide.rule_summary,
        background: guide.background,
        parent_steps: Array.isArray(guide.parent_steps) ? guide.parent_steps.slice() : [],
        watch_out_for: String(guide.watch_out_for || ""),
        total_words: unitWords.length,
        practiced_count: practicedCount,
        mastered_count: masteredCount,
        level_counts: levelCounts,
        sample_words: unitWords.slice(0, 5).map((w) => String(w.word)),
        word_ids: unitWords.map((w) => String(w.word_id)),
      };
    });
  }

  function buildTargetPracticeQueue(allWords, progressMap, attemptsMap, options) {
    const opts = options || {};
    const currentTs = nowSec(opts.now);
    const tiers = opts.tiers || null;
    const cfg = Object.assign({}, DEFAULT_WARMUP_CONFIG, opts.config || {});
    const defaultInputMode = String(cfg.default_input_mode || "paper_photo");
    const inputPolicyCfg = cfg.input_policy || null;
    const wordIds = opts.word_ids || opts.wordIds || null;
    const unitName = opts.unit_name ?? opts.unitName ?? null;
    const schoolWeek = opts.school_week ?? opts.schoolWeek ?? null;

    let filtered;
    if (Array.isArray(wordIds) && wordIds.length > 0) {
      const wanted = new Set(wordIds.map(String));
      filtered = (allWords || []).filter((w) => wanted.has(String(w.word_id)));
    } else if (unitName != null) {
      const targetU = String(unitName).trim().toLowerCase();
      filtered = (allWords || []).filter(
        (w) => String(w.unit_name || "").trim().toLowerCase() === targetU
      );
    } else if (schoolWeek != null) {
      const targetSw = Number(schoolWeek);
      filtered = (allWords || []).filter(
        (w) => w.school_week != null && Number(w.school_week) === targetSw
      );
    } else {
      filtered = (allWords || []).slice();
    }

    const orderedWords = sortWordsSimplestFirst(filtered);
    let resolvedUnitName = unitName;
    let resolvedSchoolWeek = schoolWeek;
    if (orderedWords.length > 0) {
      if (resolvedUnitName == null) resolvedUnitName = orderedWords[0].unit_name ?? null;
      if (resolvedSchoolWeek == null) resolvedSchoolWeek = orderedWords[0].school_week ?? null;
    }

    const maxNonPaper =
      orderedWords.length > 0 ? Math.max(1, Math.round(orderedWords.length * 0.35)) : 0;
    let nonPaperAssigned = 0;
    const bucketCounts = { challenging: 0, developing: 0, confident: 0, new: 0 };

    const items = orderedWords.map((wordMeta, i) => {
      const prog = getProgressForWord(progressMap, wordMeta);
      const attAsc = sortAttemptsAsc(getAttemptsForWord(attemptsMap, wordMeta));
      const level = prog ? Number(prog.mastery_level || 0) : 0;
      const stats = computeTimelineStats(attAsc, currentTs, {
        mastery_level: level,
        level_changed_at: prog ? prog.level_changed_at : null,
        tiers,
      });
      const scoreInfo = computeRepracticeScore(prog, stats, currentTs, {
        tiers,
        cooldown_override_seconds: 0.0,
        recent_attempts_asc: attAsc,
      });
      const bucket = classifyWordBucket(prog, stats);
      bucketCounts[bucket] = (bucketCounts[bucket] || 0) + 1;

      const forcePaper = nonPaperAssigned >= maxNonPaper;
      const policy = determineInputPolicy(level, attAsc, {
        config: inputPolicyCfg,
        force_paper: forcePaper,
      });
      if (policy.recommended_mode === "voice_spelling") nonPaperAssigned++;

      return {
        position: i + 1,
        word_id: String(wordMeta.word_id),
        word: String(wordMeta.word),
        bucket,
        slot_bucket: bucket,
        needs_teach: level === 0 || Boolean(prog && prog.needs_reteach),
        mastery_level: level,
        tier_label: getTierInfo(level, tiers).label,
        repractice_score: scoreInfo.repractice_score,
        score_components: scoreInfo.score_components,
        eligible: true,
        blocked_by_cooldown: false,
        cooldown_until: null,
        input_policy: policy,
        word_meta: wordMeta,
        progress: prog,
        timeline_stats: stats,
      };
    });

    // Start Target Practice on Word #1 with a voice_spelling word whenever one is in the set
    const firstVoiceIdx = items.findIndex(
      (it) => it.input_policy && it.input_policy.recommended_mode === "voice_spelling"
    );
    if (firstVoiceIdx > 0) {
      const [voiceFirst] = items.splice(firstVoiceIdx, 1);
      items.unshift(voiceFirst);
      items.forEach((it, idx) => {
        it.position = idx + 1;
      });
    }

    return {
      mode: "target_practice",
      unit_name: resolvedUnitName,
      school_week: resolvedSchoolWeek,
      total_words: items.length,
      default_input_mode: defaultInputMode,
      cold_start_simplest: false,
      all_in_cooldown: false,
      next_available_at: null,
      cooldown_remaining_seconds: 0.0,
      bucket_counts: bucketCounts,
      items,
    };
  }

  function buildTeachingCard(wordMeta, progress, tiers) {
    const word = String(wordMeta.word || "").trim();
    const mnemonic = wordMeta.mnemonic || null;
    const customMnemonic = (progress && progress.custom_mnemonic_text) || null;
    const level = Number((progress && progress.mastery_level) || 0);
    const tier = getTierInfo(level, tiers);

    return {
      word_id: wordMeta.word_id,
      word,
      grade_level: Number(wordMeta.grade_level || 1),
      skill_id: wordMeta.skill_id || "ela.spelling.grade1_core",
      source: wordMeta.source || "curriculum",
      phonics_group: wordMeta.phonics_group || null,
      phonics_chunks: Array.isArray(wordMeta.phonics_chunks) && wordMeta.phonics_chunks.length
        ? wordMeta.phonics_chunks.slice()
        : [word],
      is_rule_exception: Boolean(wordMeta.is_rule_exception),
      teaching_tip: wordMeta.teaching_tip || `Sound out each chunk of '${word}'.`,
      mnemonic,
      custom_mnemonic_text: customMnemonic,
      active_mnemonic_text: customMnemonic || (mnemonic && mnemonic.trick_text) || null,
      example_sentence: wordMeta.example_sentence || `Let's practice the word ${word}.`,
      read_aloud_text: wordMeta.read_aloud_text || `Spell the word ${word}. ${word}.`,
      watch_reversals: Array.isArray(wordMeta.watch_reversals)
        ? wordMeta.watch_reversals.slice()
        : [],
      remediation_id: wordMeta.remediation_id || null,
      paper_layout_hint: wordMeta.paper_layout_hint || `Write '${word}' neatly on the line.`,
      mastery_level: level,
      tier_label: tier.label,
      needs_reteach: Boolean(progress && progress.needs_reteach),
      show_mnemonic_proactively: Boolean(
        wordMeta.is_rule_exception || mnemonic || customMnemonic || (progress && progress.needs_reteach)
      ),
    };
  }

  function makeFallbackWordEntry(rawWord, unitName, schoolWeek, weekOrder) {
    const clean = String(rawWord || "").trim().toLowerCase();
    const slug = slugify(clean);
    const reversals = [];
    for (const ch of clean) {
      if (REVERSAL_REMEDIATION_MAP[ch] && !reversals.includes(ch)) {
        reversals.push(ch);
      }
    }
    const remediationId = reversals.length ? REVERSAL_REMEDIATION_MAP[reversals[0]] : null;
    const difficulty = clean.length >= 6 ? "stretch" : clean.length <= 3 ? "easier" : "standard";
    const sentence = `Let us practice spelling the word ${clean}.`;
    return {
      word_id: `g1-sp-${slug}`,
      word: clean,
      grade_level: 1,
      skill_id: "ela.spelling.grade1_core",
      source: "parent_unit_override",
      source_week: schoolWeek != null ? `Week ${schoolWeek}` : null,
      school_week: schoolWeek ?? null,
      week_order: weekOrder ?? null,
      unit_name: unitName || "Bonus / Extra Words",
      phonics_group: "grade1_phonics",
      phonics_chunks: [clean],
      is_rule_exception: false,
      teaching_tip: `Sound out each part of '${clean}' carefully.`,
      mnemonic: null,
      example_sentence: sentence,
      read_aloud_text: `Spell the word ${clean}. ${sentence} ${clean}.`,
      difficulty,
      watch_reversals: reversals,
      remediation_id: remediationId,
      paper_layout_hint: `Write '${clean}' neatly on the line.`,
    };
  }

  /**
   * Non-destructively apply local parent unit_overrides onto curriculum words:
   * - Already-practiced words removed from an overridden unit are moved to "Bonus / Extra Words"
   *   so child progress is NEVER lost.
   * - Unpracticed guessed words removed from an overridden unit are replaced cleanly.
   * - Newly added words enter at Level 0 with deterministic word_id = "g1-sp-<word>".
   */
  function applyUnitOverrides(allWords, unitOverrides, progressMap) {
    const overridesList = Array.isArray(unitOverrides)
      ? unitOverrides
      : Object.values(unitOverrides || {});
    if (overridesList.length === 0) {
      return {
        words: sortWordsSimplestFirst(allWords || []),
        summary: { kept_practiced: 0, removed_unpracticed: 0, added_new: 0, moved_to_bonus: 0 },
      };
    }

    const byWordKey = new Map();
    for (const w of allWords || []) {
      const k = String(w.word || "").trim().toLowerCase();
      if (k) byWordKey.set(k, Object.assign({}, w));
    }

    let keptPracticed = 0;
    let removedUnpracticed = 0;
    let addedNew = 0;
    let movedToBonus = 0;

    for (const ov of overridesList) {
      if (!ov || !Array.isArray(ov.words)) continue;
      const targetKey = slugify(ov.unit_key || ov.unit_name || "");
      const desiredWords = [];
      const desiredSet = new Set();
      for (const raw of ov.words) {
        const clean = String(raw || "").trim().toLowerCase();
        if (clean && !desiredSet.has(clean)) {
          desiredSet.add(clean);
          desiredWords.push(clean);
        }
      }

      // Find existing words currently assigned to this unit
      let resolvedUnitName = ov.unit_name || null;
      let resolvedSchoolWeek = ov.school_week ?? null;
      const currentUnitKeys = [];
      for (const [k, entry] of byWordKey.entries()) {
        if (slugify(entry.unit_name || "") === targetKey) {
          currentUnitKeys.push(k);
          if (!resolvedUnitName) resolvedUnitName = entry.unit_name;
          if (resolvedSchoolWeek == null && entry.school_week != null) {
            resolvedSchoolWeek = entry.school_week;
          }
        }
      }
      if (!resolvedUnitName) resolvedUnitName = ov.unit_key || "Custom Unit";

      // Handle words removed from this unit
      for (const k of currentUnitKeys) {
        if (desiredSet.has(k)) continue;
        const entry = byWordKey.get(k);
        const prog = getProgressForWord(progressMap, entry);
        const practiced = Boolean(
          prog &&
            (Number(prog.mastery_level || 0) >= 1 ||
              Number(prog.correct_count || 0) + Number(prog.incorrect_count || 0) > 0)
        );
        if (practiced) {
          entry.unit_name = "Bonus / Extra Words";
          entry.school_week = null;
          entry.week_order = null;
          movedToBonus++;
        } else {
          byWordKey.delete(k);
          removedUnpracticed++;
        }
      }

      // Apply desired words in order
      desiredWords.forEach((clean, idx) => {
        const order = idx + 1;
        if (byWordKey.has(clean)) {
          const existing = byWordKey.get(clean);
          const prog = getProgressForWord(progressMap, existing);
          if (prog && Number(prog.mastery_level || 0) >= 1) keptPracticed++;
          existing.unit_name = resolvedUnitName;
          existing.school_week = resolvedSchoolWeek;
          existing.week_order = order;
        } else {
          byWordKey.set(
            clean,
            makeFallbackWordEntry(clean, resolvedUnitName, resolvedSchoolWeek, order)
          );
          addedNew++;
        }
      });
    }

    return {
      words: sortWordsSimplestFirst(Array.from(byWordKey.values())),
      summary: {
        kept_practiced: keptPracticed,
        removed_unpracticed: removedUnpracticed,
        added_new: addedNew,
        moved_to_bonus: movedToBonus,
      },
    };
  }

  return {
    SECONDS_PER_DAY,
    DEFAULT_TIERS,
    EFFORT_TOKEN_REWARDS,
    DEFAULT_WARMUP_CONFIG,
    DEFAULT_INPUT_POLICY_CONFIG,
    DIFFICULTY_ORDER,
    REVERSAL_PAIRS,
    getTierInfo,
    getAllTiers,
    localDateFromTimestamp,
    damerauLevenshteinDistance,
    computeSimilarityScore,
    computeLetterDiff,
    evaluateTypedAttempt,
    computeTimelineStats,
    computeProgressToNextLevel,
    applyProgression,
    classifyWordBucket,
    determineInputPolicy,
    sortWordsSimplestFirst,
    selectNextLessonWords,
    computeRepracticeScore,
    buildPracticeQueue,
    buildTargetPracticeQueue,
    listCurriculumUnits,
    buildTeachingCard,
    applyUnitOverrides,
    makeFallbackWordEntry,
    slugify,
  };
});
