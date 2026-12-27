/**
 * Pure helpers shared by the UI and its tests.
 *
 * Kept free of DOM and localStorage access so it can run under Deno's test
 * runner as well as in the browser.
 */

export const VIDEO_ID_RE = /^[A-Za-z0-9_-]{11}$/;

/* Video links may arrive one per line, or as one giant blob copied from the
 * Watch Later page. Match watch?v=, youtu.be/, /shorts/, /embed/, /live/ and /v/,
 * but only on YouTube hosts so unrelated links are ignored. */
export const LINK_RE =
  /(?:youtu\.be\/|(?:[a-z0-9-]+\.)*(?:youtube\.com|youtube-nocookie\.com)\/(?:watch\/?\?(?:[^=&#?\s"']+=[^&#\s"']*&)?v=|shorts\/|embed\/|live\/|v\/))([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])/gi;

export const BARE_ID_RE = /^\s*([A-Za-z0-9_-]{11})\s*$/gm;

/**
 * Extract unique YouTube video ids from pasted text, preserving order.
 * @param {string} text
 * @returns {string[]}
 */
export function parseVideoIds(text) {
  if (typeof text !== "string" || !text) return [];
  const ids = [];
  const seen = new Set();
  const add = (id) => {
    if (id && VIDEO_ID_RE.test(id) && !seen.has(id)) {
      seen.add(id);
      ids.push(id);
    }
  };
  for (const match of text.matchAll(LINK_RE)) add(match[1]);
  for (const match of text.matchAll(BARE_ID_RE)) add(match[1]);
  return ids;
}

/**
 * Validate a persisted library payload.
 * @param {unknown} data
 * @returns {{videos: Map<string, any>, order: string[], favourites: Set<string>} | null}
 */
export function normaliseStore(data) {
  if (
    !data ||
    typeof data !== "object" ||
    typeof data.videos !== "object" ||
    data.videos === null ||
    Array.isArray(data.videos)
  ) {
    return null;
  }
  const videos = new Map();
  for (const [id, record] of Object.entries(data.videos)) {
    if (
      VIDEO_ID_RE.test(id) &&
      record &&
      typeof record === "object" &&
      Array.isArray(record.summary?.bullets) &&
      record.summary.bullets.length > 0
    ) {
      videos.set(id, record);
    }
  }
  const source = Array.isArray(data.order) ? data.order : [...videos.keys()];
  const order = [];
  const seen = new Set();
  for (const id of source) {
    if (videos.has(id) && !seen.has(id)) {
      seen.add(id);
      order.push(id);
    }
  }

  // Favourites are a pin/filter marker and always have a stored summary.
  const favourites = new Set();
  if (Array.isArray(data.favourites)) {
    for (const id of data.favourites) {
      if (typeof id === "string" && videos.has(id)) favourites.add(id);
    }
  }

  return { videos, order, favourites };
}

/**
 * Merge a freshly pasted list into the existing library order.
 *
 * Pasted ids come first (in paste order), then every previously stored id that
 * is not in the paste. Nothing is ever dropped: only an explicit delete or
 * "Delete all summaries" removes a video.
 *
 * @param {string[]} pastedIds
 * @param {string[]} previousOrder
 * @returns {string[]}
 */
export function mergeOrder(pastedIds, previousOrder) {
  const seen = new Set();
  const order = [];

  for (const id of pastedIds) {
    if (typeof id === "string" && id && !seen.has(id)) {
      seen.add(id);
      order.push(id);
    }
  }
  for (const id of previousOrder) {
    if (typeof id === "string" && id && !seen.has(id)) {
      seen.add(id);
      order.push(id);
    }
  }

  return order;
}
