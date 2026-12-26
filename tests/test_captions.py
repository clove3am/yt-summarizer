import json

from app.captions import iter_caption_candidates, parse_captions, pick_caption_language


def test_json3_prefers_clean_sentences_and_drops_rolling_duplicates():
    payload = json.dumps(
        {
            "events": [
                {"segs": [{"utf8": "Hello "}, {"utf8": "there."}]},
                {"segs": [{"utf8": "Hello there."}]},
                {"segs": [{"utf8": "Hello there. Today"}]},
                {"segs": [{"utf8": "we build"}]},
                {"segs": [{"utf8": "\n"}]},
                {"segs": [{"utf8": "[Music]"}]},
                {"segs": [{"utf8": "a bench."}]},
            ]
        }
    )
    text = parse_captions(payload, "json3")
    assert text == "Hello there. Today we build a bench."


def test_vtt_strips_cue_numbers_timestamps_and_tags():
    payload = """WEBVTT
Kind: captions
Language: en

00:00:00.000 --> 00:00:02.000 align:start position:0%
<v Speaker>First<00:00:00.500> line

00:00:02.000 --> 00:00:04.000
First line
Second line &amp; more.
"""
    assert parse_captions(payload, "vtt") == "First line Second line & more."


def test_srv1_collects_text_nodes():
    payload = (
        '<?xml version="1.0" encoding="utf-8"?><transcript>'
        '<text start="0" dur="2">Hello</text>'
        '<text start="2" dur="2">world &amp; friends</text>'
        "</transcript>"
    )
    assert parse_captions(payload, "srv1") == "Hello world & friends"


def test_unknown_or_broken_payloads_return_empty():
    assert parse_captions("not json", "json3") == ""
    assert parse_captions("", "ttml") == ""


def test_track_selection_prefers_manual_english_then_auto():
    info = {
        "subtitles": {"en-GB": [{"ext": "vtt", "url": "https://example/en-gb"}]},
        "automatic_captions": {
            "fr": [{"ext": "json3", "url": "https://example/fr"}],
            "en": [
                {"ext": "vtt", "url": "https://example/en.vtt"},
                {"ext": "json3", "url": "https://example/en.json3"},
            ],
        },
    }
    candidates = list(iter_caption_candidates(info))
    # Manual English wins even though it is a regional variant.
    assert candidates[0][:2] == ("captions", "en-GB")
    # Within the auto English track, json3 is preferred over vtt.
    assert ("auto", "en", "json3", "https://example/en.json3") in candidates
    assert pick_caption_language(info) == "en-GB (manual)"


def test_no_caption_tracks():
    assert list(iter_caption_candidates({})) == []
    assert pick_caption_language({"subtitles": {}, "automatic_captions": {}}) is None
