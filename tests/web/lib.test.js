import assert from "node:assert/strict";

import { keepOnly, normaliseStore, orderAfterPaste, parseVideoIds } from "../../web/lib.js";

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
  assert.deepEqual(result.pastedIds, ["aaaaaaaaaaa"]);
  assert.equal(result.favourites.size, 0);
});

Deno.test("normaliseStore restores favourites and the last pasted list", () => {
  const data = {
    videos: { aaaaaaaaaaa: record("aaaaaaaaaaa"), bbbbbbbbbbb: record("bbbbbbbbbbb") },
    order: ["aaaaaaaaaaa", "bbbbbbbbbbb"],
    favourites: ["bbbbbbbbbbb", "bbbbbbbbbbb", "missingxyz1"],
    pastedIds: ["aaaaaaaaaaa", "aaaaaaaaaaa", "bad"],
  };
  const result = normaliseStore(data);
  assert.ok(result);
  assert.deepEqual([...result.favourites], ["bbbbbbbbbbb"]);
  assert.deepEqual(result.pastedIds, ["aaaaaaaaaaa"]);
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

Deno.test("orderAfterPaste prunes non-favourites and appends favourites", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"];
  const favourites = new Set(["bbbbbbbbbbb"]);
  const available = new Set(previous);

  assert.deepEqual(orderAfterPaste(["ccccccccccc"], previous, favourites, available), [
    "ccccccccccc",
    "bbbbbbbbbbb",
  ]);
});

Deno.test("orderAfterPaste keeps a favourite in its paste position", () => {
  const order = orderAfterPaste(
    ["bbbbbbbbbbb", "aaaaaaaaaaa"],
    ["aaaaaaaaaaa", "bbbbbbbbbbb"],
    new Set(["bbbbbbbbbbb"]),
    new Set(["aaaaaaaaaaa", "bbbbbbbbbbb"]),
  );
  assert.deepEqual(order, ["bbbbbbbbbbb", "aaaaaaaaaaa"]);
});

Deno.test("orderAfterPaste appends several favourites in their previous order", () => {
  const previous = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd"];
  const favourites = new Set(["ddddddddddd", "bbbbbbbbbbb"]);

  assert.deepEqual(
    orderAfterPaste(["ccccccccccc"], previous, favourites, new Set(previous)),
    ["ccccccccccc", "bbbbbbbbbbb", "ddddddddddd"],
  );
});

Deno.test("orderAfterPaste ignores favourites with no stored card", () => {
  const order = orderAfterPaste(
    ["aaaaaaaaaaa"],
    ["aaaaaaaaaaa", "bbbbbbbbbbb"],
    new Set(["bbbbbbbbbbb"]),
    new Set(["aaaaaaaaaaa"]),
  );
  assert.deepEqual(order, ["aaaaaaaaaaa"]);
});

Deno.test("normaliseStore rejects junk", () => {
  assert.equal(normaliseStore(null), null);
  assert.equal(normaliseStore({}), null);
  assert.equal(normaliseStore({ videos: [] }), null);
});

Deno.test("keepOnly prunes maps and sets (new paste removes missing videos)", () => {
  const videos = new Map([
    ["aaaaaaaaaaa", record("aaaaaaaaaaa")],
    ["bbbbbbbbbbb", record("bbbbbbbbbbb")],
  ]);
  keepOnly(videos, ["bbbbbbbbbbb", "ccccccccccc"]);
  assert.deepEqual([...videos.keys()], ["bbbbbbbbbbb"]);

  const errors = new Map([["aaaaaaaaaaa", "boom"]]);
  keepOnly(errors, ["bbbbbbbbbbb"]);
  assert.equal(errors.size, 0);
});
