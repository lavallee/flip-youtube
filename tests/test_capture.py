import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flip_youtube.archive import read_member
from flip_youtube.cli import CaptureError, bundle, fetch, main, plugin_path, video_id

FIXTURE = {"video_id": "abcDEF123_-", "language": "en", "origin": "manual-captions",
           "backend": "synthetic", "segments": [{"start": 1.25, "duration": 2.5, "text": "Twelve items."}]}


class CaptureTests(unittest.TestCase):
    def test_plugin_assets_and_exports(self):
        import tomllib
        root = plugin_path()
        manifest = tomllib.loads((root / "flip-plugin.toml").read_text())
        for exports in manifest["exports"].values():
            for relative in exports:
                self.assertTrue((root / relative).exists(), relative)
        self.assertTrue((root / "LICENSE").is_file())

    def test_url_scope(self):
        for url in ["https://youtu.be/abcDEF123_-", "https://www.youtube.com/watch?v=abcDEF123_-&list=x",
                    "https://m.youtube.com/shorts/abcDEF123_-"]:
            self.assertEqual(video_id(url), FIXTURE["video_id"])
        for url in ["https://youtube.com.evil/watch?v=abcDEF123_-", "https://youtube.com/@someone", "--version"]:
            with self.assertRaises(CaptureError):
                video_id(url)

    def test_manual_preference_and_origin(self):
        def track(generated, language):
            return SimpleNamespace(is_generated=generated, language_code=language,
                                   fetch=lambda: SimpleNamespace(to_raw_data=lambda: FIXTURE["segments"]))
        api = SimpleNamespace(list=lambda _: [track(True, "en"), track(False, "en-US")])
        result = fetch(FIXTURE["video_id"], ["en", "en-US"], api)
        self.assertEqual(result["origin"], "manual-captions")
        self.assertEqual(result["language"], "en-US")
        result = fetch(FIXTURE["video_id"], ["en"], api)
        self.assertEqual(result["origin"], "automatic-captions")
        with self.assertRaises(CaptureError):
            fetch(FIXTURE["video_id"], ["de"], api)

    def test_stable_bundle_and_raw_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a", Path(tmp)/"b"
            raw = json.dumps(FIXTURE).encode()
            bundle(FIXTURE, a, raw_bytes=raw)
            bundle(FIXTURE, b, raw_bytes=raw)
            self.assertEqual(read_member(a, "backend.json"), raw)
            self.assertEqual({p.name:p.read_bytes() for p in a.iterdir()},
                             {p.name:p.read_bytes() for p in b.iterdir()})
            with self.assertRaises(CaptureError):
                bundle(FIXTURE, a)

    def test_bad_timing_and_empty_leave_no_bundle(self):
        for rows in [[], [{"start": float("nan"), "duration": 1, "text": "x"}],
                     [{"start": 0, "duration": -1, "text": "x"}],
                     [{"start": 0, "duration": 1, "text": " "}]]:
            payload = dict(FIXTURE, segments=rows)
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp)/"capture"
                with self.assertRaises(CaptureError):
                    bundle(payload, dest)
                self.assertFalse(dest.exists())

    def test_asr_requires_and_retains_audio_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = dict(FIXTURE, origin="local-asr", model="test-model")
            with self.assertRaises(CaptureError):
                bundle(payload, root/"missing")
            audio = root/"input.wav"
            audio.write_bytes(b"synthetic audio" * 1000)
            evidence = bundle(payload, root/"capture", audio=audio)
            self.assertEqual(read_member(root/"capture", "audio.bin"), audio.read_bytes())
            self.assertEqual(len(evidence["audio_sha256"]), 64)
            out = root/"text.txt"
            self.assertEqual(main(["--extract", str(root/"capture/bundle.zip"), "--out", str(out)]), 0)
            self.assertIn("Twelve items", out.read_text())

    def test_mismatch_and_invalid_json_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"fixture.json"
            source.write_text(json.dumps(dict(FIXTURE, video_id="zzzzzzzzzzz")))
            self.assertEqual(main([FIXTURE["video_id"], str(root/"dest"), "--import-json", str(source)]), 1)
            self.assertFalse((root/"dest").exists())

    def test_extractor_refuses_existing_output_and_input_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture = root / "capture"
            bundle(FIXTURE, capture)
            original = {p: p.read_bytes() for p in capture.iterdir()}
            output = root / "existing.txt"
            output.write_text("human derivative")
            symlink = root / "alias.txt"
            symlink.symlink_to(capture / "bundle.zip")
            hardlink = root / "hardlink.txt"
            hardlink.hardlink_to(capture / "bundle.zip")
            dangling = root / "dangling.txt"
            dangling.symlink_to(root / "missing.txt")
            for target in [output, symlink, hardlink, dangling, *original]:
                with self.subTest(target=target):
                    self.assertEqual(main(["--extract", str(capture / "bundle.zip"),
                                           "--out", str(target)]), 1)
            self.assertEqual(output.read_text(), "human derivative")
            self.assertFalse((root / "missing.txt").exists())
            self.assertEqual(original, {p: p.read_bytes() for p in original})

    def test_import_records_copy_and_producer_declared_origin_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.json"
            source.write_text(json.dumps(dict(FIXTURE, backend_version="fixture-1")))
            self.assertEqual(main([FIXTURE["video_id"], str(root / "dest"), "--import-json", str(source), "--synthetic"]), 0)
            envelope = json.loads((root / "dest/flip.json").read_text())
            self.assertEqual(envelope["flip"]["strategy"], "copy")
            self.assertEqual(envelope["receipt"]["origin"], "manual-captions")
            self.assertEqual(envelope["receipt"]["backend_version"], "fixture-1")
            self.assertEqual(envelope["receipt"]["version_basis"], "producer-declared")
            self.assertTrue(envelope["receipt"]["synthetic"])

    def test_live_backend_version_retained_separately_from_evidence(self):
        track = SimpleNamespace(is_generated=False, language_code="en",
                                fetch=lambda: SimpleNamespace(to_raw_data=lambda: FIXTURE["segments"]))
        with patch("flip_youtube.cli.importlib.metadata.version", return_value="1.2.test"):
            payload = fetch(FIXTURE["video_id"], ["en"], SimpleNamespace(list=lambda _: [track]))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "capture"
            evidence = bundle(payload, dest, acquisition="media-extract")
            receipt = json.loads((dest / "flip.json").read_text())
            self.assertNotIn("backend_version", evidence)
            self.assertEqual(receipt["receipt"]["backend_version"], "1.2.test")
            self.assertEqual(receipt["receipt"]["version_basis"], "installed-backend")
            self.assertEqual(receipt["flip"]["strategy"], "media-extract")

    def test_backend_failure_does_not_leak_diagnostics(self):
        def fail(_):
            raise RuntimeError("secret=https://user:password@private")
        with self.assertRaisesRegex(CaptureError, "RuntimeError") as caught:
            fetch(FIXTURE["video_id"], ["en"], SimpleNamespace(list=fail))
        self.assertNotIn("password", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
