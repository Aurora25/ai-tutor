(() => {
  const state = {
    exercises: [],
    currentExercise: null,
    session: null,
    latestSubmission: null,
    eventSource: null,
    countdownTimer: null,
    evaluatorInfo: null,
    customMode: false,
  };

  const el = (id) => document.getElementById(id);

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
    el("pill-theme").textContent = `Theme: ${theme.theme_id}`;
  }

  function speakText(text) {
    if (!text || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 0.92;
    window.speechSynthesis.speak(utter);
  }

  function renderExerciseCard(ex) {
    state.currentExercise = ex;
    el("ex-skill-badge").textContent = `${(ex.subject || "custom").toUpperCase()} · ${ex.skill_title || ex.skill_id}`;
    el("ex-prompt-text").textContent = ex.prompt_text || "";
    el("ex-layout-hint").textContent = ex.paper_layout_hint ? `Paper hint: ${ex.paper_layout_hint}` : "";

    const watchRow = el("ex-watch-row");
    watchRow.innerHTML = "";
    const watch = (ex.handwriting_focus && ex.handwriting_focus.watch_reversals) || [];
    if (watch.length) {
      const label = document.createElement("span");
      label.className = "pill warn";
      label.textContent = `Watch reversals: ${watch.join(", ")}`;
      watchRow.appendChild(label);
    }
    if (ex.difficulty) {
      const diff = document.createElement("span");
      diff.className = "pill";
      diff.textContent = `Difficulty: ${ex.difficulty}`;
      watchRow.appendChild(diff);
    }
  }

  function setStatusBanner(status, message) {
    const banner = el("session-status-banner");
    banner.className = "status-banner";
    const classMap = {
      waiting: "status-waiting",
      mobile_connected: "status-connected",
      evaluating: "status-evaluating",
      completed: "status-completed",
      rescan_needed: "status-rescan",
      expired: "status-rescan",
    };
    banner.classList.add(classMap[status] || "status-waiting");
    el("session-status-text").textContent = message;
  }

  function startCountdown(expiresAtEpoch) {
    if (state.countdownTimer) clearInterval(state.countdownTimer);
    const tick = () => {
      const secs = Math.max(0, Math.floor(expiresAtEpoch - Date.now() / 1000));
      const mm = String(Math.floor(secs / 60)).padStart(2, "0");
      const ss = String(secs % 60).padStart(2, "0");
      const pill = el("qr-countdown");
      pill.textContent = secs > 0 ? `Expires in ${mm}:${ss}` : "QR Expired";
      pill.className = secs > 60 ? "pill" : secs > 0 ? "pill warn" : "pill danger";
      if (secs === 0) {
        setStatusBanner("expired", "QR code expired — click Refresh QR for a new code.");
        clearInterval(state.countdownTimer);
      }
    };
    tick();
    state.countdownTimer = setInterval(tick, 1000);
  }

  function connectSSE(sessionId) {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    const es = new EventSource(`/api/qr/sessions/${encodeURIComponent(sessionId)}/events`);
    state.eventSource = es;

    es.addEventListener("CONNECTED", () => {
      el("sse-indicator").textContent = "SSE: live";
    });

    es.addEventListener("SESSION_OPENED_ON_MOBILE", () => {
      setStatusBanner("mobile_connected", "Phone connected! Ready to snap a photo of the paper.");
    });

    es.addEventListener("PHOTO_UPLOADED", () => {
      setStatusBanner("evaluating", "Photo received! Evaluating handwriting with Vision AI...");
    });

    es.addEventListener("SET_EVALUATED", (evt) => {
      const parsed = JSON.parse(evt.data);
      const sub = parsed.payload && parsed.payload.submission;
      if (sub) {
        renderSubmission(sub);
        loadHistory();
      }
      setStatusBanner("completed", "Evaluation complete! You can snap another photo or pick a new prompt.");
    });

    es.addEventListener("RESCAN_REQUIRED", (evt) => {
      const parsed = JSON.parse(evt.data);
      const sub = parsed.payload && parsed.payload.submission;
      if (sub) {
        renderSubmission(sub);
        loadHistory();
      }
      const reason = (parsed.payload && parsed.payload.reason) || "Please retake a clearer photo.";
      setStatusBanner("rescan_needed", `Re-scan needed: ${reason}`);
    });

    es.onerror = () => {
      el("sse-indicator").textContent = "SSE: reconnecting...";
    };
  }

  async function createQRSession() {
    const baseUrl = el("base-url-input").value.trim();
    const payload = { base_url: baseUrl || undefined };

    if (state.customMode) {
      const promptText = el("custom-prompt").value.trim();
      if (!promptText) {
        alert("Please enter a prompt for the custom exercise.");
        return;
      }
      payload.custom_exercise = {
        prompt_text: promptText,
        expected_answer: el("custom-answer").value.trim(),
        watch_reversals: el("custom-reversals").value.trim(),
      };
    } else if (state.currentExercise) {
      payload.exercise_id = state.currentExercise.exercise_id;
    }

    setStatusBanner("waiting", "Generating secure QR session...");
    const resp = await fetch("/api/qr/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setStatusBanner("rescan_needed", data.error || "Failed to create QR session.");
      return;
    }

    state.session = data;
    renderExerciseCard(data.exercise);
    el("qr-svg-container").innerHTML = data.qr_svg;
    el("open-mobile-link").href = data.capture_url;
    setStatusBanner("waiting", "Waiting for phone scan or local photo upload...");
    startCountdown(data.expires_at);
    connectSSE(data.session_id);
  }

  function renderSubmission(sub) {
    state.latestSubmission = sub;
    const ev = sub.evaluation || {};

    el("eval-empty-state").classList.add("hidden");
    el("eval-result-panel").classList.remove("hidden");
    el("btn-request-rescan").classList.remove("hidden");
    el("btn-reevaluate").classList.remove("hidden");

    const hero = el("eval-feedback-hero");
    hero.textContent = ev.encouraging_feedback || "Great effort!";
    const isWarn = ev.image_quality !== "clear" || !ev.is_answer_correct || ev.needs_remediation || !ev.completeness_ok;
    hero.className = isWarn ? "feedback-hero warn" : "feedback-hero";

    el("metric-correct").textContent =
      ev.image_quality !== "clear"
        ? `Re-scan (${ev.image_quality})`
        : ev.is_answer_correct
        ? "Correct"
        : "Needs Review";
    el("metric-correct").style.color =
      ev.image_quality === "clear" && ev.is_answer_correct ? "var(--success-color)" : "var(--warning-color)";

    el("metric-complete").textContent = ev.completeness_ok ? "Complete" : "Missing Parts";
    el("metric-complete").style.color = ev.completeness_ok ? "var(--success-color)" : "var(--warning-color)";

    const neatPct = Math.round((ev.neatness_score || 0) * 100);
    el("metric-neatness").textContent = `${neatPct}%`;

    const durSuffix = sub.duration_ms ? ` · ${(sub.duration_ms / 1000).toFixed(1)}s` : "";
    el("eval-model-pill").textContent = `${sub.evaluator_mode.toUpperCase()} · ${sub.model_name}${durSuffix}`;
    el("eval-photo").src = sub.image_url;
    el("eval-transcription").textContent = ev.transcribed_work || "(none transcribed)";
    el("eval-parent-notes").textContent = ev.parent_notes || "No additional parent notes.";

    // Missing elements
    const missing = ev.missing_elements || [];
    const missingWrap = el("eval-missing-wrap");
    const missingList = el("eval-missing-list");
    missingList.innerHTML = "";
    if (missing.length) {
      missingWrap.classList.remove("hidden");
      missing.forEach((item) => {
        const span = document.createElement("span");
        span.className = "pill warn";
        span.textContent = item;
        missingList.appendChild(span);
      });
    } else {
      missingWrap.classList.add("hidden");
    }

    // Reversals
    const reversals = ev.detected_reversals || [];
    const revWrap = el("eval-reversals-wrap");
    const revList = el("eval-reversals-list");
    revList.innerHTML = "";
    if (reversals.length) {
      revWrap.classList.remove("hidden");
      reversals.forEach((r) => {
        const box = document.createElement("div");
        box.className = "pill danger";
        box.style.borderRadius = "10px";
        box.style.display = "block";
        box.style.padding = "8px 12px";
        const pct = Math.round((r.confidence || 0) * 100);
        box.textContent = `Character '${r.character}' looked like '${r.observed_as}' (${pct}% confidence) — ${r.note || ""}`;
        revList.appendChild(box);
      });
    } else {
      revWrap.classList.add("hidden");
    }

    // Remediation drill card
    const drillCard = el("eval-drill-card");
    const drill = sub.remediation_drill;
    if (ev.needs_remediation && drill) {
      drillCard.classList.remove("hidden");
      el("drill-char-badge").textContent = drill.character || "?";
      el("drill-prompt-text").textContent = drill.prompt_text || "";
      const cuesRow = el("drill-cues-row");
      cuesRow.innerHTML = "";
      (drill.multisensory_cues || []).forEach((cue) => {
        const p = document.createElement("span");
        p.className = "pill warn";
        p.textContent = cue.replace(/_/g, " ");
        cuesRow.appendChild(p);
      });
      el("btn-drill-read-aloud").onclick = () => speakText(drill.read_aloud_text || drill.prompt_text);
    } else {
      drillCard.classList.add("hidden");
    }

    el("eval-raw-json").textContent = JSON.stringify(ev, null, 2);
  }

  function selectedModelOverride() {
    const mode = el("vision-mode-select").value;
    if (mode === "gemini") {
      return el("gemini-model-select").value || undefined;
    }
    if (mode === "local_ollama") {
      return el("ollama-model-select").value || undefined;
    }
    return undefined;
  }

  async function uploadFromDesktop(file) {
    if (!state.session) {
      await createQRSession();
    }
    if (!state.session) return;

    const mode = el("vision-mode-select").value;
    const modelOverride = selectedModelOverride();
    setStatusBanner("evaluating", `Uploading photo & evaluating with ${mode}${modelOverride ? ` (${modelOverride})` : ""}...`);
    const form = new FormData();
    form.append("photo", file);
    form.append("mode", mode);
    if (modelOverride) form.append("model", modelOverride);
    form.append("mock_scenario", el("mock-scenario-select").value);

    const resp = await fetch(`/api/mobile/upload/${encodeURIComponent(state.session.token)}`, {
      method: "POST",
      body: form,
    });
    const data = await resp.json();
    if (!resp.ok) {
      setStatusBanner("rescan_needed", data.error || "Upload/evaluation failed.");
      return;
    }
    renderSubmission(data.submission);
    setStatusBanner("completed", "Evaluation complete!");
    loadHistory();
  }

  async function reevaluateCurrent() {
    if (!state.latestSubmission) return;
    const mode = el("vision-mode-select").value;
    const modelOverride = selectedModelOverride();
    setStatusBanner("evaluating", `Re-evaluating stored photo with ${mode}${modelOverride ? ` (${modelOverride})` : ""}...`);
    const resp = await fetch(
      `/api/submissions/${encodeURIComponent(state.latestSubmission.submission_id)}/reevaluate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode,
          model: modelOverride,
          mock_scenario: el("mock-scenario-select").value,
        }),
      }
    );
    const data = await resp.json();
    if (!resp.ok) {
      setStatusBanner("rescan_needed", data.error || "Re-evaluation failed.");
      return;
    }
    renderSubmission(data.submission);
    setStatusBanner("completed", "Re-evaluation complete!");
    loadHistory();
  }

  async function requestRescan() {
    if (!state.session) return;
    await fetch(`/api/qr/sessions/${encodeURIComponent(state.session.session_id)}/rescan`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "Parent/tutor requested a clearer photo." }),
    });
  }

  async function loadHistory() {
    const resp = await fetch("/api/submissions?limit=12");
    if (!resp.ok) return;
    const data = await resp.json();
    const list = el("history-list");
    list.innerHTML = "";
    const subs = data.submissions || [];
    if (!subs.length) {
      list.innerHTML = '<p class="hint-text">No submissions saved yet.</p>';
      return;
    }
    subs.forEach((sub) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-item";
      const statusText =
        sub.image_quality !== "clear"
          ? `Re-scan (${sub.image_quality})`
          : sub.needs_remediation
          ? `Reversal (${sub.remediation_id || "drill"})`
          : sub.is_answer_correct
          ? "Correct"
          : "Needs Review";
      btn.innerHTML = `
        <img class="history-thumb" src="${sub.image_url}" alt="Thumbnail" />
        <div style="min-width:0; flex:1;">
          <div style="font-weight:700; font-size:0.9rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
            ${sub.exercise_id}
          </div>
          <div style="font-size:0.82rem; color:var(--text-secondary);">
            ${statusText} · ${sub.evaluator_mode}
          </div>
        </div>
      `;
      btn.addEventListener("click", () => {
        if (sub.exercise) renderExerciseCard(sub.exercise);
        renderSubmission(sub);
      });
      list.appendChild(btn);
    });
  }

  async function populateOllamaModelsIfNeeded() {
    const sel = el("ollama-model-select");
    if (sel.options.length > 0) return;
    try {
      const resp = await fetch("/api/ollama/status");
      if (!resp.ok) return;
      const ollama = await resp.json();
      const installed = ollama.installed_models || [];
      const recommended = ollama.recommended_models || ["qwen3-vl:4b", "gemma4:e4b"];
      const seen = new Set();
      installed.forEach((m) => {
        seen.add(m);
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        sel.appendChild(opt);
      });
      recommended.forEach((m) => {
        if (!seen.has(m)) {
          seen.add(m);
          const opt = document.createElement("option");
          opt.value = m;
          opt.textContent = `${m} (not pulled)`;
          sel.appendChild(opt);
        }
      });
    } catch {
      // Ignore if Ollama is unused
    }
  }

  function syncModeControls() {
    const mode = el("vision-mode-select").value;
    el("gemini-model-select").classList.toggle("hidden", mode !== "gemini");
    el("mock-scenario-select").classList.toggle("hidden", mode !== "mock");
    el("ollama-model-select").classList.toggle("hidden", mode !== "local_ollama");
    if (mode === "local_ollama") {
      populateOllamaModelsIfNeeded();
    }
  }

  async function init() {
    const [themeResp, healthResp, exResp] = await Promise.all([
      fetch("/api/theme"),
      fetch("/api/health"),
      fetch("/api/curriculum/exercises"),
    ]);

    if (themeResp.ok) applyTheme(await themeResp.json());

    if (healthResp.ok) {
      const health = await healthResp.json();
      state.evaluatorInfo = health.evaluator;
      const ev = health.evaluator;
      const pill = el("pill-vision");
      if (ev.gemini_configured) {
        pill.textContent = `Gemini Ready (${ev.model_name})`;
        pill.className = "pill ok";
      } else {
        pill.textContent = "Mock Mode (Add GEMINI_API_KEY in .env)";
        pill.className = "pill warn";
      }
      const gemSel = el("gemini-model-select");
      if (ev.model_name && ![...gemSel.options].some((o) => o.value === ev.model_name)) {
        const opt = document.createElement("option");
        opt.value = ev.model_name;
        opt.textContent = ev.model_name;
        gemSel.prepend(opt);
      }
      if (ev.model_name) gemSel.value = ev.model_name;
      el("vision-mode-select").value = ev.default_mode || "mock";
      syncModeControls();
      const baseUrls = health.base_urls || [];
      el("base-url-input").value = baseUrls[0] || window.location.origin;
    }

    if (exResp.ok) {
      const exData = await exResp.json();
      state.exercises = exData.exercises || [];
      const sel = el("exercise-select");
      sel.innerHTML = "";
      state.exercises.forEach((ex) => {
        const opt = document.createElement("option");
        opt.value = ex.exercise_id;
        opt.textContent = `[${ex.subject.toUpperCase()}] ${ex.exercise_id} — ${ex.prompt_text.slice(0, 68)}`;
        sel.appendChild(opt);
      });
      if (state.exercises.length) {
        state.currentExercise = state.exercises[0];
        renderExerciseCard(state.currentExercise);
      }
    }

    // Wire events
    el("exercise-select").addEventListener("change", (e) => {
      const found = state.exercises.find((x) => x.exercise_id === e.target.value);
      if (found) {
        renderExerciseCard(found);
        createQRSession();
      }
    });

    el("toggle-custom-mode").addEventListener("change", (e) => {
      state.customMode = e.target.checked;
      el("curriculum-picker").classList.toggle("hidden", state.customMode);
      el("custom-picker").classList.toggle("hidden", !state.customMode);
    });

    el("btn-create-custom").addEventListener("click", () => createQRSession());
    el("btn-regenerate-qr").addEventListener("click", () => createQRSession());
    el("btn-read-aloud").addEventListener("click", () => {
      if (state.currentExercise) {
        speakText(state.currentExercise.read_aloud_text || state.currentExercise.prompt_text);
      }
    });
    el("btn-copy-link").addEventListener("click", async () => {
      if (!state.session) return;
      try {
        await navigator.clipboard.writeText(state.session.capture_url);
        el("btn-copy-link").textContent = "Copied!";
        setTimeout(() => (el("btn-copy-link").textContent = "Copy Link"), 1500);
      } catch {
        prompt("Copy this mobile capture link:", state.session.capture_url);
      }
    });

    el("vision-mode-select").addEventListener("change", syncModeControls);
    el("desktop-file-input").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) uploadFromDesktop(file);
      e.target.value = "";
    });
    el("btn-reevaluate").addEventListener("click", reevaluateCurrent);
    el("btn-request-rescan").addEventListener("click", requestRescan);
    el("btn-refresh-history").addEventListener("click", loadHistory);

    await createQRSession();
    await loadHistory();
  }

  init().catch((err) => {
    console.error(err);
    setStatusBanner("rescan_needed", `Initialization error: ${err.message}`);
  });
})();
