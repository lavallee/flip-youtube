"""Explicit, bounded caption adapter for the operator's installed yt-dlp."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

LIMIT = 64 * 1024 * 1024


def _run(args, runner=subprocess.run):
    try:
        result = runner(args, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("yt-dlp exceeded 120 seconds; no successful transcript capture") from exc
    except OSError as exc:
        raise ValueError("yt-dlp is unavailable; install it separately") from exc
    if result.returncode:
        stderr = result.stderr.decode("utf-8", errors="replace")
        # Do not echo signed URLs or credential-bearing backend diagnostics.
        status = next((code for code in ("429", "403", "401") if code in stderr), None)
        reason = f"HTTP {status}" if status else "backend refusal"
        raise ValueError(f"yt-dlp failed ({reason}); no successful transcript capture")
    if len(result.stdout) > LIMIT:
        raise ValueError("yt-dlp output exceeds 64 MiB limit")
    return result.stdout


def parse_json3(raw: bytes) -> list[dict]:
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise ValueError("caption response is not JSON3 events")
    rows = []
    for event in data["events"]:
        if not isinstance(event, dict):
            raise ValueError("invalid JSON3 event")
        parts = event.get("segs")
        if parts is None:
            continue  # JSON3 window/control events contain no speech.
        if not isinstance(parts, list) or any(not isinstance(s, dict) or not isinstance(s.get("utf8"), str) for s in parts):
            raise ValueError("invalid JSON3 text segments")
        text = "".join(s["utf8"] for s in parts)
        if not text.strip():
            continue
        start, duration = event.get("tStartMs"), event.get("dDurationMs")
        if any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in (start, duration)):
            raise ValueError("caption event is missing a start time or duration")
        rows.append({"start": start / 1000, "duration": duration / 1000, "text": text})
    return rows


def fetch_ytdlp(vid: str, languages: list[str], runner=subprocess.run):
    base = ["yt-dlp", "--ignore-config", "--no-playlist", "--no-progress", "--no-warnings",
            "--no-cache-dir", "--socket-timeout", "20", "--retries", "0", "--extractor-retries", "0"]
    url = f"https://www.youtube.com/watch?v={vid}"
    version = _run(["yt-dlp", "--ignore-config", "--version"], runner).decode().strip()
    metadata_raw = _run(base + ["--skip-download", "--dump-single-json", url], runner)
    metadata = json.loads(metadata_raw)
    if not isinstance(metadata, dict) or metadata.get("id") != vid:
        raise ValueError("yt-dlp returned a different video identity")
    chosen = None
    for origin, field in [("manual-captions", "subtitles"), ("automatic-captions", "automatic_captions")]:
        tracks = metadata.get(field) or {}
        if not isinstance(tracks, dict):
            raise ValueError("yt-dlp returned invalid track metadata")
        for language in languages:
            if language == "live_chat":
                continue
            formats = tracks.get(language, [])
            if not isinstance(formats, list):
                raise ValueError("yt-dlp returned invalid track formats")
            # Automatic translated tracks have a tlang query parameter. Never
            # quietly promote those to an original-language caption track.
            usable = any(isinstance(f, dict) and f.get("ext") == "json3" and
                         isinstance(f.get("url"), str) and not re.search(r"[?&]tlang=", f["url"])
                         for f in formats)
            if usable:
                chosen = origin, language
                break
        if chosen:
            break
    if chosen is None:
        raise ValueError("yt-dlp found no original JSON3 caption track in requested languages")
    origin, language = chosen
    with tempfile.TemporaryDirectory(prefix="flip-youtube-captions-") as temp:
        dest = Path(temp)
        modes = (["--write-subs", "--no-write-auto-subs"] if origin == "manual-captions"
                 else ["--no-write-subs", "--write-auto-subs"])
        _run(base + ["--skip-download", *modes, "--sub-langs", "^" + re.escape(language) + "$",
                     "--sub-format", "json3", "--output", str(dest / "captions.%(ext)s"), url], runner)
        files = list(dest.glob("*.json3"))
        if len(files) != 1 or files[0].stat().st_size > LIMIT:
            raise ValueError("yt-dlp did not retain exactly one bounded JSON3 caption artifact")
        captions = files[0].read_bytes()
    payload = {"video_id": vid, "origin": origin, "language": language, "backend": "yt-dlp",
               "backend_version": version, "segments": parse_json3(captions),
               "metadata": {key: metadata.get(key) for key in ("title", "channel", "channel_id", "upload_date", "duration")}}
    return payload, {"metadata.json": metadata_raw, "caption.json3": captions}
