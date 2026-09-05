import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

from flip_youtube.ytdlp import fetch_ytdlp, parse_json3

VID = "abcDEF123_-"
CAPTIONS = b'{"events":[{"tStartMs":1250,"dDurationMs":2500,"segs":[{"utf8":"Twelve items."}]}]}'


def metadata(generated=False, translated=False):
    return {"id": VID, "title": "Synthetic video", "automatic_captions" if generated else "subtitles": {
        "en": [{"ext": "json3", "url": "https://example.org/caption" + ("?tlang=en" if translated else "")}]
    }}


class Runner:
    def __init__(self, info=None, failure=False, empty=False):
        self.calls = []
        self.info = metadata() if info is None else info
        self.failure, self.empty = failure, empty

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if "--version" in args:
            return SimpleNamespace(returncode=0, stdout=b"fixture-version\n", stderr=b"")
        if "--dump-single-json" in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.info).encode(), stderr=b"")
        path = Path(args[args.index("--output") + 1]).parent / "captions.en.json3"
        if not self.empty:
            path.write_bytes(CAPTIONS)
        return SimpleNamespace(returncode=int(self.failure), stdout=b"", stderr=b"HTTP 429 https://secret:pass@example.org")


class YtdlpTests(unittest.TestCase):
    def test_manual_and_automatic_metadata_control_flags_and_raw_custody(self):
        for generated in (False, True):
            runner = Runner(metadata(generated))
            payload, artifacts = fetch_ytdlp(VID, ["en"], runner)
            self.assertEqual(payload["origin"], "automatic-captions" if generated else "manual-captions")
            self.assertEqual(artifacts["caption.json3"], CAPTIONS)
            self.assertEqual(json.loads(artifacts["metadata.json"]), metadata(generated))
            self.assertIn("--no-write-subs" if generated else "--no-write-auto-subs", runner.calls[-1])
            self.assertEqual(runner.calls[-1][runner.calls[-1].index("--sub-langs") + 1], "^en$")
            self.assertEqual(payload["segments"][0]["start"], 1.25)

    def test_refusal_is_not_salvaged_as_success_even_with_file(self):
        runner = Runner(failure=True)
        with self.assertRaisesRegex(ValueError, "429") as caught:
            fetch_ytdlp(VID, ["en"], runner)
        self.assertNotIn("pass", str(caught.exception))
        self.assertEqual(len(runner.calls), 3)

    def test_wrong_identity_translated_track_missing_track_and_empty_output_refused(self):
        for info in [dict(metadata(), id="different01"), metadata(translated=True), {"id": VID}]:
            with self.assertRaises(ValueError):
                fetch_ytdlp(VID, ["en"], Runner(info))
        with self.assertRaises(ValueError):
            fetch_ytdlp(VID, ["en"], Runner(empty=True))

    def test_timing_required_timeout_explicit(self):
        with self.assertRaises(ValueError):
            parse_json3(b'{"events":[{"segs":[{"utf8":"words"}]}]}')
        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired("yt-dlp", 120)
        with self.assertRaisesRegex(ValueError, "120 seconds"):
            fetch_ytdlp(VID, ["en"], timeout)
