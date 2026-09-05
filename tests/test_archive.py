import copy
import tempfile
import unittest
import zipfile
from pathlib import Path

from flip_youtube.archive import compare, inspect_bundle, read_member, write_archive
from flip_youtube.cli import bundle, main
from test_capture import FIXTURE


class ArchiveTests(unittest.TestCase):
    def test_audio_transcript_and_metadata_changes_are_distinguished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "speech.wav"
            audio.write_bytes(b"synthetic audio" * 1000)
            first = dict(FIXTURE, origin="local-asr", model="fixture")
            bundle(first, root / "first", audio=audio)
            second = copy.deepcopy(first)
            second["segments"][0]["text"] = "Thirteen items."
            bundle(second, root / "second", audio=audio)
            result = compare(root / "first", root / "second")
            self.assertTrue(result["evidence_changed"])
            self.assertIn("transcript.txt", result["changed_members"])
            self.assertNotIn("audio.bin", result["changed_members"])
            audio.write_bytes(b"different synthetic audio" * 1000)
            bundle(first, root / "third", audio=audio)
            self.assertIn("audio.bin", compare(root / "first", root / "third")["changed_members"])

    def test_transport_metadata_change_is_not_normalized_evidence_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle(FIXTURE, root / "one", artifacts={"metadata.json": b'{"request":"one"}'})
            bundle(FIXTURE, root / "two", artifacts={"metadata.json": b'{"request":"two"}'})
            result = compare(root / "one", root / "two")
            self.assertTrue(result["changed"])
            self.assertFalse(result["evidence_changed"])
            self.assertEqual(result["changed_members"], ["metadata.json"])

    def test_legacy_loose_bundle_readable_and_comparable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle(FIXTURE, root / "new")
            old = root / "old"
            old.mkdir()
            for name in ["backend.json", "evidence.json", "transcript.txt"]:
                (old / name).write_bytes(read_member(root / "new", name))
            self.assertFalse(compare(old, root / "new")["changed"])
            self.assertEqual(main(["--extract", str(old / "evidence.json"), "--out", str(root / "text.txt")]), 0)

    def test_duplicate_unsafe_members_and_audio_corruption_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "audio.wav"
            audio.write_bytes(b"first")
            bundle(dict(FIXTURE, origin="local-asr", model="fixture"), root / "good", audio=audio)
            broken = root / "broken"
            broken.mkdir()
            contents = {name: read_member(root / "good", name) for name in ["backend.json", "evidence.json", "transcript.txt"]}
            audio.write_bytes(b"changed")
            write_archive(broken / "bundle.zip", contents, audio)
            with self.assertRaisesRegex(ValueError, "audio"):
                inspect_bundle(broken)
            with zipfile.ZipFile(broken / "bundle.zip", "a") as archive:
                archive.writestr("../escape", "bad")
            with self.assertRaisesRegex(ValueError, "archive members"):
                inspect_bundle(broken)

    def test_capture_refuses_audio_changed_between_hash_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "audio.wav"
            audio.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed during capture"):
                write_archive(root / "bundle.zip", {}, audio, expected_audio_sha="wrong")
