import assert from "node:assert/strict";

import { mergeOrder, normaliseStore, parseVideoIds } from "../../web/lib.js";

Deno.test("parses one link per line and ignores channel links", () => {
  const text = `https://accounts.youtube.com/RotateCookiesPage?origin=https://www.youtube.com&yt_pid=1
https://www.youtube.com/@Techmoan/videos
https://www.youtube.com/watch?v=faJVz_NlPLg&list=WL&index=1&pp=iAQBsAgC
https://www.youtube.com/watch?v=sssgKeDNFhU&list=WL&index=44&t=166s
`;
  assert.deepEqual(parseVideoIds(text), ["faJVz_NlPLg", "sssgKeDNFhU"]);
});

Deno.test("parses a blob of concatenated URLs copied from Watch Later", () => {
  const text =
    "https://www.youtube.com/watch?v=aaaaaaaaaaa&list=WL&index=1&pp=iAQBsAgC" +
    "https://www.youtube.com/watch?v=bbbbbbbbbbb&list=WL&index=2&pp=iAQBsAgC" +
    "https://www.youtube.com/watch?v=ccccccccccc&list=WL&index=3";
  assert.deepEqual(parseVideoIds(text), ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]);
});

Deno.test("supports extra query params before v=", () => {
  const text = `https://www.youtube.com/watch?feature=share&v=aaaaaaaaaaa
https://www.youtube.com/watch/?v=bbbbbbbbbbb
https://www.youtube-nocookie.com/embed/ccccccccccc`;
  assert.deepEqual(parseVideoIds(text), ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]);
});

Deno.test("supports share, shorts, embed, live and bare ids", () => {
  const text = `https://youtu.be/aaaaaaaaaaa?t=30
https://www.youtube.com/shorts/bbbbbbbbbbb
https://www.youtube.com/embed/ccccccccccc?autoplay=1
https://www.youtube.com/live/ddddddddddd
https://m.youtube.com/watch?v=eeeeeeeeeee
fffffffffff`;
  assert.deepEqual(parseVideoIds(text), [
    "aaaaaaaaaaa",
    "bbbbbbbbbbb",
    "ccccccccccc",
    "ddddddddddd",
    "eeeeeeeeeee",
    "fffffffffff",
  ]);
});

Deno.test("dedupes while preserving first-seen order", () => {
  const text = `https://www.youtube.com/watch?v=bbbbbbbbbbb&list=WL&index=2
https://www.youtube.com/watch?v=aaaaaaaaaaa&list=WL&index=1
https://www.youtube.com/watch?v=bbbbbbbbbbb&list=WL`;
  assert.deepEqual(parseVideoIds(text), ["bbbbbbbbbbb", "aaaaaaaaaaa"]);
});

Deno.test("ignores lookalikes and junk", () => {
  const text = `https://www.youtube.com/watch?v=tooshort
https://www.youtube.com/watch?v=aaaaaaaaaaaa
https://example.com/watch?v=bbbbbbbbbbb
https://www.youtube.com/watch?v=ccccccccccc`;
  assert.deepEqual(parseVideoIds(text), ["ccccccccccc"]);
});

Deno.test("returns nothing for empty input", () => {
  assert.deepEqual(parseVideoIds(""), []);
  assert.deepEqual(parseVideoIds("no links here"), []);
});

const record = (id) => ({
  id,
  title: `Video ${id}`,
  channel: "Test",
  summary: { bullets: ["One point.", "Two point.", "Three point."], source: "auto" },
});

Deno.test("normaliseStore keeps valid records and fixes the order list", () => {
  const data = {
    version: 1,
    order: ["aaaaaaaaaaa", "missing12345", "bbbbbbbbbbb", "aaaaaaaaaaa"],
    videos: {
      aaaaaaaaaaa: record("aaaaaaaaaaa"),
      bbbbbbbbbbb: record("bbbbbbbbbbb"),
      corrupt1: { title: "no summary" },
      badid: record("badid"),
    },
  };
  const result = normaliseStore(data);
  assert.ok(result);
  assert.deepEqual([...result.videos.keys()], ["aaaaaaaaaaa", "bbbbbbbbbbb"]);
  assert.deepEqual(result.order, ["aaaaaaaaaaa", "bbbbbbbbbbb"]);
});

Deno.test("normaliseStore falls back to insertion order without an order list", () => {
  const result = normaliseStore({ videos: { aaaaaaaaaaa: record("aaaaaaaaaaa") } });
  assert.ok(result);
  assert.deepEqual(result.order, ["aaaaaaaaaaa"]);
  assert.equal(result.favourites.size, 0);
});

Deno.test("normaliseStore upgrades legacy payloads without losing summaries", () => {
  // Older builds stored `pastedIds`; it must be ignored, not required.
  const data = {
    version: 1,
    order: ["aaaaaaaaaaa", "bbbbbbbbbbb"],
    favourites: ["bbbbbbbbbbb", "bbbbbbbbbbb", "missingxyz1"],
    pastedIds: ["aaaaaaaaaaa", "aaaaaaaaaaa", "bad"],
    videos: { aaaaaaaaaaa: record("aaaaaaaaaaa"), bbbbbbbbbbb: record("bbbbbbbbbbb") },
  };
  const result = normaliseStore(data);
  assert.ok(result);
  assert.deepEqual([...result.videos.keys()], ["aaaaaaaaaaa", "bbbbbbbbbbb"]);
  assert.deepEqual(result.order, ["aaaaaaaaaaa", "bbbbbbbbbbb"]);
  assert.deepEqual([...result.favourites], ["bbbbbbbbbbb"]);
  assert.equal("pastedIds" in result, false);
});

Deno.test("normaliseStore drops favourites that have no stored summary", () => {
  const result = normaliseStore({
    videos: { aaaaaaaaaaa: record("aaaaaaaaaaa") },
    order: ["aaaaaaaaaaa"],
    favourites: ["bbbbbbbbbbb"],
  });
  assert.ok(result);
  assert.equal(result.favourites.size, 0);
});

Deno.test("mergeOrder keeps every existing summary when paste is a subset", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"];

  assert.deepEqual(mergeOrder(["ccccccccccc"], previous), ["ccccccccccc", "aaaaaaaaaaa", "bbbbbbbbbbb"]);
});

Deno.test("mergeOrder appends brand-new videos and dedupes", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb"];
  assert.deepEqual(
    mergeOrder(["aaaaaaaaaaa", "ccccccccccc", "ccccccccccc"], previous),
    ["aaaaaaaaaaa", "ccccccccccc", "bbbbbbbbbbb"],
  );
});

Deno.test("mergeOrder with an empty paste leaves the library untouched", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb"];
  assert.deepEqual(mergeOrder([], previous), previous);
});

Deno.test("mergeOrder keeps videos that were deleted from the pasted list", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb"];
  // A full re-paste that no longer contains the first id.
  assert.deepEqual(mergeOrder(["bbbbbbbbbbb"], previous), ["bbbbbbbbbbb", "aaaaaaaaaaa"]);
});

Deno.test("normaliseStore rejects junk", () => {
  assert.equal(normaliseStore(null), null);
  assert.equal(normaliseStore({}), null);
  assert.equal(normaliseStore({ videos: [] }), null);
});
