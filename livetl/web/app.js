/* Subtitle feed. Segments arrive as deltas and are rewritten in place until the
   server marks them final, so every render is an update, not an append.

   Furigana and rōmaji only exist on finalised segments -- while a sentence is
   still streaming there is nothing reliable to annotate, so it renders plain. */

const feed = document.getElementById("feed");
const empty = document.getElementById("empty");
const jump = document.getElementById("jump");
const dot = document.getElementById("dot");
const stateLabel = document.getElementById("state");
const deviceLabel = document.getElementById("device");

const btnMute = document.getElementById("mute");
const btnJa = document.getElementById("toggleJa");
const btnReading = document.getElementById("reading");
const btnClear = document.getElementById("clear");

const READINGS = [
  { mode: "furigana", glyph: "ふ", label: "Furigana" },
  { mode: "romaji", glyph: "R", label: "Rōmaji" },
  { mode: "none", glyph: "ふ", label: "No reading" },
];

const nodes = new Map(); // segment id -> <article>
let socket = null;
let retry = 500;
let muted = false;
let pinned = true; // following the bottom of the feed

/* ---------- preferences ---------- */

const prefs = {
  get size() { return Number(localStorage.getItem("livetl.size")) || 25; },
  set size(v) {
    const clamped = Math.min(64, Math.max(14, v));
    localStorage.setItem("livetl.size", clamped);
    document.documentElement.style.setProperty("--en-size", clamped + "px");
  },

  get showJa() { return localStorage.getItem("livetl.ja") !== "0"; },
  set showJa(v) {
    localStorage.setItem("livetl.ja", v ? "1" : "0");
    document.body.classList.toggle("hide-ja", !v);
    btnJa.setAttribute("aria-pressed", String(v));
  },

  get reading() { return localStorage.getItem("livetl.reading") || "furigana"; },
  set reading(mode) {
    const entry = READINGS.find((r) => r.mode === mode) || READINGS[0];
    localStorage.setItem("livetl.reading", entry.mode);
    for (const r of READINGS) document.body.classList.toggle("reading-" + r.mode, r === entry);
    btnReading.querySelector(".glyph").textContent = entry.glyph;
    btnReading.querySelector(".label").textContent = entry.label;
    btnReading.classList.toggle("on", entry.mode !== "none");
  },
};

prefs.size = prefs.size;
prefs.showJa = prefs.showJa;
prefs.reading = prefs.reading;

/* ---------- rendering ---------- */

function render(seg) {
  empty.hidden = true;

  let node = nodes.get(seg.id);
  if (!node) {
    node = document.createElement("article");
    node.className = "seg";
    node.dataset.id = seg.id;
    node.innerHTML =
      '<div class="en"></div>' +
      '<div class="ja"><span class="ja-text"></span><div class="romaji"></div></div>';
    feed.appendChild(node);
    nodes.set(seg.id, node);
    trim();
  }

  node.querySelector(".en").textContent = seg.en;
  paintJapanese(node.querySelector(".ja-text"), seg);
  node.querySelector(".romaji").textContent = seg.romaji || "";
  node.classList.toggle("live", !seg.final);

  if (pinned) scrollToEnd();
  else jump.hidden = false;
}

// Built as DOM nodes rather than an HTML string: the transcript is untrusted
// text and must never be parsed as markup.
function paintJapanese(host, seg) {
  host.textContent = "";

  if (!seg.ruby || !seg.ruby.length) {
    host.textContent = seg.ja;
    return;
  }

  for (const [surface, reading] of seg.ruby) {
    if (!reading) {
      host.append(surface);
      continue;
    }
    const ruby = document.createElement("ruby");
    ruby.append(surface);
    const rt = document.createElement("rt");
    rt.textContent = reading;
    ruby.append(rt);
    host.append(ruby);
  }
}

// The DOM only needs what a person could plausibly scroll back to; the full
// record lives on the server and comes down via /export.
function trim(keep = 400) {
  while (nodes.size > keep) {
    const oldest = feed.querySelector(".seg");
    if (!oldest) break;
    nodes.delete(Number(oldest.dataset.id));
    oldest.remove();
  }
}

function scrollToEnd() {
  feed.scrollTop = feed.scrollHeight;
  jump.hidden = true;
}

function clearFeed() {
  nodes.clear();
  feed.querySelectorAll(".seg").forEach((n) => n.remove());
  empty.hidden = false;
  pinned = true;
  jump.hidden = true;
}

function setStatus({ status, detail, device, muted: isMuted }) {
  muted = Boolean(isMuted);
  const shown = muted ? "muted" : status;

  dot.dataset.state = shown;
  stateLabel.textContent =
    { live: "listening", muted: "paused", connecting: "connecting",
      error: "error", starting: "starting" }[shown] || shown;
  deviceLabel.textContent = status === "error" ? detail : device || detail || "—";
  deviceLabel.title = deviceLabel.textContent;

  btnMute.classList.toggle("on", muted);
  btnMute.querySelector(".glyph").textContent = muted ? "▶" : "⏸";
  btnMute.querySelector(".label").textContent = muted ? "Resume" : "Pause";
}

/* ---------- socket ---------- */

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${location.host}/ws`);

  socket.onopen = () => { retry = 500; };

  socket.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "init") {
      clearFeed();
      msg.segments.forEach(render);
      setStatus(msg);
      scrollToEnd();
    } else if (msg.type === "segment") {
      render(msg.segment);
    } else if (msg.type === "status") {
      setStatus(msg);
    } else if (msg.type === "cleared") {
      clearFeed();
    }
  };

  socket.onclose = () => {
    setStatus({ status: "connecting", detail: "reconnecting to the app…", device: null, muted });
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 8000);
  };

  socket.onerror = () => socket.close();
}

function send(payload) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}

/* ---------- interaction ---------- */

feed.addEventListener("scroll", () => {
  pinned = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 120;
  if (pinned) jump.hidden = true;
});

jump.addEventListener("click", () => { pinned = true; scrollToEnd(); });

btnMute.addEventListener("click", () => send({ type: "mute", value: !muted }));
btnJa.addEventListener("click", () => { prefs.showJa = !prefs.showJa; });
btnClear.addEventListener("click", () => send({ type: "clear" }));

btnReading.addEventListener("click", () => {
  const next = (READINGS.findIndex((r) => r.mode === prefs.reading) + 1) % READINGS.length;
  prefs.reading = READINGS[next].mode;
  if (pinned) scrollToEnd(); // line heights changed under us
});

document.getElementById("bigger").addEventListener("click", () => { prefs.size = prefs.size + 2; });
document.getElementById("smaller").addEventListener("click", () => { prefs.size = prefs.size - 2; });

document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea") || e.ctrlKey || e.metaKey || e.altKey) return;
  const key = e.key.toLowerCase();
  if (key === "m") btnMute.click();
  else if (key === "j") btnJa.click();
  else if (key === "r") btnReading.click();
  else if (e.key === "+" || e.key === "=") prefs.size = prefs.size + 2;
  else if (e.key === "-") prefs.size = prefs.size - 2;
  else return;
  e.preventDefault();
});

connect();
