"""A small evidence adapter around youtube-transcript-api, not a downloader."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import re
import sys
import tempfile
import zipfile
from pathlib import Path

from . import __version__
from .archive import compare, read_member, write_archive
from urllib.parse import parse_qs, urlsplit


class CaptureError(ValueError):
    """An explicit capture refusal; no successful bundle was written."""


def video_id(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    parsed = urlsplit(value)
    if parsed.scheme not in {"https", "http"} or parsed.username or parsed.password:
        raise CaptureError("expected a YouTube video URL or 11-character video id")
    host = parsed.hostname
    parts = parsed.path.strip("/").split("/")
    candidate = ""
    if host == "youtu.be" and len(parts) == 1:
        candidate = parts[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if parsed.path == "/watch":
            candidate = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
            candidate = parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
        raise CaptureError("expected one YouTube video, not a channel, playlist, or foreign host")
    return candidate


def dump(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            + "\n").encode("utf-8")


def segments(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        raise CaptureError("segments must be a list")
    result = []
    previous = -1.0
    for row in raw:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise CaptureError("segment must have text, start, and duration")
        start, duration = row.get("start"), row.get("duration")
        if any(isinstance(x, bool) or not isinstance(x, (float, int)) or
               not math.isfinite(x) or x < 0 for x in (start, duration)):
            raise CaptureError("segment timestamps must be finite nonnegative numbers")
        if start < previous:
            raise CaptureError("segment start times must be ordered")
        previous = start
        if row["text"].strip():
            result.append({"start": start, "duration": duration, "text": row["text"]})
    if not result:
        raise CaptureError("no timed speech returned; no transcript captured")
    return result


def fetch(vid: str, languages: list[str], api=None) -> dict:
    if api is None:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
        except ImportError as exc:
            raise CaptureError("install flip-youtube[captions] to fetch captions") from exc
        from requests import Session
        class TimedSession(Session):
            def request(self, *args, **kwargs):
                kwargs.setdefault("timeout", (10, 30))
                return super().request(*args, **kwargs)
        api = YouTubeTranscriptApi(http_client=TimedSession())
    try:
        available = list(api.list(vid))
        # A human-created requested language wins over any generated requested language.
        chosen = next((t for generated in (False, True) for lang in languages
                       for t in available if t.is_generated == generated and
                       t.language_code == lang), None)
        if chosen is None:
            raise CaptureError("no caption track in requested languages")
        fetched = chosen.fetch()
        try:
            backend_version = importlib.metadata.version("youtube-transcript-api")
        except importlib.metadata.PackageNotFoundError:
            backend_version = None
        return {"video_id": vid, "language": chosen.language_code,
                "backend_version": backend_version,
                "origin": "automatic-captions" if chosen.is_generated else "manual-captions",
                "backend": "youtube-transcript-api", "segments": fetched.to_raw_data()}
    except CaptureError:
        raise
    except Exception as exc:
        # Exception strings can contain signed URLs, cookies, and proxy credentials.
        raise CaptureError(f"caption acquisition failed ({type(exc).__name__}); "
                           "no transcript captured") from exc


def bundle(payload: dict, dest: Path, *, raw_bytes: bytes | None = None,
           audio: Path | None = None, synthetic: bool = False,
           acquisition: str = "copy", artifacts: dict[str, bytes] | None = None) -> dict:
    artifacts = artifacts or {}
    if set(artifacts) - {"metadata.json", "caption.json3"} or any(not isinstance(v, bytes) for v in artifacts.values()):
        raise CaptureError("unsupported raw backend artifacts")
    if acquisition not in {"copy", "media-extract"}:
        raise CaptureError("unsupported acquisition method")
    if synthetic and acquisition != "copy":
        raise CaptureError("synthetic inputs must use copy acquisition")
    vid = video_id(payload.get("video_id", ""))
    origin = payload.get("origin")
    if origin not in {"manual-captions", "automatic-captions", "local-asr"}:
        raise CaptureError("origin must explicitly identify manual captions, automatic captions, or local ASR")
    for key in ("language", "backend"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise CaptureError(f"missing {key}")
    rows = segments(payload.get("segments"))
    if origin == "local-asr" and (audio is None or not audio.is_file() or
                                  not isinstance(payload.get("model"), str) or not payload["model"].strip()):
        raise CaptureError("local ASR requires retained input audio and a model identifier")
    if dest.is_symlink() or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
        raise CaptureError("destination must be new or empty; use a new destination for refresh")
    canonical = f"https://www.youtube.com/watch?v={vid}"
    evidence = {"schema_version": 1, "video_id": vid, "url": canonical,
                "origin": origin, "language": payload["language"], "backend": payload["backend"],
                "segments": rows, "synthetic": synthetic,
                "coverage": {"scope": "one selected caption or ASR track",
                             "whole_video_verified": False,
                             "first_start_s": rows[0]["start"],
                             "last_end_s": max(r["start"] + r["duration"] for r in rows)},
                "quote_status": "unverified against audio"}
    if payload.get("metadata") is not None:
        if not isinstance(payload["metadata"], dict):
            raise CaptureError("metadata must be an object")
        evidence["metadata"] = payload["metadata"]
    if origin == "local-asr":
        evidence["model"] = payload["model"]
        with audio.open("rb") as stream:
            evidence["audio_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "bundle"
        stage.mkdir()
        contents = {"backend.json": raw_bytes if raw_bytes is not None else dump(payload),
                    "evidence.json": dump(evidence), **artifacts}
        lines = [f"[{r['start']:.3f}s +{r['duration']:.3f}s] {r['text']}" for r in rows]
        contents["transcript.txt"] = ("\n".join(lines) + "\n").encode("utf-8")
        write_archive(stage / "bundle.zip", contents, audio if origin == "local-asr" else None,
                      expected_audio_sha=evidence.get("audio_sha256"))
        note = (f"{origin}; language {payload['language']}; single track, whole-video coverage "
                "unverified; verify quotations against audio")
        if synthetic:
            note = "SYNTHETIC FIXTURE; " + note
        backend_version = payload.get("backend_version")
        if backend_version is not None and not isinstance(backend_version, str):
            raise CaptureError("backend_version must be a string when declared")
        receipt = {"adapter": "flip-youtube", "adapter_version": __version__,
                   "acquisition": acquisition, "origin": origin, "synthetic": synthetic,
                   "backend": payload["backend"], "backend_version": backend_version,
                   "version_basis": "producer-declared" if acquisition == "copy" else "installed-backend",
                   "origin_basis": "producer-declared" if acquisition == "copy" else "backend-track-metadata",
                   "backend_sha256": hashlib.sha256(contents["backend.json"]).hexdigest(),
                   "evidence_sha256": hashlib.sha256(contents["evidence.json"]).hexdigest()}
        receipt["layout"] = "deterministic-zip-v2"
        with (stage / "bundle.zip").open("rb") as stream:
            receipt["bundle_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        if acquisition == "copy":
            note = "Imported producer payload; " + note
        (stage / "flip.json").write_bytes(dump({"receipt": receipt, "flip": {
            "title": f"YouTube {vid} transcript", "canonical_url": canonical,
            "strategy": acquisition, "status": "success", "mime": "application/zip", "note": note}}))
        if dest.exists():
            dest.rmdir()
        stage.rename(dest)
    return evidence


def plugin_path() -> Path:
    """Locate bundled definitions in a wheel or an editable source checkout."""
    installed = Path(__file__).resolve().parent / "plugin"
    if (installed / "flip-plugin.toml").is_file():
        return installed
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "flip-plugin.toml").is_file():
        return checkout
    raise CaptureError("plugin assets missing; reinstall flip-youtube from a complete wheel")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?")
    parser.add_argument("dest", nargs="?", type=Path)
    parser.add_argument("--languages", default="en,en-US,en-GB")
    parser.add_argument("--backend", choices=["transcript-api", "yt-dlp"], default="transcript-api")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("OLD", "NEW"), help="compare captured bundles without platform access")
    parser.add_argument("--import-json", type=Path, help="import a backend payload; preserve original bytes")
    parser.add_argument("--audio", type=Path, help="required retained input audio for local-asr payloads")
    parser.add_argument("--synthetic", action="store_true", help="mark imported fixture as synthetic")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--plugin-path", action="store_true", help="print installed Flip plugin directory")
    parser.add_argument("--extract", type=Path, help="read a captured bundle primary file and extract its transcript")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--version", action="version", version=f"flip-youtube {__version__}")
    args = parser.parse_args(argv)
    if args.compare:
        try:
            print(json.dumps(compare(*args.compare), sort_keys=True))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            print(f"flip-youtube: bundle comparison refused ({type(exc).__name__})", file=sys.stderr)
            return 1
        return 0
    if args.plugin_path:
        try:
            print(plugin_path())
        except CaptureError as exc:
            print(f"flip-youtube: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.extract:
        if args.out is None:
            parser.error("--extract requires --out")
        try:
            evidence_path = args.extract.parent / "evidence.json"
            if not args.extract.is_file():
                raise CaptureError("input must be an existing captured file")
            if args.out.resolve() in {args.extract.resolve(), evidence_path.resolve()}:
                raise CaptureError("output must not alias captured input")
            evidence = json.loads(read_member(args.extract, "evidence.json"))
            rows = segments(evidence["segments"])
            # Exclusive creation also rejects existing files, hardlinks and dangling
            # symlinks atomically; an extractor never overwrites custody or derivatives.
            with args.out.open("x", encoding="utf-8") as stream:
                stream.write("\n".join(f"[{r['start']:.3f}s] {r['text']}" for r in rows) + "\n")
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            print(f"flip-youtube: extraction refused ({type(exc).__name__}); output must be new and input valid", file=sys.stderr)
            return 1
        return 0
    if args.doctor:
        try:
            version = importlib.metadata.version("youtube-transcript-api")
        except importlib.metadata.PackageNotFoundError:
            version = None
        print(json.dumps({"captions_backend_version": version, "import_ready": True,
                          "network_access_tested": False}))
        return 0
    if not args.url or args.dest is None:
        parser.error("URL and DEST are required")
    try:
        vid = video_id(args.url)
        if args.dest.exists() and (not args.dest.is_dir() or any(args.dest.iterdir())):
            raise CaptureError("destination must be new or empty; use a new destination for refresh")
        raw = args.import_json.read_bytes() if args.import_json else None
        artifacts = {}
        if raw is not None:
            payload = json.loads(raw)
        elif args.backend == "yt-dlp":
            from .ytdlp import fetch_ytdlp
            payload, artifacts = fetch_ytdlp(vid, args.languages.split(","))
        else:
            payload = fetch(vid, args.languages.split(","))
        if not isinstance(payload, dict) or payload.get("video_id") != vid:
            raise CaptureError("backend payload video id does not match requested video")
        if args.synthetic and args.import_json is None:
            raise CaptureError("--synthetic requires --import-json")
        evidence = bundle(payload, args.dest, raw_bytes=raw, audio=args.audio, synthetic=args.synthetic,
                          acquisition="copy" if args.import_json else "media-extract", artifacts=artifacts)
    except (CaptureError, OSError, ValueError, TypeError) as exc:
        print(f"flip-youtube: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": "success", "origin": evidence["origin"],
                      "segments": len(evidence["segments"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
