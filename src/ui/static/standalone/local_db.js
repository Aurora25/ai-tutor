/* IndexedDB persistence wrapper for Standalone Offline-First Spelling Studio PWA. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.LocalSpellingDB = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DB_NAME = "SpellingStudioDB";
  const DB_VERSION = 1;
  const DEFAULT_PROFILE_ID = "default";

  function nowSec() {
    return Date.now() / 1000;
  }

  function localDateFromTs(ts) {
    const d = new Date(Number(ts) * 1000);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function normalizeWordKey(word) {
    return String(word || "").trim().toLowerCase();
  }

  function slugify(text) {
    return (
      String(text || "")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "") || "child"
    );
  }

  function genId(prefix) {
    const rand = Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
    return `${prefix}_${rand}`;
  }

  function reqToPromise(req) {
    return new Promise((resolve, reject) => {
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error("IndexedDB request failed"));
    });
  }

  function txDone(tx) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error || new Error("IndexedDB transaction failed"));
      tx.onabort = () => reject(tx.error || new Error("IndexedDB transaction aborted"));
    });
  }

  class SpellingStudioDB {
    constructor(dbName) {
      this.dbName = dbName || DB_NAME;
      this._db = null;
      this._opening = null;
    }

    async open() {
      if (this._db) return this._db;
      if (this._opening) return this._opening;

      this._opening = new Promise((resolve, reject) => {
        const req = indexedDB.open(this.dbName, DB_VERSION);
        req.onupgradeneeded = (ev) => {
          const db = ev.target.result;
          if (!db.objectStoreNames.contains("profiles")) {
            db.createObjectStore("profiles", { keyPath: "profile_id" });
          }
          if (!db.objectStoreNames.contains("word_progress")) {
            const st = db.createObjectStore("word_progress", {
              keyPath: ["profile_id", "word_key"],
            });
            st.createIndex("by_profile", "profile_id", { unique: false });
          }
          if (!db.objectStoreNames.contains("attempts")) {
            const st = db.createObjectStore("attempts", { keyPath: "attempt_id" });
            st.createIndex("by_profile", "profile_id", { unique: false });
            st.createIndex("by_profile_word", ["profile_id", "word_key"], { unique: false });
          }
          if (!db.objectStoreNames.contains("lessons")) {
            const st = db.createObjectStore("lessons", { keyPath: "lesson_id" });
            st.createIndex("by_profile", "profile_id", { unique: false });
          }
          if (!db.objectStoreNames.contains("custom_words")) {
            db.createObjectStore("custom_words", { keyPath: "word_key" });
          }
          if (!db.objectStoreNames.contains("redemptions")) {
            const st = db.createObjectStore("redemptions", { keyPath: "redemption_id" });
            st.createIndex("by_profile", "profile_id", { unique: false });
          }
          if (!db.objectStoreNames.contains("unit_overrides")) {
            db.createObjectStore("unit_overrides", { keyPath: "unit_key" });
          }
          if (!db.objectStoreNames.contains("app_meta")) {
            db.createObjectStore("app_meta", { keyPath: "key" });
          }
        };
        req.onsuccess = async () => {
          this._db = req.result;
          try {
            await this._ensureDefaultProfile();
            resolve(this._db);
          } catch (err) {
            reject(err);
          }
        };
        req.onerror = () => reject(req.error || new Error("Failed to open IndexedDB"));
      });

      return this._opening;
    }

    async _ensureDefaultProfile() {
      const profiles = await this.listProfiles();
      if (profiles.length === 0) {
        const tx = this._db.transaction("profiles", "readwrite");
        tx.objectStore("profiles").put({
          profile_id: DEFAULT_PROFILE_ID,
          display_name: "Learner",
          avatar: "🦊",
          grade_level: 1,
          created_at: nowSec(),
        });
        await txDone(tx);
      }
    }

    // ---------------- Profiles ----------------

    async listProfiles() {
      const db = await this.open();
      const tx = db.transaction("profiles", "readonly");
      const all = await reqToPromise(tx.objectStore("profiles").getAll());
      all.sort(
        (a, b) =>
          Number(a.created_at || 0) - Number(b.created_at || 0) ||
          String(a.profile_id || "").localeCompare(String(b.profile_id || ""))
      );
      return all;
    }

    async getProfile(profileId) {
      const db = await this.open();
      const tx = db.transaction("profiles", "readonly");
      const row = await reqToPromise(tx.objectStore("profiles").get(String(profileId)));
      return row || null;
    }

    async createProfile({ display_name, avatar = "🦊", grade_level = 1, profile_id = null }) {
      const cleanName = String(display_name || "").trim();
      if (!cleanName) throw new Error("display_name must be non-empty");
      const db = await this.open();
      const existing = await this.listProfiles();
      const existingIds = new Set(existing.map((p) => p.profile_id));

      let finalId;
      if (profile_id) {
        finalId = slugify(profile_id);
        if (existingIds.has(finalId)) {
          throw new Error(`Profile '${finalId}' already exists`);
        }
      } else {
        const base = slugify(cleanName);
        finalId = base;
        let suffix = 2;
        while (existingIds.has(finalId)) {
          finalId = `${base}-${suffix}`;
          suffix++;
        }
      }

      const record = {
        profile_id: finalId,
        display_name: cleanName,
        avatar: String(avatar || "🦊").trim() || "🦊",
        grade_level: Number(grade_level || 1),
        created_at: nowSec(),
      };
      const tx = db.transaction("profiles", "readwrite");
      tx.objectStore("profiles").put(record);
      await txDone(tx);
      return record;
    }

    // ---------------- Word Progress ----------------

    async getProgress(profileId, wordKey) {
      const db = await this.open();
      const key = normalizeWordKey(wordKey);
      const tx = db.transaction("word_progress", "readonly");
      const row = await reqToPromise(tx.objectStore("word_progress").get([String(profileId), key]));
      return row || null;
    }

    async listProgress(profileId) {
      const db = await this.open();
      const tx = db.transaction("word_progress", "readonly");
      const idx = tx.objectStore("word_progress").index("by_profile");
      const rows = await reqToPromise(idx.getAll(String(profileId)));
      const map = {};
      for (const r of rows) {
        if (r.word_key) map[r.word_key] = r;
        if (r.word_id) map[r.word_id] = r;
      }
      return map;
    }

    async listProgressArray(profileId) {
      const db = await this.open();
      const tx = db.transaction("word_progress", "readonly");
      const idx = tx.objectStore("word_progress").index("by_profile");
      return reqToPromise(idx.getAll(String(profileId)));
    }

    async upsertProgress(profileId, record) {
      const db = await this.open();
      const wordKey = normalizeWordKey(record.word || record.word_key);
      const clean = Object.assign(
        {
          profile_id: String(profileId),
          word_key: wordKey,
          grade_level: 1,
          word_id: record.word_id || `g1-sp-${slugify(wordKey)}`,
          word: wordKey,
          mastery_level: 0,
          correct_count: 0,
          incorrect_count: 0,
          current_streak: 0,
          best_streak: 0,
          effort_tokens_earned: 0,
          needs_reteach: false,
          custom_mnemonic_text: null,
          introduced_at: null,
          last_attempted_at: null,
          last_correct_at: null,
          last_incorrect_at: null,
          next_review_at: null,
          level_changed_at: null,
        },
        record,
        {
          profile_id: String(profileId),
          word_key: wordKey,
          word: String(record.word || wordKey).trim(),
        }
      );
      const tx = db.transaction("word_progress", "readwrite");
      tx.objectStore("word_progress").put(clean);
      await txDone(tx);
      return clean;
    }

    async updateCustomMnemonic(profileId, wordId, word, customMnemonicText) {
      const wordKey = normalizeWordKey(word);
      const existing = (await this.getProgress(profileId, wordKey)) || {
        word_id: wordId,
        word,
      };
      const cleanText = customMnemonicText ? String(customMnemonicText).trim() : null;
      existing.custom_mnemonic_text = cleanText || null;
      return this.upsertProgress(profileId, existing);
    }

    // ---------------- Attempts ----------------

    async recordAttempt(profileId, attempt) {
      const db = await this.open();
      const ts = attempt.created_at != null ? Number(attempt.created_at) : nowSec();
      const wordKey = normalizeWordKey(attempt.word || attempt.word_key);
      const clean = Object.assign(
        {
          attempt_id: attempt.attempt_id || genId("att"),
          profile_id: String(profileId),
          grade_level: Number(attempt.grade_level || 1),
          word_id: attempt.word_id || `g1-sp-${slugify(wordKey)}`,
          word_key: wordKey,
          word: String(attempt.word || wordKey).trim(),
          context: attempt.context || "practice",
          response_mode: attempt.response_mode || "typing",
          submitted_text: String(attempt.submitted_text || ""),
          is_correct: Boolean(attempt.is_correct),
          similarity_score: Number(attempt.similarity_score || 0.0),
          improved_over_previous: Boolean(attempt.improved_over_previous),
          effort_tokens_awarded: Number(attempt.effort_tokens_awarded || 0),
          level_before: Number(attempt.level_before || 0),
          level_after: Number(attempt.level_after || 0),
          leveled_up: Boolean(attempt.leveled_up),
          submission_id: attempt.submission_id || null,
          diagnostics: attempt.diagnostics || {},
          created_at: ts,
          local_date: attempt.local_date || localDateFromTs(ts),
        },
        attempt,
        {
          profile_id: String(profileId),
          word_key: wordKey,
          created_at: ts,
          local_date: attempt.local_date || localDateFromTs(ts),
        }
      );
      const tx = db.transaction("attempts", "readwrite");
      tx.objectStore("attempts").put(clean);
      await txDone(tx);
      return clean;
    }

    async getAttempt(attemptId) {
      const db = await this.open();
      const tx = db.transaction("attempts", "readonly");
      const row = await reqToPromise(tx.objectStore("attempts").get(String(attemptId)));
      return row || null;
    }

    async overrideAttemptCorrect(attemptId, { new_level_after, leveled_up, effort_tokens_awarded, diagnostics }) {
      const existing = await this.getAttempt(attemptId);
      if (!existing) return null;
      const mergedDiag = Object.assign({}, existing.diagnostics || {}, diagnostics || {}, {
        parent_override: true,
      });
      const updated = Object.assign({}, existing, {
        is_correct: true,
        similarity_score: 1.0,
        improved_over_previous: false,
        level_after: Number(new_level_after),
        leveled_up: Boolean(leveled_up),
        effort_tokens_awarded: Number(effort_tokens_awarded),
        diagnostics: mergedDiag,
      });
      const db = await this.open();
      const tx = db.transaction("attempts", "readwrite");
      tx.objectStore("attempts").put(updated);
      await txDone(tx);
      return updated;
    }

    async listAttempts(profileId, wordKey, limit = 50) {
      const db = await this.open();
      const tx = db.transaction("attempts", "readonly");
      const idx = tx.objectStore("attempts").index("by_profile_word");
      const rows = await reqToPromise(idx.getAll([String(profileId), normalizeWordKey(wordKey)]));
      rows.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
      return rows.slice(0, Math.max(1, Number(limit || 50)));
    }

    async listAllAttempts(profileId, limitPerWord = 50) {
      const db = await this.open();
      const tx = db.transaction("attempts", "readonly");
      const idx = tx.objectStore("attempts").index("by_profile");
      const rows = await reqToPromise(idx.getAll(String(profileId)));
      rows.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
      const grouped = {};
      for (const r of rows) {
        const wk = r.word_key || normalizeWordKey(r.word);
        if (!grouped[wk]) grouped[wk] = [];
        if (grouped[wk].length < limitPerWord) grouped[wk].push(r);
        if (r.word_id && r.word_id !== wk) {
          if (!grouped[r.word_id]) grouped[r.word_id] = grouped[wk];
        }
      }
      return grouped;
    }

    // ---------------- Lessons ----------------

    async getLesson(lessonId) {
      const db = await this.open();
      const tx = db.transaction("lessons", "readonly");
      const row = await reqToPromise(tx.objectStore("lessons").get(String(lessonId)));
      return row || null;
    }

    async listLessons(profileId) {
      const db = await this.open();
      const tx = db.transaction("lessons", "readonly");
      const idx = tx.objectStore("lessons").index("by_profile");
      const rows = await reqToPromise(idx.getAll(String(profileId)));
      rows.sort(
        (a, b) =>
          Number(a.lesson_number || 0) - Number(b.lesson_number || 0) ||
          Number(a.created_at || 0) - Number(b.created_at || 0)
      );
      return rows;
    }

    async getActiveLesson(profileId) {
      const all = await this.listLessons(profileId);
      const active = all.filter((l) => l.status === "active");
      return active.length ? active[active.length - 1] : null;
    }

    async createLesson(profileId, { lesson_id, lesson_number, word_ids, grade_level = 1 }) {
      const db = await this.open();
      const record = {
        lesson_id: lesson_id || genId("les"),
        profile_id: String(profileId),
        grade_level: Number(grade_level || 1),
        lesson_number: Number(lesson_number || 1),
        word_ids: (word_ids || []).map(String),
        completed_word_ids: [],
        status: "active",
        created_at: nowSec(),
        completed_at: null,
      };
      const tx = db.transaction("lessons", "readwrite");
      tx.objectStore("lessons").put(record);
      await txDone(tx);
      return record;
    }

    async markLessonWordCompleted(lessonId, wordId) {
      const lesson = await this.getLesson(lessonId);
      if (!lesson) return null;
      const completed = Array.isArray(lesson.completed_word_ids)
        ? lesson.completed_word_ids.slice()
        : [];
      if (!completed.includes(String(wordId))) completed.push(String(wordId));
      const allDone =
        lesson.word_ids.length > 0 &&
        lesson.word_ids.every((wid) => completed.includes(String(wid)));
      const updated = Object.assign({}, lesson, {
        completed_word_ids: completed,
        status: allDone ? "completed" : lesson.status,
        completed_at: allDone ? lesson.completed_at || nowSec() : lesson.completed_at,
      });
      const db = await this.open();
      const tx = db.transaction("lessons", "readwrite");
      tx.objectStore("lessons").put(updated);
      await txDone(tx);
      return updated;
    }

    // ---------------- Custom Words ----------------

    async listCustomWords() {
      const db = await this.open();
      const tx = db.transaction("custom_words", "readonly");
      const rows = await reqToPromise(tx.objectStore("custom_words").getAll());
      rows.sort((a, b) => Number(a.created_at || 0) - Number(b.created_at || 0));
      return rows;
    }

    async upsertCustomWord(entry) {
      const db = await this.open();
      const wordKey = normalizeWordKey(entry.word || entry.word_key);
      const ts = nowSec();
      const clean = Object.assign({}, entry, {
        word_key: wordKey,
        word: wordKey,
        word_id: entry.word_id || `g1-sp-${slugify(wordKey)}`,
        created_at: entry.created_at || ts,
        updated_at: ts,
      });
      const tx = db.transaction("custom_words", "readwrite");
      tx.objectStore("custom_words").put(clean);
      await txDone(tx);
      return clean;
    }

    // ---------------- Treasure Tokens & Redemptions ----------------

    async getTotalEarnedTokens(profileId) {
      const progRows = await this.listProgressArray(profileId);
      const progSum = progRows.reduce((s, r) => s + Number(r.effort_tokens_earned || 0), 0);
      const db = await this.open();
      const tx = db.transaction("attempts", "readonly");
      const attRows = await reqToPromise(
        tx.objectStore("attempts").index("by_profile").getAll(String(profileId))
      );
      const attSum = attRows.reduce(
        (s, r) => s + Math.max(0, Number(r.effort_tokens_awarded || 0)),
        0
      );
      return Math.max(progSum, attSum);
    }

    async getTotalRedeemedTokens(profileId) {
      const list = await this.listRedemptions(profileId, 10000);
      return list.reduce((s, r) => s + Number(r.tokens_spent || 0), 0);
    }

    async getTotalEffortTokens(profileId) {
      const earned = await this.getTotalEarnedTokens(profileId);
      const spent = await this.getTotalRedeemedTokens(profileId);
      return Math.max(0, earned - spent);
    }

    async listRedemptions(profileId, limit = 30) {
      const db = await this.open();
      const tx = db.transaction("redemptions", "readonly");
      const rows = await reqToPromise(
        tx.objectStore("redemptions").index("by_profile").getAll(String(profileId))
      );
      rows.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
      return rows.slice(0, Math.max(1, Number(limit || 30)));
    }

    async redeemEffortTokens(profileId, tokens, note = "") {
      if (typeof tokens !== "number" || !Number.isInteger(tokens) || tokens < 1) {
        throw new Error("tokens must be a positive integer.");
      }
      const totalEarned = await this.getTotalEarnedTokens(profileId);
      const totalSpentBefore = await this.getTotalRedeemedTokens(profileId);
      const balanceBefore = Math.max(0, totalEarned - totalSpentBefore);
      if (tokens > balanceBefore) {
        throw new Error(`Cannot redeem ${tokens} tokens; only ${balanceBefore} available.`);
      }
      const ts = nowSec();
      const record = {
        redemption_id: genId("rdm"),
        profile_id: String(profileId),
        grade_level: 1,
        tokens_spent: tokens,
        note: String(note || "").trim().slice(0, 120),
        created_at: ts,
        local_date: localDateFromTs(ts),
      };
      const db = await this.open();
      const tx = db.transaction("redemptions", "readwrite");
      tx.objectStore("redemptions").put(record);
      await txDone(tx);
      return {
        redemption: record,
        balance_before: balanceBefore,
        balance_after: balanceBefore - tokens,
        total_earned: totalEarned,
        total_spent: totalSpentBefore + tokens,
      };
    }

    async getEffortTokenHistory(profileId, limitEvents = 50) {
      const db = await this.open();
      const tx = db.transaction("attempts", "readonly");
      const rows = await reqToPromise(
        tx.objectStore("attempts").index("by_profile").getAll(String(profileId))
      );
      const positive = rows
        .filter((r) => Number(r.effort_tokens_awarded || 0) > 0)
        .sort((a, b) => Number(a.created_at || 0) - Number(b.created_at || 0));

      const allEvents = [];
      const dayBuckets = {};
      let runningEventTotal = 0;
      for (const r of positive) {
        const tokens = Number(r.effort_tokens_awarded);
        runningEventTotal += tokens;
        const day = String(r.local_date || localDateFromTs(r.created_at || nowSec()));
        if (!dayBuckets[day]) dayBuckets[day] = { tokens: 0, attempts: 0 };
        dayBuckets[day].tokens += tokens;
        dayBuckets[day].attempts += 1;
        allEvents.push({
          attempt_id: r.attempt_id,
          word_id: r.word_id,
          word: r.word,
          tokens,
          context: r.context,
          is_correct: Boolean(r.is_correct),
          leveled_up: Boolean(r.leveled_up),
          level_after: Number(r.level_after || 0),
          created_at: Number(r.created_at || 0),
          local_date: day,
          cumulative: runningEventTotal,
        });
      }

      const byDay = [];
      let runningDayTotal = 0;
      let bestDay = null;
      for (const day of Object.keys(dayBuckets).sort()) {
        const dt = dayBuckets[day].tokens;
        runningDayTotal += dt;
        byDay.push({
          date: day,
          tokens: dt,
          cumulative: runningDayTotal,
          attempts: dayBuckets[day].attempts,
        });
        if (!bestDay || dt > bestDay.tokens) bestDay = { date: day, tokens: dt };
      }

      const totalEarned = Math.max(await this.getTotalEarnedTokens(profileId), runningEventTotal);
      const totalSpent = await this.getTotalRedeemedTokens(profileId);
      const totalTokens = Math.max(0, totalEarned - totalSpent);
      const redemptions = await this.listRedemptions(profileId, 30);

      return {
        profile_id: String(profileId),
        grade_level: 1,
        total_earned: totalEarned,
        total_spent: totalSpent,
        total_tokens: totalTokens,
        active_days: byDay.length,
        best_day: bestDay,
        by_day: byDay,
        events: allEvents.slice(-Math.max(1, Number(limitEvents || 50))),
        redemptions,
      };
    }

    // ---------------- Unit Overrides & App Meta ----------------

    async listUnitOverrides() {
      const db = await this.open();
      const tx = db.transaction("unit_overrides", "readonly");
      return reqToPromise(tx.objectStore("unit_overrides").getAll());
    }

    async upsertUnitOverride(overrideObj) {
      const db = await this.open();
      const clean = Object.assign({}, overrideObj, {
        unit_key: slugify(overrideObj.unit_key || overrideObj.unit_name),
        updated_at: nowSec(),
      });
      const tx = db.transaction("unit_overrides", "readwrite");
      tx.objectStore("unit_overrides").put(clean);
      await txDone(tx);
      return clean;
    }

    async getMeta(key) {
      const db = await this.open();
      const tx = db.transaction("app_meta", "readonly");
      const row = await reqToPromise(tx.objectStore("app_meta").get(String(key)));
      return row ? row.value : null;
    }

    async setMeta(key, value) {
      const db = await this.open();
      const tx = db.transaction("app_meta", "readwrite");
      tx.objectStore("app_meta").put({ key: String(key), value });
      await txDone(tx);
    }

    // ---------------- Portable Backup Export / Import ----------------

    async exportFullBackup(profileId = null) {
      const db = await this.open();
      const allProfiles = await this.listProfiles();
      const targetProfiles = profileId
        ? allProfiles.filter((p) => p.profile_id === String(profileId))
        : allProfiles;
      const targetIds = new Set(targetProfiles.map((p) => p.profile_id));

      const tx = db.transaction(
        ["word_progress", "attempts", "lessons", "custom_words", "redemptions", "unit_overrides"],
        "readonly"
      );
      const [allProg, allAtt, allLes, customWords, allRed, unitOverrides] = await Promise.all([
        reqToPromise(tx.objectStore("word_progress").getAll()),
        reqToPromise(tx.objectStore("attempts").getAll()),
        reqToPromise(tx.objectStore("lessons").getAll()),
        reqToPromise(tx.objectStore("custom_words").getAll()),
        reqToPromise(tx.objectStore("redemptions").getAll()),
        reqToPromise(tx.objectStore("unit_overrides").getAll()),
      ]);

      const filterByProf = (arr) =>
        profileId ? arr.filter((r) => targetIds.has(String(r.profile_id))) : arr;

      return {
        schema_version: 1,
        exported_at: new Date().toISOString(),
        grade_level: 1,
        profiles: targetProfiles,
        word_progress: filterByProf(allProg),
        attempts: filterByProf(allAtt),
        lessons: filterByProf(allLes),
        custom_words: customWords,
        redemptions: filterByProf(allRed),
        unit_overrides: unitOverrides,
      };
    }

    async importFullBackup(payload) {
      if (!payload || typeof payload !== "object") {
        throw new Error("Invalid backup payload");
      }
      const db = await this.open();
      const profiles = Array.isArray(payload.profiles) ? payload.profiles : [];
      const wordProgress = Array.isArray(payload.word_progress) ? payload.word_progress : [];
      const attempts = Array.isArray(payload.attempts) ? payload.attempts : [];
      const lessons = Array.isArray(payload.lessons) ? payload.lessons : [];
      const customWords = Array.isArray(payload.custom_words) ? payload.custom_words : [];
      const redemptions = Array.isArray(payload.redemptions) ? payload.redemptions : [];
      const unitOverrides = Array.isArray(payload.unit_overrides) ? payload.unit_overrides : [];

      const tx = db.transaction(
        [
          "profiles",
          "word_progress",
          "attempts",
          "lessons",
          "custom_words",
          "redemptions",
          "unit_overrides",
        ],
        "readwrite"
      );

      const fallbackPid =
        (profiles[0] && profiles[0].profile_id) || DEFAULT_PROFILE_ID;

      for (const p of profiles) {
        if (!p || !p.profile_id) continue;
        tx.objectStore("profiles").put(
          Object.assign(
            {
              avatar: "🦊",
              grade_level: 1,
              created_at: nowSec(),
            },
            p
          )
        );
      }

      for (const wp of wordProgress) {
        if (!wp || !wp.word) continue;
        const wk = normalizeWordKey(wp.word_key || wp.word);
        const pid = String(wp.profile_id || fallbackPid);
        tx.objectStore("word_progress").put(
          Object.assign({}, wp, {
            profile_id: pid,
            word_key: wk,
            word: String(wp.word).trim(),
            word_id: wp.word_id || `g1-sp-${slugify(wk)}`,
          })
        );
      }

      for (const a of attempts) {
        if (!a || !a.attempt_id) continue;
        const wk = normalizeWordKey(a.word_key || a.word);
        tx.objectStore("attempts").put(
          Object.assign({}, a, {
            profile_id: String(a.profile_id || fallbackPid),
            word_key: wk,
          })
        );
      }

      for (const l of lessons) {
        if (!l || !l.lesson_id) continue;
        tx.objectStore("lessons").put(
          Object.assign({}, l, {
            profile_id: String(l.profile_id || fallbackPid),
          })
        );
      }

      for (const cw of customWords) {
        if (!cw || !cw.word) continue;
        const wk = normalizeWordKey(cw.word_key || cw.word);
        tx.objectStore("custom_words").put(
          Object.assign({}, cw, {
            word_key: wk,
            word: wk,
            word_id: cw.word_id || `g1-sp-${slugify(wk)}`,
          })
        );
      }

      for (const r of redemptions) {
        if (!r || !r.redemption_id) continue;
        tx.objectStore("redemptions").put(
          Object.assign({}, r, {
            profile_id: String(r.profile_id || fallbackPid),
          })
        );
      }

      for (const ov of unitOverrides) {
        if (!ov || !(ov.unit_key || ov.unit_name)) continue;
        tx.objectStore("unit_overrides").put(
          Object.assign({}, ov, {
            unit_key: slugify(ov.unit_key || ov.unit_name),
          })
        );
      }

      await txDone(tx);

      // Remove empty placeholder 'default' profile if it has 0 progress and 0 attempts
      const importedNonDefault = profiles.filter((p) => p && p.profile_id && p.profile_id !== DEFAULT_PROFILE_ID);
      if (importedNonDefault.length > 0) {
        const defProg = await this.listProgressArray(DEFAULT_PROFILE_ID);
        const defAttMap = await this.listAllAttempts(DEFAULT_PROFILE_ID, 1);
        const defAttCount = Object.keys(defAttMap).length;
        if (defProg.length === 0 && defAttCount === 0) {
          const delTx = db.transaction("profiles", "readwrite");
          delTx.objectStore("profiles").delete(DEFAULT_PROFILE_ID);
          await txDone(delTx);
        }
      }

      const activeProfileId =
        (importedNonDefault[0] && importedNonDefault[0].profile_id) ||
        (profiles[0] && profiles[0].profile_id) ||
        DEFAULT_PROFILE_ID;

      await this.setMeta("last_import_at", new Date().toISOString());
      return {
        ok: true,
        active_profile_id: activeProfileId,
        recommended_profile_id: activeProfileId,
        imported_profiles: profiles.length,
        imported_progress: wordProgress.length,
        imported_attempts: attempts.length,
        imported_lessons: lessons.length,
        imported_redemptions: redemptions.length,
      };
    }
  }

  return {
    DB_NAME,
    DB_VERSION,
    DEFAULT_PROFILE_ID,
    SpellingStudioDB,
    normalizeWordKey,
    slugify,
    genId,
  };
});
