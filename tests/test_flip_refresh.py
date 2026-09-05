"""Demonstrate Flip 0.22's audio-primary recheck boundary without changing core."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.environ.get("FLIP_TEST_COMMAND"), "set FLIP_TEST_COMMAND for real Flip recheck test")
class FlipRefreshBoundary(unittest.TestCase):
    def test_audio_primary_recheck_does_not_track_transcript_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "config"
            home.mkdir()
            payload = {"video_id": "abcDEF123_-", "language": "en", "origin": "local-asr",
                       "backend": "synthetic", "backend_version": "fixture-1", "model": "test",
                       "segments": [{"start": 0, "duration": 1, "text": "first transcript"}]}
            source = base / "input.json"
            source.write_text(json.dumps(payload))
            audio = base / "audio.wav"
            audio.write_bytes(b"synthetic audio" * 10000)
            env = dict(os.environ, FLIP_HOME=str(home), FLIP_ACTOR="agent:youtube-test")
            env.pop("FLIP_NOTEBOOK", None)
            env["PYTHONPATH"] = os.pathsep.join(str(Path(p).resolve()) for p in env.get("PYTHONPATH", "").split(os.pathsep) if p)
            adapter = shlex.join([sys.executable, "-m", "flip_youtube.cli"])
            lane = adapter + " {url} {dest} --import-json " + shlex.quote(str(source)) + " --audio " + shlex.quote(str(audio)) + " --synthetic"
            (home / "config.toml").write_text('[fetchers.web]\nyoutube = ' + json.dumps(lane) + '\n[fetchers.talk]\nyoutube = ' + json.dumps(lane) + '\n')
            command = shlex.split(env["FLIP_TEST_COMMAND"])
            def run(*args):
                result = subprocess.run(command + list(args), env=env, cwd=base, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout
            run("new", "test", "--dest", str(base / "notebook"), "--kind", "ledger")
            env["FLIP_NOTEBOOK"] = str(base / "notebook")
            captured = run("add-source", "https://www.youtube.com/watch?v=abcDEF123_-", "--via", "youtube")
            source_id = re.search(r"([A-Z]+[0-9]+) ·", captured).group(1)
            self.assertIn(f"sources/raw/{source_id}/audio.bin", captured)
            payload["segments"][0]["text"] = "different transcript"
            source.write_text(json.dumps(payload))
            self.assertIn("unchanged", run("source", "recheck", source_id, "--via", "youtube"))
            # This assertion documents a limitation, never full-bundle freshness.
            preserved = json.loads((base / f"notebook/sources/raw/{source_id}/evidence.json").read_text())
            self.assertEqual(preserved["segments"][0]["text"], "first transcript")
