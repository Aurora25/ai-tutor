(() => {
  "use strict";

  const DEFAULT_TIERS = [
    { level: 0, label: "Not Started" },
    { level: 1, label: "Tier 1 · Starting" },
    { level: 2, label: "Tier 2 · Building" },
    { level: 3, label: "Tier 3 · Getting Strong" },
    { level: 4, label: "Tier 4 · Almost Mastered" },
    { level: 5, label: "Tier 5 · Mastered" },
  ];

  const LEVEL_ICONS = { 0: "🌰", 1: "🌱", 2: "🌿", 3: "🌷", 4: "🌻", 5: "⭐" };
  const LEVEL_PILL_LABELS = {
    0: "🌰 New (L0)",
    1: "🌱 Level 1",
    2: "🌿 Level 2",
    3: "🌷 Level 3",
    4: "🌻 Level 4",
    5: "⭐ Level 5",
  };
  const VOICE_STORAGE_KEY = "ai_tutor_spelling_voice";
  const PROFILE_STORAGE_KEY = "ai_tutor_spelling_profile";
  const TYPING_OVERRIDE_STORAGE_KEY = "ai_tutor_allow_typing_override";
  const SKIP_PARENT_GATE_STORAGE_KEY = "ai_tutor_skip_parent_gate";
  const PARENT_PIN_STORAGE_KEY = "ai_tutor_parent_pin";
  const DEVICE_MODALITIES_STORAGE_KEY = "ai_tutor_device_modalities_v2";
  const SEEN_UNIT_BRIEFINGS_STORAGE_KEY = "ai_tutor_seen_unit_briefings";
  const BYOK_GEMINI_KEY_STORAGE_KEY = "ai_tutor_byok_gemini_key";
  const HOME_BACKUP_URL_STORAGE_KEY = "ai_tutor_home_backup_url";
  const SAVED_SESSION_STORAGE_KEY = "ai_tutor_saved_session_v1";

  const state = {
    gradeLevel: 1,
    profiles: [{ profile_id: "default", display_name: "Learner", avatar: "🦊", grade_level: 1 }],
    activeProfileId: null,
    selectedNewAvatar: "🦊",
    tiers: DEFAULT_TIERS,
    summary: {
      total_words: 0,
      effort_tokens: 0,
      collected_count: 0,
      mastered_count: 0,
      tier_counts: { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 },
    },
    homeData: null,
    words: [],
    wordsById: {},
    activeView: "home", // 'home' | 'practice' | 'teach' | 'target' | 'ladder' | 'guide'
    activeGuideTab: "method", // 'method' | 'ladder' | 'units'
    soundEnabled: true,
    voices: [],
    selectedVoiceURI: "",
    baseUrls: [],
    ollamaLoaded: false,
    beatTimers: [],
    autoSpeakTimer: null,
    mnemonicSpeechToken: 0,
    sessionTokensEarned: 0,
    sessionLevelUps: 0,
    editingUnitObj: null,
    userExplicitlySelectedMock: false,
    sessionReview: {
      scope: "warmup", // 'warmup' | 'teach'
      index: 0,
    },
    cooldownTimer: null,
    celebrationOnClose: null,
    parentGateCallback: null,
    parentPinValue: "",
    parentControlsUnlocked: false,
    enabledModalities: { paper: true, voice: true, typing: false },
    micFallbackActive: false,
    geminiRateLimited: false,
    rateLimitResetTimer: null,
    voiceRecorder: null,
    voiceChunks: [],
    voiceStopTimer: null,
    voiceActiveScope: null,
    readRecognition: null,
    readAdvanceTimer: null,

    warmup: {
      mode: "daily", // 'daily' | 'target'
      targetUnitName: null,
      id: null,
      items: [],
      index: 0,
      inputMode: "paper_photo",
      usedMnemonic: false,
      isRetry: false,
      hasAnsweredCurrent: false,
      results: [],
      tokensEarned: 0,
      levelUps: 0,
      paperSession: null,
      eventSource: null,
      countdownTimer: null,
      copyPaper: {
        paperSession: null,
        eventSource: null,
        countdownTimer: null,
      },
    },

    teach: {
      lessonMode: true,
      lesson: null,
      lessonWords: [],
      remainingIds: [],
      completedIds: new Set(),
      completedRecords: [],
      wordId: null,
      wordData: null,
      step: 1,
      step2Mode: "voice_spelling",
      recallMode: "paper_photo",
      paperSession: null,
      eventSource: null,
      countdownTimer: null,
      copyPaper: {
        paperSession: null,
        eventSource: null,
        countdownTimer: null,
      },
    },

    drawerWordId: null,
    treasureHistory: null,
    treasureChartMode: "timeline", // 'days' | 'timeline'
    unitsCache: [],
    unitsByName: {},
    activeBriefingUnitName: null,
    camera: {
      stream: null,
      track: null,
      desiredZoom: 2,
      hardwareZoomActive: false,
      digitalZoomFactor: 1,
      scope: null,
      fallbackInputId: null,
      onEvaluated: null,
    },
  };

  const el = (id) => document.getElementById(id);

  function isStandaloneMode() {
    return Boolean(window.SPELLING_STANDALONE && window.LocalApiAdapter);
  }

  function getByokGeminiKey() {
    try {
      return (window.localStorage.getItem(BYOK_GEMINI_KEY_STORAGE_KEY) || "").trim();
    } catch {
      return "";
    }
  }

  function isStandaloneNoKeyFallback() {
    return isStandaloneMode() && !getByokGeminiKey() && selectedVisionMode() !== "mock";
  }

  function updateByokWelcomeBanner() {
    const banner = el("home-byok-banner");
    if (!banner) return;
    banner.classList.toggle("hidden", !(isStandaloneMode() && !getByokGeminiKey()));
  }

  function spellingFetch(url, options = {}) {
    const pid = state.activeProfileId || (state.profiles[0] && state.profiles[0].profile_id) || "default";
    const headers = Object.assign(
      { "X-Profile-Id": pid },
      options.headers || {}
    );
    const merged = Object.assign({}, options, { headers });
    if (isStandaloneMode()) {
      return window.LocalApiAdapter.handleFetch(url, merged);
    }
    return fetch(url, merged);
  }

  // ============================================================
  // HANDWRITING-FIRST INPUT POLICY HELPERS
  // ============================================================
  function isTypingOverrideEnabled() {
    const cb = el("toggle-allow-typing-override");
    return Boolean(cb && cb.checked);
  }

  function isSkipParentGateEnabled() {
    const cb = el("toggle-skip-parent-gate");
    return Boolean(cb && cb.checked);
  }

  function getSavedParentPin() {
    try {
      const p = (window.localStorage.getItem(PARENT_PIN_STORAGE_KEY) || "").replace(/\D/g, "");
      if (p.length === 4) return p;
    } catch {
      // ignore
    }
    return "1234";
  }

  function getEnabledModalities() {
    return state.enabledModalities || { paper: true, voice: true, typing: false };
  }

  function isPaperDisabledOverride() {
    return !getEnabledModalities().paper;
  }

  function saveDeviceModalities() {
    try {
      window.localStorage.setItem(DEVICE_MODALITIES_STORAGE_KEY, JSON.stringify(state.enabledModalities));
    } catch {
      // ignore
    }
  }

  function applyDeviceModalityVisibility() {
    const mods = getEnabledModalities();
    el("warmup-mode-paper").classList.toggle("hidden", !mods.paper);
    el("warmup-mode-typing").classList.toggle("hidden", !mods.typing);
    el("mode-btn-voice").classList.toggle("hidden", !mods.voice);

    el("teach-copy-mode-voice").classList.toggle("hidden", !mods.voice);
    el("teach-copy-mode-typing").classList.toggle("hidden", !mods.typing);
    el("teach-copy-mode-paper").classList.toggle("hidden", !mods.paper || (mods.voice || mods.typing));

    el("teach-mode-paper").classList.toggle("hidden", !mods.paper);
    el("teach-mode-typing").classList.toggle("hidden", !mods.typing);
    el("teach-mode-btn-voice").classList.toggle("hidden", !mods.voice);
  }

  function setParentalControlsUnlocked(unlocked) {
    state.parentControlsUnlocked = Boolean(unlocked);
  }

  function initTypingOverridePref() {
    const cb = el("toggle-allow-typing-override");
    if (cb) {
      try {
        cb.checked = window.localStorage.getItem(TYPING_OVERRIDE_STORAGE_KEY) === "1";
      } catch {
        cb.checked = false;
      }
    }
    const gateCb = el("toggle-skip-parent-gate");
    if (gateCb) {
      try {
        gateCb.checked = window.localStorage.getItem(SKIP_PARENT_GATE_STORAGE_KEY) === "1";
      } catch {
        gateCb.checked = false;
      }
    }
    const geminiKeyInp = el("settings-gemini-key");
    if (geminiKeyInp) {
      geminiKeyInp.value = getByokGeminiKey();
    }
    const backupUrlInp = el("settings-backup-url");
    if (backupUrlInp) {
      try {
        backupUrlInp.value = window.localStorage.getItem(HOME_BACKUP_URL_STORAGE_KEY) || "";
      } catch {
        backupUrlInp.value = "";
      }
    }
    updateByokWelcomeBanner();

    try {
      const raw = window.localStorage.getItem(DEVICE_MODALITIES_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        const next = {
          paper: parsed.paper !== false,
          voice: parsed.voice !== false,
          typing: parsed.typing === true,
        };
        if (next.paper || next.typing || next.voice) {
          state.enabledModalities = next;
        }
      }
    } catch {
      // keep defaults
    }
    el("toggle-enable-paper").checked = state.enabledModalities.paper;
    el("toggle-enable-typing").checked = state.enabledModalities.typing;
    el("toggle-enable-voice").checked = state.enabledModalities.voice;
    setParentalControlsUnlocked(false);
    applyDeviceModalityVisibility();
  }

  function renderPinDots() {
    const row = el("pin-dots-row");
    if (!row) return;
    const len = state.parentPinValue.length;
    row.querySelectorAll(".pin-dot").forEach((dot, idx) => {
      dot.classList.toggle("filled", idx < len);
    });
    const inp = el("parent-pin-input");
    if (inp && inp.value !== state.parentPinValue) inp.value = state.parentPinValue;
  }

  function setParentPinValue(raw) {
    state.parentPinValue = String(raw || "").replace(/\D/g, "").slice(0, 4);
    el("parent-gate-error").classList.add("hidden");
    renderPinDots();
    if (state.parentPinValue.length === 4) {
      if (state.parentPinValue === getSavedParentPin()) {
        const cb = state.parentGateCallback;
        closeParentGateModal();
        if (typeof cb === "function") cb();
      } else {
        const row = el("pin-dots-row");
        row.classList.remove("shake");
        void row.offsetWidth;
        row.classList.add("shake");
        el("parent-gate-error").textContent = "Wrong PIN — try again!";
        el("parent-gate-error").classList.remove("hidden");
        setTimeout(() => {
          state.parentPinValue = "";
          renderPinDots();
        }, 360);
      }
    }
  }

  function requestParentApproval(onApproved) {
    if (isSkipParentGateEnabled()) {
      onApproved();
      return;
    }
    state.parentGateCallback = onApproved;
    state.parentPinValue = "";
    el("parent-gate-error").classList.add("hidden");
    renderPinDots();
    if (document.activeElement && typeof document.activeElement.blur === "function") {
      document.activeElement.blur();
    }
    el("parent-gate-modal").classList.remove("hidden");
  }

  function closeParentGateModal() {
    el("parent-gate-modal").classList.add("hidden");
    state.parentGateCallback = null;
    state.parentPinValue = "";
  }

  function pushAppHistoryState(payload) {
    try {
      if (window.history && typeof window.history.pushState === "function") {
        window.history.pushState(Object.assign({ spellingApp: true }, payload || {}), "");
      }
    } catch {
      // ignore
    }
  }

  function getSavedSessionsMap() {
    try {
      const raw = window.localStorage.getItem(SAVED_SESSION_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch {
      // ignore
    }
    return {};
  }

  function activeSessionProfileKey() {
    return state.activeProfileId || (state.profiles[0] && state.profiles[0].profile_id) || "default";
  }

  function getSavedSessionForActiveProfile() {
    const map = getSavedSessionsMap();
    const snap = map[activeSessionProfileKey()];
    if (!snap || typeof snap !== "object") return null;
    if (snap.kind === "practice" || snap.kind === "target_practice") {
      if (!Array.isArray(snap.items) || !snap.items.length || Number(snap.idx || 0) >= snap.items.length) {
        return null;
      }
    }
    return snap;
  }

  function writeSavedSessionSnapshot(snapshot) {
    if (!snapshot) return;
    try {
      const map = getSavedSessionsMap();
      const pid = snapshot.profileId || activeSessionProfileKey();
      map[pid] = Object.assign({}, snapshot, { profileId: pid, savedAt: Date.now() });
      window.localStorage.setItem(SAVED_SESSION_STORAGE_KEY, JSON.stringify(map));
    } catch {
      // ignore
    }
  }

  function clearSavedSessionSnapshot() {
    try {
      const map = getSavedSessionsMap();
      delete map[activeSessionProfileKey()];
      window.localStorage.setItem(SAVED_SESSION_STORAGE_KEY, JSON.stringify(map));
    } catch {
      // ignore
    }
    renderHomeResumeCard();
  }

  function saveCurrentSessionSnapshot() {
    const pid = activeSessionProfileKey();
    if (state.activeView === "practice") {
      const items = state.warmup.items || [];
      const idx = Number(state.warmup.index || 0);
      const summaryVisible = !el("warmup-summary").classList.contains("hidden");
      if (!summaryVisible && items.length > 0 && idx < items.length) {
        writeSavedSessionSnapshot({
          profileId: pid,
          kind: state.warmup.mode === "target" ? "target_practice" : "practice",
          unitName: state.warmup.targetUnitName || null,
          warmupId: state.warmup.id || null,
          items,
          idx,
          total: items.length,
          results: state.warmup.results || [],
          sessionTokensEarned: state.sessionTokensEarned || 0,
          sessionLevelUps: state.sessionLevelUps || 0,
        });
      }
    } else if (state.activeView === "teach") {
      const completeVisible = !el("teach-lesson-complete").classList.contains("hidden");
      const allStartedVisible = !el("teach-all-started-card").classList.contains("hidden");
      if (!completeVisible && !allStartedVisible && state.teach.lessonMode && state.teach.lesson && state.teach.wordId) {
        const allIds = state.teach.lesson.word_ids || [];
        const completedCount = state.teach.completedIds ? state.teach.completedIds.size : 0;
        const currentPos = Math.min(allIds.length || 10, completedCount + 1);
        writeSavedSessionSnapshot({
          profileId: pid,
          kind: "teach",
          unitName: (state.teach.wordData && state.teach.wordData.unit_name) || null,
          items: allIds,
          idx: Math.max(0, currentPos - 1),
          total: allIds.length || 10,
          teachWordId: state.teach.wordId,
          lessonNumber: state.teach.lesson.lesson_number || 1,
          results: [],
          sessionTokensEarned: state.sessionTokensEarned || 0,
          sessionLevelUps: state.sessionLevelUps || 0,
        });
      }
    }
  }

  function renderHomeResumeCard() {
    const card = el("home-resume-card");
    const sub = el("home-resume-subtitle");
    if (!card || !sub) return;
    const snap = getSavedSessionForActiveProfile();
    if (!snap) {
      card.classList.add("hidden");
      return;
    }
    const wordNum = Number(snap.idx || 0) + 1;
    const total = Number(snap.total || (snap.items && snap.items.length) || 12);
    if (snap.kind === "target_practice") {
      const uLabel = snap.unitName ? ` (${snap.unitName})` : "";
      sub.textContent = `▶ Resume Target Practice${uLabel} · Word ${wordNum} of ${total}`;
    } else if (snap.kind === "teach") {
      sub.textContent = `▶ Resume Teach Lesson · Word ${wordNum} of ${total}`;
    } else {
      sub.textContent = `▶ Resume Daily Practice · Word ${wordNum} of ${total}`;
    }
    card.classList.remove("hidden");
  }

  async function resumeSavedSession() {
    const snap = getSavedSessionForActiveProfile();
    if (!snap) {
      renderHomeResumeCard();
      return;
    }
    if (snap.kind === "teach") {
      const savedTokens = Number(snap.sessionTokensEarned || 0);
      const savedLvls = Number(snap.sessionLevelUps || 0);
      await startTeachLesson();
      state.sessionTokensEarned = savedTokens;
      state.sessionLevelUps = savedLvls;
      renderHudTreasure();
      return;
    }

    state.warmup.mode = snap.kind === "target_practice" ? "target" : "daily";
    state.warmup.targetUnitName = snap.unitName || null;
    state.warmup.id = snap.warmupId || null;
    state.warmup.items = Array.isArray(snap.items) ? snap.items : [];
    state.warmup.index = Math.max(0, Math.min(Number(snap.idx || 0), Math.max(0, state.warmup.items.length - 1)));
    state.warmup.results = Array.isArray(snap.results) ? snap.results : [];
    state.warmup.tokensEarned = Number(snap.sessionTokensEarned || 0);
    state.warmup.levelUps = Number(snap.sessionLevelUps || 0);
    state.sessionTokensEarned = Number(snap.sessionTokensEarned || 0);
    state.sessionLevelUps = Number(snap.sessionLevelUps || 0);

    showView("practice");
    if (!state.warmup.items.length) {
      clearSavedSessionSnapshot();
      return;
    }
    renderWarmupWord();
  }

  // ============================================================
  // IN-APP 2x AUTO-ZOOM CAMERA VIEWFINDER (WITH NATIVE FALLBACK)
  // ============================================================
  function canUseInAppCamera() {
    return Boolean(
      window.isSecureContext &&
        navigator.mediaDevices &&
        typeof navigator.mediaDevices.getUserMedia === "function"
    );
  }

  function stopInAppCamera() {
    if (state.camera.stream) {
      state.camera.stream.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch {
          // ignore
        }
      });
    }
    state.camera.stream = null;
    state.camera.track = null;
    state.camera.hardwareZoomActive = false;
    state.camera.digitalZoomFactor = 1;
    const video = el("camera-video");
    if (video) {
      video.srcObject = null;
      video.style.transform = "";
    }
  }

  function closeInAppCamera() {
    stopInAppCamera();
    const modal = el("camera-viewfinder-modal");
    if (modal) modal.classList.add("hidden");
  }

  async function applyCameraZoom(desiredZoom) {
    const zoom = Math.max(1, Math.min(3, Number(desiredZoom) || 2));
    state.camera.desiredZoom = zoom;

    const pills = el("camera-zoom-pills");
    if (pills) {
      pills.querySelectorAll(".camera-zoom-pill").forEach((btn) => {
        btn.classList.toggle("active", Number(btn.dataset.zoom) === zoom);
      });
    }

    const track = state.camera.track;
    const video = el("camera-video");
    let usedHardware = false;
    let digitalFactor = 1;

    if (track && typeof track.getCapabilities === "function") {
      try {
        const caps = track.getCapabilities();
        if (caps && caps.zoom && typeof caps.zoom.max === "number" && caps.zoom.max > 1) {
          const minZ = typeof caps.zoom.min === "number" ? caps.zoom.min : 1;
          const clamped = Math.max(minZ, Math.min(caps.zoom.max, zoom));
          await track.applyConstraints({ advanced: [{ zoom: clamped }] });
          usedHardware = true;
          digitalFactor = zoom > clamped ? zoom / clamped : 1;
        }
      } catch {
        usedHardware = false;
      }
    }

    if (!usedHardware) {
      digitalFactor = zoom;
    }

    state.camera.hardwareZoomActive = usedHardware;
    state.camera.digitalZoomFactor = digitalFactor;
    if (video) {
      video.style.transform = digitalFactor > 1.01 ? `scale(${digitalFactor.toFixed(2)})` : "";
    }
    const status = el("camera-zoom-status");
    if (status) {
      status.textContent = `🔍 ${zoom}x Zoom`;
    }
  }

  async function openInAppCamera(scope, fallbackInputId, onEvaluated) {
    state.camera.scope = scope;
    state.camera.fallbackInputId = fallbackInputId;
    state.camera.onEvaluated = onEvaluated;

    if (!canUseInAppCamera()) {
      const inp = el(fallbackInputId);
      if (inp) inp.click();
      return;
    }

    stopInAppCamera();
    const modal = el("camera-viewfinder-modal");
    const video = el("camera-video");
    if (!modal || !video) {
      const inp = el(fallbackInputId);
      if (inp) inp.click();
      return;
    }

    modal.classList.remove("hidden");
    pushAppHistoryState({ overlay: "camera" });
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
        audio: false,
      });
      state.camera.stream = stream;
      state.camera.track = stream.getVideoTracks()[0] || null;
      video.srcObject = stream;
      await video.play().catch(() => {});
      await applyCameraZoom(2);
    } catch {
      closeInAppCamera();
      const inp = el(fallbackInputId);
      if (inp) inp.click();
    }
  }

  function captureInAppCameraPhoto() {
    const video = el("camera-video");
    if (!video || !video.videoWidth || !video.videoHeight) return;

    const vw = video.videoWidth;
    const vh = video.videoHeight;
    const cropFactor = Math.max(1, state.camera.digitalZoomFactor || 1);
    const stageRect = video.getBoundingClientRect();
    const stageAspect = stageRect.width > 0 && stageRect.height > 0 ? stageRect.width / stageRect.height : 16 / 9;
    const videoAspect = vw / vh;

    let visW;
    let visH;
    if (videoAspect > stageAspect) {
      visH = vh / cropFactor;
      visW = visH * stageAspect;
    } else {
      visW = vw / cropFactor;
      visH = visW / stageAspect;
    }

    // Center single-word framing window (82% width x 28% height) + ~10% safety padding
    const sw = Math.min(vw, visW * Math.min(1, 0.82 * 1.12));
    const sh = Math.min(vh, visH * Math.min(1, 0.28 * 1.35));
    const sx = Math.max(0, (vw - sw) / 2);
    const sy = Math.max(0, (vh - sh) / 2);

    const maxEdge = 1600;
    const scale = Math.min(1, maxEdge / Math.max(sw, sh));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(sw * scale));
    canvas.height = Math.max(1, Math.round(sh * scale));
    const ctx = canvas.getContext("2d");
    ctx.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);

    const scope = state.camera.scope;
    const onEvaluated = state.camera.onEvaluated;

    canvas.toBlob(
      (blob) => {
        closeInAppCamera();
        if (!blob || !scope) return;
        let file = blob;
        try {
          file = new File([blob], "paper-photo.jpg", { type: "image/jpeg" });
        } catch {
          // Older browsers: Blob works directly in FormData
        }
        uploadPaperPhotoFromDesktop(scope, file, onEvaluated);
      },
      "image/jpeg",
      0.9
    );
  }

  // ============================================================
  // GRACEFUL 429 RATE-LIMIT FALLBACK TO TYPING
  // ============================================================
  function triggerGeminiRateLimitFallback(scope) {
    state.geminiRateLimited = true;
    const banner = el("rate-limit-banner");
    if (banner) banner.classList.remove("hidden");
    if (state.rateLimitResetTimer) clearTimeout(state.rateLimitResetTimer);
    state.rateLimitResetTimer = setTimeout(() => {
      state.geminiRateLimited = false;
      if (banner) banner.classList.add("hidden");
    }, 60000);

    stopVoiceRecording(true);
    closePaperSession("warmup");
    closePaperSession("teach");
    closePaperSession("teach-copy");

    if (scope === "warmup" || state.activeView === "practice") {
      const btn = el("warmup-mode-typing");
      if (btn) btn.disabled = false;
      state.warmup.inputMode = "typing";
      syncWarmupInputModeUI();
      setTimeout(() => el("warmup-typing-input").focus(), 60);
    } else if (state.activeView === "teach") {
      const cBtn = el("teach-copy-mode-typing");
      const rBtn = el("teach-mode-typing");
      if (cBtn) cBtn.disabled = false;
      if (rBtn) rBtn.disabled = false;
      state.teach.step2Mode = "typing";
      state.teach.recallMode = "typing";
      syncTeachCopyModeUI();
      syncTeachRecallModeUI();
    }
  }

  // ============================================================
  // STEP 1: READ IT OUT LOUD (FREE BROWSER SPEECH RECOGNITION)
  // ============================================================
  const READ_HOMOPHONE_GROUPS = [
    ["to", "too", "two"],
    ["for", "four"],
    ["be", "bee"],
    ["no", "know"],
    ["so", "sew"],
    ["by", "buy", "bye"],
    ["one", "won"],
    ["their", "there", "theyre"],
    ["in", "inn"],
    ["sun", "son"],
    ["see", "sea"],
    ["here", "hear"],
    ["her", "hear"],
    ["not", "knot"],
    ["would", "wood"],
    ["some", "sum"],
    ["or", "oar"],
    ["an", "ann"],
    ["made", "maid"],
    ["ate", "eight"],
    ["tail", "tale"],
    ["mail", "male"],
    ["sail", "sale"],
    ["pain", "pane"],
    ["rain", "reign"],
  ];

  function getSpeechRecognitionCtor() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function normalizeSpokenWord(raw) {
    return String(raw || "")
      .toLowerCase()
      .replace(/[^a-z\s]/g, "")
      .trim();
  }

  function getAcceptedReadForms(targetWord) {
    const clean = normalizeSpokenWord(targetWord);
    const set = new Set([clean]);
    READ_HOMOPHONE_GROUPS.forEach((grp) => {
      if (grp.includes(clean)) {
        grp.forEach((w) => set.add(w));
      }
    });
    return set;
  }

  function transcriptMatchesTargetWord(transcript, targetWord) {
    const cleanTranscript = normalizeSpokenWord(transcript);
    if (!cleanTranscript) return false;
    const accepted = getAcceptedReadForms(targetWord);
    if (accepted.has(cleanTranscript)) return true;
    const tokens = cleanTranscript.split(/\s+/).filter(Boolean);
    return tokens.some((tok) => accepted.has(tok));
  }

  function setReadAloudStatus(msg, isSuccess = false) {
    const st = el("teach-read-status");
    if (!st) return;
    if (!msg) {
      st.classList.add("hidden");
      st.textContent = "";
      st.classList.remove("ok");
      return;
    }
    st.textContent = msg;
    st.classList.toggle("ok", Boolean(isSuccess));
    st.classList.remove("hidden");
  }

  function stopReadAloudRecognition() {
    if (state.readAdvanceTimer) {
      clearTimeout(state.readAdvanceTimer);
      state.readAdvanceTimer = null;
    }
    if (state.readRecognition) {
      try {
        state.readRecognition.onresult = null;
        state.readRecognition.onerror = null;
        state.readRecognition.onend = null;
        state.readRecognition.abort();
      } catch {
        // ignore
      }
      state.readRecognition = null;
    }
    const btn = el("btn-teach-read-aloud");
    if (btn) {
      btn.classList.remove("is-listening");
      btn.textContent = "🗣️ Read It Out Loud";
    }
  }

  function syncReadAloudAvailability() {
    const btn = el("btn-teach-read-aloud");
    const skipBtn = el("btn-teach-skip-read");
    const available = Boolean(getSpeechRecognitionCtor() && getEnabledModalities().voice);
    if (btn) btn.classList.toggle("hidden", !available);
    if (skipBtn) {
      if (available) {
        skipBtn.className = "quiet-link-btn";
        skipBtn.textContent = "Skip →";
      } else {
        skipBtn.className = "btn btn-go btn-xl";
        skipBtn.textContent = "Next: Spell Aloud →";
      }
    }
  }

  function startReadAloudRecognition() {
    const w = state.teach.wordData;
    if (!w || !w.word) return;
    const SpeechRec = getSpeechRecognitionCtor();
    if (!SpeechRec) {
      syncReadAloudAvailability();
      return;
    }

    if (state.readRecognition) {
      stopReadAloudRecognition();
      return;
    }

    stopReadAloudRecognition();
    cancelAutoSpeak();
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }

    const btn = el("btn-teach-read-aloud");
    if (btn) {
      btn.classList.add("is-listening");
      btn.textContent = "👂 Listening... say the word!";
    }
    setReadAloudStatus("");

    const rec = new SpeechRec();
    rec.lang = "en-US";
    rec.interimResults = true;
    rec.maxAlternatives = 5;
    rec.continuous = false;
    state.readRecognition = rec;

    let matched = false;
    let lastHeard = "";

    rec.onresult = (event) => {
      if (matched) return;
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const res = event.results[i];
        for (let a = 0; a < res.length; a += 1) {
          const text = (res[a] && res[a].transcript) || "";
          if (text && !lastHeard) lastHeard = text.trim();
          if (res.isFinal && text) lastHeard = text.trim();
          if (transcriptMatchesTargetWord(text, w.word)) {
            matched = true;
            stopReadAloudRecognition();
            playChime("correct");
            setReadAloudStatus("🎉 Great reading!", true);
            state.readAdvanceTimer = setTimeout(() => {
              state.readAdvanceTimer = null;
              if (state.activeView === "teach" && state.teach.step === 1) {
                setTeachStep(2);
              }
            }, 650);
            return;
          }
        }
      }
    };

    rec.onerror = (event) => {
      if (matched) return;
      const err = (event && event.error) || "";
      stopReadAloudRecognition();
      if (err === "not-allowed" || err === "service-not-allowed") {
        setReadAloudStatus("Mic permission blocked — tap Skip → to continue!", false);
      } else if (err === "no-speech") {
        setReadAloudStatus("Didn't hear anything — tap the button and say the word!", false);
      } else if (err !== "aborted") {
        setReadAloudStatus("Couldn't hear clearly — try again or tap Skip →!", false);
      }
    };

    rec.onend = () => {
      if (matched) return;
      state.readRecognition = null;
      if (btn) {
        btn.classList.remove("is-listening");
        btn.textContent = "🗣️ Read It Out Loud";
      }
      if (lastHeard) {
        setReadAloudStatus(`I heard "${lastHeard}" — try again!`, false);
      }
    };

    try {
      rec.start();
    } catch {
      stopReadAloudRecognition();
      setReadAloudStatus("Tap Skip → to continue!", false);
    }
  }

  // ============================================================
  // VOICE SPELLING (🎤 SPELL OUT LOUD VIA MEDIARECORDER)
  // ============================================================
  function setVoiceStatus(scope, msg, showSwitchToType = false) {
    const st = el(`${scope}-voice-status`);
    if (st) {
      if (!msg) {
        st.classList.add("hidden");
        st.textContent = "";
      } else {
        st.textContent = msg;
        st.classList.remove("hidden");
      }
    }
    const fbId =
      scope === "warmup"
        ? "btn-warmup-mic-fallback"
        : scope === "teach-copy"
        ? "btn-teach-copy-mic-fallback"
        : "btn-teach-mic-fallback";
    const fbBtn = el(fbId);
    if (fbBtn) {
      // Always offer 1-tap typing fallback when mic is denied/unavailable, even when typing is hidden in normal play
      fbBtn.classList.toggle("hidden", !showSwitchToType);
    }
  }

  function showVoiceFocusOverlay(phase = "recording", showWordObj = null) {
    const ov = el("voice-focus-overlay");
    const orb = el("voice-focus-orb");
    const promptEl = el("voice-focus-prompt");
    const doneBtn = el("btn-voice-focus-done");
    const wordDisp = el("voice-focus-word-display");
    if (!ov) return;
    const wasHidden = ov.classList.contains("hidden");
    ov.classList.remove("hidden");
    if (wasHidden && phase === "recording") {
      pushAppHistoryState({ overlay: "voice" });
    }
    const isRec = phase === "recording";
    orb.classList.toggle("is-recording", isRec);
    promptEl.textContent = isRec ? "Spell it out loud..." : "🎧 Listening...";
    doneBtn.classList.toggle("hidden", !isRec);

    if (wordDisp) {
      if (showWordObj && isRec) {
        renderPhonicsChunks(wordDisp, showWordObj);
        wordDisp.classList.remove("hidden");
      } else if (!showWordObj) {
        wordDisp.classList.add("hidden");
        wordDisp.innerHTML = "";
      }
    }
  }

  function hideVoiceFocusOverlay() {
    const ov = el("voice-focus-overlay");
    if (ov) ov.classList.add("hidden");
    const wordDisp = el("voice-focus-word-display");
    if (wordDisp) {
      wordDisp.classList.add("hidden");
      wordDisp.innerHTML = "";
    }
  }

  function stopVoiceRecording(discard = false) {
    if (state.voiceStopTimer) {
      clearTimeout(state.voiceStopTimer);
      state.voiceStopTimer = null;
    }
    const rec = state.voiceRecorder;
    if (rec && rec.state !== "inactive") {
      if (discard) rec.onstop = null;
      try {
        rec.stop();
      } catch {
        // ignore
      }
      if (rec.stream) {
        rec.stream.getTracks().forEach((t) => t.stop());
      }
    }
    state.voiceRecorder = null;
    state.voiceActiveScope = null;
    if (discard) hideVoiceFocusOverlay();
    ["btn-warmup-voice-record", "btn-teach-voice-record", "btn-teach-copy-voice-record"].forEach((id) => {
      const b = el(id);
      if (b) {
        b.classList.remove("recording");
        b.textContent = "🎤 Tap & Spell Out Loud";
      }
    });
  }

  async function toggleVoiceRecording(scope, wordObj, context, onEvaluated, showWordInOverlay = false) {
    if (!wordObj) return;
    const btn = el(`btn-${scope}-voice-record`);

    if (state.voiceRecorder && state.voiceActiveScope === scope) {
      stopVoiceRecording(false);
      return;
    }

    stopVoiceRecording(true);

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      setVoiceStatus(scope, "Mic needs localhost or HTTPS — use ⌨️ Type or 📷 Paper!", true);
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType =
        MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported("audio/webm")
          ? "audio/webm"
          : "";
      const rec = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      state.voiceRecorder = rec;
      state.voiceActiveScope = scope;
      state.voiceChunks = [];

      rec.ondataavailable = (evt) => {
        if (evt.data && evt.data.size > 0) state.voiceChunks.push(evt.data);
      };

      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(state.voiceChunks, { type: rec.mimeType || "audio/webm" });
        state.voiceChunks = [];
        if (blob.size === 0) {
          hideVoiceFocusOverlay();
          return;
        }

        showVoiceFocusOverlay("grading", null);
        setVoiceStatus(scope, "🎧 Listening...");
        const form = new FormData();
        form.append("audio", blob, "spelling.webm");
        form.append("word_id", wordObj.word_id);
        form.append("context", context);
        const mode = effectiveVisionMode();
        const modelOverride = selectedVisionModel();
        form.append("mode", mode);
        if (modelOverride) form.append("model", modelOverride);
        if (mode === "mock") {
          form.append("mock_scenario", el("mock-scenario-select").value || "auto");
        }
        form.append("used_mnemonic", String(Boolean(state.warmup.usedMnemonic)));
        form.append("is_retry", String(Boolean(state.warmup.isRetry)));
        if (isTypingOverrideEnabled() || isPaperDisabledOverride()) form.append("parent_override", "true");

        try {
          const resp = await spellingFetch("/api/spelling/audio-attempt", {
            method: "POST",
            body: form,
          });
          const data = await resp.json();
          hideVoiceFocusOverlay();
          if (resp.status === 429 || data.code === "gemini_rate_limited" || data.fallback_to_typing) {
            triggerGeminiRateLimitFallback(scope);
            return;
          }
          if (!resp.ok) {
            setVoiceStatus(scope, data.error || "Could not check audio — try again!");
            return;
          }
          if (data.retry_spell_letters) {
            setVoiceStatus(
              scope,
              (data.audio_evaluation && data.audio_evaluation.encouraging_feedback) ||
                "Try saying each letter one by one! (e.g. r - a - b - b - i - t)"
            );
            return;
          }
          setVoiceStatus(scope, "");
          onEvaluated(data);
        } catch {
          hideVoiceFocusOverlay();
          setVoiceStatus(scope, "Audio upload failed — try again or switch to Type/Paper.");
        }
      };

      rec.start();
      showVoiceFocusOverlay("recording", showWordInOverlay ? wordObj : null);
      if (btn) {
        btn.classList.add("recording");
        btn.textContent = "⏹ Done Spelling";
      }
      setVoiceStatus(scope, "🎙️ Recording... spell each letter out loud!", false);
      state.voiceStopTimer = setTimeout(() => stopVoiceRecording(false), 15000);
    } catch {
      hideVoiceFocusOverlay();
      setVoiceStatus(scope, "Mic permission denied or unavailable — use ⌨️ Type or 📷 Paper!", true);
    }
  }

  function resolveWordInputPolicy(wordObj, itemObj = null) {
    const raw = (itemObj && itemObj.input_policy) || (wordObj && wordObj.input_policy) || null;
    if (raw && typeof raw === "object") return raw;
    const lvl = Number((wordObj && wordObj.mastery_level) || 0);
    if (lvl >= 4) {
      return {
        handwriting_only: true,
        typing_allowed: false,
        recommended_mode: "paper_photo",
        allowed_modes: ["paper_photo"],
        reason: "level_4_5_handwriting_only",
      };
    }
    return {
      handwriting_only: false,
      typing_allowed: false,
      recommended_mode: "paper_photo",
      allowed_modes: ["paper_photo"],
      reason: "handwriting_practice_turn",
    };
  }

  function applyPolicyToToggle(policy, typingBtnId, badgeId, voiceBtnId = null) {
    const mods = getEnabledModalities();
    const noKeyFallback = isStandaloneNoKeyFallback();
    const override = isTypingOverrideEnabled() || state.geminiRateLimited || !mods.paper || noKeyFallback;
    const typingBtn = el(typingBtnId);
    const voiceBtn = voiceBtnId ? el(voiceBtnId) : null;
    const badge = el(badgeId);
    const typingAllowed =
      (mods.typing || noKeyFallback) &&
      (override || Boolean(policy && (policy.typing_allowed || policy.voice_allowed)));
    const voiceAllowed =
      mods.voice &&
      !noKeyFallback &&
      (override ||
        (policy && typeof policy.voice_allowed === "boolean"
          ? policy.voice_allowed
          : Boolean(policy && policy.typing_allowed)));

    const lockTip =
      policy && policy.handwriting_only
        ? "Level 4 & 5 words require writing on paper!"
        : "Handwriting turn — write this word on paper!";

    if (typingBtn) {
      typingBtn.disabled = !typingAllowed;
      typingBtn.title = typingAllowed ? "Type on keyboard (Fallback)" : lockTip;
    }
    if (voiceBtn) {
      voiceBtn.disabled = !voiceAllowed;
      voiceBtn.title = voiceAllowed ? "Spell Out Loud (Mic)" : lockTip;
    }

    if (badge) {
      if (override) {
        badge.className = "policy-badge hidden";
      } else if (policy && policy.handwriting_only) {
        badge.className = "policy-badge paper-only";
        badge.textContent = "🌻✏️ Paper only";
      } else if (policy && (policy.voice_allowed || policy.typing_allowed)) {
        if (mods.voice) {
          badge.className = "policy-badge typing-turn";
          badge.textContent = "🎤 Vocal spelling turn!";
        } else if (mods.typing) {
          badge.className = "policy-badge typing-turn";
          badge.textContent = "⌨️ Typing turn!";
        } else {
          badge.className = "policy-badge paper-turn";
          badge.textContent = "✏️ Write on paper!";
        }
      } else {
        badge.className = "policy-badge paper-turn";
        badge.textContent = "✏️ Write on paper!";
      }
    }

    let rec = override ? null : (policy && policy.recommended_mode) || "paper_photo";
    if (noKeyFallback) {
      rec = "typing";
    } else if (!mods.paper) {
      rec = mods.voice ? "voice_spelling" : "typing";
    } else if (rec === "voice_spelling" && !mods.voice) {
      rec = mods.typing ? "typing" : "paper_photo";
    } else if (rec === "typing" && !mods.typing) {
      rec = mods.voice ? "voice_spelling" : "paper_photo";
    }

    return {
      typingAllowed,
      voiceAllowed,
      recommendedMode: rec,
    };
  }

  // ============================================================
  // CHILD PROFILE SWITCHER
  // ============================================================
  function getActiveProfile() {
    return (
      state.profiles.find((p) => p.profile_id === state.activeProfileId) ||
      state.profiles[0] || { profile_id: "default", display_name: "Learner", avatar: "🦊" }
    );
  }

  function renderProfileHud() {
    const prof = getActiveProfile();
    el("hud-profile-avatar").textContent = prof.avatar || "🦊";
    el("hud-profile-name").textContent = prof.display_name || "Learner";

    const listEl = el("profile-list");
    listEl.innerHTML = "";
    state.profiles.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const isAct = p.profile_id === state.activeProfileId;
      btn.className = `profile-item-btn${isAct ? " active" : ""}`;
      btn.innerHTML = `<span>${escHtml(p.avatar || "🦁")} ${escHtml(p.display_name)}</span><span>${isAct ? "✓" : ""}</span>`;
      btn.addEventListener("click", () => switchProfile(p.profile_id));
      listEl.appendChild(btn);
    });
  }

  function toggleProfilePopover(forceOpen) {
    const pop = el("profile-popover");
    const btn = el("btn-profile-toggle");
    const willOpen = typeof forceOpen === "boolean" ? forceOpen : pop.classList.contains("hidden");
    if (willOpen) toggleSettingsPopover(false);
    pop.classList.toggle("hidden", !willOpen);
    btn.setAttribute("aria-expanded", String(willOpen));
  }

  async function loadProfiles() {
    let savedId = "";
    try {
      savedId = window.localStorage.getItem(PROFILE_STORAGE_KEY) || "";
    } catch {
      savedId = "";
    }

    try {
      const resp = await spellingFetch("/api/spelling/profiles");
      if (resp.ok) {
        const data = await resp.json();
        if (Array.isArray(data.profiles) && data.profiles.length) {
          state.profiles = data.profiles;
        }
        const firstId = (state.profiles[0] && state.profiles[0].profile_id) || "default";
        const defaultId = data.default_profile_id || firstId;
        const hasSaved = savedId && state.profiles.some((p) => p.profile_id === savedId);
        state.activeProfileId = hasSaved ? savedId : defaultId;
      }
    } catch {
      const firstId = (state.profiles[0] && state.profiles[0].profile_id) || "default";
      state.activeProfileId = savedId || firstId;
    }
    renderProfileHud();
  }

  async function switchProfile(profileId) {
    toggleProfilePopover(false);
    if (!profileId) return;
    state.activeProfileId = profileId;
    try {
      window.localStorage.setItem(PROFILE_STORAGE_KEY, profileId);
    } catch {
      // Ignore storage errors
    }

    // Clear in-progress session state for previous child
    clearBeatTimers();
    closePaperSession("warmup");
    closePaperSession("teach");
    closePaperSession("teach-copy");
    closeWordDrawer();
    state.warmup.items = [];
    state.warmup.results = [];
    state.teach.lesson = null;
    state.teach.lessonWords = [];
    state.teach.wordId = null;
    state.teach.wordData = null;

    renderProfileHud();
    await Promise.all([loadWords(), loadHome()]);
    showView("home");
  }

  function openAddProfileModal() {
    toggleProfilePopover(false);
    el("add-profile-status").textContent = "";
    el("add-profile-name").value = "";
    el("add-profile-modal").classList.remove("hidden");
    setTimeout(() => el("add-profile-name").focus(), 40);
  }

  function closeAddProfileModal() {
    el("add-profile-modal").classList.add("hidden");
  }

  async function submitNewProfile(evt) {
    evt.preventDefault();
    const displayName = el("add-profile-name").value.trim();
    if (!displayName) return;

    const status = el("add-profile-status");
    status.textContent = "Creating...";
    el("btn-submit-profile").disabled = true;
    try {
      const resp = await spellingFetch("/api/spelling/profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          display_name: displayName,
          avatar: state.selectedNewAvatar || "🦊",
          grade_level: state.gradeLevel,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        status.textContent = data.error || "Could not create profile.";
        return;
      }
      const created = data.profile;
      if (created) {
        state.profiles.push(created);
        closeAddProfileModal();
        await switchProfile(created.profile_id);
      }
    } finally {
      el("btn-submit-profile").disabled = false;
    }
  }

  // ============================================================
  // UTILITIES: HTML ESCAPE, DURATION, THEME, VOICES, SPEECH
  // ============================================================
  function escHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDuration(seconds) {
    const secs = Math.max(0, Math.floor(Number(seconds || 0)));
    if (secs <= 0) return "now";
    const hrs = Math.floor(secs / 3600);
    const mins = Math.floor((secs % 3600) / 60);
    const rem = secs % 60;
    if (hrs > 0) return mins > 0 ? `${hrs}h ${mins}m` : `${hrs}h`;
    if (mins > 0) return `${mins}m`;
    return `${rem}s`;
  }

  function clearBeatTimers() {
    state.beatTimers.forEach((t) => clearTimeout(t));
    state.beatTimers = [];
    state.mnemonicSpeechToken += 1;
    clearMnemonicHighlights();
  }

  function scheduleBeat(fn, delayMs) {
    const id = setTimeout(fn, delayMs);
    state.beatTimers.push(id);
    return id;
  }

  function applyTheme(theme) {
    if (!theme || !theme.tokens) return;
    const t = theme.tokens;
    const root = document.documentElement.style;
    if (t.background_primary) root.setProperty("--bg-primary", t.background_primary);
    if (t.background_surface) root.setProperty("--bg-surface", t.background_surface);
    if (t.text_primary) root.setProperty("--text-primary", t.text_primary);
    if (t.text_secondary) root.setProperty("--text-secondary", t.text_secondary);
    if (t.accent_primary) root.setProperty("--accent-primary", t.accent_primary);
    if (t.success_color) root.setProperty("--success-color", t.success_color);
    if (t.warning_color) root.setProperty("--warning-color", t.warning_color);
    if (t.page_padding_px) root.setProperty("--page-padding", `${t.page_padding_px}px`);
    if (t.card_gap_px) root.setProperty("--card-gap", `${t.card_gap_px}px`);
  }

  function scoreVoice(voice) {
    if (!voice) return -1000;
    const name = String(voice.name || "").toLowerCase();
    const lang = String(voice.lang || "").toLowerCase().replace("_", "-");
    let score = 0;

    // Strongly prioritize American English (en-US) over non-US accents
    if (lang === "en-us") score += 120;
    else if (lang.startsWith("en-us")) score += 105;
    else if (lang.startsWith("en")) score -= 25;
    else score -= 140;

    if (name.includes("natural")) score += 55;
    if (name.includes("neural")) score += 55;
    if (name.includes("online")) score += 30;
    if (name.includes("google") && (lang === "en-us" || name.includes("us english"))) score += 55;
    else if (name.includes("google")) score += 35;
    if (name.includes("wavenet") || name.includes("studio") || name.includes("enhanced") || name.includes("premium")) {
      score += 45;
    }
    if (
      name.includes("aria") ||
      name.includes("jenny") ||
      name.includes("samantha") ||
      name.includes("ava") ||
      name.includes("allison") ||
      name.includes("united states") ||
      name.includes("us english")
    ) {
      score += 48;
    }
    if (name.includes("microsoft")) score += 25;

    if (
      name.includes("espeak") ||
      name.includes("festival") ||
      name.includes("mbrola") ||
      name.includes("pico") ||
      name.includes("flite") ||
      name.includes("robot") ||
      name.includes("compact")
    ) {
      score -= 150;
    }
    return score;
  }

  function populateVoiceSelector() {
    if (!("speechSynthesis" in window)) return;
    const rawVoices = window.speechSynthesis.getVoices() || [];
    if (!rawVoices.length) return;

    const ranked = [...rawVoices].sort((a, b) => scoreVoice(b) - scoreVoice(a));
    const english = ranked.filter((v) => String(v.lang || "").toLowerCase().startsWith("en"));
    const displayList = english.length ? english : ranked;
    state.voices = displayList;

    let savedURI = "";
    try {
      savedURI = window.localStorage.getItem(VOICE_STORAGE_KEY) || "";
    } catch {
      savedURI = "";
    }

    const sel = el("voice-select");
    if (!sel) return;
    sel.innerHTML = "";
    displayList.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.voiceURI || v.name;
      opt.textContent = `${v.name} (${v.lang})`;
      sel.appendChild(opt);
    });

    const hasSaved = savedURI && displayList.some((v) => (v.voiceURI || v.name) === savedURI);
    state.selectedVoiceURI = hasSaved ? savedURI : displayList[0].voiceURI || displayList[0].name;
    sel.value = state.selectedVoiceURI;
  }

  function initVoices() {
    if (!("speechSynthesis" in window)) return;
    populateVoiceSelector();
    if (typeof window.speechSynthesis.addEventListener === "function") {
      window.speechSynthesis.addEventListener("voiceschanged", populateVoiceSelector);
    } else {
      window.speechSynthesis.onvoiceschanged = populateVoiceSelector;
    }
  }

  function getSelectedVoice() {
    if (!state.voices.length) return null;
    return (
      state.voices.find((v) => (v.voiceURI || v.name) === state.selectedVoiceURI) || state.voices[0]
    );
  }

  function clearSpeakingHighlight() {
    document.querySelectorAll(".is-speaking").forEach((node) => {
      node.classList.remove("is-speaking");
    });
  }

  function cancelAutoSpeak() {
    if (state.autoSpeakTimer) {
      clearTimeout(state.autoSpeakTimer);
      state.autoSpeakTimer = null;
    }
  }

  function scheduleAutoSpeak(wordObj, activeBtnId = null) {
    cancelAutoSpeak();
    if (!state.soundEnabled || !wordObj || !wordObj.word) return;
    state.autoSpeakTimer = setTimeout(() => {
      state.autoSpeakTimer = null;
      speakWord(wordObj, false, activeBtnId);
    }, 500);
  }

  function speakText(text, rate = 0.9, activeBtnId = null) {
    if (!text || !("speechSynthesis" in window)) return;
    try {
      clearSpeakingHighlight();
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      const voice = getSelectedVoice();
      if (voice) utter.voice = voice;
      utter.lang = (voice && voice.lang) || "en-US";
      utter.rate = rate;
      utter.pitch = 1.04;
      const btn = activeBtnId ? el(activeBtnId) : null;
      if (btn) btn.classList.add("is-speaking");
      const cleanup = () => {
        if (btn) btn.classList.remove("is-speaking");
      };
      utter.onend = cleanup;
      utter.onerror = cleanup;
      window.speechSynthesis.speak(utter);
    } catch {
      clearSpeakingHighlight();
    }
  }

  function speakWord(wordObj, slow = false, activeBtnId = null) {
    if (!wordObj || !wordObj.word) return;
    speakText(String(wordObj.word), slow ? 0.55 : 0.9, activeBtnId);
  }

  function speakSentence(wordObj) {
    if (!wordObj || !wordObj.example_sentence) return;
    speakText(String(wordObj.example_sentence), 0.9);
  }

  function clearMnemonicHighlights() {
    document.querySelectorAll(".mnemonic-word-chip.mnemonic-active").forEach((node) => {
      node.classList.remove("mnemonic-active");
    });
  }

  function setMnemonicBeatActive(container, beatNum) {
    clearMnemonicHighlights();
    const root = container || document;
    root.querySelectorAll(`.mnemonic-word-chip[data-mnemonic-beat="${beatNum}"]`).forEach((node) => {
      node.classList.add("mnemonic-active");
    });
  }

  function speakMnemonic(wordObj, container = null) {
    const m = getMnemonicInfo(wordObj);
    if (!m.hasAny) return;

    state.mnemonicSpeechToken += 1;
    const token = state.mnemonicSpeechToken;
    clearMnemonicHighlights();

    const beat1Text = m.activeText || `Look closely at ${wordObj.word}`;
    const beat2Text =
      m.contrastWord && m.contrastNote
        ? `${m.contrastWord}: ${m.contrastNote}`
        : m.contrastNote || "";

    const hasSpeech = "speechSynthesis" in window;
    if (!hasSpeech) {
      setMnemonicBeatActive(container, 1);
      setTimeout(() => {
        if (state.mnemonicSpeechToken !== token) return;
        if (beat2Text) {
          setMnemonicBeatActive(container, 2);
          setTimeout(() => {
            if (state.mnemonicSpeechToken === token) clearMnemonicHighlights();
          }, 1200);
        } else {
          clearMnemonicHighlights();
        }
      }, 1200);
      return;
    }

    try {
      window.speechSynthesis.cancel();
      const voice = getSelectedVoice();
      const lang = (voice && voice.lang) || "en-US";

      const u1 = new SpeechSynthesisUtterance(beat1Text);
      if (voice) u1.voice = voice;
      u1.lang = lang;
      u1.rate = 0.9;
      u1.pitch = 1.04;

      setMnemonicBeatActive(container, 1);

      const finishAll = () => {
        if (state.mnemonicSpeechToken === token) clearMnemonicHighlights();
      };

      u1.onend = () => {
        if (state.mnemonicSpeechToken !== token) return;
        if (beat2Text) {
          setMnemonicBeatActive(container, 2);
          const u2 = new SpeechSynthesisUtterance(beat2Text);
          if (voice) u2.voice = voice;
          u2.lang = lang;
          u2.rate = 0.9;
          u2.pitch = 1.04;
          u2.onend = finishAll;
          u2.onerror = finishAll;
          window.speechSynthesis.speak(u2);
        } else {
          finishAll();
        }
      };
      u1.onerror = finishAll;

      window.speechSynthesis.speak(u1);
    } catch {
      clearMnemonicHighlights();
    }
  }

  function shortMnemonicCue(wordObj) {
    const m = getMnemonicInfo(wordObj);
    if (!m.activeText) return "";
    const first = m.activeText.split(/(?<=[.!?])\s+/)[0] || m.activeText;
    return first.length > 78 ? `${first.slice(0, 75).trim()}…` : first;
  }

  function playChime(kind) {
    if (!state.soundEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const now = ctx.currentTime;
      const notesMap = {
        correct: [523.25, 659.25],
        closer: [440, 554.37],
        coin: [880, 1174.66],
        levelup: [523.25, 659.25, 783.99, 1046.5],
        mastered: [523.25, 659.25, 783.99, 1046.5, 1318.5],
      };
      const notes = notesMap[kind] || notesMap.correct;
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        const start = now + idx * 0.085;
        gain.gain.setValueAtTime(0.001, start);
        gain.gain.exponentialRampToValueAtTime(0.08, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.26);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + 0.28);
      });
    } catch {
      // Ignore audio errors
    }
  }

  function tierLabel(level) {
    const found = state.tiers.find((t) => Number(t.level) === Number(level));
    return found ? found.label : `Level ${level}`;
  }

  function maskWordInSentence(sentence, targetWord) {
    if (!sentence) return "";
    if (!targetWord) return sentence;
    const escaped = targetWord.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`\\b${escaped}\\b`, "gi");
    return sentence.replace(re, "_____");
  }

  function inferWordIcon(word, noteText = "") {
    const w = String(word || "").toLowerCase();
    const n = String(noteText || "").toLowerCase();
    if (w === "their" || n.includes("person") || n.includes("people")) return "👤";
    if (w === "there" || w === "where" || n.includes("place") || n.includes("here")) return "📍";
    if (w === "said" || w === "says" || n.includes("say")) return "💬";
    if (w === "friend") return "🤝";
    if (w === "because") return "🔗";
    return "⭐";
  }

  function inferContrastHighlight(contrastWord, mainWord) {
    const cw = String(contrastWord || "").toLowerCase();
    const mw = String(mainWord || "").toLowerCase();
    if (!cw) return "";
    if (cw === "there" && cw.includes("here")) return "here";
    if (cw === "their") return "i";
    if (cw === "say" && cw.includes("ay")) return "ay";
    let start = 0;
    while (start < cw.length && start < mw.length && cw[start] === mw[start]) start += 1;
    let endC = cw.length - 1;
    let endM = mw.length - 1;
    while (endC >= start && endM >= start && cw[endC] === mw[endM]) {
      endC -= 1;
      endM -= 1;
    }
    return cw.slice(start, endC + 1) || cw;
  }

  function getMnemonicInfo(wordObj) {
    const m = wordObj && wordObj.mnemonic ? wordObj.mnemonic : {};
    const customText = (wordObj && wordObj.custom_mnemonic_text) || "";
    const builtInText = m.trick_text || m.mnemonic_text || "";
    const highlightChars = Array.isArray(m.highlight_chars) ? m.highlight_chars : [];
    const contrastWord = m.contrast_word || "";
    const contrastNote = m.contrast_note || "";
    const icon = m.icon || inferWordIcon(wordObj && wordObj.word, customText || builtInText);
    const contrastHighlight =
      m.contrast_highlight || (contrastWord ? inferContrastHighlight(contrastWord, wordObj && wordObj.word) : "");
    const contrastIcon =
      m.contrast_icon || (contrastWord ? inferWordIcon(contrastWord, contrastNote) : "");
    return {
      customText: customText.trim(),
      builtInText: builtInText.trim(),
      activeText: customText.trim() || builtInText.trim(),
      highlightChars,
      icon,
      contrastWord,
      contrastNote,
      contrastHighlight,
      contrastIcon,
      hasAny: Boolean(customText.trim() || builtInText.trim() || contrastWord),
    };
  }

  function renderHighlightedWordSpans(word, highlights, icon, isContrast = false) {
    const text = String(word || "");
    if (!text) return "";
    const list = (Array.isArray(highlights) ? highlights : [highlights])
      .map((h) => String(h || "").trim())
      .filter(Boolean);

    if (!list.length) {
      return `<span class="mn-base-char">${escHtml(text)}</span>`;
    }

    const sorted = [...list].sort((a, b) => b.length - a.length);
    const lower = text.toLowerCase();
    let html = "";
    let idx = 0;
    let iconPlaced = false;

    while (idx < text.length) {
      const matched = sorted.find((sub) => lower.startsWith(sub.toLowerCase(), idx));
      if (matched) {
        const piece = text.slice(idx, idx + matched.length);
        const iconHtml = !iconPlaced && icon ? `<span class="mn-icon" aria-hidden="true">${escHtml(icon)}</span>` : "";
        iconPlaced = true;
        html += `<span class="mn-hl-tile${isContrast ? " contrast-hl" : ""}">${iconHtml}${escHtml(piece)}</span>`;
        idx += matched.length;
      } else {
        html += `<span class="mn-base-char">${escHtml(text[idx])}</span>`;
        idx += 1;
      }
    }
    return html;
  }

  function renderMnemonicVisualStageHtml(wordObj) {
    const m = getMnemonicInfo(wordObj);
    if (!m.hasAny) return "";
    const mainSpans = renderHighlightedWordSpans(wordObj.word, m.highlightChars, m.icon, false);
    let html = `<div class="mnemonic-word-chip" data-mnemonic-beat="1">${mainSpans}</div>`;
    if (m.contrastWord) {
      const contrastSpans = renderHighlightedWordSpans(
        m.contrastWord,
        m.contrastHighlight,
        m.contrastIcon,
        true
      );
      html += `<span class="mnemonic-vs">vs</span>`;
      html += `<div class="mnemonic-word-chip contrast" data-mnemonic-beat="2">${contrastSpans}</div>`;
    }
    return html;
  }

  function formatTimestamp(ts) {
    if (!ts) return "";
    const date = typeof ts === "number" ? new Date(ts > 1e12 ? ts : ts * 1000) : new Date(ts);
    if (Number.isNaN(date.getTime())) return String(ts);
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  // ============================================================
  // GAME HUD: PER-ICON TIER COUNTS + CARD WORD BADGE + TREASURE CHEST
  // ============================================================
  function updateCardWordLevelBadge(wordObj, pulse = false) {
    const lvl = wordObj ? Math.max(0, Math.min(5, Number(wordObj.mastery_level || 0))) : 0;
    const label = LEVEL_PILL_LABELS[lvl] || `🌰 New (L0)`;
    const wordName = wordObj ? wordObj.word : "";
    const tip = wordName
      ? `${wordName}: ${tierLabel(lvl)}`
      : tierLabel(lvl);

    ["practice-word-level-badge", "teach-word-level-badge"].forEach((id) => {
      const badge = el(id);
      if (!badge) return;
      badge.textContent = label;
      badge.title = tip;
      if (pulse) {
        badge.classList.remove("pulse");
        void badge.offsetWidth;
        badge.classList.add("pulse");
        setTimeout(() => badge.classList.remove("pulse"), 650);
      }
    });
  }

  function renderHudTierCounts(tierCounts, animate = false) {
    const bar = el("hud-tier-counts");
    if (!bar) return;
    const prev = state.summary.tier_counts || { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
    const next = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
    let totalCollected = 0;

    for (let lvl = 1; lvl <= 5; lvl += 1) {
      const count = Math.max(0, Number((tierCounts && tierCounts[lvl]) || 0));
      next[lvl] = count;
      totalCollected += count;
      const numEl = el(`hud-count-${lvl}`);
      if (numEl) numEl.textContent = String(count);

      const chip = bar.querySelector(`.tier-count-chip[data-tier="${lvl}"]`);
      if (chip) {
        chip.classList.toggle("has-words", count > 0);
        chip.title = `${tierLabel(lvl)}: ${count} word${count === 1 ? "" : "s"}`;
        if (animate && count > Number(prev[lvl] || 0)) {
          chip.classList.remove("pop");
          void chip.offsetWidth;
          chip.classList.add("pop");
          setTimeout(() => chip.classList.remove("pop"), 540);
        }
      }
    }

    bar.title = `${totalCollected} collected word${totalCollected === 1 ? "" : "s"} — click to open Word Ladder`;
    state.summary.tier_counts = next;
    state.summary.collected_count = totalCollected;
  }

  function applyImmediateTierDelta(levelBefore, levelAfter) {
    const b = Number(levelBefore || 0);
    const a = Number(levelAfter || 0);
    if (b === a) return;
    const next = Object.assign({ 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 }, state.summary.tier_counts || {});
    if (b >= 1 && b <= 5) next[b] = Math.max(0, Number(next[b] || 0) - 1);
    if (a >= 1 && a <= 5) next[a] = Number(next[a] || 0) + 1;
    renderHudTierCounts(next, true);
  }

  function flyCoinsToTreasure(count, originEl) {
    const tokens = Math.max(0, Number(count || 0));
    if (!tokens) return;
    const treasureEl = el("hud-treasure");
    if (!treasureEl) return;

    const targetRect = treasureEl.getBoundingClientRect();
    const originRect = originEl
      ? originEl.getBoundingClientRect()
      : { left: window.innerWidth / 2, top: window.innerHeight * 0.55, width: 0, height: 0 };

    const startX = originRect.left + originRect.width / 2;
    const startY = originRect.top + originRect.height / 2;
    const endX = targetRect.left + targetRect.width / 2;
    const endY = targetRect.top + targetRect.height / 2;

    const coinCount = Math.min(tokens, 3);
    for (let i = 0; i < coinCount; i += 1) {
      const coin = document.createElement("span");
      coin.className = "flying-coin";
      coin.textContent = i % 2 === 0 ? "🪙" : "✨";
      coin.style.left = `${startX - 12 + (i - 1) * 18}px`;
      coin.style.top = `${startY - 12}px`;
      coin.style.opacity = "1";
      document.body.appendChild(coin);

      requestAnimationFrame(() => {
        setTimeout(() => {
          coin.style.transform = `translate(${endX - startX}px, ${endY - startY}px) scale(0.55)`;
          coin.style.opacity = "0.2";
        }, i * 80);
      });

      setTimeout(() => coin.remove(), 820 + i * 80);
    }

    setTimeout(() => {
      treasureEl.classList.remove("bounce");
      void treasureEl.offsetWidth;
      treasureEl.classList.add("bounce");
      playChime("coin");

      const badge = document.createElement("span");
      badge.className = "treasure-float-plus";
      badge.textContent = `+${tokens}`;
      badge.style.left = `${endX - 18}px`;
      badge.style.top = `${targetRect.top - 6}px`;
      document.body.appendChild(badge);
      setTimeout(() => badge.remove(), 950);
    }, 520);
  }

  // ============================================================
  // VISION MODE & BOOTSTRAP
  // ============================================================
  function selectedVisionMode() {
    return el("vision-mode-select").value || "mock";
  }

  function selectedVisionModel() {
    const mode = selectedVisionMode();
    if (mode === "local_ollama") return el("ollama-model-select").value || undefined;
    if (mode === "gemini") return el("gemini-model-select").value || undefined;
    return undefined;
  }

  function populateOllamaSelect(installed = [], recommended = []) {
    const sel = el("ollama-model-select");
    sel.innerHTML = "";
    const seen = new Set();
    (installed || []).forEach((m) => {
      if (!m || seen.has(m)) return;
      seen.add(m);
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      sel.appendChild(opt);
    });
    (recommended || ["qwen3-vl:4b", "gemma4:e4b"]).forEach((m) => {
      if (!m || seen.has(m)) return;
      seen.add(m);
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = `${m} (not pulled)`;
      sel.appendChild(opt);
    });
    state.ollamaLoaded = true;
  }

  async function ensureOllamaModels() {
    if (state.ollamaLoaded) return;
    try {
      const resp = await fetch("/api/ollama/status");
      if (resp.ok) {
        const data = await resp.json();
        populateOllamaSelect(data.installed_models, data.recommended_models);
      }
    } catch {
      populateOllamaSelect([], ["qwen3-vl:4b", "gemma4:e4b"]);
    }
  }

  function effectiveVisionMode() {
    if (isStandaloneMode() && getByokGeminiKey() && !state.userExplicitlySelectedMock) {
      return "gemini";
    }
    return selectedVisionMode();
  }

  function syncVisionControls() {
    const mode = selectedVisionMode();
    el("ollama-model-select").classList.toggle("hidden", mode !== "local_ollama");
    el("gemini-model-select").classList.toggle("hidden", mode !== "gemini");
    el("mock-scenario-select").classList.toggle("hidden", mode !== "mock");
    if (mode === "local_ollama") ensureOllamaModels();
  }

  async function loadBootstrap() {
    let loaded = false;
    try {
      const resp = await spellingFetch("/api/bootstrap");
      if (resp.ok) {
        const data = await resp.json();
        loaded = true;
        if (data.theme) applyTheme(data.theme);
        if (data.grade_level) {
          state.gradeLevel = data.grade_level;
          el("pill-grade").textContent = `Grade ${data.grade_level}`;
        }
        const urls = data.candidate_base_urls || data.base_urls || [];
        state.baseUrls = urls;
        el("warmup-base-url").value = urls[0] || window.location.origin;

        const vision = data.vision || data.evaluator || {};
        const resolvedMode =
          vision.default_mode || vision.mode || (data.evaluator && data.evaluator.default_mode);
        if (isStandaloneMode() && getByokGeminiKey()) {
          el("vision-mode-select").value = "gemini";
        } else if (resolvedMode) {
          el("vision-mode-select").value = resolvedMode;
        }
        if (vision.model_name) {
          const gemSel = el("gemini-model-select");
          if (![...gemSel.options].some((o) => o.value === vision.model_name)) {
            const opt = document.createElement("option");
            opt.value = vision.model_name;
            opt.textContent = vision.model_name;
            gemSel.prepend(opt);
          }
          gemSel.value = vision.model_name;
        }
        if (data.ollama_models) {
          const installed = Array.isArray(data.ollama_models)
            ? data.ollama_models
            : data.ollama_models.installed_models || [];
          const recommended = Array.isArray(data.ollama_models)
            ? []
            : data.ollama_models.recommended_models || [];
          populateOllamaSelect(installed, recommended);
        }
      }
    } catch {
      // Fallback below
    }

    if (!loaded) {
      const [themeResp, healthResp] = await Promise.all([
        fetch("/api/theme").catch(() => null),
        fetch("/api/health").catch(() => null),
      ]);
      if (themeResp && themeResp.ok) applyTheme(await themeResp.json());
      if (healthResp && healthResp.ok) {
        const health = await healthResp.json();
        if (health.grade_level) {
          state.gradeLevel = health.grade_level;
          el("pill-grade").textContent = `Grade ${health.grade_level}`;
        }
        const urls = health.base_urls || [];
        state.baseUrls = urls;
        el("warmup-base-url").value = urls[0] || window.location.origin;
        const ev = health.evaluator || {};
        if (ev.default_mode) el("vision-mode-select").value = ev.default_mode;
      }
    }

    syncVisionControls();
  }

  // ============================================================
  // LOAD HOME SUMMARY & WORDS
  // ============================================================
  function isInActiveSession() {
    return state.activeView === "practice" || state.activeView === "teach";
  }

  function updateModeEmblem(emblemId, mode) {
    const node = el(emblemId);
    if (!node) return;
    if (mode === "voice_spelling") {
      node.className = "mode-emblem emblem-voice";
      node.textContent = "🎤 Spell Aloud";
    } else if (mode === "typing") {
      node.className = "mode-emblem emblem-typing";
      node.textContent = "⌨️ Type";
    } else {
      node.className = "mode-emblem emblem-paper";
      node.textContent = "✏️ Write";
    }
  }

  function syncModeToggleGroupVisibility() {
    const showToggles = isTypingOverrideEnabled() || getEnabledModalities().typing;
    ["warmup-mode-toggle-group", "teach-copy-mode-toggle-group", "teach-recall-mode-toggle-group"].forEach((id) => {
      const grp = el(id);
      if (grp) grp.classList.toggle("hidden", !showToggles);
    });
  }

  function renderHudTreasure() {
    const hud = el("game-hud");
    const profileAnchor = el("hud-profile-anchor");
    const tierCounts = el("hud-tier-counts");
    const lvlUpPill = el("hud-session-levelups");
    const btn = el("hud-treasure");
    const chestIcon = el("hud-treasure-chest-icon");
    const coinIcon = el("hud-session-coin-icon");
    const countEl = el("header-tokens-count");
    const inSession = isInActiveSession();

    if (hud) hud.classList.toggle("in-active-session", inSession);
    if (profileAnchor) profileAnchor.classList.toggle("hidden", inSession);
    if (tierCounts) tierCounts.classList.toggle("hidden", inSession);
    if (lvlUpPill) {
      const showLvls = inSession && state.sessionLevelUps > 0;
      lvlUpPill.classList.toggle("hidden", !showLvls);
      if (showLvls) lvlUpPill.textContent = `⬆️ 🌱×${state.sessionLevelUps}`;
    }

    if (!btn || !countEl) return;

    if (inSession) {
      btn.disabled = true;
      btn.classList.add("session-only");
      btn.title = "Coins earned this session";
      btn.setAttribute("aria-label", "Coins earned this session");
      if (chestIcon) chestIcon.classList.add("hidden");
      if (coinIcon) coinIcon.classList.remove("hidden");
      countEl.textContent = `+${state.sessionTokensEarned || 0}`;
    } else {
      btn.disabled = false;
      btn.classList.remove("session-only");
      btn.title = "See Treasure Graph";
      btn.setAttribute("aria-label", "Open Treasure Collection Graph");
      if (chestIcon) chestIcon.classList.remove("hidden");
      if (coinIcon) coinIcon.classList.add("hidden");
      countEl.textContent = String(Number(state.summary.effort_tokens || 0));
    }
  }

  function updateHeaderCounters(summary) {
    const nextTokens = Number(summary.effort_tokens ?? summary.total_effort_tokens ?? 0);
    state.summary.effort_tokens = nextTokens;
    renderHudTreasure();
  }

  async function loadHome() {
    try {
      const resp = await spellingFetch("/api/spelling/home");
      if (!resp.ok) return;
      const data = await resp.json();
      state.homeData = data;
      updateHeaderCounters({ effort_tokens: data.total_effort_tokens });
      renderHomeCards(data);
    } catch {
      // Fallback if /api/spelling/home not reachable
    }
  }

  function getPracticeLength() {
    const sel = el("warmup-count-select");
    return Math.max(1, Number(sel && sel.value) || 12);
  }

  function renderHomeCards(data) {
    if (!data) return;
    const teachPill = el("home-teach-pill");
    const active = data.active_lesson;
    if (active) {
      const total = (active.word_ids || []).length || 10;
      const done = (active.completed_word_ids || []).length;
      teachPill.textContent = `Lesson ${active.lesson_number || 1} · ${done} / ${total}`;
    } else if (Number(data.unstarted_count || 0) > 0) {
      const nextNum = Number(data.completed_lessons_count || 0) + 1;
      const batchSize = Math.min(10, Number(data.unstarted_count));
      teachPill.textContent = `Start Lesson ${nextNum} (${batchSize} words)`;
    } else {
      teachPill.textContent = "All words introduced! 🌟";
    }

    const pracPill = el("home-practice-pill");
    const practicedCount = Number(data.practiced_count || 0);
    const readyCount = Number(data.ready_to_practice_count || 0);
    const totalWords = Number(data.total_words || 0);
    const roundLen = getPracticeLength();

    if (practicedCount === 0) {
      const n = Math.max(1, Math.min(roundLen, totalWords || roundLen));
      pracPill.className = "home-card-pill practice-pill";
      pracPill.textContent = `🎯 ${n} easy word${n === 1 ? "" : "s"}`;
      pracPill.title = "Starts with the easiest words";
    } else if (data.all_in_cooldown) {
      pracPill.className = "home-card-pill resting-pill";
      pracPill.textContent = `😴 Resting · ready in ${formatDuration(data.cooldown_remaining_seconds)}`;
      pracPill.title = "All practiced words are resting on cooldown";
    } else {
      const n = Math.max(1, Math.min(roundLen, readyCount || roundLen));
      pracPill.className = "home-card-pill practice-pill";
      pracPill.textContent = `🎯 ${n} word${n === 1 ? "" : "s"}`;
      pracPill.title = `${readyCount} words ready in your practice pool`;
    }
  }

  async function loadWords() {
    const resp = await spellingFetch("/api/spelling/words");
    if (!resp.ok) throw new Error("Failed to load spelling words.");
    const data = await resp.json();

    if (data.grade_level) {
      state.gradeLevel = data.grade_level;
      el("pill-grade").textContent = `Grade ${data.grade_level}`;
    }
    if (Array.isArray(data.tiers) && data.tiers.length) {
      state.tiers = data.tiers;
    }
    state.words = Array.isArray(data.words) ? data.words : [];
    state.wordsById = {};
    state.words.forEach((w) => {
      state.wordsById[w.word_id] = w;
    });

    const tierCounts = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
    state.words.forEach((w) => {
      const lvl = Number(w.mastery_level || 0);
      if (lvl >= 1 && lvl <= 5) tierCounts[lvl] += 1;
    });
    const computedCollected = tierCounts[1] + tierCounts[2] + tierCounts[3] + tierCounts[4] + tierCounts[5];
    const computedMastered = tierCounts[5];
    const computedTokens = state.words.reduce((acc, w) => acc + Number(w.effort_tokens_earned || 0), 0);
    state.summary = Object.assign(
      {
        total_words: state.words.length,
        effort_tokens: computedTokens,
        collected_count: computedCollected,
        mastered_count: computedMastered,
      },
      data.summary || {},
      { collected_count: computedCollected }
    );
    updateHeaderCounters(state.summary);
    renderHudTierCounts(tierCounts, true);
    renderLadder();
  }

  // ============================================================
  // VIEW NAVIGATION
  // ============================================================
  function showView(viewName, options = {}) {
    if (state.activeView === "practice" || state.activeView === "teach") {
      if (viewName !== state.activeView) saveCurrentSessionSnapshot();
    }
    clearBeatTimers();
    cancelAutoSpeak();
    clearSpeakingHighlight();
    stopReadAloudRecognition();
    if (state.cooldownTimer) {
      clearInterval(state.cooldownTimer);
      state.cooldownTimer = null;
    }
    if (viewName !== "practice") closePaperSession("warmup");
    if (viewName !== "teach") {
      closePaperSession("teach");
      closePaperSession("teach-copy");
    }

    const prevView = state.activeView;
    state.activeView = viewName;
    if (!options.fromPopstate && viewName !== "home" && viewName !== prevView) {
      pushAppHistoryState({ view: viewName });
    }
    renderHudTreasure();
    el("view-home").classList.toggle("hidden", viewName !== "home");
    el("view-target-units").classList.toggle("hidden", viewName !== "target");
    el("view-warmup").classList.toggle("hidden", viewName !== "practice");
    el("view-teach").classList.toggle("hidden", viewName !== "teach");
    el("view-ladder").classList.toggle("hidden", viewName !== "ladder");
    el("view-guide").classList.toggle("hidden", viewName !== "guide");
    el("view-parental").classList.toggle("hidden", viewName !== "parental");

    if (viewName !== "parental") {
      setParentalControlsUnlocked(false);
    }

    el("btn-back-home").classList.toggle("hidden", viewName === "home");

    if (viewName === "home") {
      if (!state.activeProfileId || !state.profiles.length) {
        loadProfiles()
          .then(() => {
            renderHomeResumeCard();
            loadHome();
            if (!state.words.length) loadWords().catch(() => {});
          })
          .catch(() => {
            renderHomeResumeCard();
            loadHome();
          });
      } else {
        renderHomeResumeCard();
        loadHome();
        if (!state.words.length) {
          loadWords().catch(() => {});
        }
      }
    } else if (viewName === "target") {
      loadTargetUnits();
    } else if (viewName === "ladder") {
      loadWords().catch(() => {});
    } else if (viewName === "guide") {
      setGuideTab(state.activeGuideTab || "method");
      loadGuideUnits();
    }
  }

  function setGuideTab(tabName) {
    state.activeGuideTab = tabName;
    const tabs = [
      { key: "method", btn: "guide-tab-method", panel: "guide-panel-method" },
      { key: "ladder", btn: "guide-tab-ladder", panel: "guide-panel-ladder" },
      { key: "units", btn: "guide-tab-units", panel: "guide-panel-units" },
    ];
    tabs.forEach((t) => {
      const isActive = t.key === tabName;
      const b = el(t.btn);
      const p = el(t.panel);
      if (b) {
        b.classList.toggle("active", isActive);
        b.setAttribute("aria-selected", String(isActive));
      }
      if (p) p.classList.toggle("hidden", !isActive);
    });
    if (tabName === "units") {
      loadGuideUnits();
    }
  }

  function getSeenUnitBriefingsMap() {
    try {
      const raw = window.localStorage.getItem(SEEN_UNIT_BRIEFINGS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch {
      // ignore
    }
    return {};
  }

  function unitBriefingStorageKey(unitName) {
    return `${state.activeProfileId || "default"}::${String(unitName || "").trim()}`;
  }

  function hasSeenUnitBriefing(unitName) {
    if (!unitName) return true;
    const map = getSeenUnitBriefingsMap();
    return Boolean(map[unitBriefingStorageKey(unitName)]);
  }

  function markUnitBriefingSeen(unitName) {
    if (!unitName) return;
    try {
      const map = getSeenUnitBriefingsMap();
      map[unitBriefingStorageKey(unitName)] = true;
      window.localStorage.setItem(SEEN_UNIT_BRIEFINGS_STORAGE_KEY, JSON.stringify(map));
    } catch {
      // ignore
    }
  }

  async function ensureUnitsLoaded(forceRefresh = false) {
    if (!forceRefresh && state.unitsCache.length) return state.unitsCache;
    try {
      const resp = await spellingFetch("/api/spelling/units");
      if (!resp.ok) return state.unitsCache;
      const data = await resp.json();
      const units = Array.isArray(data.units) ? data.units : [];
      state.unitsCache = units;
      const byName = {};
      units.forEach((u) => {
        if (u && u.unit_name) byName[u.unit_name] = u;
      });
      state.unitsByName = byName;
      return units;
    } catch {
      return state.unitsCache;
    }
  }

  function openUnitBriefingModal(unitObj) {
    if (!unitObj || !Array.isArray(unitObj.parent_steps) || !unitObj.parent_steps.length) return;
    state.activeBriefingUnitName = unitObj.unit_name || "";
    el("briefing-unit-name").textContent = unitObj.unit_name || "Unit Coaching";
    el("briefing-rule-pill").textContent = unitObj.rule_summary || "Grade 1 phonics & sight words";
    const bgEl = el("briefing-background");
    if (bgEl) {
      bgEl.textContent = unitObj.background || "";
      bgEl.classList.toggle("hidden", !unitObj.background);
    }
    const stepsEl = el("briefing-parent-steps");
    stepsEl.innerHTML = unitObj.parent_steps.map((s) => `<li>${escHtml(s)}</li>`).join("");
    const watchEl = el("briefing-watch-out");
    if (unitObj.watch_out_for) {
      watchEl.innerHTML = `👀 <strong>Watch out for:</strong> ${escHtml(unitObj.watch_out_for)}`;
      watchEl.classList.remove("hidden");
    } else {
      watchEl.classList.add("hidden");
    }
    el("toggle-briefing-remind-again").checked = false;
    el("parent-unit-briefing-modal").classList.remove("hidden");
  }

  function closeUnitBriefingModal() {
    const unitName = state.activeBriefingUnitName;
    const remindAgain = Boolean(el("toggle-briefing-remind-again").checked);
    if (unitName && !remindAgain) {
      markUnitBriefingSeen(unitName);
    }
    state.activeBriefingUnitName = null;
    el("parent-unit-briefing-modal").classList.add("hidden");
  }

  async function maybeShowUnitBriefing(unitName, options = {}) {
    const force = Boolean(options.force);
    const name = String(unitName || "").trim();
    if (!name) return;
    if (!force && hasSeenUnitBriefing(name)) return;
    await ensureUnitsLoaded(false);
    const unitObj = state.unitsByName[name];
    if (!unitObj || !Array.isArray(unitObj.parent_steps) || !unitObj.parent_steps.length) return;
    openUnitBriefingModal(unitObj);
  }

  async function loadGuideUnits() {
    const list = el("guide-units-list");
    const countPill = el("guide-units-count-pill");
    if (!list) return;
    list.innerHTML = '<p class="hint-text">Loading curriculum units...</p>';
    try {
      const units = await ensureUnitsLoaded(true);
      if (countPill) countPill.textContent = `${units.length} units`;
      list.innerHTML = "";
      if (!units.length) {
        list.innerHTML = '<p class="hint-text">No curriculum units available yet.</p>';
        return;
      }

      units.forEach((u) => {
        const card = document.createElement("div");
        card.className = "guide-unit-card";
        const weekLabel = u.school_week ? `Week ${u.school_week}` : "Extras";
        const lc = u.level_counts || {};
        const iconBits = [];
        const lvl0 = Number(lc[0] || lc["0"] || 0);
        if (lvl0 > 0) iconBits.push(`🌰 ${lvl0}`);
        for (let lvl = 1; lvl <= 5; lvl += 1) {
          const c = Number(lc[lvl] || lc[String(lvl)] || 0);
          if (c > 0) iconBits.push(`${LEVEL_ICONS[lvl]} ${c}`);
        }
        const ruleSummary = u.rule_summary || "Grade 1 phonics & sight words";
        const background = u.background || "Builds decoding and spelling fluency for this Blast Foundations unit.";
        const samples = (u.sample_words || []).join(", ");
        const steps = Array.isArray(u.parent_steps) ? u.parent_steps : [];
        const watchOut = u.watch_out_for || "";
        const coachHtml =
          steps.length || watchOut
            ? `
          <details class="guide-coach-box" open>
            <summary class="guide-coach-summary">👨‍👩‍👦 How to Coach This Unit</summary>
            ${
              steps.length
                ? `<ol class="guide-coach-steps">${steps.map((s) => `<li>${escHtml(s)}</li>`).join("")}</ol>`
                : ""
            }
            ${watchOut ? `<div class="guide-watch-out">👀 <strong>Watch out for:</strong> ${escHtml(watchOut)}</div>` : ""}
          </details>`
            : "";

        card.innerHTML = `
          <div class="guide-unit-top">
            <span class="unit-week-pill">${escHtml(weekLabel)}</span>
            <span class="pill" style="padding:2px 9px; font-size:0.78rem;">${Number(u.total_words || 0)} words</span>
          </div>
          <div class="guide-unit-title">${escHtml(u.unit_name || weekLabel)}</div>
          <div class="guide-rule-pill">${escHtml(ruleSummary)}</div>
          <p class="guide-unit-bg">${escHtml(background)}</p>
          ${coachHtml}
          ${samples ? `<div class="guide-unit-samples">Words: ${escHtml(samples)}</div>` : ""}
          <div class="guide-unit-footer">
            <div class="unit-icon-progress">${iconBits.map((b) => `<span>${escHtml(b)}</span>`).join("")}</div>
            <div class="row" style="gap:6px;">
              <button class="btn btn-secondary btn-compact guide-edit-unit-btn" type="button">✏️ Edit Words</button>
              <button class="btn btn-go btn-compact guide-practice-unit-btn" type="button">🎯 Practice Unit</button>
            </div>
          </div>
        `;
        const editBtn = card.querySelector(".guide-edit-unit-btn");
        if (editBtn) editBtn.addEventListener("click", () => openUnitEditorModal(u));
        const btn = card.querySelector(".guide-practice-unit-btn");
        if (btn) btn.addEventListener("click", () => startTargetUnitPractice(u));
        list.appendChild(card);
      });
    } catch {
      list.innerHTML = '<p class="hint-text">Could not load curriculum units.</p>';
    }
  }

  // ============================================================
  // TARGET PRACTICE UNIT PICKER (#view-target-units)
  // ============================================================
  async function loadTargetUnits() {
    const grid = el("target-units-grid");
    grid.innerHTML = '<p class="hint-text">Loading school units...</p>';
    try {
      const resp = await spellingFetch("/api/spelling/units");
      if (!resp.ok) throw new Error("Failed to load units");
      const data = await resp.json();
      const units = Array.isArray(data.units) ? data.units : [];
      grid.innerHTML = "";
      if (!units.length) {
        grid.innerHTML = '<p class="hint-text">No school units available yet.</p>';
        return;
      }

      units.forEach((u) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "unit-card";
        const weekLabel = u.school_week ? `Week ${u.school_week}` : "Extras";
        const lc = u.level_counts || {};
        const iconBits = [];
        for (let lvl = 1; lvl <= 5; lvl += 1) {
          const c = Number(lc[lvl] || lc[String(lvl)] || 0);
          if (c > 0) iconBits.push(`${LEVEL_ICONS[lvl]} ${c}`);
        }
        const lvl0 = Number(lc[0] || lc["0"] || 0);
        if (lvl0 > 0) iconBits.unshift(`🌰 ${lvl0}`);

        card.innerHTML = `
          <div class="unit-card-top">
            <span class="unit-week-pill">${escHtml(weekLabel)}</span>
            <span class="pill" style="padding:2px 9px; font-size:0.78rem;">${Number(u.total_words || 0)} words</span>
          </div>
          <div class="unit-card-title">${escHtml(u.unit_name || weekLabel)}</div>
          <div class="unit-sample-words">${escHtml((u.sample_words || []).join(", "))}</div>
          <div class="unit-icon-progress">${iconBits.map((b) => `<span>${escHtml(b)}</span>`).join("")}</div>
        `;
        card.addEventListener("click", () => startTargetUnitPractice(u));
        grid.appendChild(card);
      });
    } catch {
      grid.innerHTML = '<p class="hint-text">Could not load school units.</p>';
    }
  }

  async function startTargetUnitPractice(unitObj) {
    state.sessionTokensEarned = 0;
    state.sessionLevelUps = 0;
    showView("practice");
    clearBeatTimers();
    closePaperSession("warmup");

    state.warmup.mode = "target";
    state.warmup.targetUnitName = unitObj.unit_name || null;

    const payload = {};
    if (unitObj.unit_name) payload.unit_name = unitObj.unit_name;
    else if (unitObj.school_week != null) payload.school_week = unitObj.school_week;

    const resp = await spellingFetch("/api/spelling/target-practice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.error || "Could not start unit practice.");
      return;
    }

    state.warmup.id = data.practice_id || null;
    state.warmup.items = Array.isArray(data.items) ? data.items : [];
    state.warmup.index = 0;
    state.warmup.results = [];
    state.warmup.tokensEarned = 0;
    state.warmup.levelUps = 0;

    if (!state.warmup.items.length) {
      el("practice-cooldown-card").classList.add("hidden");
      el("warmup-active").classList.add("hidden");
      el("warmup-empty").classList.remove("hidden");
      return;
    }
    renderWarmupWord();
    const targetUnit = unitObj.unit_name || (state.warmup.items[0] && state.warmup.items[0].unit_name);
    if (targetUnit) {
      maybeShowUnitBriefing(targetUnit, { force: false });
    }
  }

  function toggleSettingsPopover(forceOpen) {
    const pop = el("settings-popover");
    const btn = el("btn-settings-toggle");
    const willOpen = typeof forceOpen === "boolean" ? forceOpen : pop.classList.contains("hidden");
    pop.classList.toggle("hidden", !willOpen);
    btn.setAttribute("aria-expanded", String(willOpen));
    if (!willOpen) setParentalControlsUnlocked(false);
  }

  // ============================================================
  // STRICT POSITIONAL COMPARISON & SHARED RENDERERS
  // ============================================================
  function compareWordsPositional(submittedText, targetWord) {
    const sub = String(submittedText || "").trim();
    const tgt = String(targetWord || "").trim();
    const a = sub.toLowerCase();
    const b = tgt.toLowerCase();

    const subMatched = [];
    for (let i = 0; i < a.length; i += 1) {
      subMatched.push(i < b.length && a[i] === b[i]);
    }

    const tgtMatched = [];
    for (let i = 0; i < b.length; i += 1) {
      tgtMatched.push(i < a.length && a[i] === b[i]);
    }

    return { sub, tgt, subMatched, tgtMatched };
  }

  function renderLetterDiff(container, _letterDiff, targetWord, submittedText, wordObj = null) {
    container.innerHTML = "";
    container.className = "word-compare-stack";

    const { sub, tgt, subMatched, tgtMatched } = compareWordsPositional(submittedText, targetWord);
    const m = getMnemonicInfo(wordObj || {});
    const highlightSet = new Set(m.highlightChars.map((c) => String(c).toLowerCase()));

    const row1 = document.createElement("div");
    row1.className = "compare-row";
    const lbl1 = document.createElement("div");
    lbl1.className = "compare-symbol-badge sym-attempt";
    lbl1.setAttribute("aria-label", "You wrote");
    lbl1.innerHTML = '<span class="sym-emoji" aria-hidden="true">✏️</span><span class="sym-sub">You</span>';
    const tiles1 = document.createElement("div");
    tiles1.className = "letter-diff-row";
    if (!sub.length) {
      tiles1.innerHTML = '<span class="hint-text">(empty)</span>';
    } else {
      for (let i = 0; i < sub.length; i += 1) {
        const tile = document.createElement("div");
        tile.className = `letter-tile ${subMatched[i] ? "tile-match" : "tile-amber"}`;
        tile.textContent = sub[i];
        tiles1.appendChild(tile);
      }
    }
    row1.appendChild(lbl1);
    row1.appendChild(tiles1);

    const row2 = document.createElement("div");
    row2.className = "compare-row";
    const lbl2 = document.createElement("div");
    lbl2.className = "compare-symbol-badge sym-correct";
    lbl2.setAttribute("aria-label", "Correct word");
    lbl2.innerHTML = '<span class="sym-emoji" aria-hidden="true">✅</span><span class="sym-sub">Right</span>';
    const tiles2 = document.createElement("div");
    tiles2.className = "letter-diff-row";
    for (let i = 0; i < tgt.length; i += 1) {
      const ch = tgt[i];
      const isMatch = tgtMatched[i];
      const isMnemonicChar = highlightSet.has(ch.toLowerCase());
      const tile = document.createElement("div");
      if (isMatch) tile.className = "letter-tile tile-match";
      else if (isMnemonicChar) tile.className = "letter-tile tile-mnemonic-star";
      else tile.className = "letter-tile tile-target-diff";
      tile.textContent = ch;
      if (!isMatch && isMnemonicChar) {
        const badge = document.createElement("span");
        badge.className = "tile-star-badge";
        badge.title = "Memory trick letter!";
        badge.textContent = "★";
        tile.appendChild(badge);
      }
      tiles2.appendChild(tile);
    }
    row2.appendChild(lbl2);
    row2.appendChild(tiles2);

    container.appendChild(row1);
    container.appendChild(row2);
  }

  function renderProgressMeter(cardEl, labelEl, dotsEl, progressInfo, levelAfter) {
    if (!progressInfo || Number(levelAfter) >= 5) {
      cardEl.classList.add("hidden");
      return;
    }

    const hitsCurrent = Number(
      progressInfo.hits_current ??
        progressInfo.streak_current ??
        progressInfo.current_hits ??
        progressInfo.current ??
        0
    );
    const hitsRequired = Number(
      progressInfo.hits_required ??
        progressInfo.streak_required ??
        progressInfo.required_hits ??
        progressInfo.required ??
        0
    );
    if (hitsRequired <= 0) {
      cardEl.classList.add("hidden");
      return;
    }

    cardEl.classList.remove("hidden");
    dotsEl.innerHTML = "";
    for (let i = 0; i < hitsRequired; i += 1) {
      const dot = document.createElement("span");
      const filled = i < hitsCurrent;
      dot.className = `meter-dot${filled ? " filled" : ""}`;
      dot.textContent = filled ? "✓" : "";
      dotsEl.appendChild(dot);
    }

    const daysCurrent = Number(progressInfo.days_current ?? progressInfo.distinct_days_current ?? 0);
    const daysRequired = Number(progressInfo.days_required ?? progressInfo.distinct_days_required ?? 0);
    if (daysRequired > 1 && hitsCurrent >= hitsRequired) {
      labelEl.textContent = `${Math.max(1, daysRequired - daysCurrent)} more day to level up!`;
    } else {
      labelEl.textContent = `${Math.min(hitsCurrent, hitsRequired)} / ${hitsRequired} to next level`;
    }
  }

  function renderPhonicsChunks(container, wordObj) {
    if (!container || !wordObj) return;
    container.innerHTML = "";
    const word = String(wordObj.word || "");
    const chunks =
      Array.isArray(wordObj.phonics_chunks) && wordObj.phonics_chunks.length
        ? wordObj.phonics_chunks
        : [word];
    const m = getMnemonicInfo(wordObj);
    const highlightSet = new Set(m.highlightChars.map((c) => String(c).toLowerCase()));

    chunks.forEach((chunk) => {
      const span = document.createElement("span");
      span.className = "phonics-chunk";
      let html = "";
      for (const ch of String(chunk)) {
        if (highlightSet.has(ch.toLowerCase())) {
          html += `<span class="hl-char" title="Tricky letter">${escHtml(ch)}</span>`;
        } else {
          html += escHtml(ch);
        }
      }
      span.innerHTML = html;
      container.appendChild(span);
    });
  }

  function renderDotStrip(container, timelineStats) {
    container.innerHTML = "";
    const dots =
      (timelineStats &&
        (timelineStats.recent_dots ||
          timelineStats.timeline_dots ||
          timelineStats.dots ||
          timelineStats.recent_results)) ||
      [];
    if (!dots.length) {
      const empty = document.createElement("span");
      empty.className = "hint-text";
      empty.style.fontSize = "0.78rem";
      empty.textContent = "New";
      container.appendChild(empty);
      return;
    }
    dots.forEach((d) => {
      const dot = document.createElement("span");
      const isHit =
        typeof d === "object" && d !== null
          ? Boolean(d.is_correct) || d.symbol === "●"
          : d === true || d === 1 || d === "correct" || d === "●" || d === "hit";
      dot.className = `t-dot ${isHit ? "hit" : "miss"}`;
      dot.title = isHit ? "Correct" : "Missed";
      container.appendChild(dot);
    });
  }

  function renderMnemonicCardHtml(wordObj) {
    const m = getMnemonicInfo(wordObj);
    if (!m.hasAny) return "";
    const cue = shortMnemonicCue(wordObj);
    let html = `<div class="row-between" style="gap:8px;">
      <span class="section-label" style="color:#4338CA; margin:0;">💡 Memory Trick</span>
      <button class="btn btn-purple btn-compact" type="button" data-speak-mnemonic="${escHtml(wordObj.word_id || "")}">🔊 Hear Trick</button>
    </div>`;
    html += `<div class="mnemonic-visual-stage">${renderMnemonicVisualStageHtml(wordObj)}</div>`;
    if (cue) {
      html += `<div class="mnemonic-body">${escHtml(cue)}</div>`;
    }
    if (m.contrastWord && m.contrastNote) {
      const shortContrast = m.contrastNote.split(/(?<=[.!?])\s+/)[0] || m.contrastNote;
      html += `<div class="contrast-box"><strong>${escHtml(m.contrastWord)}:</strong> ${escHtml(shortContrast)}</div>`;
    }
    return html;
  }

  function wireMnemonicSpeakButtons(container, wordObj) {
    container.querySelectorAll("[data-speak-mnemonic]").forEach((btn) => {
      btn.addEventListener("click", () => speakMnemonic(wordObj, container));
    });
  }

  function renderPaperGradedCard(container, opts) {
    const { wordObj, isCorrect, transcribed, submission, spellingResult, onRetake, onParentOverride } = opts;
    container.innerHTML = "";
    container.classList.remove("hidden");

    const ev =
      (submission && submission.evaluation) ||
      (spellingResult && spellingResult.evaluation) ||
      {};
    const imageUrl = (submission && submission.image_url) || "";
    const neatness = typeof ev.neatness_score === "number" ? ev.neatness_score : null;
    const starCount =
      neatness === null ? 0 : neatness >= 0.85 ? 3 : neatness >= 0.6 ? 2 : 1;

    const card = document.createElement("div");
    card.className = `polaroid-result-card ${isCorrect ? "is-correct" : "is-miss"}`;

    // Left: Polaroid Framed Photo + Neatness Stars + Quiet Retake Link
    const leftCol = document.createElement("div");
    leftCol.className = "polaroid-col";

    if (imageUrl) {
      const frame = document.createElement("div");
      frame.className = `polaroid-frame ${isCorrect ? "is-correct" : "is-miss"}`;
      const img = document.createElement("img");
      img.className = "polaroid-img";
      img.src = imageUrl;
      img.alt = "Handwritten spelling photo";
      frame.appendChild(img);

      if (starCount > 0) {
        const stars = document.createElement("div");
        stars.className = "polaroid-stars";
        stars.title = `Handwriting neatness: ${Math.round(neatness * 100)}%`;
        stars.textContent = "⭐".repeat(starCount) + "☆".repeat(3 - starCount);
        frame.appendChild(stars);
      }
      leftCol.appendChild(frame);
    }

    if (typeof onRetake === "function") {
      const retakeBtn = document.createElement("button");
      retakeBtn.type = "button";
      retakeBtn.className = "quiet-link-btn";
      retakeBtn.textContent = "📷 Retake";
      retakeBtn.addEventListener("click", onRetake);
      leftCol.appendChild(retakeBtn);
    }
    card.appendChild(leftCol);

    // Right: Joyful Green Tiles (Correct) OR Two-Row Positional Compare (Miss) + Reversal Tip
    const rightCol = document.createElement("div");
    rightCol.className = "polaroid-content";

    if (isCorrect) {
      const tilesRow = document.createElement("div");
      tilesRow.className = "letter-diff-row";
      const displayWord = String(wordObj.word || transcribed || "");
      for (const ch of displayWord) {
        const tile = document.createElement("div");
        tile.className = "letter-tile tile-match";
        tile.textContent = ch;
        tilesRow.appendChild(tile);
      }
      rightCol.appendChild(tilesRow);
    } else {
      const diffBox = document.createElement("div");
      renderLetterDiff(diffBox, null, wordObj.word, transcribed, wordObj);
      rightCol.appendChild(diffBox);

      const cap = document.createElement("p");
      cap.className = "compare-caption";
      cap.style.textAlign = "left";
      cap.style.marginTop = "2px";
      cap.textContent = "Spot the difference in the highlighted letters!";
      rightCol.appendChild(cap);

      if (typeof onParentOverride === "function") {
        const overrideBtn = document.createElement("button");
        overrideBtn.type = "button";
        overrideBtn.className = "btn-parent-override";
        overrideBtn.textContent = "✓ Parent: Actually Correct";
        overrideBtn.addEventListener("click", () => requestParentApproval(onParentOverride));
        rightCol.appendChild(overrideBtn);
      }
    }

    // Letter Reversal Tip Card (if any reversal detected)
    const revs =
      (spellingResult && spellingResult.detected_reversals) ||
      (submission && submission.evaluation && submission.evaluation.detected_reversals) ||
      ev.detected_reversals ||
      [];
    const needsRem = Boolean(
      (spellingResult && spellingResult.needs_remediation) ||
        (submission && submission.evaluation && submission.evaluation.needs_remediation) ||
        ev.needs_remediation ||
        revs.length > 0
    );
    const drill =
      (spellingResult && spellingResult.remediation_drill) ||
      (submission && submission.remediation_drill) ||
      (spellingResult && Array.isArray(spellingResult.reversal_drills) && spellingResult.reversal_drills[0]) ||
      null;

    if (needsRem && (revs.length || drill)) {
      const chars = revs.map((r) => `'${r.character}'`).join(", ");
      const headline = chars ? `🔄 Watch your ${chars}!` : "🔄 Handwriting Letter Tip!";
      const cueText = (drill && drill.prompt_text) || (revs[0] && revs[0].note) || "";
      const speakCue = (drill && (drill.read_aloud_text || drill.prompt_text)) || `${headline} ${cueText}`;

      const tipCard = document.createElement("div");
      tipCard.className = "reversal-tip-card";
      tipCard.innerHTML = `
        <div class="reversal-tip-text">
          <div>${escHtml(headline)}</div>
          ${cueText ? `<div style="font-size:0.84rem; font-weight:600; margin-top:2px;">${escHtml(cueText)}</div>` : ""}
        </div>
        <button class="btn btn-sunny btn-compact" type="button" data-speak-reversal>🔊</button>
      `;
      tipCard.querySelector("[data-speak-reversal]").addEventListener("click", () => speakText(speakCue));
      rightCol.appendChild(tipCard);
    }

    card.appendChild(rightCol);
    container.appendChild(card);
  }

  function showLevelUpCelebration(word, progression, onCloseAdvance = null) {
    const lvlAfter = Math.max(1, Math.min(5, Number(progression.level_after || 1)));
    const lvlBefore = Math.max(0, Math.min(4, Number(progression.level_before || 0)));
    const isMastered = lvlAfter >= 5;
    const isBreakthrough = Boolean(progression.is_breakthrough);
    const leveledUp = Boolean(progression.leveled_up);
    const climbIcons = { 0: "🌰", 1: "🌱", 2: "🌿", 3: "🌷", 4: "🌻", 5: "⭐👑" };

    state.celebrationOnClose = typeof onCloseAdvance === "function" ? onCloseAdvance : null;

    const card = el("levelup-card");
    card.classList.toggle("mastered", isMastered);
    card.classList.toggle("breakthrough", isBreakthrough);

    el("levelup-breakthrough-banner").classList.toggle("hidden", !isBreakthrough);
    el("levelup-climb").classList.toggle("hidden", !leveledUp);
    el("levelup-from-icon").textContent = climbIcons[lvlBefore] || "🌰";
    el("levelup-to-icon").textContent = climbIcons[lvlAfter] || "🌱";
    el("levelup-word").textContent = word;

    el("levelup-ladder-bar").querySelectorAll(".cl-icon").forEach((icon) => {
      const n = Number(icon.dataset.cl);
      icon.classList.toggle("reached", n <= lvlAfter);
      icon.classList.toggle("unlocked", n === lvlAfter);
    });

    const tokens = Number(progression.effort_tokens_awarded || 0);
    const chip = el("levelup-treasure-chip");
    if (tokens > 0) {
      chip.textContent = `🪙 +${tokens}`;
      chip.classList.remove("hidden");
    } else {
      chip.classList.add("hidden");
    }

    el("btn-close-levelup").textContent = isBreakthrough ? "🚀 Next ➜" : "🌟 Next ➜";
    el("levelup-overlay").classList.remove("hidden");
    playChime(isMastered || isBreakthrough ? "mastered" : "levelup");
  }

  function closeCelebrationModal() {
    if (el("levelup-overlay").classList.contains("hidden")) return;
    el("levelup-overlay").classList.add("hidden");
    const cb = state.celebrationOnClose;
    state.celebrationOnClose = null;
    if (typeof cb === "function") cb();
  }

  async function overrideAttemptAsCorrect(attemptId, wordId) {
    const resp = await spellingFetch("/api/spelling/attempt/override", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        attempt_id: attemptId,
        word_id: wordId,
        reason: "parent_photo_override",
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.error || "Could not override attempt.");
      return null;
    }
    return data;
  }

  // ============================================================
  // PAPER PHOTO QR SESSION + SSE HELPER
  // ============================================================
  function getPaperBag(scope) {
    if (scope === "warmup") return state.warmup;
    if (scope === "teach-copy") return state.teach.copyPaper;
    return state.teach;
  }

  function closePaperSession(scope) {
    const bag = getPaperBag(scope);
    if (bag.eventSource) {
      bag.eventSource.close();
      bag.eventSource = null;
    }
    if (bag.countdownTimer) {
      clearInterval(bag.countdownTimer);
      bag.countdownTimer = null;
    }
    bag.paperSession = null;
  }

  function setQrBanner(scope, status, text) {
    const banner = el(`${scope}-qr-status`);
    const label = el(`${scope}-qr-status-text`);
    if (!banner || !label) return;
    banner.className = "status-banner";
    const map = {
      waiting: "status-waiting",
      mobile_connected: "status-connected",
      evaluating: "status-evaluating",
      completed: "status-completed",
      rescan_needed: "status-rescan",
      expired: "status-rescan",
    };
    banner.classList.add(map[status] || "status-waiting");
    label.textContent = text;
  }

  function startQrCountdown(scope, expiresAt) {
    const bag = getPaperBag(scope);
    if (bag.countdownTimer) clearInterval(bag.countdownTimer);
    const pill = el(`${scope}-qr-countdown`);
    const tick = () => {
      const secs = Math.max(0, Math.floor(Number(expiresAt) - Date.now() / 1000));
      const mm = String(Math.floor(secs / 60)).padStart(2, "0");
      const ss = String(secs % 60).padStart(2, "0");
      pill.textContent = secs > 0 ? `${mm}:${ss}` : "Expired";
      pill.className = secs > 60 ? "pill" : secs > 0 ? "pill warn" : "pill danger";
      if (secs === 0) {
        setQrBanner(scope, "expired", "QR expired — tap ↻ to refresh.");
        clearInterval(bag.countdownTimer);
      }
    };
    tick();
    bag.countdownTimer = setInterval(tick, 1000);
  }

  async function startPaperSession(scope, wordObj, context, onEvaluated) {
    closePaperSession(scope);
    const bag = getPaperBag(scope);
    const qrStatusEl = el(`${scope}-qr-status`);

    if (isStandaloneMode()) {
      bag.paperSession = {
        standalone: true,
        word_id: wordObj.word_id,
        word: wordObj.word,
        context,
      };
      if (qrStatusEl) qrStatusEl.classList.add("hidden");
      return;
    }

    if (qrStatusEl) qrStatusEl.classList.remove("hidden");
    const baseUrlInput = el("warmup-base-url");
    const baseUrl = (baseUrlInput && baseUrlInput.value.trim()) || state.baseUrls[0] || window.location.origin;

    setQrBanner(scope, "waiting", "Preparing QR...");
    const resp = await spellingFetch("/api/spelling/paper-session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        word_id: wordObj.word_id,
        context,
        base_url: baseUrl,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setQrBanner(scope, "rescan_needed", data.error || "Could not create QR session.");
      return;
    }

    bag.paperSession = data;
    el(`${scope}-qr-svg`).innerHTML = data.qr_svg || "<span>QR Ready</span>";
    const mobileUrl = data.mobile_url || data.capture_url || "#";
    el(`${scope}-mobile-link`).href = mobileUrl;
    setQrBanner(scope, "waiting", "Scan with phone or upload photo.");
    if (data.expires_at) startQrCountdown(scope, data.expires_at);

    const ssePath = `/api/qr/sessions/${encodeURIComponent(data.session_id)}/events`;
    const es = new EventSource(ssePath);
    bag.eventSource = es;

    es.addEventListener("CONNECTED", () => {
      el(`${scope}-sse-badge`).textContent = "Live";
    });
    es.addEventListener("SESSION_OPENED_ON_MOBILE", () => {
      setQrBanner(scope, "mobile_connected", "Phone connected! Snap photo.");
    });
    es.addEventListener("PHOTO_UPLOADED", () => {
      setQrBanner(scope, "evaluating", "Checking your writing...");
    });

    const handleEvalEvent = (evt) => {
      try {
        const parsed = JSON.parse(evt.data);
        const payload = parsed.payload || parsed;
        const sub = payload.submission || null;
        const spellingResult = payload.spelling_result || (sub && sub.spelling_result) || null;
        setQrBanner(scope, "completed", "Checked!");
        onEvaluated(spellingResult, sub);
      } catch (err) {
        console.error("SSE parse error:", err);
      }
    };

    es.addEventListener("SET_EVALUATED", handleEvalEvent);
    es.addEventListener("evaluation_completed", handleEvalEvent);
    es.addEventListener("rate_limited", () => {
      triggerGeminiRateLimitFallback(scope);
    });
    es.addEventListener("RESCAN_REQUIRED", (evt) => {
      try {
        const parsed = JSON.parse(evt.data);
        const reason = (parsed.payload && parsed.payload.reason) || "Please retake a clearer photo.";
        setQrBanner(scope, "rescan_needed", reason);
      } catch {
        setQrBanner(scope, "rescan_needed", "Please retake a clearer photo.");
      }
    });
    es.onerror = () => {
      el(`${scope}-sse-badge`).textContent = "…";
    };
  }

  async function uploadPaperPhotoFromDesktop(scope, file, onEvaluated) {
    const bag = getPaperBag(scope);
    if (!bag.paperSession) return;

    const spinnerEl = el(`${scope}-camera-spinner`);
    const qrStatusEl = el(`${scope}-qr-status`);
    if (spinnerEl) spinnerEl.classList.remove("hidden");
    // Avoid duplicate "Checking your writing... Live" banner when using direct photo button
    if (qrStatusEl) qrStatusEl.classList.add("hidden");

    const mode = effectiveVisionMode();
    const modelOverride = selectedVisionModel();
    const mockScenario = (el("mock-scenario-select") && el("mock-scenario-select").value) || "auto";

    try {
      let data = null;
      let respOk = true;
      let respStatus = 200;

      if (isStandaloneMode() && typeof window.LocalApiAdapter.gradePaperPhotoDirectly === "function") {
        data = await window.LocalApiAdapter.gradePaperPhotoDirectly({
          wordId: bag.paperSession.word_id,
          context: bag.paperSession.context || "practice",
          imageBlob: file,
          mode,
          model: modelOverride,
          mockScenario,
          profileId: state.activeProfileId || "default",
        });
        if (data && data.rateLimited) {
          respStatus = 429;
          respOk = false;
        } else if (data && data.error) {
          respOk = false;
        }
      } else {
        const form = new FormData();
        form.append("photo", file);
        form.append("mode", mode);
        if (modelOverride) form.append("model", modelOverride);
        if (mode === "mock") {
          form.append("mock_scenario", mockScenario);
        }

        const uploadUrl = bag.paperSession.token
          ? `/api/mobile/upload/${encodeURIComponent(bag.paperSession.token)}`
          : `/api/qr-sessions/${encodeURIComponent(bag.paperSession.session_id)}/upload`;

        const resp = await fetch(uploadUrl, { method: "POST", body: form });
        respStatus = resp.status;
        respOk = resp.ok;
        data = await resp.json();
      }

      if (respStatus === 429 || (data && (data.code === "gemini_rate_limited" || data.code === "gemini_key_missing" || data.fallback_to_typing))) {
        triggerGeminiRateLimitFallback(scope);
        return;
      }
      if (!respOk) {
        if (qrStatusEl) qrStatusEl.classList.remove("hidden");
        setQrBanner(scope, "rescan_needed", (data && data.error) || "Upload failed.");
        return;
      }

      const sub = (data && data.submission) || null;
      const spellingResult = (data && data.spelling_result) || (sub && sub.spelling_result) || null;
      if (sub && sub.evaluation && sub.evaluation.image_quality && sub.evaluation.image_quality !== "clear") {
        if (qrStatusEl) qrStatusEl.classList.remove("hidden");
        setQrBanner(scope, "rescan_needed", sub.evaluation.encouraging_feedback || "Photo was blurry — try again.");
        return;
      }
      onEvaluated(spellingResult, sub);
    } finally {
      if (spinnerEl) spinnerEl.classList.add("hidden");
    }
  }

  function initResponsiveQrDetails() {
    if (isStandaloneMode()) {
      document.querySelectorAll(".qr-secondary-details").forEach((det) => {
        det.classList.add("hidden");
      });
      ["warmup-qr-status", "teach-copy-qr-status", "teach-qr-status", "settings-handwriting-link"].forEach((id) => {
        const node = el(id);
        if (node) node.classList.add("hidden");
      });
      return;
    }
    if (typeof window.matchMedia !== "function") return;
    const isTouchOrTablet = window.matchMedia("(pointer: coarse), (max-width: 900px)").matches;
    document.querySelectorAll(".qr-secondary-details").forEach((det) => {
      if (isTouchOrTablet) det.removeAttribute("open");
      else det.setAttribute("open", "");
    });
  }

  // ============================================================
  // VIEW 1: PRACTICE MODE (RE-PRACTICE SCORE + COOLDOWN BLOCK)
  // ============================================================
  function currentWarmupItem() {
    return state.warmup.items[state.warmup.index] || null;
  }

  function getCompletedReviewRecords(scope) {
    if (scope === "teach") {
      return (state.teach.completedRecords || []).filter(Boolean);
    }
    return (state.warmup.results || []).filter(Boolean);
  }

  function syncReviewArrows(scope) {
    const records = getCompletedReviewRecords(scope);
    const hasRecords = records.length > 0;
    const prevBtn = el(scope === "teach" ? "teach-review-prev" : "warmup-review-prev");
    const nextBtn = el(scope === "teach" ? "teach-review-next" : "warmup-review-next");
    if (prevBtn) {
      prevBtn.classList.toggle("hidden", !hasRecords);
      prevBtn.disabled = !hasRecords;
    }
    if (nextBtn) {
      nextBtn.classList.toggle("hidden", !hasRecords);
      nextBtn.disabled = true;
    }
  }

  function renderSessionReviewModal() {
    const scope = state.sessionReview.scope;
    const records = getCompletedReviewRecords(scope);
    if (!records.length) {
      closeSessionReviewModal();
      return;
    }
    const idx = Math.max(0, Math.min(state.sessionReview.index, records.length - 1));
    state.sessionReview.index = idx;
    const rec = records[idx];

    el("session-review-title").textContent = `Word ${idx + 1} of ${records.length} (Completed)`;
    el("btn-review-prev").disabled = idx <= 0;
    el("btn-review-next").disabled = idx >= records.length - 1;

    const statusEl = el("session-review-status");
    if (rec.is_correct) {
      statusEl.className = "feedback-hero compact-hero";
      statusEl.textContent = rec.overridden
        ? `✅ "${rec.word}" — Marked Correct by Parent`
        : `✅ Great job! "${rec.word}"`;
    } else {
      statusEl.className = "feedback-hero compact-hero warn";
      statusEl.textContent = `❌ "${rec.word}"`;
    }

    const photoWrap = el("session-review-photo-wrap");
    const photoImg = el("session-review-photo");
    if (rec.photo_url) {
      photoImg.src = rec.photo_url;
      photoWrap.classList.remove("hidden");
    } else {
      photoWrap.classList.add("hidden");
    }

    const cmpEl = el("session-review-compare");
    renderLetterDiff(cmpEl, null, rec.word, rec.submitted_text || (rec.is_correct ? rec.word : ""), rec.word_obj || null);

    const ovWrap = el("session-review-override-wrap");
    const ovMsg = el("session-review-override-msg");
    ovMsg.classList.add("hidden");
    ovMsg.textContent = "";
    const canOverride = Boolean(!rec.is_correct && rec.attempt_id);
    ovWrap.classList.toggle("hidden", !canOverride);
  }

  function openSessionReviewModal(scope, index = null) {
    const records = getCompletedReviewRecords(scope);
    if (!records.length) return;
    state.sessionReview.scope = scope;
    state.sessionReview.index =
      typeof index === "number" ? Math.max(0, Math.min(index, records.length - 1)) : records.length - 1;
    renderSessionReviewModal();
    el("session-review-modal").classList.remove("hidden");
  }

  function closeSessionReviewModal() {
    el("session-review-modal").classList.add("hidden");
  }

  function renderWarmupDots() {
    const bar = el("warmup-progress-dots");
    bar.innerHTML = "";
    state.warmup.items.forEach((item, idx) => {
      const dot = document.createElement("span");
      const res = state.warmup.results[idx];
      let cls = "w-dot";
      if (res) cls += res.is_correct ? " correct clickable" : " missed clickable";
      else if (idx === state.warmup.index) cls += " current";
      dot.className = cls;
      dot.title = res ? `Review Word ${idx + 1}: ${res.word}` : `Word ${idx + 1}`;
      if (res) {
        dot.addEventListener("click", () => {
          const completed = getCompletedReviewRecords("warmup");
          const pos = completed.indexOf(res);
          if (pos >= 0) openSessionReviewModal("warmup", pos);
        });
      }
      bar.appendChild(dot);
    });
    syncReviewArrows("warmup");
  }

  function showCooldownCard(nextAvailableAt, remainingSeconds) {
    el("warmup-active").classList.add("hidden");
    el("warmup-empty").classList.add("hidden");
    el("warmup-summary").classList.add("hidden");
    el("practice-cooldown-card").classList.remove("hidden");

    const updateText = () => {
      const secs = nextAvailableAt
        ? Math.max(0, Math.floor(Number(nextAvailableAt) - Date.now() / 1000))
        : Math.max(0, Math.floor(Number(remainingSeconds || 0)));
      el("cooldown-countdown-text").textContent =
        secs > 0
          ? `Your practiced words are resting so your brain grows stronger! Ready again in ${formatDuration(secs)}.`
          : "Your words are rested and ready to practice!";
    };
    updateText();
    if (state.cooldownTimer) clearInterval(state.cooldownTimer);
    state.cooldownTimer = setInterval(updateText, 15000);
  }

  function renderWarmupWord() {
    clearBeatTimers();
    const item = currentWarmupItem();
    if (!item) {
      renderWarmupSummary();
      return;
    }

    const fullWord = state.wordsById[item.word_id] || item;
    state.warmup.usedMnemonic = false;
    state.warmup.isRetry = false;
    state.warmup.hasAnsweredCurrent = false;

    updateCardWordLevelBadge(fullWord, false);

    el("practice-cooldown-card").classList.add("hidden");
    el("warmup-empty").classList.add("hidden");
    el("warmup-summary").classList.add("hidden");
    el("warmup-active").classList.remove("hidden");
    el("warmup-play-box").classList.remove("hidden");

    const sentence = fullWord.example_sentence || item.example_sentence || "";
    el("warmup-masked-sentence").textContent = sentence
      ? `"${maskWordInSentence(sentence, fullWord.word)}"`
      : "";
    el("btn-warmup-sentence").classList.toggle("hidden", !sentence);

    const m = getMnemonicInfo(fullWord);
    el("warmup-mnemonic-peek-wrap").classList.toggle("hidden", !m.hasAny);
    el("warmup-mnemonic-peek-box").classList.add("hidden");
    el("warmup-mnemonic-peek-box").innerHTML = m.hasAny ? renderMnemonicCardHtml(fullWord) : "";
    if (m.hasAny) wireMnemonicSpeakButtons(el("warmup-mnemonic-peek-box"), fullWord);

    const warmupTipBtn = el("btn-warmup-parent-tip");
    if (warmupTipBtn) {
      warmupTipBtn.classList.toggle("hidden", !fullWord.unit_name);
    }

    el("warmup-typing-input").value = "";
    el("warmup-typing-input").disabled = false;
    el("btn-warmup-submit").disabled = false;

    el("warmup-feedback-panel").classList.add("hidden");
    el("warmup-beat-1").classList.add("hidden");
    el("warmup-beat-2").classList.add("hidden");
    el("warmup-beat-3").classList.add("hidden");
    el("warmup-paper-result").classList.add("hidden");

    state.micFallbackActive = false;
    const policy = resolveWordInputPolicy(fullWord, item);
    const applied = applyPolicyToToggle(policy, "warmup-mode-typing", "warmup-mode-policy-badge", "mode-btn-voice");
    const mods = getEnabledModalities();
    if (applied.recommendedMode) {
      state.warmup.inputMode = applied.recommendedMode;
    } else if (!mods.paper) {
      state.warmup.inputMode = mods.voice ? "voice_spelling" : "typing";
    } else if (!applied.typingAllowed && state.warmup.inputMode === "typing") {
      state.warmup.inputMode = applied.voiceAllowed ? "voice_spelling" : "paper_photo";
    } else if (!applied.voiceAllowed && state.warmup.inputMode === "voice_spelling") {
      state.warmup.inputMode = "paper_photo";
    }

    renderWarmupDots();
    syncWarmupInputModeUI();

    if (state.warmup.inputMode === "typing") {
      setTimeout(() => el("warmup-typing-input").focus(), 50);
    } else if (state.warmup.inputMode === "paper_photo") {
      startPaperSession("warmup", fullWord, "practice", handleWarmupPaperEvaluated);
    }
    scheduleAutoSpeak(fullWord, "btn-warmup-speak");
    saveCurrentSessionSnapshot();
  }

  function syncWarmupInputModeUI() {
    const mode = state.warmup.inputMode;
    updateModeEmblem("warmup-mode-emblem", mode);
    syncModeToggleGroupVisibility();
    el("warmup-mode-typing").classList.toggle("active", mode === "typing");
    el("warmup-mode-paper").classList.toggle("active", mode === "paper_photo");
    el("mode-btn-voice").classList.toggle("active", mode === "voice_spelling");
    el("warmup-typing-form").classList.toggle("hidden", mode !== "typing");
    el("warmup-paper-area").classList.toggle("hidden", mode !== "paper_photo");
    el("warmup-voice-area").classList.toggle("hidden", mode !== "voice_spelling");
    if (mode !== "paper_photo") closePaperSession("warmup");
    if (mode !== "voice_spelling") stopVoiceRecording(true);
    if (mode === "voice_spelling") setVoiceStatus("warmup", "");
  }

  async function startPractice(forceIgnoreCooldown = false) {
    state.sessionTokensEarned = 0;
    state.sessionLevelUps = 0;
    showView("practice");
    clearBeatTimers();
    closePaperSession("warmup");
    state.warmup.mode = "daily";
    state.warmup.targetUnitName = null;

    const totalWords = getPracticeLength();
    const ignoreCooldown = Boolean(forceIgnoreCooldown || el("toggle-ignore-cooldown").checked);

    const resp = await spellingFetch("/api/spelling/practice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        total_words: totalWords,
        ignore_cooldown: ignoreCooldown,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.error || "Could not start practice.");
      return;
    }

    if (data.all_in_cooldown && !ignoreCooldown) {
      showCooldownCard(data.next_available_at, data.cooldown_remaining_seconds);
      return;
    }

    state.warmup.id = data.practice_id || data.warmup_id || null;
    state.warmup.items = Array.isArray(data.items) ? data.items : [];
    state.warmup.index = 0;
    state.warmup.results = [];
    state.warmup.tokensEarned = 0;
    state.warmup.levelUps = 0;

    if (!state.warmup.items.length) {
      el("practice-cooldown-card").classList.add("hidden");
      el("warmup-active").classList.add("hidden");
      el("warmup-empty").classList.remove("hidden");
      return;
    }
    renderWarmupWord();
  }

  function applyWarmupResult(result, submission) {
    clearBeatTimers();
    const item = currentWarmupItem();
    if (!item || !result) return;

    const fullWord = state.wordsById[item.word_id] || item;
    const evaluation = result.evaluation || {};
    const progression = result.progression || {};
    const isCorrect = Boolean(evaluation.is_correct);
    const submittedText =
      (result.attempt && result.attempt.submitted_text) ||
      (submission && submission.evaluation && submission.evaluation.transcribed_work) ||
      el("warmup-typing-input").value.trim();

    state.warmup.hasAnsweredCurrent = true;
    const tokensAwarded = Number(progression.effort_tokens_awarded || 0);
    state.warmup.tokensEarned += tokensAwarded;
    if (tokensAwarded > 0) {
      state.sessionTokensEarned += tokensAwarded;
    }
    if (progression.leveled_up) {
      state.warmup.levelUps += 1;
      state.sessionLevelUps += 1;
    }
    renderHudTreasure();
    saveCurrentSessionSnapshot();

    const prevRec = state.warmup.results[state.warmup.index];
    const photoUrl =
      (submission && submission.image_url) || (prevRec && prevRec.photo_url) || null;
    state.warmup.results[state.warmup.index] = {
      word_id: fullWord.word_id,
      word: fullWord.word,
      is_correct: isCorrect || (prevRec && prevRec.is_correct),
      retried: Boolean(state.warmup.isRetry || (prevRec && prevRec.retried)),
      leveled_up: Boolean(progression.leveled_up || (prevRec && prevRec.leveled_up)),
      submitted_text: submittedText,
      attempt_id: (result.attempt && result.attempt.attempt_id) || (prevRec && prevRec.attempt_id) || null,
      photo_url: photoUrl,
      word_obj: fullWord,
      overridden: Boolean(prevRec && prevRec.overridden),
    };
    renderWarmupDots();

    el("warmup-play-box").classList.add("hidden");
    el("warmup-feedback-panel").classList.remove("hidden");
    el("warmup-beat-1").classList.add("hidden");
    el("warmup-beat-2").classList.add("hidden");
    el("warmup-beat-3").classList.add("hidden");

    // BEAT 1 (0ms)
    const hero = el("warmup-feedback-hero");
    if (isCorrect) {
      hero.className = "feedback-hero compact-hero";
      hero.textContent = state.warmup.isRetry
        ? `🎉 Nice comeback! "${fullWord.word}"`
        : `🎉 Awesome! "${fullWord.word}"`;
      playChime("correct");
    } else {
      hero.className = "feedback-hero compact-hero warn";
      hero.textContent = "Almost! Let's compare:";
    }

    const diffWrap = el("warmup-diff-wrap");
    const paperRes = el("warmup-paper-result");
    const attemptId = result.attempt && result.attempt.attempt_id;
    if (submission) {
      diffWrap.classList.add("hidden");
      renderPaperGradedCard(paperRes, {
        wordObj: fullWord,
        isCorrect,
        transcribed: submittedText,
        submission,
        spellingResult: result,
        onRetake: () => {
          clearBeatTimers();
          state.warmup.isRetry = true;
          el("warmup-feedback-panel").classList.add("hidden");
          el("warmup-play-box").classList.remove("hidden");
          startPaperSession("warmup", fullWord, "practice", handleWarmupPaperEvaluated);
        },
        onParentOverride:
          !isCorrect && attemptId
            ? async () => {
                const overridden = await overrideAttemptAsCorrect(attemptId, fullWord.word_id);
                if (overridden) applyWarmupResult(overridden, submission);
              }
            : null,
      });
    } else {
      paperRes.classList.add("hidden");
      const warmupVoiceOvBtn = el("btn-warmup-voice-override");
      if (warmupVoiceOvBtn) {
        warmupVoiceOvBtn.classList.add("hidden");
        warmupVoiceOvBtn.onclick = null;
      }
      if (!isCorrect) {
        diffWrap.classList.remove("hidden");
        renderLetterDiff(el("warmup-diff-tiles"), evaluation.letter_diff, fullWord.word, submittedText, fullWord);
        el("warmup-diff-caption").textContent = "Spot the difference in the highlighted letters!";
        if (warmupVoiceOvBtn && attemptId) {
          warmupVoiceOvBtn.classList.remove("hidden");
          warmupVoiceOvBtn.onclick = () => {
            requestParentApproval(async () => {
              const overridden = await overrideAttemptAsCorrect(attemptId, fullWord.word_id);
              if (overridden) applyWarmupResult(overridden, null);
            });
          };
        }
      } else {
        diffWrap.classList.add("hidden");
      }
    }

    if (submission) {
      const warmupVoiceOvBtn = el("btn-warmup-voice-override");
      if (warmupVoiceOvBtn) {
        warmupVoiceOvBtn.classList.add("hidden");
        warmupVoiceOvBtn.onclick = null;
      }
    }

    el("warmup-beat-1").classList.remove("hidden");

    // BEAT 2 (450ms)
    scheduleBeat(() => {
      const microEl = el("warmup-micro-banner");
      const badges = [];
      if (!isCorrect && evaluation.improved_over_previous) {
        badges.push("✨ Closer Than Last Time!");
        playChime("closer");
      }
      const micro = progression.micro_celebration;
      if (micro && typeof micro === "object" && (micro.type === "breakthrough" || micro.kind === "breakthrough")) {
        badges.push("🚀 Breakthrough!");
      }
      const reasons = Array.isArray(progression.effort_token_reasons) ? progression.effort_token_reasons : [];
      if (reasons.includes("handwriting_bonus")) {
        badges.push({ text: "✏️ +1 Writing Bonus", cls: "writing-bonus" });
      }
      if (tokensAwarded > 0) {
        badges.push({ text: `🪙 +${tokensAwarded} Treasure`, cls: "" });
        flyCoinsToTreasure(tokensAwarded, el("warmup-beat-1"));
      }

      if (badges.length) {
        microEl.classList.remove("hidden");
        microEl.innerHTML = badges
          .map((b) => {
            const txt = typeof b === "string" ? b : b.text;
            const cls = typeof b === "string" ? "" : b.cls;
            return `<span class="micro-badge${cls ? ` ${cls}` : ""}">${escHtml(txt)}</span>`;
          })
          .join("");
      } else {
        microEl.classList.add("hidden");
      }

      renderProgressMeter(
        el("warmup-progress-meter"),
        el("warmup-meter-label"),
        el("warmup-meter-dots"),
        progression.progress_to_next_level,
        progression.level_after
      );

      const updatedWord = Object.assign({}, fullWord, {
        mastery_level: progression.level_after ?? fullWord.mastery_level,
      });
      updateCardWordLevelBadge(updatedWord, Boolean(progression.leveled_up || isCorrect));
      el("warmup-beat-2").classList.remove("hidden");

      applyImmediateTierDelta(progression.level_before, progression.level_after);

      if (progression.leveled_up || progression.is_breakthrough) {
        showLevelUpCelebration(fullWord.word, progression, () => {
          state.warmup.index += 1;
          renderWarmupWord();
        });
      }
      loadWords().catch(() => {});
    }, 450);

    // BEAT 3 (900ms)
    scheduleBeat(() => {
      const missMnemonic = el("warmup-miss-mnemonic");
      const m = getMnemonicInfo(fullWord);
      if (!isCorrect && m.hasAny) {
        missMnemonic.classList.remove("hidden");
        missMnemonic.innerHTML = renderMnemonicCardHtml(fullWord);
        wireMnemonicSpeakButtons(missMnemonic, fullWord);
        if (state.soundEnabled) speakMnemonic(fullWord, missMnemonic);
      } else {
        missMnemonic.classList.add("hidden");
      }

      const isLast = state.warmup.index >= state.warmup.items.length - 1;
      el("btn-warmup-retry").textContent =
        state.warmup.inputMode === "paper_photo" ? "📷 Try Again on Paper" : "🔁 Try Again";
      el("btn-warmup-retry").classList.toggle("hidden", isCorrect);
      el("btn-warmup-next").classList.toggle("hidden", !isCorrect);
      el("btn-warmup-next").textContent = isLast ? "Finish Practice 🎉" : "Next Word →";

      el("btn-warmup-skip-after-miss").classList.toggle("hidden", isCorrect);
      el("btn-warmup-skip-after-miss").textContent = isLast ? "Finish Practice →" : "Skip to next word →";
      el("btn-warmup-reteach").classList.toggle("hidden", isCorrect && !progression.needs_reteach);

      el("warmup-beat-3").classList.remove("hidden");
    }, 900);
  }

  async function submitWarmupTypedAttempt(evt) {
    evt.preventDefault();
    const item = currentWarmupItem();
    if (!item) return;
    const submitted = el("warmup-typing-input").value.trim();
    if (!submitted) {
      el("warmup-typing-input").focus();
      return;
    }

    el("btn-warmup-submit").disabled = true;
    try {
      const resp = await spellingFetch("/api/spelling/attempt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          word_id: item.word_id,
          submitted_text: submitted,
          context: "practice",
          used_mnemonic: state.warmup.usedMnemonic,
          is_retry: state.warmup.isRetry,
          parent_override:
            isTypingOverrideEnabled() ||
            isPaperDisabledOverride() ||
            state.micFallbackActive ||
            getEnabledModalities().typing,
          fallback_reason: state.geminiRateLimited ? "gemini_rate_limited" : undefined,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        alert(data.error || "Could not check spelling.");
        return;
      }
      applyWarmupResult(data, null);
    } finally {
      el("btn-warmup-submit").disabled = false;
    }
  }

  function handleWarmupPaperEvaluated(spellingResult, submission) {
    if (spellingResult) {
      applyWarmupResult(spellingResult, submission);
    } else if (submission && submission.evaluation) {
      const transcribed = submission.evaluation.transcribed_work || "";
      const item = currentWarmupItem();
      if (item && transcribed) {
        spellingFetch("/api/spelling/attempt", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            word_id: item.word_id,
            submitted_text: transcribed,
            context: "practice",
            used_mnemonic: state.warmup.usedMnemonic,
            is_retry: state.warmup.isRetry,
          }),
        })
          .then((r) => r.json())
          .then((res) => applyWarmupResult(res, submission))
          .catch(console.error);
      }
    }
  }

  function renderWarmupSummary() {
    clearBeatTimers();
    closePaperSession("warmup");
    el("warmup-active").classList.add("hidden");
    el("warmup-empty").classList.add("hidden");
    el("practice-cooldown-card").classList.add("hidden");
    el("warmup-summary").classList.remove("hidden");
    clearSavedSessionSnapshot();

    const total = state.warmup.results.length;
    const correctCount = state.warmup.results.filter((r) => r.is_correct).length;
    el("summary-total").textContent = `${correctCount} / ${total}`;
    el("summary-tokens").textContent = `+${state.warmup.tokensEarned + 2}`;
    el("summary-levelups").textContent = String(state.warmup.levelUps);
    el("summary-subtitle").textContent =
      state.warmup.mode === "target" && state.warmup.targetUnitName
        ? `Finished ${state.warmup.targetUnitName}!`
        : "+2 Practice Finisher Treasure Tokens!";
    el("btn-summary-units").classList.toggle("hidden", state.warmup.mode !== "target");

    const grid = el("summary-word-list");
    grid.innerHTML = "";
    state.warmup.results.forEach((r) => {
      const chip = document.createElement("div");
      chip.className = `summary-word-chip ${r.is_correct ? "ok" : "retry"}`;
      chip.innerHTML = `<span>${r.is_correct ? "✓" : "↻"}</span><span>${escHtml(r.word)}</span>${
        r.leveled_up ? '<span class="pill ok" style="padding:2px 7px; font-size:0.74rem;">★</span>' : ""
      }`;
      grid.appendChild(chip);
    });
    flyCoinsToTreasure(2, el("warmup-summary"));
    playChime("levelup");
  }

  // ============================================================
  // VIEW 2: TEACH NEW WORDS — 10-WORD LESSON MODE
  // ============================================================
  function renderLessonProgressBar() {
    const bar = el("teach-lesson-bar");
    if (!state.teach.lessonMode || !state.teach.lesson) {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    const lesson = state.teach.lesson;
    const allIds = lesson.word_ids || state.teach.lessonWords.map((w) => w.word_id);
    const total = allIds.length;
    const currentIdx = Math.max(0, allIds.indexOf(state.teach.wordId));
    el("teach-lesson-label").textContent = `Lesson ${lesson.lesson_number || 1} · Word ${currentIdx + 1} of ${total}`;

    const dots = el("teach-lesson-dots");
    dots.innerHTML = "";
    allIds.forEach((wid, idx) => {
      const dot = document.createElement("span");
      const isDone = state.teach.completedIds.has(wid);
      const isCurr = wid === state.teach.wordId;
      const recIdx = (state.teach.completedRecords || []).findIndex((r) => r.word_id === wid);
      dot.className = `l-dot${isDone ? " done" : isCurr ? " current" : ""}${recIdx >= 0 ? " clickable" : ""}`;
      dot.title = recIdx >= 0 ? `Review Word ${idx + 1}` : `Word ${idx + 1}`;
      if (recIdx >= 0) {
        dot.addEventListener("click", () => openSessionReviewModal("teach", recIdx));
      }
      dots.appendChild(dot);
    });
    syncReviewArrows("teach");
  }

  async function startTeachLesson() {
    state.sessionTokensEarned = 0;
    state.sessionLevelUps = 0;
    state.teach.completedRecords = [];
    showView("teach");
    state.teach.lessonMode = true;
    el("teach-lesson-complete").classList.add("hidden");
    el("teach-all-started-card").classList.add("hidden");

    const resp = await spellingFetch("/api/spelling/lesson/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lesson_size: 10 }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.error || "Could not start lesson.");
      return;
    }

    if (data.all_words_started || !data.lesson || !(data.remaining_word_ids || []).length) {
      el("teach-lesson-bar").classList.add("hidden");
      el("teach-active-wrap").classList.add("hidden");
      el("teach-all-started-card").classList.remove("hidden");
      return;
    }

    state.teach.lesson = data.lesson;
    state.teach.lessonWords = Array.isArray(data.words) ? data.words : [];
    state.teach.remainingIds = Array.isArray(data.remaining_word_ids) ? data.remaining_word_ids : [];
    state.teach.completedIds = new Set(data.lesson.completed_word_ids || []);

    el("teach-active-wrap").classList.remove("hidden");
    await loadTeachWord(state.teach.remainingIds[0], 1);
  }

  function showLessonCompleteCard(lesson, wordPlacements) {
    el("teach-lesson-bar").classList.add("hidden");
    el("teach-active-wrap").classList.add("hidden");
    el("teach-lesson-complete").classList.remove("hidden");
    clearSavedSessionSnapshot();

    el("lesson-complete-title").textContent = `Lesson ${lesson.lesson_number || 1} Complete!`;
    const grid = el("lesson-placements-grid");
    grid.innerHTML = "";
    (wordPlacements || []).forEach((p) => {
      const lvl = Number(p.mastery_level || 0);
      const chip = document.createElement("div");
      chip.className = "placement-chip";
      chip.innerHTML = `<span>${escHtml(p.word)}</span><span title="${escHtml(p.level_label || tierLabel(lvl))}">${LEVEL_ICONS[lvl] || "🌱"} L${lvl}</span>`;
      grid.appendChild(chip);
    });
    flyCoinsToTreasure(2, el("teach-lesson-complete"));
    playChime("levelup");
    loadHome();
    loadWords().catch(() => {});
  }

  async function completeCurrentLessonWordAndAdvance() {
    if (!state.teach.lessonMode || !state.teach.lesson || !state.teach.wordId) {
      showView("home");
      return;
    }

    const resp = await spellingFetch("/api/spelling/lesson/complete-word", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lesson_id: state.teach.lesson.lesson_id,
        word_id: state.teach.wordId,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.error || "Could not advance lesson.");
      return;
    }

    state.teach.lesson = data.lesson || state.teach.lesson;
    state.teach.completedIds = new Set((state.teach.lesson && state.teach.lesson.completed_word_ids) || []);

    if (data.lesson_completed) {
      showLessonCompleteCard(state.teach.lesson, data.word_placements || []);
      return;
    }

    const allIds = state.teach.lesson.word_ids || [];
    const nextId = allIds.find((wid) => !state.teach.completedIds.has(wid));
    if (nextId) {
      await loadTeachWord(nextId, 1);
    } else {
      showLessonCompleteCard(state.teach.lesson, data.word_placements || []);
    }
  }

  async function loadTeachWord(wordId, jumpToStep = 1) {
    if (!wordId) return;
    state.teach.wordId = wordId;
    closePaperSession("teach");
    closePaperSession("teach-copy");

    let wordObj =
      state.teach.lessonWords.find((w) => w.word_id === wordId) || state.wordsById[wordId] || null;
    let showWorkshop = false;

    try {
      const resp = await spellingFetch(`/api/spelling/teach/${encodeURIComponent(wordId)}`);
      if (resp.ok) {
        const data = await resp.json();
        wordObj = Object.assign({}, wordObj || {}, data.word || {}, data.progress || {});
        showWorkshop = Boolean(data.show_mnemonic_workshop);
      }
    } catch {
      // Fallback to cached word
    }

    if (!wordObj) return;
    state.teach.wordData = wordObj;
    updateCardWordLevelBadge(wordObj, false);
    renderLessonProgressBar();
    saveCurrentSessionSnapshot();

    const teachTipBtn = el("btn-teach-parent-tip");
    if (teachTipBtn) {
      teachTipBtn.classList.toggle("hidden", !wordObj.unit_name);
    }
    if (wordObj.unit_name) {
      maybeShowUnitBriefing(wordObj.unit_name, { force: false });
    }

    // Step 1: See & Hear
    renderPhonicsChunks(el("teach-phonics-chunks"), wordObj);
    const hasSentence = Boolean(wordObj.example_sentence);
    el("btn-teach-recall-sentence").classList.toggle("hidden", !hasSentence);
    el("teach-example-sentence").textContent = hasSentence ? `"${wordObj.example_sentence}"` : "";
    el("teach-tip-text").textContent = wordObj.teaching_tip || "";

    const m = getMnemonicInfo(wordObj);
    const mnCardWrap = el("teach-mnemonic-card");
    const editBtn = el("btn-toggle-teach-mnemonic-edit");
    el("btn-teach-speak-mnemonic").classList.toggle("hidden", !m.hasAny);
    const teachVis = el("teach-mnemonic-visual");
    if (m.hasAny) {
      if (mnCardWrap) mnCardWrap.classList.remove("mnemonic-empty-compact");
      if (editBtn) editBtn.textContent = "✏️ Edit Trick";
      teachVis.classList.remove("hidden");
      teachVis.innerHTML = renderMnemonicVisualStageHtml(wordObj);
    } else {
      if (mnCardWrap) mnCardWrap.classList.add("mnemonic-empty-compact");
      if (editBtn) editBtn.textContent = "✏️ Add Trick";
      teachVis.classList.add("hidden");
      teachVis.innerHTML = "";
    }
    const disp = el("teach-mnemonic-display");
    if (m.activeText) {
      disp.classList.remove("hidden");
      disp.innerHTML = escHtml(shortMnemonicCue(wordObj));
    } else {
      disp.classList.add("hidden");
      disp.innerHTML = "";
    }

    const contrastBox = el("teach-contrast-box");
    if (m.contrastWord || m.contrastNote) {
      contrastBox.classList.remove("hidden");
      const shortContrast = (m.contrastNote || "").split(/(?<=[.!?])\s+/)[0] || m.contrastNote;
      contrastBox.innerHTML = `<strong>${escHtml(m.contrastWord)}:</strong> ${escHtml(shortContrast)}`;
    } else {
      contrastBox.classList.add("hidden");
    }

    el("teach-custom-mnemonic-input").value = m.customText;
    el("teach-mnemonic-editor").classList.toggle("hidden", !(showWorkshop && !m.activeText));
    el("teach-mnemonic-save-status").textContent = "";

    // Step 1 Read reset & Step 2 Spell Aloud chunks
    stopReadAloudRecognition();
    setReadAloudStatus("");
    syncReadAloudAvailability();
    renderPhonicsChunks(el("teach-copy-phonics-chunks"), wordObj);
    el("teach-copy-input").value = "";
    el("teach-copy-live-tiles").innerHTML = "";
    el("teach-copy-feedback").classList.add("hidden");
    el("teach-copy-diff-wrap").classList.add("hidden");
    el("teach-copy-paper-result").classList.add("hidden");
    el("teach-copy-mnemonic-card").classList.add("hidden");
    el("teach-copy-retry-bar").classList.add("hidden");
    el("btn-teach-copy-parent-override").classList.add("hidden");
    el("btn-teach-check-copy").classList.remove("hidden");
    el("teach-copy-next-bar").classList.add("hidden");
    setVoiceStatus("teach-copy", "");

    // Step 3: Unassisted Recall
    el("teach-recall-sentence").textContent = hasSentence
      ? `"${maskWordInSentence(wordObj.example_sentence, wordObj.word)}"`
      : "";
    el("teach-recall-input").value = "";
    el("teach-recall-feedback").classList.add("hidden");
    el("teach-recall-paper-result").classList.add("hidden");
    el("teach-recall-mnemonic-card").classList.add("hidden");
    el("btn-teach-recall-retry-paper").classList.add("hidden");
    el("btn-teach-next-word").textContent = state.teach.lessonMode ? "Next Word →" : "Done ✓";

    setTeachStep(jumpToStep);

    if (
      state.activeView === "teach" &&
      jumpToStep === 1 &&
      state.soundEnabled &&
      m.hasAny &&
      (wordObj.is_rule_exception || wordObj.needs_reteach || showWorkshop)
    ) {
      setTimeout(() => speakMnemonic(wordObj, el("teach-mnemonic-card")), 300);
    }
  }

  function setTeachStep(stepNum) {
    const normalizedStep = stepNum === 2 ? 2 : stepNum === 3 ? 3 : 1;
    state.teach.step = normalizedStep;
    [1, 2, 3].forEach((n) => {
      el(`teach-step-${n}`).classList.toggle("hidden", n !== normalizedStep);
      const btn = el(`teach-step-btn-${n}`);
      if (btn) {
        btn.classList.toggle("active", n === normalizedStep);
        btn.classList.toggle("done", n < normalizedStep);
      }
    });

    state.micFallbackActive = false;
    cancelAutoSpeak();
    stopReadAloudRecognition();
    if (normalizedStep === 1) {
      // Step 1 (Read It Out Loud): show phonics + mnemonic + free SpeechRecognition
      // Do NOT auto-speak on Step 1 so the learner reads the word themselves first (🔊 Listen stays clickable as a hint)
      closePaperSession("teach");
      closePaperSession("teach-copy");
      stopVoiceRecording(true);
      setReadAloudStatus("");
      syncReadAloudAvailability();
    } else if (normalizedStep === 2) {
      // Step 2 (Spell Aloud): default to Voice Spelling if enabled, else Typing, else Paper!
      closePaperSession("teach");
      closePaperSession("teach-copy");
      if (state.teach.wordData) {
        renderPhonicsChunks(el("teach-copy-phonics-chunks"), state.teach.wordData);
      }
      const mods = getEnabledModalities();
      const noKeyFallback = isStandaloneNoKeyFallback();
      if (mods.voice && !state.geminiRateLimited && !noKeyFallback) {
        state.teach.step2Mode = "voice_spelling";
      } else if (mods.typing || noKeyFallback) {
        state.teach.step2Mode = "typing";
      } else {
        state.teach.step2Mode = "paper_photo";
      }
      const typingBtn = el("teach-copy-mode-typing");
      if (typingBtn) typingBtn.disabled = !(mods.typing || noKeyFallback);
      syncTeachCopyModeUI();
      if (state.teach.step2Mode === "typing") {
        setTimeout(() => el("teach-copy-input").focus(), 50);
      } else if (state.teach.step2Mode === "paper_photo" && state.teach.wordData) {
        startPaperSession("teach-copy", state.teach.wordData, "guided_copy", handleTeachCopyPaperEvaluated);
      }
    } else {
      // Step 3 (Write from Memory): default to Paper Photo if enabled, else Typing/Voice!
      closePaperSession("teach-copy");
      stopVoiceRecording(true);
      const mods = getEnabledModalities();
      const noKeyFallback = isStandaloneNoKeyFallback();
      const lvl = Number((state.teach.wordData && state.teach.wordData.mastery_level) || 0);
      const allowTyping = (mods.typing || noKeyFallback) && (isTypingOverrideEnabled() || state.geminiRateLimited || !mods.paper || lvl === 0 || noKeyFallback);
      const typingBtn = el("teach-mode-typing");
      if (typingBtn) {
        typingBtn.disabled = !allowTyping;
        typingBtn.title = allowTyping ? "Type on keyboard" : "Write on paper!";
      }
      const badge = el("teach-recall-mode-policy-badge");
      if (mods.paper && !state.geminiRateLimited && !noKeyFallback) {
        state.teach.recallMode = "paper_photo";
      } else if (mods.voice && !state.geminiRateLimited && !noKeyFallback) {
        state.teach.recallMode = "voice_spelling";
      } else {
        state.teach.recallMode = "typing";
      }
      if (badge) {
        badge.className = state.teach.recallMode === "paper_photo" ? "policy-badge paper-turn" : "policy-badge typing-turn";
        badge.textContent =
          state.teach.recallMode === "paper_photo"
            ? "✏️ Write on paper!"
            : state.teach.recallMode === "voice_spelling"
            ? "🎤 Spell from memory!"
            : "⌨️ Type from memory!";
      }
      syncTeachRecallModeUI();
      if (state.teach.recallMode === "typing") {
        setTimeout(() => el("teach-recall-input").focus(), 50);
      } else if (state.teach.recallMode === "paper_photo" && state.teach.wordData) {
        const ctx = state.teach.wordData.needs_reteach ? "reteach" : "teaching";
        startPaperSession("teach", state.teach.wordData, ctx, handleTeachPaperEvaluated);
      }
      if (state.teach.wordData) {
        scheduleAutoSpeak(state.teach.wordData, "btn-teach-recall-speak");
      }
    }
  }

  function syncTeachCopyModeUI() {
    const mode = state.teach.step2Mode || "voice_spelling";
    updateModeEmblem("teach-copy-mode-emblem", mode);
    syncModeToggleGroupVisibility();
    el("teach-copy-mode-voice").classList.toggle("active", mode === "voice_spelling");
    el("teach-copy-mode-typing").classList.toggle("active", mode === "typing");
    el("teach-copy-mode-paper").classList.toggle("active", mode === "paper_photo");
    el("teach-copy-voice-area").classList.toggle("hidden", mode !== "voice_spelling");
    el("teach-copy-form").classList.toggle("hidden", mode !== "typing");
    el("teach-copy-live-tiles").classList.toggle("hidden", mode !== "typing");
    el("teach-copy-paper-area").classList.toggle("hidden", mode !== "paper_photo");
    const badge = el("teach-copy-mode-policy-badge");
    if (badge) {
      badge.className = "policy-badge typing-turn hidden";
    }
    if (mode !== "paper_photo") closePaperSession("teach-copy");
    if (mode !== "voice_spelling") stopVoiceRecording(true);
    const step2Ov = el("btn-teach-copy-parent-override");
    if (step2Ov) step2Ov.classList.add("hidden");
  }

  function handleTeachStep2VoiceEvaluated(data) {
    const w = state.teach.wordData;
    if (!w || !data) return;
    const ev = data.evaluation || {};
    const audioEv = data.audio_evaluation || {};
    const isCorrect = Boolean(data.is_correct ?? ev.is_correct);
    const spelled = audioEv.spelled_letters || audioEv.heard_transcript || "";

    const fb = el("teach-copy-feedback");
    const diffWrap = el("teach-copy-diff-wrap");
    const step2Ov = el("btn-teach-copy-parent-override");
    if (isCorrect) {
      diffWrap.classList.add("hidden");
      el("teach-copy-retry-bar").classList.add("hidden");
      if (step2Ov) step2Ov.classList.add("hidden");
      el("teach-copy-voice-area").classList.add("hidden");
      el("teach-copy-form").classList.add("hidden");
      el("teach-copy-live-tiles").classList.add("hidden");
      fb.className = "feedback-hero compact-hero";
      fb.textContent = `🎉 Great spelling! "${w.word}"`;
      fb.classList.remove("hidden");
      el("teach-copy-next-bar").classList.remove("hidden");
      playChime("correct");
    } else {
      fb.className = "feedback-hero compact-hero warn";
      fb.textContent = "Almost! Let's compare:";
      fb.classList.remove("hidden");
      el("teach-copy-next-bar").classList.add("hidden");
      diffWrap.classList.remove("hidden");
      renderLetterDiff(el("teach-copy-diff-tiles"), ev.letter_diff, w.word, spelled, w);
      el("teach-copy-diff-caption").textContent = "Spot the difference in the highlighted letters!";
      el("teach-copy-retry-bar").classList.remove("hidden");
      if (step2Ov) step2Ov.classList.remove("hidden");
    }
  }

  function syncTeachRecallModeUI() {
    const mode = state.teach.recallMode;
    updateModeEmblem("teach-recall-mode-emblem", mode);
    syncModeToggleGroupVisibility();
    el("teach-mode-typing").classList.toggle("active", mode === "typing");
    el("teach-mode-paper").classList.toggle("active", mode === "paper_photo");
    el("teach-mode-btn-voice").classList.toggle("active", mode === "voice_spelling");
    el("teach-recall-form").classList.toggle("hidden", mode !== "typing");
    el("teach-paper-area").classList.toggle("hidden", mode !== "paper_photo");
    el("teach-voice-area").classList.toggle("hidden", mode !== "voice_spelling");
    if (mode !== "paper_photo") closePaperSession("teach");
    if (mode !== "voice_spelling") stopVoiceRecording(true);
    if (mode === "voice_spelling") setVoiceStatus("teach", "");
  }

  function reopenTeachCopyPaperCapture() {
    el("teach-copy-feedback").classList.add("hidden");
    el("teach-copy-paper-result").classList.add("hidden");
    el("teach-copy-mnemonic-card").classList.add("hidden");
    el("teach-copy-retry-bar").classList.add("hidden");
    el("teach-copy-next-bar").classList.add("hidden");
    el("teach-copy-paper-area").classList.remove("hidden");
    if (state.teach.wordData && state.teach.recallMode === "paper_photo") {
      startPaperSession("teach-copy", state.teach.wordData, "guided_copy", handleTeachCopyPaperEvaluated);
    }
  }

  function handleTeachCopyPaperEvaluated(spellingResult, submission) {
    const w = state.teach.wordData;
    if (!w) return;
    const ev = (spellingResult && spellingResult.evaluation) || (submission && submission.evaluation) || {};
    const transcribed =
      (spellingResult && spellingResult.transcribed_word) ||
      ev.transcribed_work ||
      "";
    const isCorrect =
      typeof (spellingResult && spellingResult.is_correct) === "boolean"
        ? spellingResult.is_correct
        : Boolean(ev.is_answer_correct) ||
          transcribed.trim().toLowerCase() === String(w.word || "").toLowerCase();

    // Collapse the QR capture panel so the Graded / Correction Card takes center stage!
    el("teach-copy-paper-area").classList.add("hidden");

    renderPaperGradedCard(el("teach-copy-paper-result"), {
      wordObj: w,
      isCorrect,
      transcribed,
      submission,
      spellingResult,
      onRetake: reopenTeachCopyPaperCapture,
      onParentOverride: !isCorrect
        ? () => {
            const fb = el("teach-copy-feedback");
            fb.className = "feedback-hero compact-hero";
            fb.textContent = `🎉 Approved by Parent! "${w.word}"`;
            fb.classList.remove("hidden");
            el("teach-copy-mnemonic-card").classList.add("hidden");
            el("teach-copy-retry-bar").classList.add("hidden");
            el("teach-copy-next-bar").classList.remove("hidden");
            renderPaperGradedCard(el("teach-copy-paper-result"), {
              wordObj: w,
              isCorrect: true,
              transcribed: w.word,
              submission,
              spellingResult,
              onRetake: reopenTeachCopyPaperCapture,
            });
            playChime("correct");
          }
        : null,
    });

    const fb = el("teach-copy-feedback");
    const mnCard = el("teach-copy-mnemonic-card");
    const m = getMnemonicInfo(w);

    if (isCorrect) {
      fb.className = "feedback-hero compact-hero";
      fb.textContent = `🎉 Nice handwriting! "${w.word}"`;
      fb.classList.remove("hidden");
      mnCard.classList.add("hidden");
      el("teach-copy-retry-bar").classList.add("hidden");
      el("teach-copy-next-bar").classList.remove("hidden");
      playChime("correct");
    } else {
      fb.className = "feedback-hero compact-hero warn";
      fb.textContent = "Almost! Let's compare:";
      fb.classList.remove("hidden");
      el("teach-copy-next-bar").classList.add("hidden");
      el("teach-copy-retry-bar").classList.remove("hidden");

      if (m.hasAny) {
        mnCard.classList.remove("hidden");
        mnCard.innerHTML = renderMnemonicCardHtml(w);
        wireMnemonicSpeakButtons(mnCard, w);
        if (state.soundEnabled) setTimeout(() => speakMnemonic(w, mnCard), 350);
      } else {
        mnCard.classList.add("hidden");
      }
    }
  }

  function showGuidedCopySuccess(w) {
    const fb = el("teach-copy-feedback");
    fb.className = "feedback-hero compact-hero";
    fb.textContent = `🎉 Nice copy! "${w.word}"`;
    fb.classList.remove("hidden");
    el("teach-copy-voice-area").classList.add("hidden");
    el("teach-copy-form").classList.add("hidden");
    el("teach-copy-live-tiles").classList.add("hidden");
    el("btn-teach-check-copy").classList.add("hidden");
    el("teach-copy-next-bar").classList.remove("hidden");
    playChime("correct");
  }

  function updateGuidedCopyLive() {
    const w = state.teach.wordData;
    if (!w) return;
    const typed = el("teach-copy-input").value.trim();
    const tiles = el("teach-copy-live-tiles");
    if (!typed) {
      tiles.innerHTML = "";
      el("teach-copy-feedback").classList.add("hidden");
      el("btn-teach-check-copy").classList.remove("hidden");
      el("teach-copy-next-bar").classList.add("hidden");
      return;
    }

    const { sub, subMatched } = compareWordsPositional(typed, w.word);
    tiles.innerHTML = "";
    tiles.className = "letter-diff-row";
    for (let i = 0; i < sub.length; i += 1) {
      const tile = document.createElement("div");
      tile.className = `letter-tile ${subMatched[i] ? "tile-match" : "tile-amber"}`;
      tile.textContent = sub[i];
      tiles.appendChild(tile);
    }

    if (typed.toLowerCase() === String(w.word || "").toLowerCase()) {
      showGuidedCopySuccess(w);
    } else {
      el("teach-copy-feedback").classList.add("hidden");
      el("btn-teach-check-copy").classList.remove("hidden");
      el("teach-copy-next-bar").classList.add("hidden");
    }
  }

  function checkGuidedCopy(evt) {
    evt.preventDefault();
    const w = state.teach.wordData;
    if (!w) return;
    const typed = el("teach-copy-input").value.trim().toLowerCase();
    const target = String(w.word || "").toLowerCase();
    if (typed === target) {
      showGuidedCopySuccess(w);
    } else {
      const fb = el("teach-copy-feedback");
      fb.className = "feedback-hero compact-hero warn";
      fb.textContent = "Check the yellow letters and try again!";
      fb.classList.remove("hidden");
    }
  }

  function reopenTeachRecallPaperCapture() {
    el("teach-recall-feedback").classList.add("hidden");
    el("teach-recall-paper-result").classList.add("hidden");
    el("teach-recall-mnemonic-card").classList.add("hidden");
    el("btn-teach-recall-retry-paper").classList.add("hidden");
    el("teach-paper-area").classList.remove("hidden");
    if (state.teach.wordData && state.teach.recallMode === "paper_photo") {
      const ctx = state.teach.wordData.needs_reteach ? "reteach" : "teaching";
      startPaperSession("teach", state.teach.wordData, ctx, handleTeachPaperEvaluated);
    }
  }

  function applyTeachRecallResult(result, submission = null) {
    const w = state.teach.wordData;
    if (!w || !result) return;
    const ev = result.evaluation || {};
    const prog = result.progression || {};
    const isCorrect = Boolean(ev.is_correct);
    const submitted =
      (result.attempt && result.attempt.submitted_text) ||
      (submission && submission.evaluation && submission.evaluation.transcribed_work) ||
      el("teach-recall-input").value.trim();

    if (submission) {
      // Collapse the QR box once graded!
      el("teach-paper-area").classList.add("hidden");
    }

    el("teach-recall-feedback").classList.remove("hidden");
    const hero = el("teach-recall-hero");
    if (isCorrect) {
      hero.className = "feedback-hero compact-hero";
      hero.textContent = `🎉 You spelled "${w.word}"!`;
      playChime("correct");
    } else {
      hero.className = "feedback-hero compact-hero warn";
      hero.textContent = "Almost! Let's compare:";
    }

    const diffWrap = el("teach-recall-diff-wrap");
    const paperRes = el("teach-recall-paper-result");
    const mnCard = el("teach-recall-mnemonic-card");
    const m = getMnemonicInfo(w);

    const attemptId = result.attempt && result.attempt.attempt_id;
    if (submission) {
      diffWrap.classList.add("hidden");
      renderPaperGradedCard(paperRes, {
        wordObj: w,
        isCorrect,
        transcribed: submitted,
        submission,
        spellingResult: result,
        onRetake: reopenTeachRecallPaperCapture,
        onParentOverride:
          !isCorrect && attemptId
            ? async () => {
                const overridden = await overrideAttemptAsCorrect(attemptId, w.word_id);
                if (overridden) applyTeachRecallResult(overridden, submission);
              }
            : null,
      });
    } else {
      paperRes.classList.add("hidden");
      const recallVoiceOvBtn = el("btn-teach-recall-voice-override");
      if (recallVoiceOvBtn) {
        recallVoiceOvBtn.classList.add("hidden");
        recallVoiceOvBtn.onclick = null;
      }
      if (!isCorrect) {
        diffWrap.classList.remove("hidden");
        renderLetterDiff(el("teach-recall-diff-tiles"), ev.letter_diff, w.word, submitted, w);
        el("teach-recall-diff-caption").textContent = "Spot the difference in the highlighted letters!";
        if (recallVoiceOvBtn && attemptId) {
          recallVoiceOvBtn.classList.remove("hidden");
          recallVoiceOvBtn.onclick = () => {
            requestParentApproval(async () => {
              const overridden = await overrideAttemptAsCorrect(attemptId, w.word_id);
              if (overridden) applyTeachRecallResult(overridden, null);
            });
          };
        }
      } else {
        diffWrap.classList.add("hidden");
      }
    }

    if (submission) {
      const recallVoiceOvBtn = el("btn-teach-recall-voice-override");
      if (recallVoiceOvBtn) {
        recallVoiceOvBtn.classList.add("hidden");
        recallVoiceOvBtn.onclick = null;
      }
    }

    if (!isCorrect && m.hasAny) {
      mnCard.classList.remove("hidden");
      mnCard.innerHTML = renderMnemonicCardHtml(w);
      wireMnemonicSpeakButtons(mnCard, w);
      if (state.soundEnabled) setTimeout(() => speakMnemonic(w, mnCard), 400);
    } else {
      mnCard.classList.add("hidden");
    }

    el("btn-teach-recall-retry-paper").classList.toggle("hidden", isCorrect || !submission);

    const tokens = Number(prog.effort_tokens_awarded || 0);
    const reasons = Array.isArray(prog.effort_token_reasons) ? prog.effort_token_reasons : [];
    const microEl = el("teach-recall-micro");
    const parts = [];
    if (!isCorrect && ev.improved_over_previous) parts.push({ text: "✨ Closer Than Last Time!", cls: "" });
    if (reasons.includes("handwriting_bonus")) parts.push({ text: "✏️ +1 Writing Bonus", cls: "writing-bonus" });
    if (prog.leveled_up) {
      state.sessionLevelUps += 1;
    }
    if (tokens > 0) {
      state.sessionTokensEarned += tokens;
      parts.push({ text: `🪙 +${tokens} Treasure`, cls: "" });
      flyCoinsToTreasure(tokens, el("teach-recall-hero"));
    }
    const existingRecIdx = (state.teach.completedRecords || []).findIndex((r) => r.word_id === w.word_id);
    const teachRec = {
      word_id: w.word_id,
      word: w.word,
      is_correct: isCorrect,
      submitted_text: submittedText,
      attempt_id: (result.attempt && result.attempt.attempt_id) || null,
      photo_url: (submission && submission.image_url) || null,
      word_obj: w,
      overridden: false,
    };
    if (existingRecIdx >= 0) state.teach.completedRecords[existingRecIdx] = teachRec;
    else state.teach.completedRecords.push(teachRec);
    renderLessonProgressBar();
    renderHudTreasure();
    if (parts.length) {
      microEl.classList.remove("hidden");
      microEl.innerHTML = parts
        .map((p) => `<span class="micro-badge${p.cls ? ` ${p.cls}` : ""}">${escHtml(p.text)}</span>`)
        .join("");
    } else {
      microEl.classList.add("hidden");
    }

    renderProgressMeter(
      el("teach-recall-meter"),
      el("teach-recall-meter-label"),
      el("teach-recall-meter-dots"),
      prog.progress_to_next_level,
      prog.level_after
    );

    const updatedWord = Object.assign({}, w, { mastery_level: prog.level_after ?? w.mastery_level });
    updateCardWordLevelBadge(updatedWord, Boolean(prog.leveled_up || isCorrect));
    applyImmediateTierDelta(prog.level_before, prog.level_after);

    if (prog.leveled_up || prog.is_breakthrough) {
      showLevelUpCelebration(w.word, prog, () => {
        completeCurrentLessonWordAndAdvance();
      });
    }
    loadWords().catch(() => {});
  }

  async function submitTeachRecall(evt) {
    evt.preventDefault();
    const w = state.teach.wordData;
    if (!w) return;
    const submitted = el("teach-recall-input").value.trim();
    if (!submitted) return;

    const context = w.needs_reteach ? "reteach" : "teaching";
    el("btn-teach-submit-recall").disabled = true;
    try {
      const resp = await spellingFetch("/api/spelling/attempt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          word_id: w.word_id,
          submitted_text: submitted,
          context,
          used_mnemonic: getMnemonicInfo(w).hasAny,
          is_retry: false,
          parent_override:
            isTypingOverrideEnabled() ||
            isPaperDisabledOverride() ||
            state.micFallbackActive ||
            getEnabledModalities().typing,
          fallback_reason: state.geminiRateLimited ? "gemini_rate_limited" : undefined,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        alert(data.error || "Could not record attempt.");
        return;
      }
      applyTeachRecallResult(data);
    } finally {
      el("btn-teach-submit-recall").disabled = false;
    }
  }

  function handleTeachPaperEvaluated(spellingResult, submission) {
    if (spellingResult) {
      applyTeachRecallResult(spellingResult, submission);
    } else if (submission && submission.evaluation && state.teach.wordData) {
      const transcribed = submission.evaluation.transcribed_work || "";
      if (!transcribed) return;
      spellingFetch("/api/spelling/attempt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          word_id: state.teach.wordData.word_id,
          submitted_text: transcribed,
          context: state.teach.wordData.needs_reteach ? "reteach" : "teaching",
          used_mnemonic: true,
        }),
      })
        .then((r) => r.json())
        .then((res) => applyTeachRecallResult(res, submission))
        .catch(console.error);
    }
  }

  async function saveCustomMnemonic(wordId, text, statusEl) {
    statusEl.textContent = "Saving...";
    const resp = await spellingFetch(`/api/spelling/words/${encodeURIComponent(wordId)}/mnemonic`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ custom_mnemonic_text: text }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      statusEl.textContent = data.error || "Failed to save.";
      return false;
    }
    statusEl.textContent = "Saved! ✓";
    await loadWords();
    return true;
  }

  function openSingleWordInTeach(wordId) {
    state.sessionTokensEarned = 0;
    state.sessionLevelUps = 0;
    state.teach.lessonMode = false;
    showView("teach");
    el("teach-lesson-complete").classList.add("hidden");
    el("teach-all-started-card").classList.add("hidden");
    el("teach-active-wrap").classList.remove("hidden");
    loadTeachWord(wordId, 1);
  }

  // ============================================================
  // VIEW 3: WORD LADDER & TIMELINE DRAWER (WITH RE-PRACTICE SCORE)
  // ============================================================
  function renderWordTile(w, isLevel0 = false) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `word-tile${w.needs_reteach ? " needs-reteach" : ""}`;

    const trend = String((w.timeline_stats && w.timeline_stats.trend) || "steady").toLowerCase();
    const trendArrow = trend === "rising" ? "↗" : trend === "slipping" ? "↘" : "→";

    const badges = [];
    if (w.is_rule_exception) badges.push('<span title="Heart Word">♥</span>');
    if (w.needs_reteach) badges.push('<span title="Needs Re-Teach">↻</span>');
    if (w.blocked_by_cooldown) badges.push('<span title="Resting on cooldown">😴</span>');
    if (Number(w.mastery_level) >= 5) badges.push('<span title="Mastered">⭐</span>');

    btn.innerHTML = `
      <div class="word-tile-top">
        <span class="word-tile-name">${escHtml(w.word)}</span>
        <span>${badges.join(" ")}</span>
      </div>
      <div class="word-tile-meta">
        <div class="dot-strip" data-dots></div>
        ${
          isLevel0
            ? '<span class="pill info" style="padding:2px 8px; font-size:0.74rem;">Teach →</span>'
            : `<span class="trend-tag trend-${escHtml(trend)}">${trendArrow}</span>`
        }
      </div>
    `;
    renderDotStrip(btn.querySelector("[data-dots]"), w.timeline_stats);
    btn.addEventListener("click", () => openWordDrawer(w.word_id));
    return btn;
  }

  function renderLadder() {
    const query = (el("ladder-search-input").value || "").trim().toLowerCase();
    const filtered = state.words.filter((w) => !query || String(w.word).toLowerCase().includes(query));

    el("ladder-stats-text").textContent = `${state.words.length} words · ${state.summary.mastered_count || 0} mastered`;

    const container = el("ladder-tiers-container");
    container.innerHTML = "";

    const lvl0All = filtered.filter((w) => Number(w.mastery_level) === 0);
    const lvl0Practiced = lvl0All.filter((w) => Number(w.correct_count || 0) + Number(w.incorrect_count || 0) > 0);
    const lvl0Unstarted = lvl0All.filter((w) => Number(w.correct_count || 0) + Number(w.incorrect_count || 0) === 0);

    // 1. Level 0 — Practiced (expanded by default if non-empty; hidden if 0)
    if (lvl0Practiced.length > 0) {
      const det0 = document.createElement("details");
      det0.className = "tier-band tier-band-0 ladder-level-details";
      det0.open = true;
      det0.innerHTML = `
        <summary class="tier-band-header ladder-level-summary">
          <div class="row">
            <span class="tier-badge tier-0">🌰 Level 0</span>
            <strong>Practiced</strong>
            <span class="pill">${lvl0Practiced.length} words</span>
          </div>
          <span class="ladder-chevron" aria-hidden="true">▾</span>
        </summary>
        <div class="ladder-word-grid" data-grid></div>
      `;
      const grid0 = det0.querySelector("[data-grid]");
      lvl0Practiced.forEach((w) => grid0.appendChild(renderWordTile(w, false)));
      container.appendChild(det0);
    }

    // 2–6. Levels 1 -> 5 (L1 & L2 expanded; L3, L4, L5 collapsed by default)
    for (let lvl = 1; lvl <= 5; lvl += 1) {
      const det = document.createElement("details");
      det.className = `tier-band tier-band-${lvl} ladder-level-details`;
      det.open = lvl <= 2 || Boolean(query);
      const tierWords = filtered.filter((w) => Number(w.mastery_level) === lvl);
      const titleSuffix = lvl === 5 ? "Mastered" : tierLabel(lvl);

      det.innerHTML = `
        <summary class="tier-band-header ladder-level-summary">
          <div class="row">
            <span class="tier-badge tier-${lvl}">${LEVEL_ICONS[lvl]} Level ${lvl}</span>
            <strong>${escHtml(titleSuffix)}</strong>
            <span class="pill">${tierWords.length} words</span>
          </div>
          <span class="ladder-chevron" aria-hidden="true">▾</span>
        </summary>
        <div class="ladder-word-grid" data-grid></div>
      `;

      const grid = det.querySelector("[data-grid]");
      if (!tierWords.length) {
        grid.innerHTML = '<span class="hint-text" style="font-size:0.86rem;">Empty rung</span>';
      } else {
        tierWords.forEach((w) => grid.appendChild(renderWordTile(w, false)));
      }
      container.appendChild(det);
    }

    // 7. Level 0 — Not Started Yet (collapsed by default at bottom)
    const tray = el("ladder-level0-tray");
    if (tray) tray.open = Boolean(query);
    el("level0-count-pill").textContent = `${lvl0Unstarted.length} words`;
    const lvl0Grid = el("level0-words-grid");
    lvl0Grid.innerHTML = "";
    if (!lvl0Unstarted.length) {
      lvl0Grid.innerHTML = '<span class="hint-text" style="font-size:0.86rem;">All words introduced!</span>';
    } else {
      lvl0Unstarted.forEach((w) => lvl0Grid.appendChild(renderWordTile(w, true)));
    }
  }

  async function openWordDrawer(wordId) {
    state.drawerWordId = wordId;
    el("drawer-backdrop").classList.remove("hidden");
    el("word-drawer").classList.remove("hidden");
    el("drawer-timeline-list").innerHTML = '<p class="hint-text">Loading...</p>';
    el("drawer-mnemonic-status").textContent = "";

    let wordObj = state.wordsById[wordId] || { word_id: wordId, word: wordId };
    let stats = wordObj.timeline_stats || {};
    let attempts = [];

    try {
      const resp = await spellingFetch(`/api/spelling/words/${encodeURIComponent(wordId)}/timeline`);
      if (resp.ok) {
        const data = await resp.json();
        wordObj = Object.assign({}, wordObj, data.word || {}, data.progress || {});
        stats = data.timeline_stats || stats;
        attempts = Array.isArray(data.attempts) ? data.attempts : [];
      }
    } catch {
      // Cached fallback
    }

    el("drawer-word-title").textContent = wordObj.word || wordId;
    const lvl = Number(wordObj.mastery_level || 0);
    el("drawer-level-pill").textContent = `${LEVEL_ICONS[lvl] || ""} Level ${lvl}`;

    const trend = String(stats.trend || "steady").toLowerCase();
    const trendPill = el("drawer-trend-pill");
    trendPill.textContent = trend === "rising" ? "↗ Rising" : trend === "slipping" ? "↘ Slipping" : "→ Steady";
    trendPill.className = `pill ${trend === "rising" ? "ok" : trend === "slipping" ? "warn" : ""}`;

    // Cooldown & Re-Practice Priority Score
    const cdPill = el("drawer-cooldown-pill");
    if (lvl === 0) {
      cdPill.className = "pill";
      cdPill.textContent = "Not Started";
    } else if (wordObj.blocked_by_cooldown) {
      const remSecs = wordObj.cooldown_until
        ? Math.max(0, Math.floor(Number(wordObj.cooldown_until) - Date.now() / 1000))
        : 0;
      cdPill.className = "pill warn";
      cdPill.textContent = remSecs > 0 ? `😴 Resting (${formatDuration(remSecs)})` : "😴 Resting";
    } else {
      cdPill.className = "pill ok";
      cdPill.textContent = "✓ Ready";
    }

    const rScore = wordObj.repractice_score;
    el("drawer-repractice-score").textContent =
      typeof rScore === "number" ? `${Math.round(rScore)} / 100` : "--";

    el("drawer-source-text").textContent = wordObj.source ? `Source: ${wordObj.source}` : "";
    el("drawer-correct").textContent = String(wordObj.correct_count ?? stats.correct_count ?? 0);
    el("drawer-incorrect").textContent = String(wordObj.incorrect_count ?? stats.incorrect_count ?? 0);
    el("drawer-streak").textContent = `${wordObj.current_streak ?? 0} (${wordObj.best_streak ?? 0})`;

    const last5 = stats.last_5_accuracy ?? stats.recent_accuracy;
    el("drawer-last5").textContent = typeof last5 === "number" ? `${Math.round(last5 * 100)}%` : "--";
    el("drawer-days").textContent = String(stats.distinct_correct_days ?? stats.distinct_days_correct ?? 0);
    el("drawer-tokens").textContent = String(wordObj.effort_tokens_earned ?? 0);

    renderDotStrip(el("drawer-dot-strip"), stats);

    const m = getMnemonicInfo(wordObj);
    el("btn-drawer-speak-mnemonic").classList.toggle("hidden", !m.hasAny);
    const drawerVis = el("drawer-mnemonic-visual");
    if (m.hasAny) {
      drawerVis.classList.remove("hidden");
      drawerVis.innerHTML = renderMnemonicVisualStageHtml(wordObj);
    } else {
      drawerVis.classList.add("hidden");
      drawerVis.innerHTML = "";
    }
    el("drawer-builtin-mnemonic").textContent = m.builtInText || "No built-in trick yet.";
    el("drawer-mnemonic-input").value = m.customText;

    const listEl = el("drawer-timeline-list");
    listEl.innerHTML = "";
    if (!attempts.length) {
      listEl.innerHTML = '<p class="hint-text">No attempts yet.</p>';
    } else {
      attempts.forEach((a) => {
        const row = document.createElement("div");
        const isHit = Boolean(a.is_correct);
        row.className = `timeline-item ${isHit ? "hit" : "miss"}`;
        const pct = Math.round(Number(a.similarity_score || 0) * 100);
        row.innerHTML = `
          <div>
            <strong>${isHit ? "✓" : "↻"} "${escHtml(a.submitted_text)}"</strong>
            <div class="hint-text" style="font-size:0.78rem;">
              ${escHtml(a.context || "practice")} · ${escHtml(a.response_mode || "typing")} · ${pct}%
              ${a.level_before !== undefined && a.level_after !== undefined ? ` · L${a.level_before}→L${a.level_after}` : ""}
            </div>
          </div>
          <div style="text-align:right; font-size:0.78rem; color:var(--text-secondary);">
            <div>${escHtml(formatTimestamp(a.created_at || a.local_date))}</div>
            ${Number(a.effort_tokens_awarded || 0) > 0 ? `<span style="color:#B45309; font-weight:700;">+${a.effort_tokens_awarded}🪙</span>` : ""}
          </div>
        `;
        if (!isHit && a.attempt_id) {
          const rightCol = row.lastElementChild;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn-parent-override drawer-override-btn";
          btn.textContent = "🛡️ Actually Correct";
          btn.addEventListener("click", () => {
            requestParentApproval(async () => {
              btn.disabled = true;
              btn.textContent = "Updating...";
              const overridden = await overrideAttemptAsCorrect(a.attempt_id, wordObj.word_id);
              if (overridden) {
                await Promise.all([loadWords(), loadHome()]);
                await openWordDrawer(wordId);
              } else {
                btn.disabled = false;
                btn.textContent = "🛡️ Actually Correct";
              }
            });
          });
          if (rightCol) rightCol.appendChild(btn);
        }
        listEl.appendChild(row);
      });
    }
  }

  function closeWordDrawer() {
    el("drawer-backdrop").classList.add("hidden");
    el("word-drawer").classList.add("hidden");
    state.drawerWordId = null;
  }

  // ============================================================
  // + ADD WORD / BULK PASTE MODAL
  // ============================================================
  function openAddModal() {
    el("add-single-status").textContent = "";
    el("add-bulk-status").textContent = "";
    el("add-word-modal").classList.remove("hidden");
    el("add-word-text").focus();
  }

  function closeAddModal() {
    el("add-word-modal").classList.add("hidden");
  }

  async function submitSingleWord(evt) {
    evt.preventDefault();
    const word = el("add-word-text").value.trim();
    if (!word) return;

    const status = el("add-single-status");
    status.textContent = "Adding...";
    const payload = {
      word,
      source: el("add-word-source").value.trim() || "parent_custom",
      example_sentence: el("add-word-sentence").value.trim() || undefined,
      teaching_tip: el("add-word-tip").value.trim() || undefined,
      is_rule_exception: el("add-word-exception").checked,
      mnemonic_text: el("add-word-mnemonic").value.trim() || undefined,
      contrast_word: el("add-word-contrast").value.trim() || undefined,
      contrast_note: el("add-word-contrast-note").value.trim() || undefined,
    };

    const resp = await spellingFetch("/api/spelling/words", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      status.textContent = data.error || "Could not add word.";
      return;
    }

    status.textContent = `Added "${word}"! ✓`;
    el("single-word-form").reset();
    el("add-word-source").value = "parent_custom";
    await loadWords();
    loadHome();
  }

  async function submitBulkWords(evt) {
    evt.preventDefault();
    const raw = el("bulk-words-textarea").value;
    const source = el("bulk-word-source").value.trim() || "school_email";
    const tokens = raw
      .split(/[\n,;]+/)
      .map((s) => s.replace(/^[-•*\d.)\s]+/, "").trim())
      .filter((s) => s.length > 0);

    const uniqueWords = [...new Set(tokens.map((w) => w.toLowerCase()))];
    if (!uniqueWords.length) {
      el("add-bulk-status").textContent = "Paste at least one word.";
      return;
    }

    const status = el("add-bulk-status");
    el("btn-submit-bulk-words").disabled = true;
    let added = 0;
    let failed = 0;

    for (const w of uniqueWords) {
      status.textContent = `Importing ${added + failed + 1} / ${uniqueWords.length}...`;
      try {
        const resp = await spellingFetch("/api/spelling/words", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ word: w, source }),
        });
        if (resp.ok) added += 1;
        else failed += 1;
      } catch {
        failed += 1;
      }
    }

    el("btn-submit-bulk-words").disabled = false;
    status.textContent = `Imported ${added} word${added === 1 ? "" : "s"}${failed ? ` (${failed} skipped)` : ""}! ✓`;
    el("bulk-words-textarea").value = "";
    await loadWords();
    loadHome();
  }

  // ============================================================
  // TREASURE COLLECTION GRAPH MODAL (PURE INLINE SVG)
  // ============================================================
  function formatShortTime(ts) {
    if (!ts) return "";
    const d = typeof ts === "number" ? new Date(ts > 1e12 ? ts : ts * 1000) : new Date(ts);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  }

  function formatShortDate(dateStr) {
    if (!dateStr) return "";
    const parts = String(dateStr).split("-");
    if (parts.length === 3) return `${Number(parts[1])}/${Number(parts[2])}`;
    return String(dateStr);
  }

  function renderTreasureChartSvg(history, mode) {
    const container = el("treasure-chart-container");
    const byDay = Array.isArray(history && history.by_day) ? history.by_day : [];
    const events = Array.isArray(history && history.events) ? history.events : [];

    const points =
      mode === "days"
        ? byDay.slice(-12).map((d) => ({
            label: formatShortDate(d.date),
            subLabel: `${d.attempts || 0}x`,
            value: Number(d.tokens || 0),
            cumulative: Number(d.cumulative || 0),
          }))
        : events.slice(-12).map((e) => ({
            label: String(e.word || "").slice(0, 7),
            subLabel: formatShortTime(e.created_at),
            value: Number(e.tokens || 0),
            cumulative: Number(e.cumulative || 0),
          }));

    if (!points.length) {
      container.innerHTML =
        '<div class="treasure-empty-msg">🪙 Spell a word to earn your first treasure!</div>';
      return;
    }

    const W = 540;
    const H = 205;
    const padL = 24;
    const padR = 24;
    const padT = 30;
    const padB = 42;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const maxBar = Math.max(1, ...points.map((p) => p.value));
    const maxCum = Math.max(1, ...points.map((p) => p.cumulative));
    const slotW = plotW / points.length;
    const barW = Math.min(40, Math.max(14, slotW * 0.56));

    let barsSvg = "";
    let lineCoords = [];

    points.forEach((p, idx) => {
      const cx = padL + slotW * idx + slotW / 2;
      const barH = Math.max(8, (p.value / maxBar) * (plotH * 0.78));
      const x = cx - barW / 2;
      const y = padT + plotH - barH;

      barsSvg += `
        <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${barH.toFixed(1)}" rx="7" fill="url(#goldBarGrad)" stroke="#D97706" stroke-width="1.5">
          <title>${escHtml(p.label)}: +${p.value} tokens (Total: ${p.cumulative})</title>
        </rect>
        <text x="${cx.toFixed(1)}" y="${(y - 6).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="800" fill="#92400E">+${p.value}</text>
        <text x="${cx.toFixed(1)}" y="${(padT + plotH + 16).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">${escHtml(p.label)}</text>
        <text x="${cx.toFixed(1)}" y="${(padT + plotH + 30).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#64748B">${escHtml(p.subLabel)}</text>
      `;

      const cy = padT + plotH - (p.cumulative / maxCum) * (plotH * 0.92);
      lineCoords.push({ x: cx, y: cy, cum: p.cumulative });
    });

    const polyline =
      lineCoords.length >= 2
        ? `<polyline fill="none" stroke="#16A34A" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="4 3" points="${lineCoords
            .map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`)
            .join(" ")}" />`
        : "";
    const dotsSvg = lineCoords
      .map(
        (c) =>
          `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4" fill="#22C55E" stroke="#FFFFFF" stroke-width="1.5"><title>Total: ${c.cum}</title></circle>`
      )
      .join("");

    container.innerHTML = `
      <svg class="treasure-chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Treasure tokens chart">
        <defs>
          <linearGradient id="goldBarGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#FDE047"/>
            <stop offset="100%" stop-color="#F59E0B"/>
          </linearGradient>
        </defs>
        <line x1="${padL}" y1="${padT + plotH}" x2="${W - padR}" y2="${padT + plotH}" stroke="#E2E8F0" stroke-width="1.5" />
        ${barsSvg}
        ${polyline}
        ${dotsSvg}
      </svg>
    `;
  }

  function formatShortDate(tsOrIso) {
    if (!tsOrIso) return "";
    const d = typeof tsOrIso === "number" ? new Date(tsOrIso * 1000) : new Date(String(tsOrIso) + "T12:00:00");
    if (Number.isNaN(d.getTime())) return String(tsOrIso);
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  function renderTreasureModal(history) {
    state.treasureHistory = history;
    const balance = Number(history.total_tokens ?? 0);
    const totalEarned = Number(history.total_earned ?? balance);
    const totalSpent = Number(history.total_spent ?? 0);

    el("treasure-stat-total").textContent = String(balance);
    el("treasure-stat-earned").textContent = String(totalEarned);
    el("treasure-stat-spent").textContent = String(totalSpent);
    el("treasure-stat-days").textContent = String(history.active_days ?? 0);
    el("treasure-stat-best").textContent =
      history.best_day && history.best_day.tokens ? `+${history.best_day.tokens}` : "--";
    el("redeem-available-pill").textContent = `${balance} available`;
    el("redeem-tokens-amount").max = String(Math.max(1, balance));
    el("btn-open-redeem-tokens").disabled = balance <= 0;

    // Keep HUD Treasure badge synced with live spendable balance
    state.summary.effort_tokens = balance;
    el("header-tokens-count").textContent = String(balance);

    const byDay = Array.isArray(history.by_day) ? history.by_day : [];
    const events = Array.isArray(history.events) ? history.events : [];
    const redemptions = Array.isArray(history.redemptions) ? history.redemptions : [];

    // Auto-smart default: By Day when >= 2 days exist, Timeline on Day 1
    state.treasureChartMode = byDay.length >= 2 ? "days" : "timeline";
    el("treasure-view-days").classList.toggle("active", state.treasureChartMode === "days");
    el("treasure-view-timeline").classList.toggle("active", state.treasureChartMode === "timeline");

    renderTreasureChartSvg(history, state.treasureChartMode);

    const recentList = el("treasure-recent-list");
    recentList.innerHTML = "";
    const latest = [...events].reverse().slice(0, 8);
    if (!latest.length) {
      recentList.innerHTML = '<span class="hint-text" style="font-size:0.86rem;">No treasure drops yet.</span>';
    } else {
      latest.forEach((ev) => {
        const chip = document.createElement("div");
        chip.className = "treasure-drop-chip";
        const icon = ev.leveled_up ? LEVEL_ICONS[ev.level_after] || "🌟" : "🪙";
        chip.innerHTML = `
          <span>${icon}</span>
          <span>${escHtml(ev.word)}</span>
          <span class="treasure-drop-plus">+${Number(ev.tokens || 0)}</span>
          <span class="treasure-drop-time">${escHtml(formatShortTime(ev.created_at))}</span>
        `;
        recentList.appendChild(chip);
      });
    }

    const rdmSection = el("treasure-redemptions-section");
    const rdmList = el("treasure-redemptions-list");
    rdmList.innerHTML = "";
    if (!redemptions.length) {
      rdmSection.classList.add("hidden");
    } else {
      rdmSection.classList.remove("hidden");
      redemptions.slice(0, 10).forEach((r) => {
        const chip = document.createElement("div");
        chip.className = "treasure-redemption-chip";
        const notePart = r.note ? ` · ${r.note}` : "";
        const datePart = formatShortDate(r.created_at || r.local_date);
        chip.innerHTML = `
          <span>🎁</span>
          <span class="treasure-redemption-minus">-${Number(r.tokens_spent || 0)}</span>
          <span>${escHtml(notePart ? notePart.slice(3) : "Reward")}</span>
          ${datePart ? `<span class="treasure-drop-time">· ${escHtml(datePart)}</span>` : ""}
        `;
        rdmList.appendChild(chip);
      });
    }
  }

  function openRedeemTokensForm() {
    const balance = Number((state.treasureHistory && state.treasureHistory.total_tokens) ?? state.summary.effort_tokens ?? 0);
    el("redeem-tokens-form").classList.remove("hidden");
    el("redeem-tokens-msg").classList.add("hidden");
    el("redeem-tokens-msg").textContent = "";
    el("redeem-tokens-amount").value = balance > 0 ? String(Math.min(10, balance)) : "";
    el("redeem-tokens-note").value = "";
    setTimeout(() => el("redeem-tokens-amount").focus(), 40);
  }

  function closeRedeemTokensForm() {
    el("redeem-tokens-form").classList.add("hidden");
    el("redeem-tokens-msg").classList.add("hidden");
    el("redeem-tokens-msg").textContent = "";
  }

  async function submitRedeemTokens(e) {
    e.preventDefault();
    const amount = Number.parseInt(el("redeem-tokens-amount").value, 10);
    const note = (el("redeem-tokens-note").value || "").trim().slice(0, 120);
    const msgEl = el("redeem-tokens-msg");
    if (!Number.isInteger(amount) || amount < 1) {
      msgEl.className = "redeem-msg error";
      msgEl.textContent = "Please enter at least 1 coin to redeem.";
      msgEl.classList.remove("hidden");
      return;
    }

    const btn = el("btn-confirm-redeem-tokens");
    btn.disabled = true;
    try {
      const resp = await spellingFetch("/api/spelling/tokens/redeem", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tokens: amount, note }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        msgEl.className = "redeem-msg error";
        msgEl.textContent = data.error || "Could not redeem coins.";
        msgEl.classList.remove("hidden");
        return;
      }

      if (typeof data.balance_after === "number") {
        state.summary.effort_tokens = data.balance_after;
        el("header-tokens-count").textContent = String(data.balance_after);
      }
      if (data.history) {
        renderTreasureModal(data.history);
      }
      closeRedeemTokensForm();
    } catch {
      msgEl.className = "redeem-msg error";
      msgEl.textContent = "Network error while redeeming coins.";
      msgEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  }

  async function openTreasureModal() {
    if (isInActiveSession()) return;
    closeRedeemTokensForm();
    el("treasure-history-modal").classList.remove("hidden");
    el("treasure-chart-container").innerHTML = '<span class="hint-text">Loading treasure graph...</span>';
    try {
      const resp = await spellingFetch("/api/spelling/tokens/history");
      if (!resp.ok) throw new Error("Could not load token history");
      const data = await resp.json();
      renderTreasureModal(data);
    } catch {
      renderTreasureModal({
        total_tokens: state.summary.effort_tokens || 0,
        total_earned: state.summary.effort_tokens || 0,
        total_spent: 0,
        active_days: 0,
        best_day: null,
        by_day: [],
        events: [],
        redemptions: [],
      });
    }
  }

  function closeTreasureModal() {
    closeRedeemTokensForm();
    el("treasure-history-modal").classList.add("hidden");
  }

  // ============================================================
  // PARENT UNIT WORD EDITOR & BACKUP / BYOK HELPERS
  // ============================================================
  function parseUnitWordsInput(raw) {
    const seen = new Set();
    const out = [];
    String(raw || "")
      .split(/[\n,;]+/)
      .map((s) => s.trim().toLowerCase())
      .filter((s) => s.length >= 1)
      .forEach((w) => {
        if (!seen.has(w)) {
          seen.add(w);
          out.push(w);
        }
      });
    return out;
  }

  function updateUnitEditorPreview() {
    const prev = el("unit-editor-preview");
    if (!prev || !state.editingUnitObj) return;
    const nextWords = parseUnitWordsInput(el("unit-editor-textarea").value);
    const practicedSet = new Set(
      state.words
        .filter((w) => Number(w.correct_count || 0) + Number(w.incorrect_count || 0) > 0)
        .map((w) => String(w.word || "").toLowerCase())
    );
    const preserved = nextWords.filter((w) => practicedSet.has(w)).length;
    prev.textContent = `${nextWords.length} words ready · ${preserved} already-practiced word(s) will keep their full progress.`;
  }

  function openUnitEditorModal(unitObj) {
    if (!unitObj) return;
    state.editingUnitObj = unitObj;
    const unitName = unitObj.unit_name || `Week ${unitObj.school_week || ""}`;
    el("unit-editor-title").textContent = `Edit Words — ${unitName}`;
    const existingWords = state.words
      .filter((w) => w.unit_name === unitObj.unit_name)
      .map((w) => w.word);
    el("unit-editor-textarea").value = (existingWords.length ? existingWords : unitObj.sample_words || []).join("\n");
    el("unit-editor-status").classList.add("hidden");
    el("unit-editor-status").textContent = "";
    updateUnitEditorPreview();
    el("unit-editor-modal").classList.remove("hidden");
  }

  function closeUnitEditorModal() {
    state.editingUnitObj = null;
    el("unit-editor-modal").classList.add("hidden");
  }

  async function saveUnitEditorWords() {
    const unitObj = state.editingUnitObj;
    if (!unitObj) return;
    const words = parseUnitWordsInput(el("unit-editor-textarea").value);
    const statusEl = el("unit-editor-status");
    if (!words.length) {
      statusEl.className = "redeem-msg error";
      statusEl.textContent = "Please enter at least 1 word.";
      statusEl.classList.remove("hidden");
      return;
    }
    const unitKey = unitObj.unit_name || String(unitObj.school_week || "custom");
    el("btn-save-unit-words").disabled = true;
    try {
      const resp = await spellingFetch(`/api/spelling/units/${encodeURIComponent(unitKey)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ unit_name: unitObj.unit_name, school_week: unitObj.school_week, words }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        statusEl.className = "redeem-msg error";
        statusEl.textContent = data.error || "Unit word editing is supported in Standalone PWA mode.";
        statusEl.classList.remove("hidden");
        return;
      }
      await loadWords();
      await loadGuideUnits();
      closeUnitEditorModal();
    } catch {
      statusEl.className = "redeem-msg error";
      statusEl.textContent = "Could not save unit words.";
      statusEl.classList.remove("hidden");
    } finally {
      el("btn-save-unit-words").disabled = false;
    }
  }

  async function exportProgressBackup() {
    const statusEl = el("backup-sync-status");
    try {
      const url = isStandaloneMode() ? "/api/spelling/backup/export" : "/api/spelling/export?all_profiles=1";
      const resp = await spellingFetch(url);
      if (!resp.ok) throw new Error("Export failed");
      const data = await resp.json();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      const stamp = new Date().toISOString().slice(0, 10);
      a.download = `spelling-studio-backup-${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
      if (statusEl) {
        statusEl.textContent = "✅ Backup downloaded!";
        statusEl.classList.remove("hidden");
      }
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `⚠️ Export failed: ${err.message}`;
        statusEl.classList.remove("hidden");
      }
    }
  }

  async function importProgressBackupFile(file) {
    if (!file) return;
    const statusEl = el("backup-sync-status");
    try {
      const text = await file.text();
      const payload = JSON.parse(text);
      const url = isStandaloneMode() ? "/api/spelling/backup/import" : "/api/spelling/backup/sync";
      const resp = await spellingFetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || "Import failed");
      if (data && data.active_profile_id) {
        state.activeProfileId = data.active_profile_id;
        try {
          window.localStorage.setItem(PROFILE_STORAGE_KEY, data.active_profile_id);
        } catch {
          // ignore
        }
      }
      await loadProfiles();
      await Promise.all([loadWords(), loadHome()]);
      if (statusEl) {
        statusEl.textContent = "✅ Backup imported!";
        statusEl.classList.remove("hidden");
      }
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `⚠️ Import failed: ${err.message}`;
        statusEl.classList.remove("hidden");
      }
    }
  }

  async function syncBackupToHomePc() {
    const statusEl = el("backup-sync-status");
    const rawUrl = (el("settings-backup-url").value || "").trim().replace(/\/+$/, "");
    if (!rawUrl) {
      statusEl.textContent = "Enter your Home PC URL first (e.g. http://192.168.1.129:8000).";
      statusEl.classList.remove("hidden");
      return;
    }
    try {
      window.localStorage.setItem(HOME_BACKUP_URL_STORAGE_KEY, rawUrl);
    } catch {
      // ignore
    }
    el("btn-sync-home-backup").disabled = true;
    statusEl.textContent = "🔄 Syncing to Home PC...";
    statusEl.classList.remove("hidden");
    try {
      let data;
      if (isStandaloneMode() && typeof window.LocalApiAdapter.syncBackupToHomeServer === "function") {
        data = await window.LocalApiAdapter.syncBackupToHomeServer(rawUrl, state.activeProfileId || "default");
      } else {
        const expResp = await spellingFetch(isStandaloneMode() ? "/api/spelling/backup/export" : "/api/spelling/export?all_profiles=1");
        const backup = await expResp.json();
        const syncResp = await fetch(`${rawUrl}/api/spelling/backup/sync`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Profile-Id": state.activeProfileId || "default" },
          body: JSON.stringify(backup),
        });
        data = await syncResp.json();
        if (!syncResp.ok) throw new Error(data.error || "Sync failed");
      }
      statusEl.textContent = `✅ Synced to Home PC! (${(data && data.backup_file) || "saved"})`;
    } catch (err) {
      statusEl.textContent = `⚠️ Sync failed: ${err.message}`;
    } finally {
      el("btn-sync-home-backup").disabled = false;
    }
  }

  async function testByokGeminiKey() {
    const key = (el("settings-gemini-key").value || "").trim();
    const statusEl = el("gemini-key-status");
    try {
      if (key) {
        window.localStorage.setItem(BYOK_GEMINI_KEY_STORAGE_KEY, key);
        state.userExplicitlySelectedMock = false;
        el("vision-mode-select").value = "gemini";
        syncVisionControls();
      } else {
        window.localStorage.removeItem(BYOK_GEMINI_KEY_STORAGE_KEY);
      }
    } catch {
      // ignore
    }
    updateByokWelcomeBanner();
    if (!key) {
      statusEl.textContent = "Key cleared (using Typing fallback in standalone mode).";
      statusEl.classList.remove("hidden");
      return;
    }
    statusEl.textContent = "Testing Gemini key...";
    statusEl.classList.remove("hidden");
    try {
      let res;
      if (window.GeminiBrowserClient && typeof window.GeminiBrowserClient.testApiKey === "function") {
        res = await window.GeminiBrowserClient.testApiKey(key);
      } else {
        const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models?key=${encodeURIComponent(key)}`);
        res = { ok: r.ok, error: r.ok ? "" : `HTTP ${r.status}` };
      }
      statusEl.textContent = res.ok ? "✅ Gemini key works!" : `⚠️ Key check failed: ${res.error || "Invalid key"}`;
    } catch (err) {
      statusEl.textContent = `⚠️ Could not test key: ${err.message}`;
    }
  }

  // ============================================================
  // WIRE EVENTS & INIT
  // ============================================================
  function wireEvents() {
    const bind = (id, evt, fn) => {
      const node = el(id);
      if (node) node.addEventListener(evt, fn);
    };
    // Home & HUD Navigation
    bind("btn-back-home", "click", () => showView("home"));
    bind("btn-hud-brand", "click", () => showView("home"));
    bind("hud-tier-counts", "click", () => showView("ladder"));
    bind("hud-treasure", "click", openTreasureModal);
    bind("btn-close-treasure-modal", "click", closeTreasureModal);
    bind("treasure-history-modal", "click", (e) => {
      if (e.target === el("treasure-history-modal")) closeTreasureModal();
    });
    bind("btn-open-redeem-tokens", "click", () => {
      requestParentApproval(openRedeemTokensForm);
    });
    bind("btn-cancel-redeem-tokens", "click", closeRedeemTokensForm);
    bind("redeem-tokens-form", "submit", submitRedeemTokens);
    (el("redeem-quick-pills") ? el("redeem-quick-pills").querySelectorAll(".redeem-pill-btn") : []).forEach((btn) => {
      btn.addEventListener("click", () => {
        const balance = Number((state.treasureHistory && state.treasureHistory.total_tokens) ?? state.summary.effort_tokens ?? 0);
        const val = btn.dataset.redeem === "all" ? balance : Math.min(balance, Number(btn.dataset.redeem));
        el("redeem-tokens-amount").value = val > 0 ? String(val) : "";
        el("redeem-tokens-msg").classList.add("hidden");
      });
    });
    [el("treasure-view-days"), el("treasure-view-timeline")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => {
        state.treasureChartMode = btn.dataset.chart;
        el("treasure-view-days").classList.toggle("active", state.treasureChartMode === "days");
        el("treasure-view-timeline").classList.toggle("active", state.treasureChartMode === "timeline");
        if (state.treasureHistory) renderTreasureChartSvg(state.treasureHistory, state.treasureChartMode);
      });
    });
    bind("btn-home-teach", "click", startTeachLesson);
    bind("btn-home-practice", "click", () => startPractice(false));
    bind("btn-home-target", "click", () => showView("target"));
    bind("btn-home-ladder", "click", () => showView("ladder"));
    bind("btn-home-guide", "click", () => showView("guide"));
    bind("btn-home-resume", "click", resumeSavedSession);
    bind("btn-home-resume-discard", "click", clearSavedSessionSnapshot);

    // Android Edge-Swipe Back Gesture Guard (popstate)
    window.addEventListener("popstate", () => {
      const camModal = el("camera-viewfinder-modal");
      if (camModal && !camModal.classList.contains("hidden")) {
        closeInAppCamera();
        return;
      }
      const voiceOv = el("voice-focus-overlay");
      if (voiceOv && !voiceOv.classList.contains("hidden")) {
        stopVoiceRecording(true);
        return;
      }
      const modalClosers = [
        ["parent-gate-modal", closeParentGateModal],
        ["session-review-modal", closeSessionReviewModal],
        ["treasure-history-modal", closeTreasureModal],
        ["parent-unit-briefing-modal", closeUnitBriefingModal],
        ["unit-editor-modal", closeUnitEditorModal],
        ["add-word-modal", closeAddModal],
        ["add-profile-modal", closeAddProfileModal],
        ["levelup-overlay", closeCelebrationModal],
      ];
      for (const [id, closeFn] of modalClosers) {
        const node = el(id);
        if (node && !node.classList.contains("hidden")) {
          closeFn();
          return;
        }
      }
      const drawer = el("word-drawer");
      if (drawer && !drawer.classList.contains("hidden")) {
        closeWordDrawer();
        return;
      }
      if (state.activeView !== "home") {
        showView("home", { fromPopstate: true });
      }
    });
    bind("btn-settings-guide", "click", () => {
      el("settings-popover").classList.add("hidden");
      setParentalControlsUnlocked(false);
      showView("guide");
    });
    bind("btn-parent-coaching-ref", "click", () => {
      el("settings-popover").classList.add("hidden");
      setParentalControlsUnlocked(false);
      state.activeGuideTab = "units";
      showView("guide");
      setGuideTab("units");
    });
    [el("guide-tab-method"), el("guide-tab-ladder"), el("guide-tab-units")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => setGuideTab(btn.dataset.guideTab));
    });
    bind("btn-briefing-start", "click", closeUnitBriefingModal);
    bind("btn-close-briefing", "click", closeUnitBriefingModal);
    bind("parent-unit-briefing-modal", "click", (e) => {
      if (e.target === el("parent-unit-briefing-modal")) closeUnitBriefingModal();
    });
    bind("btn-teach-parent-tip", "click", () => {
      const unitName = state.teach.wordData && state.teach.wordData.unit_name;
      if (unitName) maybeShowUnitBriefing(unitName, { force: true });
    });
    bind("btn-warmup-parent-tip", "click", () => {
      const item = currentWarmupItem();
      const fullWord = (item && state.wordsById[item.word_id]) || item;
      const unitName = (fullWord && fullWord.unit_name) || state.warmup.targetUnitName;
      if (unitName) maybeShowUnitBriefing(unitName, { force: true });
    });
    bind("btn-summary-units", "click", () => showView("target"));

    // Finished-Word Review Arrows & Modal
    bind("warmup-review-prev", "click", () => openSessionReviewModal("warmup"));
    bind("teach-review-prev", "click", () => openSessionReviewModal("teach"));
    bind("btn-review-prev", "click", () => {
      state.sessionReview.index -= 1;
      renderSessionReviewModal();
    });
    bind("btn-review-next", "click", () => {
      state.sessionReview.index += 1;
      renderSessionReviewModal();
    });
    bind("btn-close-session-review", "click", closeSessionReviewModal);
    bind("session-review-modal", "click", (e) => {
      if (e.target === el("session-review-modal")) closeSessionReviewModal();
    });
    bind("btn-review-parent-override", "click", () => {
      const records = getCompletedReviewRecords(state.sessionReview.scope);
      const rec = records[state.sessionReview.index];
      if (!rec || !rec.attempt_id) return;
      requestParentApproval(async () => {
        const msgEl = el("session-review-override-msg");
        try {
          const resp = await spellingFetch("/api/spelling/attempt/override", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              word_id: rec.word_id,
              attempt_id: rec.attempt_id,
              override_correct: true,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            msgEl.textContent = data.error || "Could not override attempt.";
            msgEl.classList.remove("hidden");
            return;
          }
          rec.is_correct = true;
          rec.overridden = true;
          const prog = data.progression || {};
          const extraTokens = Number(prog.effort_tokens_awarded || 0);
          if (extraTokens > 0) state.sessionTokensEarned += extraTokens;
          if (prog.leveled_up) state.sessionLevelUps += 1;
          renderHudTreasure();
          if (state.sessionReview.scope === "warmup") {
            renderWarmupDots();
            saveCurrentSessionSnapshot();
          } else {
            renderLessonProgressBar();
          }
          renderSessionReviewModal();
          loadWords().catch(() => {});
        } catch {
          msgEl.textContent = "Network error while overriding.";
          msgEl.classList.remove("hidden");
        }
      });
    });

    // 4-Digit Parent PIN Gate Modal
    bind("btn-close-parent-gate", "click", closeParentGateModal);
    bind("parent-gate-modal", "click", (e) => {
      if (e.target === el("parent-gate-modal")) closeParentGateModal();
    });
    bind("parent-pin-input", "input", (e) => setParentPinValue(e.target.value));
    document.addEventListener("keydown", (e) => {
      const modal = el("parent-gate-modal");
      if (!modal || modal.classList.contains("hidden")) return;
      if (/^[0-9]$/.test(e.key)) {
        e.preventDefault();
        setParentPinValue(state.parentPinValue + e.key);
      } else if (e.key === "Backspace") {
        e.preventDefault();
        setParentPinValue(state.parentPinValue.slice(0, -1));
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeParentGateModal();
      }
    });
    (el("pin-keypad") ? el("pin-keypad").querySelectorAll(".pin-key") : []).forEach((btn) => {
      btn.addEventListener("click", () => {
        const k = btn.dataset.key;
        if (k === "clear") setParentPinValue("");
        else if (k === "back") setParentPinValue(state.parentPinValue.slice(0, -1));
        else setParentPinValue(state.parentPinValue + k);
      });
    });
    bind("toggle-skip-parent-gate", "change", (e) => {
      try {
        window.localStorage.setItem(SKIP_PARENT_GATE_STORAGE_KEY, e.target.checked ? "1" : "0");
      } catch {
        // Ignore storage errors
      }
    });
    bind("btn-parental-done", "click", () => {
      setParentalControlsUnlocked(false);
      showView("home");
    });
    bind("pin-change-form", "submit", (e) => {
      e.preventDefault();
      const cur = (el("pin-change-current").value || "").trim();
      const next = (el("pin-change-new").value || "").trim();
      const conf = (el("pin-change-confirm").value || "").trim();
      const msgEl = el("pin-change-msg");

      const showPinMsg = (text, isErr) => {
        msgEl.className = isErr ? "redeem-msg error" : "redeem-msg";
        msgEl.textContent = text;
        msgEl.classList.remove("hidden");
      };

      if (cur !== getSavedParentPin()) {
        showPinMsg("Current PIN does not match.", true);
        return;
      }
      if (!/^\d{4}$/.test(next)) {
        showPinMsg("New PIN must be exactly 4 digits.", true);
        return;
      }
      if (next !== conf) {
        showPinMsg("New PIN and confirmation do not match.", true);
        return;
      }
      try {
        window.localStorage.setItem(PARENT_PIN_STORAGE_KEY, next);
      } catch {
        // ignore
      }
      el("pin-change-current").value = "";
      el("pin-change-new").value = "";
      el("pin-change-confirm").value = "";
      showPinMsg("✅ Parent PIN updated on this device!", false);
    });

    // Cooldown card buttons
    bind("btn-cooldown-teach", "click", startTeachLesson);
    bind("btn-cooldown-override", "click", () => startPractice(true));

    // Profile switcher & Add Child modal
    bind("btn-profile-toggle", "click", (e) => {
      e.stopPropagation();
      toggleProfilePopover();
    });
    bind("btn-open-add-profile", "click", openAddProfileModal);
    bind("btn-close-add-profile", "click", closeAddProfileModal);
    bind("add-profile-modal", "click", (e) => {
      if (e.target === el("add-profile-modal")) closeAddProfileModal();
    });
    document.querySelectorAll("#avatar-picker-grid .avatar-opt").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedNewAvatar = btn.dataset.avatar;
        document.querySelectorAll("#avatar-picker-grid .avatar-opt").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
      });
    });
    bind("add-profile-form", "submit", submitNewProfile);

    // Settings popover
    bind("btn-settings-toggle", "click", (e) => {
      e.stopPropagation();
      toggleProfilePopover(false);
      toggleSettingsPopover();
    });
    bind("btn-settings-close", "click", () => toggleSettingsPopover(false));
    bind("btn-profile-close", "click", () => toggleProfilePopover(false));
    document.addEventListener("click", (e) => {
      const pop = el("settings-popover");
      const btn = el("btn-settings-toggle");
      const gateModal = el("parent-gate-modal");
      const byokBtn = el("btn-open-byok-settings");
      const gateOpen = Boolean(gateModal && !gateModal.classList.contains("hidden"));
      const insideGate = Boolean(gateModal && gateModal.contains(e.target));
      const insideByokBtn = Boolean(byokBtn && byokBtn.contains(e.target));
      if (
        !pop.classList.contains("hidden") &&
        !pop.contains(e.target) &&
        !btn.contains(e.target) &&
        !gateOpen &&
        !insideGate &&
        !insideByokBtn
      ) {
        toggleSettingsPopover(false);
      }
      const pPop = el("profile-popover");
      const pBtn = el("btn-profile-toggle");
      if (!pPop.classList.contains("hidden") && !pPop.contains(e.target) && !pBtn.contains(e.target)) {
        toggleProfilePopover(false);
      }
    });

    bind("btn-open-byok-settings", "click", (e) => {
      e.stopPropagation();
      toggleSettingsPopover(false);
      requestParentApproval(() => {
        setParentalControlsUnlocked(true);
        showView("parental");
        setTimeout(() => {
          const inp = el("settings-gemini-key");
          if (inp) {
            inp.scrollIntoView({ block: "center" });
            inp.focus();
          }
        }, 60);
      });
    });
    const handleGeminiKeySave = (val) => {
      const cleaned = String(val || "").trim();
      try {
        if (cleaned) window.localStorage.setItem(BYOK_GEMINI_KEY_STORAGE_KEY, cleaned);
        else window.localStorage.removeItem(BYOK_GEMINI_KEY_STORAGE_KEY);
      } catch {
        // ignore
      }
      if (cleaned) {
        state.userExplicitlySelectedMock = false;
        el("vision-mode-select").value = "gemini";
        syncVisionControls();
      }
      updateByokWelcomeBanner();
    };
    bind("settings-gemini-key", "input", (e) => handleGeminiKeySave(e.target.value));
    bind("settings-gemini-key", "change", (e) => handleGeminiKeySave(e.target.value));
    bind("btn-test-gemini-key", "click", testByokGeminiKey);
    bind("btn-export-backup", "click", exportProgressBackup);
    bind("input-import-backup", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) importProgressBackupFile(file);
      e.target.value = "";
    });
    bind("settings-backup-url", "change", (e) => {
      try {
        window.localStorage.setItem(HOME_BACKUP_URL_STORAGE_KEY, (e.target.value || "").trim());
      } catch {
        // ignore
      }
    });
    bind("btn-sync-home-backup", "click", syncBackupToHomePc);

    // Parent Unit Editor modal
    bind("btn-close-unit-editor", "click", closeUnitEditorModal);
    bind("btn-cancel-unit-editor", "click", closeUnitEditorModal);
    bind("unit-editor-modal", "click", (e) => {
      if (e.target === el("unit-editor-modal")) closeUnitEditorModal();
    });
    bind("unit-editor-textarea", "input", updateUnitEditorPreview);
    bind("btn-save-unit-words", "click", saveUnitEditorWords);

    // PIN-Protected Parental Controls Unlock -> Dedicated #view-parental Page
    bind("btn-unlock-parent-controls", "click", (e) => {
      e.stopPropagation();
      toggleSettingsPopover(false);
      requestParentApproval(() => {
        setParentalControlsUnlocked(true);
        showView("parental");
      });
    });

    const handleModalityToggle = (key, inputId) => {
      bind(inputId, "change", (e) => {
        const next = Object.assign({}, state.enabledModalities, { [key]: e.target.checked });
        // Always keep at least 1 modality enabled
        if (!next.paper && !next.typing && !next.voice) {
          e.target.checked = true;
          return;
        }
        state.enabledModalities = next;
        saveDeviceModalities();
        applyDeviceModalityVisibility();
        syncModeToggleGroupVisibility();
        // Refresh active view cleanly
        if (state.activeView === "practice" && currentWarmupItem()) {
          renderWarmupWord();
        } else if (state.activeView === "teach" && state.teach.wordData) {
          setTeachStep(state.teach.step);
        }
      });
    };
    handleModalityToggle("paper", "toggle-enable-paper");
    handleModalityToggle("typing", "toggle-enable-typing");
    handleModalityToggle("voice", "toggle-enable-voice");

    // 1-Tap Mic Fallback -> Type instead (works even when typing is hidden in normal play)
    bind("btn-warmup-mic-fallback", "click", () => {
      state.micFallbackActive = true;
      el("warmup-mode-typing").disabled = false;
      state.warmup.inputMode = "typing";
      syncWarmupInputModeUI();
      setTimeout(() => el("warmup-typing-input").focus(), 40);
    });
    bind("btn-teach-copy-mic-fallback", "click", () => {
      state.micFallbackActive = true;
      el("teach-copy-mode-typing").disabled = false;
      state.teach.step2Mode = "typing";
      syncTeachCopyModeUI();
      setTimeout(() => el("teach-copy-input").focus(), 40);
    });
    bind("btn-teach-mic-fallback", "click", () => {
      state.micFallbackActive = true;
      el("teach-mode-typing").disabled = false;
      state.teach.recallMode = "typing";
      syncTeachRecallModeUI();
      setTimeout(() => el("teach-recall-input").focus(), 40);
    });

    bind("vision-mode-select", "change", () => {
      state.userExplicitlySelectedMock = selectedVisionMode() === "mock";
      syncVisionControls();
    });
    bind("warmup-count-select", "change", () => {
      if (state.homeData) renderHomeCards(state.homeData);
    });
    bind("toggle-allow-typing-override", "change", (e) => {
      try {
        window.localStorage.setItem(TYPING_OVERRIDE_STORAGE_KEY, e.target.checked ? "1" : "0");
      } catch {
        // Ignore storage errors
      }
      syncModeToggleGroupVisibility();
      // Immediately unlock/re-lock toggles on the active word
      if (state.activeView === "practice" && currentWarmupItem()) {
        const item = currentWarmupItem();
        const fullWord = state.wordsById[item.word_id] || item;
        applyPolicyToToggle(
          resolveWordInputPolicy(fullWord, item),
          "warmup-mode-typing",
          "warmup-mode-policy-badge",
          "mode-btn-voice"
        );
      } else if (state.activeView === "teach" && state.teach.wordData) {
        const policy = resolveWordInputPolicy(state.teach.wordData);
        applyPolicyToToggle(policy, "teach-mode-typing", "teach-recall-mode-policy-badge", "teach-mode-btn-voice");
      }
    });
    bind("voice-select", "change", (e) => {
      state.selectedVoiceURI = e.target.value;
      try {
        window.localStorage.setItem(VOICE_STORAGE_KEY, state.selectedVoiceURI);
      } catch {
        // Ignore storage errors
      }
      speakText("Hi! Let's practice spelling together!");
    });
    bind("btn-sound-toggle", "click", () => {
      state.soundEnabled = !state.soundEnabled;
      const btn = el("btn-sound-toggle");
      btn.textContent = state.soundEnabled ? "🔊 On" : "🔇 Off";
      btn.setAttribute("aria-pressed", String(state.soundEnabled));
    });

    // Practice controls
    bind("btn-start-warmup", "click", () => startPractice(false));
    bind("btn-launch-warmup", "click", () => startPractice(false));
    bind("btn-summary-again", "click", () => startPractice(false));
    bind("btn-summary-teach", "click", startTeachLesson);
    bind("btn-summary-ladder", "click", () => showView("ladder"));

    [el("warmup-mode-typing"), el("warmup-mode-paper"), el("mode-btn-voice")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.disabled) return;
        state.warmup.inputMode = btn.dataset.mode;
        syncWarmupInputModeUI();
        const item = currentWarmupItem();
        if (item && state.warmup.inputMode === "paper_photo") {
          startPaperSession("warmup", state.wordsById[item.word_id] || item, "practice", handleWarmupPaperEvaluated);
        }
      });
    });

    bind("btn-warmup-voice-record", "click", () => {
      const item = currentWarmupItem();
      if (!item) return;
      toggleVoiceRecording("warmup", state.wordsById[item.word_id] || item, "practice", (data) => {
        applyWarmupResult(data, null);
      });
    });

    bind("btn-warmup-speak", "click", () => {
      const item = currentWarmupItem();
      if (item) speakWord(state.wordsById[item.word_id] || item, false, "btn-warmup-speak");
    });
    bind("btn-warmup-slow", "click", () => {
      const item = currentWarmupItem();
      if (item) speakWord(state.wordsById[item.word_id] || item, true);
    });
    bind("btn-warmup-sentence", "click", () => {
      const item = currentWarmupItem();
      if (item) speakSentence(state.wordsById[item.word_id] || item);
    });

    bind("btn-warmup-peek-mnemonic", "click", () => {
      state.warmup.usedMnemonic = true;
      const box = el("warmup-mnemonic-peek-box");
      const opening = box.classList.contains("hidden");
      box.classList.toggle("hidden");
      if (opening && state.soundEnabled) {
        const item = currentWarmupItem();
        if (item) speakMnemonic(state.wordsById[item.word_id] || item, box);
      }
    });

    bind("warmup-typing-form", "submit", submitWarmupTypedAttempt);

    bind("btn-warmup-retry", "click", () => {
      clearBeatTimers();
      state.warmup.isRetry = true;
      el("warmup-feedback-panel").classList.add("hidden");
      el("warmup-play-box").classList.remove("hidden");
      el("warmup-typing-input").value = "";
      if (state.warmup.inputMode === "typing") {
        el("warmup-typing-input").focus();
      } else {
        const item = currentWarmupItem();
        if (item) {
          startPaperSession("warmup", state.wordsById[item.word_id] || item, "practice", handleWarmupPaperEvaluated);
        }
      }
    });

    bind("btn-warmup-reteach", "click", () => {
      const item = currentWarmupItem();
      if (item) openSingleWordInTeach(item.word_id);
    });

    const advancePractice = () => {
      state.warmup.index += 1;
      renderWarmupWord();
    };
    bind("btn-warmup-next", "click", advancePractice);
    bind("btn-warmup-skip-after-miss", "click", advancePractice);

    // Practice QR controls
    bind("btn-warmup-refresh-qr", "click", () => {
      const item = currentWarmupItem();
      if (item) startPaperSession("warmup", state.wordsById[item.word_id] || item, "practice", handleWarmupPaperEvaluated);
    });
    bind("btn-warmup-copy-link", "click", async () => {
      const url = el("warmup-mobile-link").href;
      if (!url || url === "#") return;
      try {
        await navigator.clipboard.writeText(url);
        el("btn-warmup-copy-link").textContent = "Copied!";
        setTimeout(() => (el("btn-warmup-copy-link").textContent = "Copy"), 1400);
      } catch {
        prompt("Copy mobile link:", url);
      }
    });
    bind("warmup-file-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("warmup", file, handleWarmupPaperEvaluated);
      e.target.value = "";
    });
    bind("warmup-camera-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("warmup", file, handleWarmupPaperEvaluated);
      e.target.value = "";
    });
    bind("btn-warmup-take-photo", "click", (e) => {
      if (canUseInAppCamera()) {
        e.preventDefault();
        openInAppCamera("warmup", "warmup-camera-input", handleWarmupPaperEvaluated);
      }
    });

    // In-App 2x Auto-Zoom Camera Viewfinder controls
    bind("btn-camera-close", "click", closeInAppCamera);
    bind("btn-camera-shutter", "click", captureInAppCameraPhoto);
    bind("btn-camera-native-fallback", "click", () => {
      const fallbackId = state.camera.fallbackInputId;
      closeInAppCamera();
      if (fallbackId && el(fallbackId)) el(fallbackId).click();
    });
    (el("camera-zoom-pills") ? el("camera-zoom-pills").querySelectorAll(".camera-zoom-pill") : []).forEach((btn) => {
      btn.addEventListener("click", () => applyCameraZoom(Number(btn.dataset.zoom)));
    });

    // Teach Lesson controls
    bind("btn-all-started-practice", "click", () => startPractice(false));
    bind("btn-all-started-add", "click", openAddModal);
    bind("btn-lesson-go-practice", "click", () => startPractice(false));
    bind("btn-lesson-next-set", "click", startTeachLesson);

    [1, 2, 3].forEach((n) => {
      bind(`teach-step-btn-${n}`, "click", () => setTeachStep(n));
    });
    bind("btn-teach-read-aloud", "click", startReadAloudRecognition);
    bind("btn-teach-skip-read", "click", () => setTeachStep(2));
    bind("btn-teach-back-1", "click", () => setTeachStep(1));
    bind("btn-teach-to-step-3", "click", () => setTeachStep(3));
    bind("btn-teach-back-2", "click", () => setTeachStep(2));

    bind("btn-teach-recall-speak", "click", () => speakWord(state.teach.wordData, false, "btn-teach-recall-speak"));
    bind("btn-teach-recall-slow", "click", () => speakWord(state.teach.wordData, true));
    bind("btn-teach-recall-sentence", "click", () => speakSentence(state.teach.wordData));

    bind("btn-teach-speak-mnemonic", "click", () => {
      if (state.teach.wordData) speakMnemonic(state.teach.wordData, el("teach-mnemonic-card"));
    });
    bind("btn-toggle-teach-mnemonic-edit", "click", () => {
      el("teach-mnemonic-editor").classList.toggle("hidden");
    });
    bind("btn-cancel-teach-mnemonic", "click", () => {
      el("teach-mnemonic-editor").classList.add("hidden");
    });
    bind("btn-save-teach-mnemonic", "click", async () => {
      const w = state.teach.wordData;
      if (!w) return;
      const ok = await saveCustomMnemonic(
        w.word_id,
        el("teach-custom-mnemonic-input").value.trim(),
        el("teach-mnemonic-save-status")
      );
      if (ok) await loadTeachWord(w.word_id, state.teach.step);
    });

    bind("teach-copy-input", "input", updateGuidedCopyLive);
    bind("teach-copy-form", "submit", checkGuidedCopy);
    bind("teach-recall-form", "submit", submitTeachRecall);

    [el("teach-copy-mode-voice"), el("teach-copy-mode-typing"), el("teach-copy-mode-paper")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.disabled) return;
        state.teach.step2Mode = btn.dataset.mode;
        syncTeachCopyModeUI();
        if (state.teach.step2Mode === "typing") {
          setTimeout(() => el("teach-copy-input").focus(), 40);
        } else if (state.teach.step2Mode === "paper_photo" && state.teach.wordData) {
          startPaperSession("teach-copy", state.teach.wordData, "guided_copy", handleTeachCopyPaperEvaluated);
        }
      });
    });

    bind("btn-teach-copy-voice-record", "click", () => {
      const w = state.teach.wordData;
      if (!w) return;
      toggleVoiceRecording("teach-copy", w, "guided_spell", handleTeachStep2VoiceEvaluated, true);
    });

    bind("btn-teach-copy-refresh-qr", "click", () => {
      if (state.teach.wordData) {
        startPaperSession("teach-copy", state.teach.wordData, "guided_copy", handleTeachCopyPaperEvaluated);
      }
    });
    bind("teach-copy-file-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("teach-copy", file, handleTeachCopyPaperEvaluated);
      e.target.value = "";
    });
    bind("teach-copy-camera-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("teach-copy", file, handleTeachCopyPaperEvaluated);
      e.target.value = "";
    });
    bind("btn-teach-copy-take-photo", "click", (e) => {
      if (canUseInAppCamera()) {
        e.preventDefault();
        openInAppCamera("teach-copy", "teach-copy-camera-input", handleTeachCopyPaperEvaluated);
      }
    });
    bind("btn-teach-copy-parent-override", "click", () => {
      requestParentApproval(() =>
        handleTeachStep2VoiceEvaluated({ is_correct: true, evaluation: { is_correct: true }, audio_evaluation: {} })
      );
    });
    bind("btn-teach-copy-retry", "click", () => {
      if (state.teach.step2Mode === "paper_photo") {
        reopenTeachCopyPaperCapture();
      } else {
        el("teach-copy-feedback").classList.add("hidden");
        el("teach-copy-diff-wrap").classList.add("hidden");
        el("teach-copy-retry-bar").classList.add("hidden");
        el("btn-teach-copy-parent-override").classList.add("hidden");
        if (state.teach.step2Mode === "voice_spelling" && state.teach.wordData) {
          toggleVoiceRecording("teach-copy", state.teach.wordData, "guided_spell", handleTeachStep2VoiceEvaluated, true);
        }
      }
    });
    bind("btn-teach-recall-retry-paper", "click", reopenTeachRecallPaperCapture);

    [el("teach-mode-typing"), el("teach-mode-paper"), el("teach-mode-btn-voice")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.disabled) return;
        state.teach.recallMode = btn.dataset.mode;
        syncTeachRecallModeUI();
        if (state.teach.recallMode === "paper_photo" && state.teach.wordData) {
          const ctx = state.teach.wordData.needs_reteach ? "reteach" : "teaching";
          startPaperSession("teach", state.teach.wordData, ctx, handleTeachPaperEvaluated);
        }
      });
    });

    bind("btn-teach-voice-record", "click", () => {
      const w = state.teach.wordData;
      if (!w) return;
      const ctx = w.needs_reteach ? "reteach" : "teaching";
      toggleVoiceRecording("teach", w, ctx, (data) => {
        applyTeachRecallResult(data, null);
      });
    });

    bind("btn-teach-refresh-qr", "click", () => {
      if (state.teach.wordData) {
        const ctx = state.teach.wordData.needs_reteach ? "reteach" : "teaching";
        startPaperSession("teach", state.teach.wordData, ctx, handleTeachPaperEvaluated);
      }
    });
    bind("teach-file-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("teach", file, handleTeachPaperEvaluated);
      e.target.value = "";
    });
    bind("teach-camera-input", "change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadPaperPhotoFromDesktop("teach", file, handleTeachPaperEvaluated);
      e.target.value = "";
    });
    bind("btn-teach-take-photo", "click", (e) => {
      if (canUseInAppCamera()) {
        e.preventDefault();
        openInAppCamera("teach", "teach-camera-input", handleTeachPaperEvaluated);
      }
    });

    bind("btn-teach-next-word", "click", completeCurrentLessonWordAndAdvance);

    // Ladder & Drawer controls
    bind("ladder-search-input", "input", renderLadder);
    bind("btn-refresh-words", "click", () => loadWords());
    bind("btn-close-drawer", "click", closeWordDrawer);
    bind("drawer-backdrop", "click", closeWordDrawer);

    bind("btn-drawer-speak", "click", () => speakWord(state.wordsById[state.drawerWordId], false));
    bind("btn-drawer-slow", "click", () => speakWord(state.wordsById[state.drawerWordId], true));
    bind("btn-drawer-teach", "click", () => {
      const wid = state.drawerWordId;
      closeWordDrawer();
      if (wid) openSingleWordInTeach(wid);
    });
    bind("btn-drawer-speak-mnemonic", "click", () => {
      const w = state.wordsById[state.drawerWordId];
      if (w) speakMnemonic(w, el("drawer-mnemonic-card"));
    });
    bind("btn-drawer-save-mnemonic", "click", async () => {
      if (!state.drawerWordId) return;
      const ok = await saveCustomMnemonic(
        state.drawerWordId,
        el("drawer-mnemonic-input").value.trim(),
        el("drawer-mnemonic-status")
      );
      if (ok) openWordDrawer(state.drawerWordId);
    });

    // Add Word Modal
    bind("btn-open-add-modal", "click", openAddModal);
    bind("btn-close-add-modal", "click", closeAddModal);
    bind("add-word-modal", "click", (e) => {
      if (e.target === el("add-word-modal")) closeAddModal();
    });
    [el("add-tab-single"), el("add-tab-bulk")].filter(Boolean).forEach((btn) => {
      btn.addEventListener("click", () => {
        const isSingle = btn.dataset.addtab === "single";
        el("add-tab-single").classList.toggle("active", isSingle);
        el("add-tab-bulk").classList.toggle("active", !isSingle);
        el("single-word-form").classList.toggle("hidden", !isSingle);
        el("bulk-word-form").classList.toggle("hidden", isSingle);
      });
    });
    bind("single-word-form", "submit", submitSingleWord);
    bind("bulk-word-form", "submit", submitBulkWords);

    // Full-Screen Voice Focus Overlay controls
    bind("btn-voice-focus-done", "click", () => stopVoiceRecording(false));
    bind("btn-voice-focus-cancel", "click", () => stopVoiceRecording(true));

    // Level-Up / Breakthrough Overlay (auto-advances straight to next word!)
    bind("btn-close-levelup", "click", closeCelebrationModal);
    bind("levelup-overlay", "click", (e) => {
      if (e.target === el("levelup-overlay")) closeCelebrationModal();
    });

    // Escape key closes overlays/drawers/settings
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        stopVoiceRecording(true);
        toggleSettingsPopover(false);
        toggleProfilePopover(false);
        closeCelebrationModal();
        closeParentGateModal();
        closeTreasureModal();
        closeAddProfileModal();
        closeAddModal();
        closeWordDrawer();
      }
    });
  }

  async function init() {
    try {
      if (window.history && typeof window.history.replaceState === "function") {
        window.history.replaceState({ spellingApp: true, view: "home" }, "");
      }
    } catch {
      // ignore
    }
    initVoices();
    initTypingOverridePref();
    try {
      initResponsiveQrDetails();
    } catch (err) {
      console.error("initResponsiveQrDetails error:", err);
    }
    try {
      wireEvents();
    } catch (err) {
      console.error("wireEvents error:", err);
    }
    if (isStandaloneMode() && typeof window.LocalApiAdapter.init === "function") {
      await window.LocalApiAdapter.init();
    }
    await loadBootstrap();
    await loadProfiles();
    await Promise.all([loadWords(), loadHome()]);
    updateByokWelcomeBanner();
    syncModeToggleGroupVisibility();
    showView("home", { fromPopstate: true });
  }

  init().catch((err) => {
    console.error("Spelling Studio init error:", err);
    showView("home");
  });
})();
