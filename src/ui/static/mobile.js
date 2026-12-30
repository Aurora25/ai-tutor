(() => {
  const el = (id) => document.getElementById(id);
  const pathParts = window.location.pathname.split("/").filter(Boolean);
  const token = decodeURIComponent(pathParts[pathParts.length - 1] || "");

  let preparedBlob = null;
  let preparedMime = "image/jpeg";

  const params = new URLSearchParams(window.location.search);
  const rawZoom = Number(params.get("zoom"));
  const defaultZoom = Number.isFinite(rawZoom) && rawZoom >= 1 && rawZoom <= 3 ? Math.round(rawZoom) : 2;
  const cameraState = {
    stream: null,
    track: null,
    desiredZoom: defaultZoom,
    digitalZoomFactor: 1,
  };

  function canUseInAppCamera() {
    return Boolean(
      window.isSecureContext &&
        navigator.mediaDevices &&
        typeof navigator.mediaDevices.getUserMedia === "function"
    );
  }

  function stopInAppCamera() {
    if (cameraState.stream) {
      cameraState.stream.getTracks().forEach((t) => {
        try {
          t.stop();
        } catch {
          // ignore
        }
      });
    }
    cameraState.stream = null;
    cameraState.track = null;
    cameraState.digitalZoomFactor = 1;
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
    const zoom = Math.max(1, Math.min(3, Number(desiredZoom) || defaultZoom));
    cameraState.desiredZoom = zoom;
    const pills = el("camera-zoom-pills");
    if (pills) {
      pills.querySelectorAll(".camera-zoom-pill").forEach((btn) => {
        btn.classList.toggle("active", Number(btn.dataset.zoom) === zoom);
      });
    }

    const track = cameraState.track;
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
    if (!usedHardware) digitalFactor = zoom;

    cameraState.digitalZoomFactor = digitalFactor;
    if (video) {
      video.style.transform = digitalFactor > 1.01 ? `scale(${digitalFactor.toFixed(2)})` : "";
    }
    const status = el("camera-zoom-status");
    if (status) status.textContent = `🔍 ${zoom}x Zoom`;
  }

  async function openInAppCamera() {
    if (!canUseInAppCamera()) {
      el("camera-input").click();
      return;
    }
    stopInAppCamera();
    const modal = el("camera-viewfinder-modal");
    const video = el("camera-video");
    if (!modal || !video) {
      el("camera-input").click();
      return;
    }
    modal.classList.remove("hidden");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
        audio: false,
      });
      cameraState.stream = stream;
      cameraState.track = stream.getVideoTracks()[0] || null;
      video.srcObject = stream;
      await video.play().catch(() => {});
      await applyCameraZoom(defaultZoom);
    } catch {
      closeInAppCamera();
      el("camera-input").click();
    }
  }

  function captureInAppCameraPhoto() {
    const video = el("camera-video");
    if (!video || !video.videoWidth || !video.videoHeight) return;

    const vw = video.videoWidth;
    const vh = video.videoHeight;
    const cropFactor = Math.max(1, cameraState.digitalZoomFactor || 1);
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

    canvas.toBlob(
      (blob) => {
        closeInAppCamera();
        if (!blob) return;
        let file = blob;
        try {
          file = new File([blob], "paper-photo.jpg", { type: "image/jpeg" });
        } catch {
          // fallback to raw Blob
        }
        handleFileSelected(file);
      },
      "image/jpeg",
      0.9
    );
  }

  function showError(msg) {
    el("mobile-error-card").classList.remove("hidden");
    el("mobile-error-text").textContent = msg;
    el("mobile-main").classList.add("hidden");
  }

  function startTimer(expiresAt) {
    const tick = () => {
      const secs = Math.max(0, Math.floor(expiresAt - Date.now() / 1000));
      const mm = String(Math.floor(secs / 60)).padStart(2, "0");
      const ss = String(secs % 60).padStart(2, "0");
      el("mobile-timer").textContent = secs > 0 ? `${mm}:${ss}` : "Expired";
      if (secs === 0) {
        showError("This QR code has expired. Please scan the fresh QR code on the computer.");
      }
    };
    tick();
    setInterval(tick, 1000);
  }

  async function compressImageIfPossible(file) {
    // Keep uploads fast on home Wi-Fi while preserving crisp pencil strokes (~1600px max edge)
    return new Promise((resolve) => {
      const img = new Image();
      const objUrl = URL.createObjectURL(file);
      img.onload = () => {
        URL.revokeObjectURL(objUrl);
        const maxDim = el("mobile-mode-select").value === "local_ollama" ? 1024 : 1600;
        let { width, height } = img;
        if (width <= maxDim && height <= maxDim && file.size < 2 * 1024 * 1024) {
          resolve({ blob: file, mime: file.type || "image/jpeg" });
          return;
        }
        const scale = Math.min(1, maxDim / Math.max(width, height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(width * scale);
        canvas.height = Math.round(height * scale);
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(
          (blob) => {
            if (blob) {
              resolve({ blob, mime: "image/jpeg" });
            } else {
              resolve({ blob: file, mime: file.type || "image/jpeg" });
            }
          },
          "image/jpeg",
          0.88
        );
      };
      img.onerror = () => {
        URL.revokeObjectURL(objUrl);
        resolve({ blob: file, mime: file.type || "image/jpeg" });
      };
      img.src = objUrl;
    });
  }

  async function handleFileSelected(file) {
    if (!file) return;
    const { blob, mime } = await compressImageIfPossible(file);
    preparedBlob = blob;
    preparedMime = mime;
    el("mobile-preview-img").src = URL.createObjectURL(blob);
    el("preview-wrap").classList.remove("hidden");
    el("mobile-result-card").classList.add("hidden");
  }

  async function uploadPhoto() {
    if (!preparedBlob) return;
    const btn = el("btn-upload-photo");
    btn.disabled = true;
    btn.textContent = "Uploading & Checking Handwriting...";

    try {
      const form = new FormData();
      const ext = preparedMime === "image/png" ? "png" : "jpg";
      form.append("photo", preparedBlob, `paper.${ext}`);
      form.append("mode", el("mobile-mode-select").value);

      const resp = await fetch(`/api/mobile/upload/${encodeURIComponent(token)}`, {
        method: "POST",
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) {
        alert(data.error || "Upload failed. Please try again.");
        return;
      }

      const sub = data.submission;
      const ev = sub.evaluation || {};
      const resultCard = el("mobile-result-card");
      const banner = el("mobile-result-banner");
      resultCard.classList.remove("hidden");

      if (ev.image_quality && ev.image_quality !== "clear") {
        banner.className = "feedback-hero warn";
        banner.textContent = ev.encouraging_feedback || "Photo was unclear — please snap one more photo.";
        el("mobile-result-sub").textContent = `Detected issue: ${ev.image_quality}. Tap 'Take Another Photo' below.`;
      } else {
        banner.className = "feedback-hero";
        banner.textContent = ev.encouraging_feedback || "Sent! Look at the computer screen for your feedback.";
        el("mobile-result-sub").textContent = "Photo received and graded! Check the computer screen for full details.";
      }
    } catch (err) {
      alert(`Network error while uploading: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Send Photo to Computer";
    }
  }

  async function init() {
    if (!token) {
      showError("Missing QR token in URL.");
      return;
    }

    const [themeResp, sessResp] = await Promise.all([
      fetch("/api/theme"),
      fetch(`/api/mobile/session/${encodeURIComponent(token)}`),
    ]);

    if (themeResp.ok) {
      const theme = await themeResp.json();
      const t = theme.tokens || {};
      const root = document.documentElement.style;
      if (t.background_primary) root.setProperty("--bg-primary", t.background_primary);
      if (t.background_surface) root.setProperty("--bg-surface", t.background_surface);
      if (t.accent_primary) root.setProperty("--accent-primary", t.accent_primary);
    }

    const data = await sessResp.json();
    if (!sessResp.ok) {
      showError(data.error || "This QR session is not valid.");
      return;
    }

    const ex = data.session.exercise || {};
    el("mobile-prompt").textContent = ex.prompt_text || "Photograph handwritten work";
    el("mobile-hint").textContent = ex.paper_layout_hint || "Make sure the full answer is visible and well-lit.";
    el("mobile-mode-select").value = (data.evaluator && data.evaluator.default_mode) || "mock";
    el("mobile-main").classList.remove("hidden");
    startTimer(data.session.expires_at);

    el("btn-mobile-take-photo").addEventListener("click", (e) => {
      if (canUseInAppCamera()) {
        e.preventDefault();
        openInAppCamera();
      }
    });
    el("btn-camera-close").addEventListener("click", closeInAppCamera);
    el("btn-camera-shutter").addEventListener("click", captureInAppCameraPhoto);
    el("btn-camera-native-fallback").addEventListener("click", () => {
      closeInAppCamera();
      el("camera-input").click();
    });
    el("camera-zoom-pills").querySelectorAll(".camera-zoom-pill").forEach((btn) => {
      btn.addEventListener("click", () => applyCameraZoom(Number(btn.dataset.zoom)));
    });

    el("camera-input").addEventListener("change", (e) => {
      if (e.target.files && e.target.files[0]) handleFileSelected(e.target.files[0]);
    });
    el("gallery-input").addEventListener("change", (e) => {
      if (e.target.files && e.target.files[0]) handleFileSelected(e.target.files[0]);
    });
    el("btn-upload-photo").addEventListener("click", uploadPhoto);
    el("btn-retake").addEventListener("click", () => {
      el("preview-wrap").classList.add("hidden");
      el("mobile-result-card").classList.add("hidden");
      el("camera-input").value = "";
      el("gallery-input").value = "";
      if (canUseInAppCamera()) {
        openInAppCamera();
      } else {
        el("camera-input").click();
      }
    });
  }

  init().catch((err) => showError(`Connection error: ${err.message}`));
})();
