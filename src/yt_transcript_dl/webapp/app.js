"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  job: null,
  watcher: null,
  settings: null,
  channels: [],
  editingHandle: null,
  lastFinishedJobId: null,
};

// ── HTTP helpers ────────────────────────────────────────────

async function api(path, body) {
  const options = body === undefined
    ? {}
    : {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      };
  const response = await fetch(path, options);
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    /* empty or non-JSON body */
  }
  if (!response.ok) {
    const error = new Error(payload.error || `Request failed (${response.status})`);
    error.payload = payload;
    throw error;
  }
  return payload;
}

function showNotice(element, message, kind = "error") {
  if (!message) {
    element.hidden = true;
    return;
  }
  element.textContent = message;
  element.className = `notice notice-${kind}`;
  element.hidden = false;
}

// ── Tabs ────────────────────────────────────────────────────

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("is-active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("is-active"));
    tab.classList.add("is-active");
    $(`panel-${tab.dataset.tab}`).classList.add("is-active");
    if (tab.dataset.tab === "channels") loadChannels();
  });
});

// ── Log ─────────────────────────────────────────────────────

const logEl = $("log");

function appendLog(entry) {
  const atBottom = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40;
  const line = document.createElement("div");
  line.className = `log-line level-${entry.level || "info"}`;

  const time = document.createElement("span");
  time.className = "log-time";
  time.textContent = entry.time;

  const text = document.createElement("span");
  text.className = "log-text";
  text.textContent = entry.text;

  line.append(time, text);
  logEl.append(line);

  while (logEl.childElementCount > 600) logEl.firstElementChild.remove();
  if (atBottom) logEl.scrollTop = logEl.scrollHeight;
}

function replaceLog(entries) {
  logEl.replaceChildren();
  (entries || []).forEach(appendLog);
  logEl.scrollTop = logEl.scrollHeight;
}

// ── Job rendering ───────────────────────────────────────────

const STATUS_PILLS = {
  running: ["Running", "pill-busy"],
  awaiting_input: ["Waiting for you", "pill-warn"],
  done: ["Done", "pill-ok"],
  stopped: ["Stopped", "pill-warn"],
  error: ["Error", "pill-error"],
};

function renderJob(job) {
  state.job = job;
  const busy = Boolean(job && job.active);

  const [label, pillClass] = job
    ? STATUS_PILLS[job.status] || ["—", "pill-muted"]
    : ["Idle", "pill-muted"];
  $("job-status").textContent = label;
  $("job-status").className = `pill ${pillClass}`;

  $("job-label").textContent = job
    ? `${job.kind === "watch" ? "Watcher" : "Download"} · ${job.label}`
    : "";

  const percent = job && job.total > 0 ? (job.current / job.total) * 100 : 0;
  $("progress-bar").style.width = `${percent}%`;
  $("progress-text").textContent = job && job.total > 0 ? `${job.current} / ${job.total}` : "";

  $("countdown").textContent =
    job && job.countdown > 0 ? `Next request in ${job.countdown}s…` : "";

  if (job && (job.saved || job.skipped || job.failed)) {
    $("job-counts").textContent =
      `${job.saved} saved · ${job.skipped} skipped · ${job.failed} failed`;
  } else if (job && job.message && !job.active) {
    $("job-counts").textContent = job.message;
  } else {
    $("job-counts").textContent = "";
  }

  // A watcher cycle blocks manual downloads outright.
  const watcherRunning = busy && job.kind === "watch";
  $("start-btn").disabled = busy;
  $("start-btn").textContent = watcherRunning
    ? "Blocked — watcher is updating"
    : "Start download";
  $("stop-btn").disabled = !busy || job.kind !== "download";
  $("watch-now").disabled = busy;
  $("watch-stop").disabled = !watcherRunning;
  document.querySelectorAll(".btn-update").forEach((btn) => { btn.disabled = busy; });

  renderPrompt(job);
}

function renderPrompt(job) {
  const prompt = job && job.status === "awaiting_input" ? job.prompt : null;
  if (!prompt) {
    $("prompt").hidden = true;
    return;
  }
  $("prompt-message").textContent = prompt.message;
  $("prompt-count").max = prompt.total;
  $("prompt").hidden = false;
  $("prompt-count").focus();
}

// ── Watcher rendering ───────────────────────────────────────

function formatStamp(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const today = new Date();
  const sameDay = date.toDateString() === today.toDateString();
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return sameDay ? `${time} today` : `${date.toLocaleDateString()} ${time}`;
}

function renderWatcher(watcher) {
  if (!watcher) return;
  state.watcher = watcher;

  const pill = $("watcher-state");
  if (state.job && state.job.active && state.job.kind === "watch") {
    pill.textContent = "Updating now";
    pill.className = "pill pill-busy";
  } else {
    pill.textContent = "Manual";
    pill.className = "pill pill-muted";
  }

  $("w-channels").textContent =
    `${watcher.channelCount} of ${watcher.totalChannels} channel(s)`;
  $("w-last").textContent = formatStamp(watcher.lastRunAt);
  $("w-result").textContent = watcher.lastResult || "—";
}

function renderSettings(settings) {
  if (!settings) return;
  state.settings = settings;

  $("s-sleep").value = settings.sleepBetweenDownloads;
  $("s-check").value = settings.checkLimit;
  $("s-language").value = settings.language;
  $("s-output").textContent = settings.outputDir;
  $("s-config").textContent = settings.configPath;
  $("config-path").textContent = settings.configPath;
  renderCookies(settings.cookies);
}

function renderCookies(cookies) {
  const present = Boolean(cookies && cookies.present);
  $("c-status").textContent = present
    ? `Uploaded — last updated ${new Date(cookies.updated).toLocaleString()}`
    : "None — members-only videos are skipped";
  $("c-upload").textContent = present ? "Replace cookies.txt" : "Upload cookies.txt";
  $("c-remove").hidden = !present;
}

function renderHistory(history) {
  const list = $("url-history");
  list.replaceChildren();
  (history || []).forEach((url) => {
    const option = document.createElement("option");
    option.value = url;
    list.append(option);
  });
}

function applySnapshot(snapshot) {
  renderJob(snapshot.job);
  renderWatcher(snapshot.watcher);
  renderSettings(snapshot.settings);
  renderHistory(snapshot.history);
  replaceLog(snapshot.log);
  if (state.settings && !$("sleep").dataset.touched) {
    $("sleep").value = state.settings.sleepBetweenDownloads;
    $("language").value = state.settings.language;
  }
}

// ── Event stream ────────────────────────────────────────────

let eventSource = null;

function connect() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource("/api/events");

  eventSource.addEventListener("open", () => {
    $("connection").textContent = "Connected";
    $("connection").className = "pill pill-ok";
  });

  eventSource.addEventListener("error", () => {
    $("connection").textContent = "Reconnecting…";
    $("connection").className = "pill pill-warn";
  });

  eventSource.addEventListener("message", (event) => {
    const data = JSON.parse(event.data);
    switch (data.type) {
      case "snapshot":
        applySnapshot(data.state);
        break;
      case "log":
        appendLog(data.entry);
        break;
      case "job":
        renderJob(data.job);
        renderWatcher(state.watcher);
        break;
      case "watcher":
        renderWatcher(data.watcher);
        break;
      case "finished":
        renderJob(data.job);
        onJobFinished(data.job);
        break;
    }
  });
}

function onJobFinished(job) {
  if (!job || job.id === state.lastFinishedJobId) return;
  state.lastFinishedJobId = job.id;
  if (job.status === "done" && job.saved > 0) {
    $("chime").play().catch(() => {
      /* autoplay blocked until the page is interacted with */
    });
  }
  loadChannels();
}

// ── Download form ───────────────────────────────────────────

["sleep", "language"].forEach((id) => {
  $(id).addEventListener("input", () => { $(id).dataset.touched = "1"; });
});

$("download-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showNotice($("download-error"), "");

  const payload = {
    url: $("url").value.trim(),
    language: $("language").value.trim(),
    limit: $("limit").value.trim() || null,
    start: $("start").value.trim() || 1,
    sleep: $("sleep").value.trim(),
    skipExisting: $("skipExisting").checked,
  };

  try {
    const result = await api("/api/download", payload);
    renderJob(result.job);
    logEl.replaceChildren();
  } catch (error) {
    showNotice($("download-error"), error.message);
  }
});

$("stop-btn").addEventListener("click", async () => {
  await api("/api/job/stop", { jobId: state.job ? state.job.id : null });
});

// ── Prompt ──────────────────────────────────────────────────

async function answerPrompt(body) {
  $("prompt").hidden = true;
  await api("/api/job/answer", body);
  $("prompt-count").value = "";
}

$("prompt-ok").addEventListener("click", () => {
  const value = $("prompt-count").value.trim();
  answerPrompt({ count: value === "" ? 0 : Number(value) });
});
$("prompt-all").addEventListener("click", () => answerPrompt({ count: 0 }));
$("prompt-cancel").addEventListener("click", () => answerPrompt({ cancel: true }));
$("prompt-count").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("prompt-ok").click();
  }
});

// ── Watcher controls ────────────────────────────────────────

$("watch-now").addEventListener("click", async () => {
  showNotice($("watcher-error"), "");
  try {
    const result = await api("/api/watcher/run", {});
    renderJob(result.job);
  } catch (error) {
    showNotice($("watcher-error"), error.message);
  }
});

$("watch-stop").addEventListener("click", async () => {
  await api("/api/job/stop", { jobId: state.job ? state.job.id : null });
});

// ── Settings ────────────────────────────────────────────────

$("settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showNotice($("settings-notice"), "");
  try {
    const result = await api("/api/settings", {
      sleepBetweenDownloads: $("s-sleep").value,
      checkLimit: $("s-check").value,
      language: $("s-language").value,
    });
    renderWatcher(result.watcher);
    showNotice($("settings-notice"), "Settings saved.", "ok");
  } catch (error) {
    showNotice($("settings-notice"), error.message);
  }
});

$("reload-config").addEventListener("click", async () => {
  showNotice($("settings-notice"), "");
  try {
    const result = await api("/api/config/reload", {});
    applySnapshot(result.state);
    renderChannels(result.channels);
    showNotice($("settings-notice"), "Reloaded from channels.yaml.", "ok");
  } catch (error) {
    showNotice($("settings-notice"), error.message);
  }
});

$("c-upload").addEventListener("click", () => {
  $("c-file").value = "";
  $("c-file").click();
});

$("c-file").addEventListener("change", async () => {
  const file = $("c-file").files[0];
  if (!file) return;
  showNotice($("cookies-notice"), "");
  try {
    const result = await api("/api/cookies", { text: await file.text() });
    renderCookies(result.cookies);
    showNotice(
      $("cookies-notice"),
      `Saved ${result.cookies.kept} youtube.com cookie(s). You can delete the exported file now.`,
      "ok",
    );
  } catch (error) {
    showNotice($("cookies-notice"), error.message);
  }
});

$("c-remove").addEventListener("click", async () => {
  if (!confirm("Remove the stored YouTube cookies? Members-only videos will be skipped.")) return;
  showNotice($("cookies-notice"), "");
  try {
    const result = await api("/api/cookies/delete", {});
    renderCookies(result.cookies);
    showNotice($("cookies-notice"), "Cookies removed.", "ok");
  } catch (error) {
    showNotice($("cookies-notice"), error.message);
  }
});

// ── Channels ────────────────────────────────────────────────

async function loadChannels() {
  try {
    const result = await api("/api/channels");
    renderChannels(result.channels);
  } catch (error) {
    showNotice($("channel-error"), error.message);
  }
}

function renderChannels(channels) {
  state.channels = channels || [];
  const enabled = state.channels.filter((c) => c.enabled).length;
  $("channel-count").textContent = `${enabled} of ${state.channels.length} enabled`;

  const rows = state.channels.map((channel) => {
    const tr = document.createElement("tr");
    if (!channel.enabled) tr.classList.add("is-off");

    const onCell = document.createElement("td");
    onCell.className = "col-on";
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.checked = channel.enabled;
    toggle.title = channel.enabled ? "Watching" : "Not watching";
    toggle.addEventListener("change", async () => {
      try {
        const result = await api("/api/channels/enabled", {
          handle: channel.handle,
          enabled: toggle.checked,
        });
        renderChannels(result.channels);
      } catch (error) {
        showNotice($("channel-error"), error.message);
        toggle.checked = channel.enabled;
      }
    });
    onCell.append(toggle);

    const handleCell = document.createElement("td");
    handleCell.className = "handle";
    const handleLink = document.createElement("a");
    // Handles are "@name" or "channel/UC…" — both are valid youtube.com paths.
    handleLink.href = `https://www.youtube.com/${channel.handle}`;
    handleLink.target = "_blank";
    handleLink.rel = "noopener";
    handleLink.textContent = channel.handle;
    handleCell.append(handleLink);

    const folderCell = document.createElement("td");
    folderCell.textContent = channel.folder;
    if (!channel.folderExists) {
      const flag = document.createElement("span");
      flag.className = "missing";
      flag.textContent = "no folder yet";
      folderCell.append(flag);
    }

    const countCell = document.createElement("td");
    countCell.className = "col-num";
    countCell.textContent = channel.transcriptCount;

    const actionCell = document.createElement("td");
    actionCell.className = "col-actions";

    const updateBtn = document.createElement("button");
    updateBtn.type = "button";
    updateBtn.className = "btn-link btn-update";
    updateBtn.textContent = "Update";
    updateBtn.title = `Check ${channel.handle} for new videos now`;
    updateBtn.disabled = Boolean(state.job && state.job.active);
    updateBtn.addEventListener("click", async () => {
      showNotice($("channel-error"), "");
      try {
        const result = await api("/api/channels/update", { handle: channel.handle });
        renderJob(result.job);
      } catch (error) {
        showNotice($("channel-error"), error.message);
      }
    });

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn-link";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => startEdit(channel));

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "btn-link is-danger";
    deleteBtn.textContent = "Remove";
    deleteBtn.addEventListener("click", async () => {
      if (!confirm(`Stop watching ${channel.handle}?\n\nDownloaded transcripts are kept.`)) {
        return;
      }
      try {
        const result = await api("/api/channels/delete", { handle: channel.handle });
        renderChannels(result.channels);
      } catch (error) {
        showNotice($("channel-error"), error.message);
      }
    });

    actionCell.append(updateBtn, editBtn, deleteBtn);
    tr.append(onCell, handleCell, folderCell, countCell, actionCell);
    return tr;
  });

  $("channel-rows").replaceChildren(...rows);
}

function startEdit(channel) {
  state.editingHandle = channel.handle;
  $("original-handle").value = channel.handle;
  $("ch-handle").value = channel.handle;
  $("ch-folder").value = channel.folder;
  $("ch-summary").value = channel.summary;
  $("ch-save").textContent = "Save changes";
  $("ch-reset").hidden = false;
  $("ch-handle").focus();
}

function resetChannelForm() {
  state.editingHandle = null;
  $("channel-form").reset();
  $("original-handle").value = "";
  $("ch-save").textContent = "Add channel";
  $("ch-reset").hidden = true;
  showNotice($("channel-error"), "");
}

$("ch-reset").addEventListener("click", resetChannelForm);

$("channel-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showNotice($("channel-error"), "");
  try {
    const result = await api("/api/channels", {
      handle: $("ch-handle").value.trim(),
      folder: $("ch-folder").value.trim(),
      summary: $("ch-summary").value.trim(),
      enabled: true,
      originalHandle: $("original-handle").value || null,
    });
    renderChannels(result.channels);
    resetChannelForm();
  } catch (error) {
    showNotice($("channel-error"), error.message);
  }
});

// ── Boot ────────────────────────────────────────────────────

(async function boot() {
  try {
    applySnapshot(await api("/api/state"));
  } catch (error) {
    showNotice($("download-error"), error.message);
  }
  await loadChannels();
  connect();
})();
