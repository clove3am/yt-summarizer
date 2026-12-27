/**
 * Watch Later Digest - front-end.
 *
 * Summaries live in this browser only (localStorage). The server is stateless:
 * it takes one video id, resolves metadata + transcript with yt-dlp, asks
 * Mistral for a short summary, and returns the finished card record.
 */

import { mergeOrder, normaliseStore, parseVideoIds } from "./lib.js";

const STORAGE_KEY = "yt-summarizer/v1";
const CONCURRENCY = 3;

const el = {
  links: document.getElementById("links"),
  parseHint: document.getElementById("parseHint"),
  submitBtn: document.getElementById("submitBtn"),
  clearBtn: document.getElementById("clearBtn"),
  composer: document.getElementById("composer"),
  composerToggle: document.getElementById("composerToggle"),
  progressPanel: document.getElementById("progressPanel"),
  progressBar: document.getElementById("progressBar"),
  progressLabel: document.getElementById("progressLabel"),
  stopBtn: document.getElementById("stopBtn"),
  search: document.getElementById("search"),
  sort: document.getElementById("sort"),
  countPill: document.getElementById("countPill"),
  grid: document.getElementById("grid"),
  emptyState: document.getElementById("emptyState"),
  serverPill: document.getElementById("serverPill"),
  menuBtn: document.getElementById("menuBtn"),
  menu: document.getElementById("menu"),
  favFilter: document.getElementById("favFilter"),
  toasts: document.getElementById("toasts"),
  footerMeta: document.getElementById("footerMeta"),
};

const state = {
  videos: new Map(), // id -> card record (persisted)
  order: [], // library order: latest paste first, older summaries after
  favourites: new Set(), // starred ids, used for filtering (persisted)
  pending: new Set(),
  stopped: new Set(),
  errors: new Map(), // id -> message (not persisted)
  query: "",
  sort: "paste",
  onlyFavourites: false,
  running: false,
  stopRequested: false,
  abort: null,
  progress: { done: 0, total: 0 },
  health: null,
  storageWarned: false,
};

/* ------------------------------------------------------------------ utils */

const icons = {
  refresh:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>',
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5l10 6.5-10 6.5z"/></svg>',
  info: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><circle cx="12" cy="8" r=".6" fill="currentColor"/></svg>',
  alert:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4l9 16H3z"/><path d="M12 10v4"/><circle cx="12" cy="17.4" r=".7" fill="currentColor"/></svg>',
  clock: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
  star: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4.4l2.4 4.86 5.36.78-3.88 3.78.92 5.34L12 16.64l-4.8 2.52.92-5.34-3.88-3.78 5.36-.78z"/></svg>',
  copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M15 5.5A1.5 1.5 0 0 0 13.5 4h-8A1.5 1.5 0 0 0 4 5.5v8A1.5 1.5 0 0 0 5.5 15"/></svg>',
  trash:
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16"/><path d="M9 7V4.8h6V7"/><path d="M6.5 7l.9 12.2h9.2L17.5 7"/><path d="M10 11v4M14 11v4"/></svg>',
};

function toast(message, kind = "", ms = 4200, action = null) {
  if (!el.toasts) return;
  const node = document.createElement("div");
  node.className = `toast ${kind}`.trim();
  const text = document.createElement("span");
  text.className = "toast-text";
  text.textContent = message;
  node.append(text);

  let timer = null;
  const remove = () => {
    clearTimeout(timer);
    node.classList.add("leaving");
    setTimeout(() => node.remove(), 220);
  };

  if (action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toast-action";
    button.textContent = action.label;
    button.addEventListener("click", () => {
      remove();
      action.onClick?.();
    });
    node.append(button);
  }

  el.toasts.append(node);
  timer = setTimeout(remove, ms);
}

function formatDuration(seconds) {
  if (!seconds || !Number.isFinite(seconds)) return "";
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

const dateFmt = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const shortDateFmt = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
});

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : dateFmt.format(date);
}

function formatShortDate(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : shortDateFmt.format(date);
}

function watchUrl(id) {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`;
}

function safeWatchUrl(value, id) {
  if (typeof value === "string" && value.startsWith("https://www.youtube.com/watch?v=")) {
    return value;
  }
  return watchUrl(id);
}

function safeThumbnail(value, id) {
  const fallback = `https://i.ytimg.com/vi/${encodeURIComponent(id)}/hqdefault.jpg`;
  if (typeof value !== "string") return fallback;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : fallback;
  } catch {
    return fallback;
  }
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy path (http://home-server has no async clipboard).
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "-1000px";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();
  area.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

async function copyVideoUrl(video) {
  const ok = await copyText(safeWatchUrl(video.url, video.id));
  if (ok) {
    toast("Video URL copied.", "ok", 2500);
  } else {
    toast("Couldn't copy the URL — open the video and copy it from the address bar.", "error", 6000);
  }
}

function downloadText(filename, text) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/* ------------------------------------------------------------------ links */

function updateHint() {
  const ids = parseVideoIds(el.links.value || "");
  const known = ids.filter((id) => state.videos.has(id)).length;
  if (!ids.length) {
    el.parseHint.textContent = state.order.length
      ? `${state.order.length} video${state.order.length === 1 ? "" : "s"} in your library`
      : "No videos detected yet";
    el.parseHint.classList.remove("live");
    return;
  }
  el.parseHint.classList.add("live");
  const fresh = ids.length - known;
  const parts = [`${ids.length} video${ids.length === 1 ? "" : "s"} detected`];
  if (known) parts.push(`${known} already summarised`);
  if (fresh) parts.push(`${fresh} to summarise`);
  el.parseHint.textContent = parts.join(" · ");
}

/* ---------------------------------------------------------------- storage */

function loadStore() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    return normaliseStore(JSON.parse(raw));
  } catch {
    return null;
  }
}

function saveStore() {
  const payload = {
    version: 1,
    savedAt: new Date().toISOString(),
    order: state.order,
    favourites: [...state.favourites],
    videos: Object.fromEntries(state.videos),
  };
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
  } catch {
    if (!state.storageWarned) {
      state.storageWarned = true;
      toast("Browser storage is full or blocked — summaries will vanish on refresh.", "error", 9000);
    }
  }
}

function applyList(ids) {
  // Pasting is additive: new videos join the library, nothing is removed.
  state.order = mergeOrder(ids, state.order);
  saveStore();
  render();
}

function toggleFavourite(id) {
  if (state.favourites.has(id)) {
    state.favourites.delete(id);
    toast("Removed from favourites.");
  } else {
    state.favourites.add(id);
    toast("Added to favourites.", "ok");
  }
  saveStore();
  render();
}

function deleteVideo(id) {
  const record = state.videos.get(id);
  const index = state.order.indexOf(id);
  if (!record && index === -1) return;

  const wasFavourite = state.favourites.has(id);
  state.videos.delete(id);
  state.errors.delete(id);
  state.stopped.delete(id);
  state.favourites.delete(id);
  state.pending.delete(id);
  state.order = state.order.filter((other) => other !== id);
  saveStore();
  render();

  const label = record?.title ? `“${record.title}”` : "the video";
  toast(`Deleted ${label}.`, "", 8000, {
    label: "Undo",
    onClick: () => {
      if (record) state.videos.set(id, record);
      if (wasFavourite) state.favourites.add(id);
      const at = index < 0 ? state.order.length : Math.min(index, state.order.length);
      state.order.splice(at, 0, id);
      saveStore();
      render();
      toast("Restored.", "ok");
    },
  });
}

/* ----------------------------------------------------------------- render */

function sortedVisibleIds() {
  const query = state.query.trim().toLowerCase();
  let ids = state.order.filter((id) => {
    if (state.onlyFavourites && !state.favourites.has(id)) return false;
    if (!query) return true;
    const video = state.videos.get(id);
    if (!video) return true;
    return `${video.title || ""} ${video.channel || ""}`.toLowerCase().includes(query);
  });

  if (state.sort === "title") {
    ids = ids.slice().sort((a, b) => {
      const left = state.videos.get(a)?.title || "zzz";
      const right = state.videos.get(b)?.title || "zzz";
      return left.localeCompare(right, undefined, { sensitivity: "base" });
    });
  } else if (state.sort === "newest") {
    ids = ids.slice().sort((a, b) => {
      const left = state.videos.get(a)?.publishedAt || "";
      const right = state.videos.get(b)?.publishedAt || "";
      if (!left && !right) return 0;
      if (!left) return 1;
      if (!right) return -1;
      return right.localeCompare(left);
    });
  }
  return ids;
}

function makeBadge(kind, label, title) {
  const badge = document.createElement("span");
  badge.className = `badge badge-${kind}`;
  badge.innerHTML = kind === "inferred" ? icons.info : kind === "transcript" ? icons.play : "";
  const text = document.createElement("span");
  text.textContent = label;
  badge.append(text);
  if (title) badge.title = title;
  return badge;
}

const SOURCE_LABELS = {
  captions: "Transcript",
  auto: "Auto captions",
  description: "Inferred from description",
  title: "Title only",
};

const SOURCE_TOOLTIPS = {
  captions: "Summarised from the video's captions.",
  auto: "Summarised from YouTube's auto-generated captions.",
  description: "No transcript was available, so this summary is based on the video description.",
  title: "No transcript or description was available, so this is based on the title alone.",
};

function sourceLabel(summary) {
  return SOURCE_LABELS[summary?.source] || SOURCE_LABELS.title;
}

function sourceBadge(summary) {
  const source = summary?.source;
  const kind = source === "captions" || source === "auto" ? "transcript" : "inferred";
  return makeBadge(kind, sourceLabel(summary), SOURCE_TOOLTIPS[source]);
}

function createThumb(video) {
  const link = document.createElement("a");
  link.className = "thumb";
  link.href = safeWatchUrl(video.url, video.id);
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.setAttribute("aria-label", `Open “${video.title || video.id}” on YouTube`);
  if (video.thumbnailSource === "dearrow") {
    link.title = "Thumbnail frame chosen by DeArrow contributors";
  }

  const img = document.createElement("img");
  img.loading = "lazy";
  img.alt = "";
  img.referrerPolicy = "no-referrer";
  img.src = safeThumbnail(video.thumbnail, video.id);
  img.addEventListener("error", () => {
    if (img.dataset.fallback === "1") {
      img.style.visibility = "hidden";
      return;
    }
    img.dataset.fallback = "1";
    img.src = `https://i.ytimg.com/vi/${encodeURIComponent(video.id)}/hqdefault.jpg`;
  });
  link.append(img);

  if (video.duration) {
    const duration = document.createElement("span");
    duration.className = "dur";
    duration.textContent = formatDuration(video.duration);
    link.append(duration);
  }
  return link;
}

function createCard(video) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.id = video.id;
  if (state.pending.has(video.id)) card.classList.add("updating");
  if (state.favourites.has(video.id)) card.classList.add("is-favourite");

  card.append(createThumb(video));

  const content = document.createElement("div");
  content.className = "content";

  const title = document.createElement("h3");
  title.className = "title";
  const titleLink = document.createElement("a");
  titleLink.href = safeWatchUrl(video.url, video.id);
  titleLink.target = "_blank";
  titleLink.rel = "noopener noreferrer";
  titleLink.textContent = video.title || "Untitled video";
  title.append(titleLink);
  content.append(title);

  const meta = document.createElement("div");
  meta.className = "meta";
  const channel = document.createElement("span");
  channel.className = "channel";
  channel.textContent = video.channel || "Unknown channel";
  meta.append(channel);
  const published = formatDate(video.publishedAt);
  if (published) {
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.textContent = "·";
    const time = document.createElement("time");
    time.dateTime = video.publishedAt;
    time.textContent = published;
    meta.append(dot, time);
  }
  content.append(meta);

  if (video.titleSource === "dearrow" && video.originalTitle) {
    const original = document.createElement("p");
    original.className = "orig-title";
    original.textContent = `Original title: ${video.originalTitle}`;
    original.title = video.originalTitle;
    content.append(original);
  }

  const bullets = document.createElement("ul");
  bullets.className = "bullets";
  const inferred = Boolean(video.summary?.inferred);
  for (const bullet of video.summary?.bullets || []) {
    const item = document.createElement("li");
    if (inferred) item.classList.add("inferred");
    item.textContent = bullet;
    bullets.append(item);
  }
  content.append(bullets);

  const foot = document.createElement("div");
  foot.className = "foot";
  foot.append(sourceBadge(video.summary || {}));
  if (video.titleSource === "dearrow") {
    const votes = Number(video.titleVotes) || 0;
    foot.append(
      makeBadge(
        "dearrow",
        "DeArrow title",
        `Crowd-sourced title from DeArrow${votes ? ` (${votes} vote${votes === 1 ? "" : "s"})` : ""}. Original: ${video.originalTitle || "unknown"}`,
      ),
    );
  }
  if (state.pending.has(video.id)) {
    const updating = makeBadge("updating", "Updating…");
    updating.classList.add("badge-live");
    foot.append(updating);
  }
  const spacer = document.createElement("span");
  spacer.className = "spacer";
  foot.append(spacer);

  const stamp = document.createElement("span");
  stamp.className = "stamp";
  const model = video.model || "mistral-small-latest";
  const when = formatShortDate(video.generatedAt);
  stamp.textContent = when ? `${model} · ${when}` : model;
  if (video.summary?.truncated) stamp.title = "The transcript was long; the middle was trimmed before summarising.";
  foot.append(stamp);

  const isFavourite = state.favourites.has(video.id);
  const star = document.createElement("button");
  star.type = "button";
  star.className = `icon-btn mini star${isFavourite ? " is-active" : ""}`;
  star.innerHTML = icons.star;
  star.title = isFavourite
    ? "Remove from favourites"
    : "Favourite this video (find it again with the ★ Favourites chip)";
  star.setAttribute("aria-pressed", String(isFavourite));
  star.setAttribute(
    "aria-label",
    isFavourite
      ? `Remove “${video.title || video.id}” from favourites`
      : `Favourite “${video.title || video.id}”`,
  );
  star.addEventListener("click", () => toggleFavourite(video.id));
  foot.append(star);

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "icon-btn mini";
  copy.innerHTML = icons.copy;
  copy.title = "Copy video URL";
  copy.setAttribute("aria-label", `Copy the YouTube URL for “${video.title || video.id}”`);
  copy.addEventListener("click", () => copyVideoUrl(video));
  foot.append(copy);

  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "icon-btn mini";
  retry.innerHTML = icons.refresh;
  retry.title = "Summarise this video again";
  retry.setAttribute("aria-label", `Summarise “${video.title || video.id}” again`);
  retry.addEventListener("click", () => runQueue([video.id], { force: true }));
  foot.append(retry);

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "icon-btn mini danger";
  remove.innerHTML = icons.trash;
  remove.title = "Delete this summary";
  remove.setAttribute("aria-label", `Delete the summary for “${video.title || video.id}”`);
  remove.addEventListener("click", () => deleteVideo(video.id));
  foot.append(remove);

  content.append(foot);
  card.append(content);
  return card;
}

function createPlaceholderCard(id, mode, message) {
  const card = document.createElement("article");
  card.className = `card ${mode}`;
  card.dataset.id = id;

  const thumb = document.createElement("div");
  thumb.className = "thumb";
  thumb.innerHTML = mode === "error" ? icons.alert : icons.clock;
  card.append(thumb);

  const content = document.createElement("div");
  content.className = "content";

  const title = document.createElement("h3");
  title.className = "title";
  title.textContent = mode === "error" ? "Couldn’t summarise this video" : "Waiting in the queue";
  content.append(title);

  const meta = document.createElement("div");
  meta.className = "meta";
  const link = document.createElement("a");
  link.href = watchUrl(id);
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = `youtube.com/watch?v=${id}`;
  link.style.color = "inherit";
  meta.append(link);
  content.append(meta);

  const copy = document.createElement("p");
  copy.className = mode === "error" ? "error-msg" : "queued-msg";
  copy.textContent = message;
  content.append(copy);

  const foot = document.createElement("div");
  foot.className = "foot";
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "btn tiny ghost";
  retry.innerHTML = `${icons.refresh}<span>${mode === "error" ? "Try again" : "Summarise"}</span>`;
  retry.addEventListener("click", () => runQueue([id], { force: state.videos.has(id) }));
  foot.append(retry);
  content.append(foot);

  card.append(content);
  return card;
}

function createSkeletonCard() {
  const card = document.createElement("article");
  card.className = "card skeleton";
  card.setAttribute("aria-hidden", "true");
  card.innerHTML = `
    <div class="sk sk-thumb"></div>
    <div class="content">
      <div class="sk sk-line title"></div>
      <div class="sk sk-line w-55"></div>
      <div class="sk sk-line w-85"></div>
      <div class="sk sk-line w-70"></div>
      <div class="sk sk-line w-85"></div>
    </div>`;
  return card;
}

function updateCounts() {
  const total = state.order.length;
  const done = state.order.filter((id) => state.videos.has(id)).length;
  const failed = state.order.filter((id) => state.errors.has(id)).length;

  if (!total) {
    el.countPill.textContent = "Empty";
    el.countPill.className = "pill pill-muted";
  } else {
    const bits = [`${done}/${total} summarised`];
    if (failed) bits.push(`${failed} failed`);
    el.countPill.textContent = bits.join(" · ");
    el.countPill.className = `pill ${failed ? "pill-warn" : done === total ? "pill-ok" : "pill-muted"}`;
  }
  const pending = state.pending.size;
  el.grid.setAttribute("aria-busy", pending > 0 ? "true" : "false");
  updateHint();
}

function updateFooter() {
  if (!state.health) {
    el.footerMeta.textContent = "";
    return;
  }
  const bits = [`Mistral ${state.health.model}`, `yt-dlp ${state.health.ytdlp}`];
  if (typeof state.health.dearrowEnabled === "boolean") {
    if (!state.health.dearrowEnabled) {
      bits.push("DeArrow off");
    } else {
      const parts = [];
      if (state.health.dearrowTitles !== false) parts.push("titles");
      if (state.health.dearrowThumbnails) parts.push("thumbs");
      bits.push(`DeArrow ${parts.length ? parts.join("+") : "on"}`);
    }
  }
  el.footerMeta.textContent = bits.join(" · ");
}

function render() {
  const ids = sortedVisibleIds();
  const fragment = document.createDocumentFragment();

  for (const id of ids) {
    const video = state.videos.get(id);
    if (video && !state.errors.has(id)) {
      fragment.append(createCard(video));
    } else if (state.pending.has(id)) {
      fragment.append(createSkeletonCard());
    } else if (state.errors.has(id)) {
      fragment.append(createPlaceholderCard(id, "error", state.errors.get(id)));
    } else {
      fragment.append(
        createPlaceholderCard(
          id,
          "queued",
          state.stopped.has(id)
            ? "Stopped before this one was summarised."
            : "This video is in your list but has not been summarised yet.",
        ),
      );
    }
  }

  el.grid.replaceChildren(fragment);
  updateCounts();
  updateFavouriteFilter();

  const isEmpty = ids.length === 0;
  el.emptyState.hidden = !isEmpty;
  if (isEmpty) {
    const heading = el.emptyState.querySelector("h3");
    const copy = el.emptyState.querySelector("p");
    if (!state.order.length) {
      heading.textContent = "Nothing summarised yet";
      copy.textContent =
        "Paste your Watch Later links above — the first run takes a few seconds per video.";
    } else if (state.onlyFavourites && !state.query.trim()) {
      heading.textContent = "No favourites yet";
      copy.textContent = "Tap the star on a card to mark it, then use this chip to see only those.";
    } else if (state.onlyFavourites) {
      heading.textContent = "No favourites match";
      copy.textContent = `No favourited video matches “${state.query.trim()}”.`;
    } else {
      heading.textContent = "No matches";
      copy.textContent = `No video matches “${state.query.trim()}”.`;
    }
  }
}

function updateFavouriteFilter() {
  if (!el.favFilter) return;
  const count = el.favFilter.querySelector(".chip-count");
  el.favFilter.classList.toggle("is-active", state.onlyFavourites);
  el.favFilter.setAttribute("aria-pressed", String(state.onlyFavourites));
  el.favFilter.title = state.onlyFavourites ? "Show all videos" : "Show favourites only";
  if (count) {
    count.textContent = state.favourites.size ? String(state.favourites.size) : "";
    count.hidden = state.favourites.size === 0;
  }
}

function updateProgress() {
  const { done, total } = state.progress;
  const active = state.running || done < total;
  if (!total || !active) {
    el.progressPanel.hidden = true;
    return;
  }
  el.progressPanel.hidden = false;
  const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
  el.progressBar.style.width = `${pct}%`;
  el.progressLabel.textContent = state.running
    ? `Summarising ${Math.min(done + 1, total)} of ${total}…`
    : `Stopped after ${done} of ${total}`;
  el.stopBtn.hidden = !state.running;
}

/* ------------------------------------------------------------------ queue */

async function fetchSummary(id, signal) {
  const response = await fetch("api/summarize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
    signal,
  });

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok || !payload || payload.ok !== true) {
    const message = payload?.error || `Request failed (HTTP ${response.status}).`;
    const error = new Error(message);
    error.code = payload?.code || "http_error";
    throw error;
  }
  return payload.video;
}

async function runQueue(ids, { force = false } = {}) {
  if (state.running) {
    toast("Already working through the list — stop it first.", "");
    return;
  }

  const targets = ids.filter((id) => (force ? true : !state.videos.has(id)));
  if (!targets.length) return;

  state.running = true;
  state.stopRequested = false;
  state.abort = new AbortController();
  state.progress = { done: 0, total: targets.length };
  for (const id of targets) {
    state.pending.add(id);
    state.errors.delete(id);
    state.stopped.delete(id);
  }
  updateProgress();
  render();

  const queue = targets.slice();
  let failed = 0;
  let aborted = false;

  const worker = async () => {
    while (queue.length) {
      if (state.stopRequested) return;
      const id = queue.shift();
      if (!id) return;
      try {
        const record = await fetchSummary(id, state.abort.signal);
        // The card may have been deleted while the request was in flight.
        if (!state.order.includes(id)) continue;
        state.videos.set(id, record);
        state.errors.delete(id);
        state.stopped.delete(id);
        saveStore();
      } catch (error) {
        if (error?.name === "AbortError" || state.stopRequested) {
          state.stopped.add(id);
          aborted = true;
        } else {
          failed += 1;
          state.errors.set(id, error?.message || "Something went wrong.");
          if (error?.code === "no_api_key") {
            state.stopRequested = true;
            aborted = true;
            toast(error.message, "error", 9000);
          }
        }
      } finally {
        state.pending.delete(id);
        state.progress.done += 1;
        updateProgress();
        render();
      }
    }
  };

  const workers = Array.from({ length: Math.min(CONCURRENCY, targets.length) }, worker);
  await Promise.all(workers);

  state.running = false;
  state.stopRequested = false;
  el.progressLabel.textContent = `Finished ${state.progress.done} of ${state.progress.total}`;
  setTimeout(() => {
    if (!state.running) el.progressPanel.hidden = true;
  }, 2600);
  updateProgress();
  render();
  saveStore();

  const summarised = targets.length - failed - (aborted ? queue.length : 0);
  if (aborted && queue.length) {
    toast(`Stopped — ${summarised} summarised, ${queue.length} skipped.`, "");
  } else if (failed) {
    toast(`Done with ${failed} failure${failed === 1 ? "" : "s"} — use the menu to retry.`, "error", 7000);
  } else {
    toast(`Summarised ${targets.length} video${targets.length === 1 ? "" : "s"}.`, "ok");
  }
}

function stopQueue() {
  if (!state.running || !state.abort) return;
  state.stopRequested = true;
  state.abort.abort();
  toast("Stopping after the current videos finish…", "");
}

/* --------------------------------------------------------------- actions */

function submitList() {
  const ids = parseVideoIds(el.links.value || "");
  if (!ids.length) {
    toast("No YouTube video links found. Paste the text you copied from Watch Later.", "error", 6000);
    el.links.focus();
    return;
  }
  applyList(ids);
  setComposerCollapsed(true);
  updateHint();

  const fresh = ids.filter((id) => !state.videos.has(id));
  if (!fresh.length) {
    toast("Everything in that list is already summarised.", "ok");
    return;
  }
  runQueue(fresh);
}

function setComposerCollapsed(collapsed) {
  el.composer.classList.toggle("is-collapsed", collapsed);
  el.composerToggle.setAttribute("aria-expanded", String(!collapsed));
  el.composerToggle.querySelector(".label").textContent = collapsed ? "Edit list" : "Hide";
}

function retryFailed() {
  const ids = state.order.filter((id) => state.errors.has(id));
  if (!ids.length) {
    toast("No failed videos to retry.", "");
    return;
  }
  for (const id of ids) state.errors.delete(id);
  runQueue(ids, { force: false });
}

function resummariseAll() {
  if (!state.order.length) {
    toast("Nothing in the library yet.", "");
    return;
  }
  const ok = window.confirm(
    `Summarise all ${state.order.length} videos again? This makes ${state.order.length} Mistral API calls.`,
  );
  if (!ok) return;
  runQueue(state.order, { force: true });
}

function filenameDate(date) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function exportLibrary() {
  const ids = state.order.filter((id) => state.videos.has(id));
  if (!ids.length) {
    toast("Nothing to export yet.", "");
    return;
  }

  const exportedAt = new Date();
  const lines = [
    "Watch Later Digest",
    `Exported ${exportedAt.toLocaleString()}`,
    `${ids.length} summar${ids.length === 1 ? "y" : "ies"}`,
    "",
  ];

  ids.forEach((id, index) => {
    const video = state.videos.get(id);
    const title = video.title || "Untitled video";
    lines.push(`${index + 1}. ${title}${state.favourites.has(id) ? " ★" : ""}`);
    if (video.originalTitle) lines.push(`   Original title: ${video.originalTitle}`);

    const meta = [];
    if (video.channel) meta.push(video.channel);
    if (video.publishedAt) meta.push(`published ${video.publishedAt}`);
    if (video.duration) meta.push(formatDuration(video.duration));
    if (meta.length) lines.push(`   ${meta.join(" · ")}`);

    lines.push(`   ${safeWatchUrl(video.url, id)}`);
    lines.push(`   ${sourceLabel(video.summary)}`);
    for (const bullet of video.summary?.bullets || []) lines.push(`   • ${bullet}`);
    lines.push("");
  });

  downloadText(`yt-summaries-${filenameDate(exportedAt)}.txt`, lines.join("\n"));
  toast(`Exported ${ids.length} summar${ids.length === 1 ? "y" : "ies"}.`, "ok");
}

function clearLibrary() {
  if (!state.order.length) {
    toast("The library is already empty.", "");
    return;
  }
  const ok = window.confirm(
    `Remove all ${state.order.length} videos (including favourites) and their summaries from this browser?`,
  );
  if (!ok) return;
  state.videos.clear();
  state.order = [];
  state.favourites.clear();
  state.errors.clear();
  state.stopped.clear();
  state.pending.clear();
  saveStore();
  render();
  el.links.value = "";
  updateHint();
  setComposerCollapsed(false);
  toast("Library cleared.", "ok");
}

/* ------------------------------------------------------------------ menu */

function setMenuOpen(open) {
  el.menu.hidden = !open;
  el.menuBtn.setAttribute("aria-expanded", String(open));
}

el.menuBtn.addEventListener("click", (event) => {
  event.stopPropagation();
  setMenuOpen(el.menu.hidden);
});

el.menu.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  setMenuOpen(false);
  const action = button.dataset.action;
  if (action === "resummarise") resummariseAll();
  if (action === "retry") retryFailed();
  if (action === "export") exportLibrary();
  if (action === "clear") clearLibrary();
});

document.addEventListener("click", (event) => {
  if (!el.menu.hidden && !el.menu.contains(event.target) && event.target !== el.menuBtn) {
    setMenuOpen(false);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    setMenuOpen(false);
    if (document.activeElement === el.links) el.links.blur();
  }
});

/* ----------------------------------------------------------------- wiring */

el.links.addEventListener("input", updateHint);
el.links.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    submitList();
  }
});

// Accept a dropped .txt file with the copied links.
el.links.addEventListener("dragover", (event) => {
  event.preventDefault();
  el.links.classList.add("dragover");
});
el.links.addEventListener("dragleave", () => el.links.classList.remove("dragover"));
el.links.addEventListener("drop", async (event) => {
  const file = event.dataTransfer?.files?.[0];
  if (!file) return;
  event.preventDefault();
  el.links.classList.remove("dragover");
  try {
    el.links.value = await file.text();
    updateHint();
  } catch {
    toast("Could not read that file.", "error");
  }
});

el.submitBtn.addEventListener("click", submitList);
el.clearBtn.addEventListener("click", () => {
  el.links.value = "";
  updateHint();
  el.links.focus();
});
el.composerToggle.addEventListener("click", () => {
  setComposerCollapsed(!el.composer.classList.contains("is-collapsed"));
  if (!el.composer.classList.contains("is-collapsed")) el.links.focus();
});
el.stopBtn.addEventListener("click", stopQueue);

let searchTimer = null;
el.search.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.query = el.search.value;
    render();
  }, 120);
});

el.sort.addEventListener("change", () => {
  state.sort = el.sort.value;
  render();
});

if (el.favFilter) {
  el.favFilter.addEventListener("click", () => {
    state.onlyFavourites = !state.onlyFavourites;
    render();
  });
}

window.addEventListener("storage", (event) => {
  if (event.key !== STORAGE_KEY || state.running) return;
  const stored = loadStore();
  if (!stored) return;
  state.videos = stored.videos;
  state.order = stored.order;
  state.favourites = stored.favourites;
  render();
});

/* ----------------------------------------------------------------- health */

async function checkHealth() {
  try {
    const response = await fetch("api/health", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const health = await response.json();
    state.health = health;
    if (!health.mistralConfigured) {
      el.serverPill.className = "pill pill-warn";
      el.serverPill.innerHTML = '<span class="dot"></span><span>API key missing</span>';
      el.serverPill.title = "Set MISTRAL_API_KEY on the server, then restart the container.";
      toast(
        "MISTRAL_API_KEY is not configured on the server, so summaries will fail. Add it to .env and restart.",
        "error",
        9000,
      );
    } else {
      el.serverPill.className = "pill pill-ok";
      el.serverPill.innerHTML = '<span class="dot"></span><span>Ready</span>';
      el.serverPill.title = `${health.model} · yt-dlp ${health.ytdlp}`;
    }
    updateFooter();
  } catch {
    el.serverPill.className = "pill pill-bad";
    el.serverPill.innerHTML = '<span class="dot"></span><span>Server unreachable</span>';
    el.serverPill.title = "The web UI loaded but the API did not respond.";
  }
}

/* ------------------------------------------------------------------- boot */

const stored = loadStore();
if (stored) {
  state.videos = stored.videos;
  state.order = stored.order;
  state.favourites = stored.favourites;
}

render();
setComposerCollapsed(false);
updateHint();
checkHealth();
