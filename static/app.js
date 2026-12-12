"use strict";

const state = {
  settings: null,
  coords: null, // { lat, lon }
  mediaRecorder: null,
  audioChunks: [],
  isRecording: false,
  previewPrescription: null,
  nearbyPlaces: [],
  nearbyFilter: "all",
  map: null,
  mapLayerGroup: null,
  alertedKeys: new Set(),
  supabase: null,
  session: null,
  authMode: "signin",
  appDataInitialized: false,
};

// ---- Helpers ----
function $(id) {
  return document.getElementById(id);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const USER_KEY_STORAGE = "medguide_user_ai_settings";

function getUserAiConfig() {
  try {
    const raw = localStorage.getItem(USER_KEY_STORAGE);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function saveUserAiConfig(cfg) {
  try {
    localStorage.setItem(USER_KEY_STORAGE, JSON.stringify(cfg));
  } catch {
    // Ignore storage quota errors
  }
}

function maskKeyLocal(key) {
  const k = String(key || "").trim();
  if (!k) return "";
  if (k.length <= 8) return "*".repeat(k.length);
  return `${k.slice(0, 4)}...${k.slice(-4)}`;
}

async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const token = state.session?.access_token;
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const resp = await fetch(url, { ...options, headers });
  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const detail = typeof data === "object" && data?.detail ? data.detail : String(data || resp.statusText);
    throw new Error(detail);
  }
  return data;
}

function showAuthError(message) {
  const el = $("auth-error");
  el.textContent = message || "";
  el.classList.toggle("hidden", !message);
}

function renderAuthState(session) {
  const wasSignedIn = Boolean(state.session?.user);
  const oldUserId = state.session?.user?.id;
  const newUserId = session?.user?.id;
  if (oldUserId && newUserId && oldUserId !== newUserId) {
    state.appDataInitialized = false;
    $("chat-messages").innerHTML = "";
    $("prescriptions-list").innerHTML = "";
    $("records-list")?.replaceChildren();
    $("symptom-history-list").innerHTML = "";
  }
  state.session = session;
  const signedIn = Boolean(session?.user);
  $("auth-screen").classList.toggle("hidden", signedIn);
  $("account-email").textContent = signedIn ? session.user.email || "Signed in" : "";
  $("auth-signout").classList.toggle("hidden", !signedIn);
  document.querySelectorAll(".app-shell > :not(#auth-screen)").forEach((el) => el.classList.toggle("hidden", !signedIn));
  if (!signedIn) {
    $("auth-password").value = "";
    showAuthError("");
  } else if (!wasSignedIn && !state.appDataInitialized) {
    bootAppData();
  }
}

async function initAuth() {
  const config = await fetch("/api/config").then((r) => r.json());
  if (!window.supabase?.createClient) throw new Error("Supabase client did not load. Check your internet connection.");
  state.supabase = window.supabase.createClient(config.supabase_url, config.supabase_publishable_key, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
  });
  const { data, error } = await state.supabase.auth.getSession();
  if (error) throw error;
  renderAuthState(data.session);
  state.supabase.auth.onAuthStateChange((_event, session) => renderAuthState(session));

  $("auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    showAuthError("");
    const button = $("auth-submit");
    button.disabled = true;
    try {
      const email = $("auth-email").value.trim();
      const password = $("auth-password").value;
      const result = state.authMode === "signup"
        ? await state.supabase.auth.signUp({ email, password })
        : await state.supabase.auth.signInWithPassword({ email, password });
      if (result.error) throw result.error;
      if (state.authMode === "signup" && !result.data.session) {
        showAuthError("Account created. Check your email to confirm it, then sign in.");
      }
    } catch (error) {
      showAuthError(error.message || "Could not sign in.");
    } finally {
      button.disabled = false;
    }
  });

  $("auth-mode-toggle").addEventListener("click", () => {
    state.authMode = state.authMode === "signin" ? "signup" : "signin";
    $("auth-submit").textContent = state.authMode === "signup" ? "Create account" : "Sign in";
    $("auth-mode-toggle").textContent = state.authMode === "signup" ? "I already have an account" : "Create an account";
    $("auth-password").autocomplete = state.authMode === "signup" ? "new-password" : "current-password";
    showAuthError("");
  });

  $("auth-signout").addEventListener("click", async () => {
    await state.supabase.auth.signOut();
  });
}

function todayIso() {
  const d = new Date();
  const offset = d.getTimezoneOffset();
  const local = new Date(d.getTime() - offset * 60000);
  return local.toISOString().slice(0, 10);
}

function formatMealLabel(meal) {
  const map = {
    before_food: "Before food",
    after_food: "After food",
    with_food: "With food",
    empty_stomach: "Empty stomach",
    bedtime: "At bedtime",
    anytime: "Anytime",
  };
  return map[meal] || meal;
}

function renderLabelReview(review, container) {
  if (!container) return;
  if (!review) {
    container.classList.add("hidden");
    container.innerHTML = "";
    return;
  }

  const medicationSections = (review.medications || []).map((item) => {
    let detail;
    if (item.status === "label_section_found") {
      detail = `
        <p class="muted small">${escapeHtml(item.message)}</p>
        <div class="label-text">${escapeHtml(item.interaction_section)}</div>`;
    } else {
      detail = `<p class="muted small">${escapeHtml(item.message)}</p>`;
    }
    return `
      <div class="label-medication">
        <strong>${escapeHtml(item.medication)}</strong>
        ${item.label_name ? `<span class="muted small"> — matched label: ${escapeHtml(item.label_name)}</span>` : ""}
        ${detail}
        ${item.source_url ? `<a class="small" href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener">View openFDA source ↗</a>` : ""}
      </div>`;
  }).join("");

  container.classList.remove("hidden");
  container.innerHTML = `
    <strong>openFDA label review — informational only</strong>
    <p class="muted small">${escapeHtml(review.scope || "Label text only; not a comprehensive or pairwise drug-interaction check. A missing result does not mean a combination is safe.")}</p>
    ${medicationSections || `<p class="muted small">No medication labels were checked.</p>`}
    <p class="muted small"><strong>This does not confirm or rule out an interaction between your prescribed medicines.</strong> Ask your doctor or pharmacist about combinations.</p>`;
}

function playChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    [523.25, 659.25, 783.99].forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.08, ctx.currentTime + idx * 0.14);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + idx * 0.14 + 0.35);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(ctx.currentTime + idx * 0.14);
      osc.stop(ctx.currentTime + idx * 0.14 + 0.36);
    });
  } catch {
    // Ignore audio context restrictions
  }
}

function speakText(text, langCode = "en-US") {
  if (!("speechSynthesis" in window) || !text) return;
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    const voices = window.speechSynthesis.getVoices();
    const cleanLang = (langCode || "en-US").toLowerCase();
    const shortLang = cleanLang.split("-")[0];
    const match =
      voices.find((v) => v.lang.toLowerCase() === cleanLang) ||
      voices.find((v) => v.lang.toLowerCase().startsWith(shortLang));
    if (match) {
      utter.voice = match;
      utter.lang = match.lang;
    } else if (langCode && langCode !== "auto") {
      utter.lang = langCode;
    }
    utter.rate = 1.0;
    window.speechSynthesis.speak(utter);
  } catch {
    // Ignore TTS failures on unsupported browsers
  }
}

// ---- Navigation ----
function switchTab(tabName) {
  sessionStorage.setItem("medguide_active_tab", tabName);
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  if (tabName === "nearby" && state.map) {
    setTimeout(() => state.map.invalidateSize(), 150);
  }
}

function initTabs() {
  const savedTab = sessionStorage.getItem("medguide_active_tab");
  if (savedTab && document.querySelector(`.nav-tab[data-tab="${savedTab}"]`)) {
    switchTab(savedTab);
  }
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll(".subtab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.subtab;
      document.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b.dataset.subtab === target));
      document.querySelectorAll(".subtab-panel").forEach((p) => p.classList.toggle("active", p.id === `subtab-${target}`));
    });
  });
}

// ---- Settings ----
async function loadSettings() {
  const s = await apiFetch("/api/settings");
  state.settings = { ...s };
  const selector = $("ai-provider-select");
  const available = new Set(s.available_providers || ["auto", "gemini", "openai"]);
  [...selector.options].forEach((option) => { option.hidden = !available.has(option.value); });
  selector.value = available.has(s.ai_provider) ? s.ai_provider : "auto";
  $("sponsor-prune-status").textContent = s.prune_configured ? "Prune Gateway configured · selectable in AI route" : "Set PRUNE_API_KEY on the server to enable the medical prompt security gateway";
  $("sponsor-featherless-status").textContent = s.featherless_configured ? "Featherless configured · open model route selectable in AI route" : "Set FEATHERLESS_API_KEY on the server to enable open-source model inference";
  $("sponsor-gnani-status").textContent = s.gnani_configured ? "GNANI credentials and REST endpoints configured" : s.gnani_token_present ? "GNANI token saved; access key, certificate, and approved upload/status endpoints still needed" : "GNANI token, access key, certificate, and approved endpoints needed";
  const cyberwaveStatus = $("sponsor-cyberwave-status");
  cyberwaveStatus.textContent = "Checking Cyberwave workspace API…";
  apiFetch("/api/cyberwave/status")
    .then((result) => {
      cyberwaveStatus.textContent = result.message;
      if (result.assets_count !== undefined) cyberwaveStatus.textContent += ` ${result.assets_count} assets available.`;
    })
    .catch(() => { cyberwaveStatus.textContent = "Cyberwave API status unavailable."; });
  if (!selector.dataset.bound) {
    selector.dataset.bound = "true";
    selector.addEventListener("change", async () => {
      selector.disabled = true;
      try {
        const result = await apiFetch("/api/settings", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ai_provider: selector.value }),
        });
        state.settings = { ...state.settings, ...result };
      } catch (error) {
        alert(`Could not change AI route: ${error.message}`);
        selector.value = state.settings.ai_provider;
      } finally { selector.disabled = false; }
    });
  }
}

function showSettingsFeedback(msg, isOk) {
  const box = $("settings-feedback");
  box.textContent = msg;
  box.className = `feedback ${isOk ? "ok" : "err"}`;
  box.classList.remove("hidden");
}

function initSettingsModal() {
  // Provider and API key are configured on the backend; no modal needed.
  return;
  const modal = $("settings-modal");
  const open = () => {
    $("settings-feedback").classList.add("hidden");
    $("set-gemini-key").value = "";
    $("set-openai-key").value = "";
    modal.showModal();
  };
  $("btn-open-settings").addEventListener("click", open);
  $("btn-banner-settings").addEventListener("click", open);
  $("btn-close-settings").addEventListener("click", () => modal.close());
  $("btn-cancel-settings").addEventListener("click", () => modal.close());

  $("btn-clear-keys").addEventListener("click", async () => {
    saveUserAiConfig({ ai_provider: $("set-provider").value });
    if (!state.settings?.ephemeral_storage) {
      await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ gemini_api_key: "", openai_api_key: "" }),
      });
    }
    $("set-gemini-key").value = "";
    $("set-openai-key").value = "";
    await loadSettings();
    showSettingsFeedback("Saved API keys cleared.", true);
  });

  $("form-settings").addEventListener("submit", async (e) => {
    e.preventDefault();
    const existing = getUserAiConfig();
    const gKey = $("set-gemini-key").value.trim();
    const oKey = $("set-openai-key").value.trim();
    const nextCfg = {
      ...existing,
      ai_provider: $("set-provider").value,
      gemini_model: $("set-gemini-model").value.trim() || "gemini-2.5-flash",
      openai_model: $("set-openai-model").value.trim() || "gpt-4o-mini",
    };
    if (gKey) nextCfg.gemini_api_key = gKey;
    if (oKey) nextCfg.openai_api_key = oKey;
    saveUserAiConfig(nextCfg);

    const payload = {
      ai_provider: nextCfg.ai_provider,
      gemini_model: nextCfg.gemini_model,
      openai_model: nextCfg.openai_model,
    };
    if (!state.settings?.ephemeral_storage) {
      if (gKey) payload.gemini_api_key = gKey;
      if (oKey) payload.openai_api_key = oKey;
    }

    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadSettings();
      showSettingsFeedback("Your API settings have been saved in your browser.", true);
    } catch (err) {
      showSettingsFeedback(err.message, false);
    }
  });

  $("btn-test-gemini").addEventListener("click", async () => {
    showSettingsFeedback("Testing Gemini API connection...", true);
    const localCfg = getUserAiConfig();
    try {
      const res = await apiFetch("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: "gemini",
          api_key: $("set-gemini-key").value.trim() || localCfg.gemini_api_key || null,
          model: $("set-gemini-model").value.trim() || null,
        }),
      });
      showSettingsFeedback(res.message, res.ok);
    } catch (err) {
      showSettingsFeedback(err.message, false);
    }
  });

  $("btn-test-openai").addEventListener("click", async () => {
    showSettingsFeedback("Testing OpenAI API connection...", true);
    const localCfg = getUserAiConfig();
    try {
      const res = await apiFetch("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: "openai",
          api_key: $("set-openai-key").value.trim() || localCfg.openai_api_key || null,
          model: $("set-openai-model").value.trim() || null,
        }),
      });
      showSettingsFeedback(res.message, res.ok);
    } catch (err) {
      showSettingsFeedback(err.message, false);
    }
  });
}

// ---- GPS Location ----
function updateGpsUi(lat, lon, label = null) {
  state.coords = { lat, lon };
  $("gps-badge").textContent = "Active";
  $("gps-badge").className = "badge badge-success";
  $("gps-coords-text").textContent = label || `Lat ${lat.toFixed(4)}, Lon ${lon.toFixed(4)}`;
}

function detectGps(autoSearchNearby = false) {
  if (!navigator.geolocation) {
    alert("Geolocation is not supported by your browser. Please search your city/area in the Nearby Care tab.");
    return;
  }
  $("gps-badge").textContent = "Locating...";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const { latitude, longitude } = pos.coords;
      updateGpsUi(latitude, longitude);
      if (autoSearchNearby) {
        fetchAndRenderNearby(latitude, longitude);
      }
    },
    (err) => {
      $("gps-badge").textContent = "Denied";
      $("gps-badge").className = "badge badge-warn";
      $("gps-coords-text").textContent = `Location unavailable (${err.message}). You can search by city/area in Nearby Care.`;
    },
    { enableHighAccuracy: true, timeout: 10000 }
  );
}

// ---- Chat & Multilingual Voice ----
function renderChatMessage(msg) {
  const container = $("chat-messages");
  const empty = container.querySelector(".chat-empty");
  if (empty) empty.remove();

  const div = document.createElement("div");
  div.className = `msg ${msg.role === "user" ? "msg-user" : "msg-assistant"}`;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const who = msg.role === "user" ? "You" : "MedGuide AI";
  const langTag = msg.language_code && msg.language_code !== "auto" ? `• ${escapeHtml(msg.language_code)}` : "";
  meta.innerHTML = `<strong>${who}</strong> <span>${langTag}</span>`;

  if (msg.role === "assistant") {
    const speakBtn = document.createElement("button");
    speakBtn.type = "button";
    speakBtn.className = "btn btn-ghost btn-sm";
    speakBtn.textContent = "🔊 Speak";
    speakBtn.addEventListener("click", () => speakText(msg.content, msg.language_code));
    meta.appendChild(speakBtn);
  }

  const body = document.createElement("div");
  body.className = "msg-body";
  body.textContent = msg.content;

  div.appendChild(meta);
  div.appendChild(body);

  const places = msg.metadata?.nearby_places || msg.nearby_places || [];
  if (msg.role === "assistant" && places.length > 0) {
    const placesDiv = document.createElement("div");
    placesDiv.className = "msg-places";
    places.slice(0, 4).forEach((p) => {
      const item = document.createElement("div");
      item.className = "mini-place";
      item.innerHTML = `
        <div>
          <strong>${escapeHtml(p.name)}</strong>
          <span class="badge badge-info">${escapeHtml(p.category)}</span>
          <div class="muted small">${escapeHtml(p.distance_km)} km${p.address ? " • " + escapeHtml(p.address) : ""}</div>
        </div>
        <a class="btn btn-outline btn-sm" href="${escapeHtml(p.directions_url)}" target="_blank" rel="noopener">Directions</a>
      `;
      placesDiv.appendChild(item);
    });
    div.appendChild(placesDiv);
  }

  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
}

async function loadChatHistory() {
  const data = await apiFetch("/api/chat/history");
  const container = $("chat-messages");
  if (!data.messages || data.messages.length === 0) return;
  container.innerHTML = "";
  data.messages.forEach(renderChatMessage);
}

async function sendTextChat(messageText) {
  const text = (messageText ?? $("chat-input").value).trim();
  if (!text) return;
  $("chat-input").value = "";
  renderChatMessage({ role: "user", content: text, language_code: $("voice-lang-select").value });

  const sendBtn = $("btn-send-chat");
  sendBtn.disabled = true;
  sendBtn.textContent = "...";
  try {
    const res = await apiFetch("/api/chat/message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        latitude: state.coords?.lat ?? null,
        longitude: state.coords?.lon ?? null,
        preferred_language: $("voice-lang-select").value,
      }),
    });
    renderChatMessage({
      role: "assistant",
      content: res.reply_text,
      language_code: res.detected_language,
      nearby_places: res.nearby_places,
    });
    if ($("toggle-auto-speak")?.checked) {
      speakText(res.reply_text, res.detected_language);
    }
  } catch (err) {
    renderChatMessage({ role: "assistant", content: `Error: ${err.message}`, language_code: "en-US" });
  } finally {
    sendBtn.disabled = false;
    sendBtn.textContent = "Send";
  }
}

async function sendVoiceAudio(blob) {
  const voiceBar = $("voice-status-bar");
  voiceBar.classList.remove("hidden");
  $("voice-status-text").textContent = "Processing voice in your language...";

  const form = new FormData();
  const audioExt = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
  form.append("audio", blob, `voice.${audioExt}`);
  if (state.coords) {
    form.append("latitude", String(state.coords.lat));
    form.append("longitude", String(state.coords.lon));
  }
  form.append("preferred_language", $("voice-lang-select").value);

  try {
    const res = await apiFetch("/api/chat/voice", { method: "POST", body: form });
    renderChatMessage({
      role: "user",
      content: `🎙️ ${res.transcript}`,
      language_code: res.detected_language,
    });
    renderChatMessage({
      role: "assistant",
      content: res.reply_text,
      language_code: res.detected_language,
      nearby_places: res.nearby_places,
    });
    if ($("toggle-auto-speak")?.checked) {
      speakText(res.reply_text, res.detected_language);
    }
  } catch (err) {
    renderChatMessage({ role: "assistant", content: `Voice Error: ${err.message}`, language_code: "en-US" });
  } finally {
    voiceBar.classList.add("hidden");
  }
}

async function toggleVoiceRecording() {
  const micBtn = $("btn-voice-record");
  const micLabel = $("mic-label");
  const voiceBar = $("voice-status-bar");

  if (state.isRecording && state.mediaRecorder) {
    state.mediaRecorder.stop();
    state.isRecording = false;
    micBtn.classList.remove("recording");
    micLabel.textContent = "Speak";
    return;
  }

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    alert("Microphone recording is not supported in this browser.");
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const supportedMime = ["audio/ogg;codecs=opus", "audio/ogg", "audio/mp4", "audio/webm;codecs=opus", "audio/webm"]
      .find((mime) => MediaRecorder.isTypeSupported(mime));
    const preferredMime = supportedMime || "";
    const recorder = new MediaRecorder(stream, { mimeType: preferredMime });
    state.audioChunks = [];
    state.mediaRecorder = recorder;

    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) state.audioChunks.push(ev.data);
    };
    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(state.audioChunks, { type: recorder.mimeType || "audio/webm" });
      if (blob.size > 0) sendVoiceAudio(blob);
    };

    recorder.start();
    state.isRecording = true;
    micBtn.classList.add("recording");
    micLabel.textContent = "Stop";
    voiceBar.classList.remove("hidden");
    $("voice-status-text").textContent = "Listening in any language... click Stop when done.";
  } catch (err) {
    alert(`Microphone access failed: ${err.message}`);
  }
}

function initAssistant() {
  $("btn-send-chat").addEventListener("click", () => sendTextChat());
  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      sendTextChat();
    }
  });
  $("btn-voice-record").addEventListener("click", toggleVoiceRecording);
  $("btn-detect-gps-quick").addEventListener("click", () => detectGps(false));
  if ($("btn-refresh-quick-sched")) $("btn-refresh-quick-sched").addEventListener("click", loadSchedule);
  $("btn-clear-chat").addEventListener("click", async () => {
    await apiFetch("/api/chat/history", { method: "DELETE" });
    $("chat-messages").innerHTML = `
      <div class="chat-empty">
        <p>Chat cleared. Tap <strong>Speak</strong> or type in any language.</p>
      </div>`;
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => sendTextChat(chip.dataset.prompt));
  });
}

// ---- Prescriptions & Daily Schedule ----
async function loadSchedule() {
  const picker = $("schedule-date-picker");
  const targetDate = (picker && picker.value) || todayIso();
  const data = await apiFetch(`/api/schedule?target_date=${encodeURIComponent(targetDate)}`);
  const reminderError = $("reminder-error");
  if (reminderError) reminderError.classList.add("hidden");

  const s = data.summary;
  renderPillboxTwin(data.slots || [], data.date);
  if ($("schedule-stats")) {
    $("schedule-stats").innerHTML = `
    <span class="stat-pill">Total: <strong>${s.total}</strong></span>
    <span class="stat-pill">Due Now: <strong>${s.due_now}</strong></span>
    <span class="stat-pill">Upcoming: <strong>${s.upcoming}</strong></span>
    <span class="stat-pill">Taken: <strong>${s.taken}</strong></span>
    <span class="stat-pill">On time: <strong>${s.on_time || 0}</strong></span>
    <span class="stat-pill">Late: <strong>${s.late || 0}</strong></span>
    <span class="stat-pill">Missed: <strong>${s.missed}</strong></span>
  `;
  }

  const list = $("daily-schedule-list");
  if (!list) return;
  if (!data.slots.length) {
    list.innerHTML = `<p class="muted">No medicines scheduled for ${escapeHtml(data.date)}. Add a doctor's prescription on the right.</p>`;
  } else {
    list.innerHTML = "";
    data.slots.forEach((slot) => {
      const card = document.createElement("div");
      card.className = `dose-card status-${slot.status}`;
      const adherenceLabel = slot.adherence === "on_time" ? "Taken on time" : slot.adherence === "late" ? "Taken late" : "";
      card.innerHTML = `
        <div class="dose-time">${escapeHtml(slot.scheduled_time)}</div>
        <div class="dose-info">
          <div class="row-between">
            <strong>${escapeHtml(slot.name)} ${escapeHtml(slot.dosage)}</strong>
            <span class="badge badge-${escapeHtml(slot.status)}">${escapeHtml(slot.status.replace("_", " "))}</span>
          </div>
          <div class="muted small">
            ${escapeHtml(formatMealLabel(slot.meal_timing))}
            ${slot.instructions ? " • " + escapeHtml(slot.instructions) : ""}
            ${adherenceLabel ? `<span class="adherence-label">${escapeHtml(adherenceLabel)}</span>` : ""}
          </div>
        </div>
        <div class="dose-actions">
          <button class="btn btn-primary btn-sm btn-take" type="button">✓ Taken</button>
          <button class="btn btn-ghost btn-sm btn-skip" type="button">Skip</button>
        </div>
      `;
      card.querySelector(".btn-take").addEventListener("click", () => logDose(slot, "taken"));
      card.querySelector(".btn-skip").addEventListener("click", () => logDose(slot, "skipped"));
      list.appendChild(card);
    });
  }

  // Update Quick Schedule sidebar if viewing today
  if (targetDate === todayIso()) {
    const qList = $("quick-schedule-list");
    if (qList) {
      if (!data.slots.length) {
        qList.innerHTML = `<p class="muted small">No medicines scheduled for today yet.</p>`;
      } else {
        qList.innerHTML = "";
        data.slots.slice(0, 6).forEach((slot) => {
          const item = document.createElement("div");
          item.className = "mini-place";
          item.innerHTML = `
            <div>
              <strong>${escapeHtml(slot.scheduled_time)} — ${escapeHtml(slot.name)}</strong>
              <div class="muted small">${escapeHtml(slot.dosage)} • ${escapeHtml(formatMealLabel(slot.meal_timing))}</div>
            </div>
            <span class="badge badge-${escapeHtml(slot.status)}">${escapeHtml(slot.status.replace("_", " "))}</span>
          `;
          qList.appendChild(item);
        });
      }
    }
    checkDueAlerts(data.slots);
  }
}

function renderPillboxTwin(slots, scheduleDate) {
  const grid = $("pillbox-compartments");
  const stateBadge = $("pillbox-twin-state");
  const dueCount = slots.filter((slot) => slot.status === "due_now").length;
  stateBadge.textContent = dueCount ? `${dueCount} compartment alert${dueCount === 1 ? "" : "s"}` : "Twin synced · " + scheduleDate;
  stateBadge.className = dueCount ? "badge badge-warn" : "badge badge-info";
  if (!slots.length) {
    grid.innerHTML = `<p class="muted small">No dose events to simulate. Add a prescription to populate the virtual pillbox.</p>`;
    return;
  }
  grid.innerHTML = slots.map((slot, index) => {
    const compartment = String(index + 1).padStart(2, "0");
    const visualState = slot.status === "due_now" ? "due" : ["taken", "skipped"].includes(slot.status) ? slot.status : "";
    const alertText = slot.status === "due_now" ? "Alert · dose due" : slot.status.replace("_", " ");
    return `<div class="pillbox-compartment ${visualState}"><strong>Compartment ${compartment} · ${escapeHtml(slot.scheduled_time)}</strong><span>${escapeHtml(slot.name)} ${escapeHtml(slot.dosage || "")}</span><span>${escapeHtml(alertText)}</span></div>`;
  }).join("");
}

async function logDose(slot, status) {
  await apiFetch("/api/schedule/dose", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      medication_id: slot.medication_id,
      scheduled_date: slot.scheduled_date,
      scheduled_time: slot.scheduled_time,
      status,
    }),
  });
  await loadSchedule();
}

function checkDueAlerts(slots) {
  const due = slots.filter((s) => s.status === "due_now");
  const newlyDue = due.filter((s) => {
    const key = `${s.medication_id}_${s.scheduled_date}_${s.scheduled_time}`;
    if (state.alertedKeys.has(key)) return false;
    state.alertedKeys.add(key);
    return true;
  });

  if (newlyDue.length > 0) {
    const names = newlyDue.map((d) => `${d.name} (${d.scheduled_time})`).join(", ");
    $("dose-alert-text").textContent = `⏰ Medicine Due Now: ${names}`;
    $("dose-alert-banner").classList.remove("hidden");
    playChime();
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification("MedGuide AI — Medicine Reminder", { body: `Time to take: ${names}` });
    }
  }
}

async function loadPrescriptions() {
  const data = await apiFetch("/api/prescriptions");
  const list = $("prescriptions-list");
  if (!data.prescriptions.length) {
    list.innerHTML = `<p class="muted">No prescriptions saved yet.</p>`;
    return;
  }
  list.innerHTML = "";
  data.prescriptions.forEach((rx) => {
    const div = document.createElement("div");
    div.className = "rx-card stack";
    const medsHtml = (rx.medications || [])
      .map(
        (m) => `
        <div class="mini-place">
          <div>
            <strong>${escapeHtml(m.name)}</strong> ${escapeHtml(m.dosage)}
            <span class="muted small">• Times: ${escapeHtml((m.times || []).join(", "))} • ${escapeHtml(formatMealLabel(m.meal_timing))}</span>
            ${m.duration_days ? `<span class="muted small">• ${escapeHtml(m.duration_days)} days</span>` : ""}
          </div>
        </div>`
      )
      .join("");

    div.innerHTML = `
      <div class="row-between">
        <div>
          <strong>${escapeHtml(rx.doctor_name || "Doctor Prescription")}</strong>
          ${rx.diagnosis ? ` — <span>${escapeHtml(rx.diagnosis)}</span>` : ""}
          <div class="muted small">Date: ${escapeHtml(rx.prescribed_date)} ${rx.clinic_name ? "• " + escapeHtml(rx.clinic_name) : ""}</div>
        </div>
        <div class="header-controls">
          <span class="badge ${rx.is_active ? "badge-success" : "badge-muted"}">${rx.is_active ? "Active" : "Paused"}</span>
          <button class="btn btn-outline btn-sm btn-toggle-rx" type="button">${rx.is_active ? "Pause" : "Resume"}</button>
          <button class="btn btn-danger btn-sm btn-del-rx" type="button">Delete</button>
        </div>
      </div>
      ${medsHtml}
    `;
    div.querySelector(".btn-toggle-rx").addEventListener("click", async () => {
      await apiFetch(`/api/prescriptions/${rx.id}/active?is_active=${!rx.is_active}`, { method: "PATCH" });
      await loadPrescriptions();
      await loadSchedule();
    });
    div.querySelector(".btn-del-rx").addEventListener("click", async () => {
      await apiFetch(`/api/prescriptions/${rx.id}`, { method: "DELETE" });
      await loadPrescriptions();
      await loadSchedule();
    });
    list.appendChild(div);
  });
}

function showParsedPreview(parsed) {
  state.previewPrescription = parsed;
  renderLabelReview(parsed.label_review, $("preview-label-review"));
  $("preview-doctor").value = parsed.doctor_name || "";
  $("preview-diagnosis").value = parsed.diagnosis || "";
  const container = $("preview-meds-list");
  container.innerHTML = "";

  (parsed.medications || []).forEach((med, idx) => {
    const row = document.createElement("div");
    row.className = "med-row-box stack";
    row.dataset.index = String(idx);
    row.innerHTML = `
      <div class="grid-2">
        <input type="text" class="pm-name" value="${escapeHtml(med.name)}" placeholder="Medicine name" />
        <input type="text" class="pm-dosage" value="${escapeHtml(med.dosage)}" placeholder="Dosage (e.g. 500mg)" />
      </div>
      <div class="grid-2">
        <input type="text" class="pm-times" value="${escapeHtml((med.times || ["08:00"]).join(", "))}" placeholder="Times (08:00, 20:00)" />
        <select class="pm-meal">
          <option value="before_food" ${med.meal_timing === "before_food" ? "selected" : ""}>Before food</option>
          <option value="after_food" ${med.meal_timing === "after_food" ? "selected" : ""}>After food</option>
          <option value="with_food" ${med.meal_timing === "with_food" ? "selected" : ""}>With food</option>
          <option value="empty_stomach" ${med.meal_timing === "empty_stomach" ? "selected" : ""}>Empty stomach</option>
          <option value="bedtime" ${med.meal_timing === "bedtime" ? "selected" : ""}>Bedtime</option>
          <option value="anytime" ${med.meal_timing === "anytime" ? "selected" : ""}>Anytime</option>
        </select>
      </div>
      <div class="grid-2">
        <input type="number" class="pm-days" value="${med.duration_days ?? ""}" placeholder="Duration (days)" />
        <input type="text" class="pm-notes" value="${escapeHtml(med.instructions || "")}" placeholder="Instructions" />
      </div>
    `;
    container.appendChild(row);
  });
  $("rx-preview-box").classList.remove("hidden");
}

function addManualMedRow() {
  const container = $("manual-meds-container");
  if (!container) return;
  const row = document.createElement("div");
  row.className = "med-row-box stack";
  row.innerHTML = `
    <div class="grid-2">
      <input type="text" class="mm-name" placeholder="Medicine Name *" required />
      <input type="text" class="mm-dosage" placeholder="Dosage (e.g. 500mg)" />
    </div>
    <div class="grid-2">
      <input type="text" class="mm-times" value="08:00, 20:00" placeholder="Times (HH:MM comma-separated)" />
      <select class="mm-meal">
        <option value="after_food">After food</option>
        <option value="before_food">Before food</option>
        <option value="with_food">With food</option>
        <option value="empty_stomach">Empty stomach</option>
        <option value="bedtime">At bedtime</option>
        <option value="anytime">Anytime</option>
      </select>
    </div>
    <div class="grid-2">
      <input type="number" class="mm-days" placeholder="Days (optional)" min="1" />
      <input type="text" class="mm-notes" placeholder="Instructions" />
    </div>
  `;
  container.appendChild(row);
}

function initPrescriptions() {
  if ($("schedule-date-picker")) {
    $("schedule-date-picker").value = todayIso();
    $("schedule-date-picker").addEventListener("change", loadSchedule);
  }
  if ($("manual-date")) $("manual-date").value = todayIso();
  if ($("btn-test-chime")) $("btn-test-chime").addEventListener("click", playChime);
  $("btn-dismiss-alert").addEventListener("click", () => $("dose-alert-banner").classList.add("hidden"));

  $("rx-file-input").addEventListener("change", (e) => {
    const f = e.target.files[0];
    $("rx-file-label").textContent = f ? `Selected: ${f.name}` : "Click to select a prescription photo or PDF";
  });

  $("form-upload-rx").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("rx-file-input").files[0];
    if (!file) return;
    const previewOnly = $("rx-preview-first").checked;
    const btn = $("btn-parse-rx-file");
    btn.disabled = true;
    btn.textContent = "Reading...";
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("save", previewOnly ? "false" : "true");
      const res = await apiFetch("/api/prescriptions/upload", { method: "POST", body: form });
      if (res.saved) {
        renderLabelReview(res.label_review, $("label-review-banner"));
        await loadPrescriptions();
        await loadSchedule();
      } else {
        showParsedPreview(res.parsed);
      }
    } catch (err) {
      alert(`Failed to parse prescription: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Scan Prescription";
    }
  });

  $("form-text-rx").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("rx-raw-text").value.trim();
    if (!text) return;
    const previewOnly = $("rx-text-preview-first").checked;
    const btn = $("btn-parse-rx-text");
    btn.disabled = true;
    btn.textContent = "Parsing...";
    try {
      const res = await apiFetch("/api/prescriptions/parse-text", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, save: !previewOnly }),
      });
      if (res.saved) {
        renderLabelReview(res.label_review, $("label-review-banner"));
        $("rx-raw-text").value = "";
        await loadPrescriptions();
        await loadSchedule();
      } else {
        showParsedPreview(res.parsed);
      }
    } catch (err) {
      alert(`Failed to parse text: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Parse Text";
    }
  });

  $("btn-cancel-preview").addEventListener("click", () => {
    $("rx-preview-box").classList.add("hidden");
    state.previewPrescription = null;
  });

  $("btn-save-preview").addEventListener("click", async () => {
    if (!state.previewPrescription) return;
    const meds = [];
    $("preview-meds-list").querySelectorAll(".med-row-box").forEach((row) => {
      const name = row.querySelector(".pm-name").value.trim();
      if (!name) return;
      const times = row
        .querySelector(".pm-times")
        .value.split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const daysVal = row.querySelector(".pm-days").value.trim();
      meds.push({
        name,
        dosage: row.querySelector(".pm-dosage").value.trim(),
        times: times.length ? times : ["08:00"],
        meal_timing: row.querySelector(".pm-meal").value,
        duration_days: daysVal ? Number(daysVal) : null,
        instructions: row.querySelector(".pm-notes").value.trim(),
      });
    });

    try {
      const saved = await apiFetch("/api/prescriptions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          doctor_name: $("preview-doctor").value.trim(),
          clinic_name: state.previewPrescription.clinic_name || "",
          prescribed_date: state.previewPrescription.prescribed_date || todayIso(),
          diagnosis: $("preview-diagnosis").value.trim(),
          notes: state.previewPrescription.notes || "",
          raw_text: state.previewPrescription.raw_text || "",
          medications: meds,
        }),
      });
      renderLabelReview(saved.label_review, $("label-review-banner"));
      $("rx-preview-box").classList.add("hidden");
      state.previewPrescription = null;
      await loadPrescriptions();
      await loadSchedule();
    } catch (err) {
      alert(`Error saving schedule: ${err.message}`);
    }
  });

  addManualMedRow();
  $("btn-add-med-row")?.addEventListener("click", addManualMedRow);
  $("form-manual-rx")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const meds = [];
    $("manual-meds-container").querySelectorAll(".med-row-box").forEach((row) => {
      const name = row.querySelector(".mm-name").value.trim();
      if (!name) return;
      const times = row
        .querySelector(".mm-times")
        .value.split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const daysVal = row.querySelector(".mm-days").value.trim();
      meds.push({
        name,
        dosage: row.querySelector(".mm-dosage").value.trim(),
        times: times.length ? times : ["08:00"],
        meal_timing: row.querySelector(".mm-meal").value,
        duration_days: daysVal ? Number(daysVal) : null,
        instructions: row.querySelector(".mm-notes").value.trim(),
      });
    });
    try {
      const saved = await apiFetch("/api/prescriptions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          doctor_name: $("manual-doctor").value.trim(),
          clinic_name: $("manual-clinic").value.trim(),
          prescribed_date: $("manual-date").value || todayIso(),
          diagnosis: $("manual-diagnosis").value.trim(),
          medications: meds,
        }),
      });
      renderLabelReview(saved.label_review, $("label-review-banner"));
      $("form-manual-rx").reset();
      $("manual-meds-container").innerHTML = "";
      addManualMedRow();
      await loadPrescriptions();
      await loadSchedule();
    } catch (err) {
      alert(err.message);
    }
  });
}

// ---- Symptoms & Medical Records ----
async function loadProfile() {
  if (!$("prof-name")) return;
  const data = await apiFetch("/api/profile");
  const p = data.profile || {};
  $("prof-name").value = p.full_name || "";
  $("prof-age").value = p.age ?? "";
  $("prof-sex").value = p.sex || "";
  $("prof-blood").value = p.blood_group || "";
  $("prof-allergies").value = p.allergies || "";
  $("prof-conditions").value = p.chronic_conditions || "";
  $("prof-emergency").value = p.emergency_contact || "";
}

async function loadRecords(query = "") {
  if (!$("records-list")) return;
  const data = await apiFetch(`/api/records?q=${encodeURIComponent(query)}`);
  const list = $("records-list");
  if (!data.records.length) {
    list.innerHTML = `<p class="muted small">No previous medical records added yet.</p>`;
    return;
  }
  list.innerHTML = "";
  data.records.forEach((rec) => {
    const card = document.createElement("div");
    card.className = "record-card stack";
    card.innerHTML = `
      <div class="row-between">
        <div>
          <strong>${escapeHtml(rec.title)}</strong>
          <span class="badge badge-info">${escapeHtml(rec.record_type)}</span>
          <div class="muted small">${escapeHtml(rec.record_date)}${rec.tags ? " • " + escapeHtml(rec.tags) : ""}</div>
        </div>
        <button class="btn btn-danger btn-sm btn-del-rec" type="button">Delete</button>
      </div>
      <div>${escapeHtml(rec.summary)}</div>
      ${rec.medications_mentioned ? `<div class="muted small">Medicines: ${escapeHtml(rec.medications_mentioned)}</div>` : ""}
    `;
    card.querySelector(".btn-del-rec").addEventListener("click", async () => {
      await apiFetch(`/api/records/${rec.id}`, { method: "DELETE" });
      await loadRecords($("records-search").value);
    });
    list.appendChild(card);
  });
}

async function loadSymptomHistory() {
  const data = await apiFetch("/api/symptoms?limit=10");
  const list = $("symptom-history-list");
  if (!data.symptoms.length) {
    list.innerHTML = `<p class="muted small">No symptom assessments recorded yet.</p>`;
    return;
  }
  list.innerHTML = "";
  data.symptoms.forEach((s) => {
    const div = document.createElement("div");
    div.className = "record-card";
    div.innerHTML = `
      <div class="row-between">
        <strong>${escapeHtml(s.symptoms)}</strong>
        <span class="badge badge-${escapeHtml(s.urgency_level)}">${escapeHtml(s.urgency_level)}</span>
      </div>
      <div class="muted small">${escapeHtml(s.created_at)} • Severity: ${escapeHtml(s.severity)}</div>
      <div class="small mt-1">${escapeHtml(s.ai_recommendation)}</div>
    `;
    list.appendChild(div);
  });
}

function renderSymptomResult(a) {
  const box = $("symptom-result-box");
  box.classList.remove("hidden");
  const recsHtml = (a.recommendations || []).map((r) => `<li>${escapeHtml(r)}</li>`).join("");
  const cautionsHtml = (a.medication_cautions || []).map((c) => `<li>${escapeHtml(c)}</li>`).join("");
  const flagsHtml = (a.red_flags || []).map((f) => `<li>${escapeHtml(f)}</li>`).join("");
  const linkedHtml = (a.related_records || [])
    .map((r) => `<span class="badge badge-info">${escapeHtml(r.title)} (${escapeHtml(r.record_date)})</span>`)
    .join(" ");

  box.innerHTML = `
    <div class="row-between">
      <strong>Assessment</strong>
      <span class="badge badge-${escapeHtml(a.urgency_level)}">Urgency: ${escapeHtml(a.urgency_level)}</span>
    </div>
    <p>${escapeHtml(a.summary)}</p>
    ${linkedHtml ? `<div><strong>Related Past Records:</strong> ${linkedHtml}</div>` : ""}
    ${recsHtml ? `<div><strong>Recommendations:</strong><ul>${recsHtml}</ul></div>` : ""}
    ${cautionsHtml ? `<div><strong>Medication / Allergy Notes:</strong><ul>${cautionsHtml}</ul></div>` : ""}
    ${flagsHtml ? `<div><strong>Seek Urgent Care If:</strong><ul>${flagsHtml}</ul></div>` : ""}
    <p class="muted small">${escapeHtml(a.disclaimer)}</p>
    ${
      a.should_visit_clinic
        ? `<button type="button" id="btn-jump-nearby" class="btn btn-outline btn-sm">📍 Find Nearby Clinics &amp; Hospitals</button>`
        : ""
    }
  `;

  const jumpBtn = $("btn-jump-nearby");
  if (jumpBtn) {
    jumpBtn.addEventListener("click", () => {
      switchTab("nearby");
      if (state.coords) {
        fetchAndRenderNearby(state.coords.lat, state.coords.lon);
      } else {
        detectGps(true);
      }
    });
  }
}

function initRecordsAndSymptoms() {
  if ($("rec-date")) $("rec-date").value = todayIso();

  if ($("form-profile")) {
    $("form-profile").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ageStr = $("prof-age").value.trim();
    await apiFetch("/api/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        full_name: $("prof-name").value.trim(),
        age: ageStr ? Number(ageStr) : null,
        sex: $("prof-sex").value.trim(),
        blood_group: $("prof-blood").value.trim(),
        allergies: $("prof-allergies").value.trim(),
        chronic_conditions: $("prof-conditions").value.trim(),
        emergency_contact: $("prof-emergency").value.trim(),
      }),
    });
    alert("Patient profile saved.");
    });
  }

  if ($("form-add-record")) {
    $("form-add-record").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/records", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        record_date: $("rec-date").value || todayIso(),
        record_type: $("rec-type").value,
        title: $("rec-title").value.trim(),
        summary: $("rec-summary").value.trim(),
        medications_mentioned: $("rec-meds").value.trim(),
        tags: $("rec-tags").value.trim(),
      }),
    });
    $("form-add-record").reset();
    $("rec-date").value = todayIso();
    await loadRecords();
    });
  }

  if ($("records-search")) {
    $("records-search").addEventListener("input", (e) => loadRecords(e.target.value));
  }

  $("form-symptom-check").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btn-check-symptoms");
    btn.disabled = true;
    btn.textContent = "Analyzing...";
    try {
      const res = await apiFetch("/api/symptoms/assess", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symptoms: $("symptom-input").value.trim(),
          severity: $("symptom-severity").value,
          duration_text: $("symptom-duration").value.trim(),
          language_code: "auto",
          save_log: true,
        }),
      });
      renderSymptomResult(res.assessment);
      await loadSymptomHistory();
      if ($("toggle-auto-speak")?.checked) {
        speakText(res.assessment.summary, res.assessment.language_code);
      }
    } catch (err) {
      alert(`Symptom analysis error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Analyze Symptoms & Records";
    }
  });
}

// ---- Nearby Clinics, Hospitals & Medicine Stores (OpenStreetMap) ----
function ensureMap(lat, lon) {
  if (typeof L === "undefined") return;
  if (!state.map) {
    state.map = L.map("nearby-map").setView([lat, lon], 14);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 19,
    }).addTo(state.map);
    state.mapLayerGroup = L.layerGroup().addTo(state.map);
  } else {
    state.map.setView([lat, lon], 14);
  }
}

function placeContactLines(place) {
  const contacts = [
    ["Main phone", place.phone],
    ["Emergency phone", place.emergency_phone],
    ["Receptionist", place.receptionist_phone],
    ["Emergency doctor", place.emergency_doctor_phone],
  ];
  return contacts
    .map(([label, value]) => `${escapeHtml(label)}: ${value ? escapeHtml(value) : "Not listed"}`)
    .join("<br/>");
}

function renderNearbyPlacesList() {
  const container = $("nearby-results-list");
  const filtered = (
    state.nearbyFilter === "all"
      ? state.nearbyPlaces
      : state.nearbyPlaces.filter((p) => p.category === state.nearbyFilter)
  ).slice(0, 5);

  if (state.mapLayerGroup && state.coords && typeof L !== "undefined") {
    state.mapLayerGroup.clearLayers();
    L.circleMarker([state.coords.lat, state.coords.lon], {
      radius: 8,
      color: "#0f172a",
      fillColor: "#0f766e",
      fillOpacity: 1,
    })
      .bindPopup("<strong>Your Location</strong>")
      .addTo(state.mapLayerGroup);

    const colorMap = { hospital: "#dc2626", clinic: "#0d9488", pharmacy: "#2563eb" };
    filtered.forEach((p) => {
      L.circleMarker([p.latitude, p.longitude], {
        radius: 7,
        color: "#ffffff",
        weight: 2,
        fillColor: colorMap[p.category] || "#0284c7",
        fillOpacity: 0.9,
      })
        .bindPopup(`
          <strong>${escapeHtml(p.name)}</strong><br/>
          ${escapeHtml(p.category)} • ${escapeHtml(p.distance_km)} km<br/>
          ${placeContactLines(p)}<br/>
          <span class="muted small">Contact source: ${escapeHtml(p.contact_source || "Not specified")}</span>`)
        .addTo(state.mapLayerGroup);
    });
  }

  if (!filtered.length) {
    container.innerHTML = `<p class="muted">No matching places found in this radius. Try increasing the radius.</p>`;
    return;
  }

  container.innerHTML = "";
  const iconMap = { hospital: "🏥 Hospital", clinic: "🩺 Clinic", pharmacy: "💊 Medicine Store" };
  filtered.forEach((p) => {
    const card = document.createElement("div");
    card.className = "place-card stack";
    card.innerHTML = `
      <div class="row-between">
        <div>
          <strong>${escapeHtml(p.name)}</strong>
          <div class="muted small">${iconMap[p.category] || escapeHtml(p.category)} • <strong>${escapeHtml(p.distance_km)} km</strong></div>
        </div>
        <a class="btn btn-outline btn-sm" href="${escapeHtml(p.directions_url)}" target="_blank" rel="noopener">Directions ↗</a>
      </div>
      ${p.address ? `<div class="small">${escapeHtml(p.address)}</div>` : ""}
      <div class="small place-contacts">
        ${placeContactLines(p)}
        <div class="muted small">Contact source: ${escapeHtml(p.contact_source || "Not specified")}</div>
      </div>
      <div class="muted small">
        ${p.opening_hours ? `🕒 ${escapeHtml(p.opening_hours)}` : ""}
        ${p.emergency === "yes" ? ` • Emergency service listed by source` : ""}
      </div>
    `;
    container.appendChild(card);
  });
}

async function fetchAndRenderNearby(lat, lon) {
  updateGpsUi(lat, lon);
  ensureMap(lat, lon);
  const radius = $("nearby-radius")?.value || "5000";
  $("nearby-results-list").innerHTML = `<p class="muted">Searching OpenStreetMap for nearby clinics, hospitals, and medicine stores...</p>`;
  try {
    const data = await apiFetch(`/api/places/nearby?lat=${lat}&lon=${lon}&radius=${radius}`);
    state.nearbyPlaces = data.places || [];
    renderNearbyPlacesList();
  } catch (err) {
    $("nearby-results-list").innerHTML = `<p class="muted">Could not load places: ${escapeHtml(err.message)}</p>`;
  }
}

function initNearby() {
  $("btn-find-gps").addEventListener("click", () => detectGps(true));
  $("nearby-radius")?.addEventListener("change", () => {
    if (state.coords) fetchAndRenderNearby(state.coords.lat, state.coords.lon);
  });

  document.querySelectorAll(".filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.nearbyFilter = pill.dataset.cat;
      document.querySelectorAll(".filter-pill").forEach((b) => b.classList.toggle("active", b === pill));
      renderNearbyPlacesList();
    });
  });

  $("form-geocode").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("geocode-input").value.trim();
    if (!q) return;
    const candBox = $("geocode-candidates");
    candBox.innerHTML = `<span class="muted small">Searching area...</span>`;
    candBox.classList.remove("hidden");
    try {
      const data = await apiFetch(`/api/places/geocode?q=${encodeURIComponent(q)}`);
      if (!data.results.length) {
        candBox.innerHTML = `<span class="muted small">No matching location found.</span>`;
        return;
      }
      candBox.innerHTML = "";
      data.results.forEach((loc) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip";
        btn.textContent = loc.display_name;
        btn.addEventListener("click", () => {
          candBox.classList.add("hidden");
          updateGpsUi(loc.latitude, loc.longitude, loc.display_name);
          fetchAndRenderNearby(loc.latitude, loc.longitude);
        });
        candBox.appendChild(btn);
      });
    } catch (err) {
      candBox.innerHTML = `<span class="muted small">Area search failed: ${escapeHtml(err.message)}</span>`;
    }
  });
}

// ---- Notifications ----
function initNotifications() {
  const btn = $("btn-enable-alerts");
  if (!btn) return;
  const label = $("alert-status-label");
  if (!("Notification" in window)) {
    label.textContent = "Alerts Unavailable";
    btn.disabled = true;
  } else {
    if (Notification.permission === "granted") {
      label.textContent = "Reminders On";
    } else if (Notification.permission === "denied") {
      label.textContent = "Reminders Blocked";
    }
    btn.addEventListener("click", async () => {
      try {
        const perm = await Notification.requestPermission();
        label.textContent = perm === "granted" ? "Reminders On" : "Reminders Blocked";
        if (perm === "granted") await loadSchedule();
      } catch {
        label.textContent = "Reminders unavailable";
      }
    });
  }

  setInterval(() => {
    if ($("schedule-date-picker") && $("schedule-date-picker").value === todayIso()) {
      loadSchedule().catch((err) => {
        const error = $("reminder-error");
        if (error) {
          error.textContent = `Reminder schedule could not refresh: ${err.message}`;
          error.classList.remove("hidden");
        }
      });
    }
  }, 30000);
}

// ---- Boot ----
async function boot() {
  try {
    await initAuth();
  } catch (err) {
    showAuthError(`Authentication setup failed: ${err.message}`);
    console.error("Auth setup error:", err);
    return;
  }
  if (!state.session) return;
  bootAppData();
}

async function bootAppData() {
  if (state.appDataInitialized) return;
  state.appDataInitialized = true;
  initTabs();
  initSettingsModal();
  initAssistant();
  initPrescriptions();
  initRecordsAndSymptoms();
  initNearby();
  initNotifications();

  try {
    await Promise.all([
      loadSettings(),
      loadChatHistory(),
      loadSchedule(),
      loadPrescriptions(),
      loadProfile(),
      loadRecords(),
      loadSymptomHistory(),
    ]);
  } catch (err) {
    console.error("Boot error:", err);
  }
}

document.addEventListener("DOMContentLoaded", boot);
