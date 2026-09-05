"""Deterministic evidence archives and integrity-aware comparisons."""
from __future__ import annotations

import hashlib
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path

MEMBERS = {"backend.json", "evidence.json", "transcript.txt", "audio.bin", "metadata.json", "caption.json3"}
REQUIRED = {"backend.json", "evidence.json", "transcript.txt"}
MAX_JSON_BYTES = 64 * 1024 * 1024


def write_archive(path: Path, contents: dict[str, bytes], audio: Path | None = None, *, expected_audio_sha=None):
    """Stable ordering/timestamps, stored bytes: no compression/version-dependent hashes."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        names = set(contents) | ({"audio.bin"} if audio is not None else set())
        for name in sorted(names):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            if name == "audio.bin":
                with audio.open("rb") as src, archive.open(info, "w", force_zip64=True) as out:
                    digest = hashlib.sha256()
                    while chunk := src.read(1024 * 1024):
                        digest.update(chunk)
                        out.write(chunk)
                if expected_audio_sha is not None and digest.hexdigest() != expected_audio_sha:
                    raise ValueError("input audio changed during capture; no bundle committed")
            else:
                archive.writestr(info, contents[name])


@contextmanager
def open_bundle(path: Path):
    """Read v2 archives or legacy v1 directories; never extract archive member paths."""
    path = Path(path)
    candidate = path / "bundle.zip" if path.is_dir() else path
    if candidate.is_file() and candidate.name == "bundle.zip":
        with zipfile.ZipFile(candidate) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or not REQUIRED <= set(names) or set(names) - MEMBERS:
                raise ValueError("unexpected, duplicate, or missing archive members")
            yield {name: (lambda name=name: archive.open(name)) for name in names}
    else:
        directory = path if path.is_dir() else path.parent
        names = {p.name for p in directory.iterdir() if p.is_file() and p.name != "flip.json"}
        if not REQUIRED <= names or names - MEMBERS:
            raise ValueError("not a recognized transcript evidence bundle")
        yield {name: (lambda name=name: (directory / name).open("rb")) for name in names}


def read_member(path: Path, name: str) -> bytes:
    with open_bundle(path) as readers:
        with readers[name]() as stream:
            body = stream.read(MAX_JSON_BYTES + 1)
            if len(body) > MAX_JSON_BYTES:
                raise ValueError("structured evidence exceeds 64 MiB limit")
            return body


def inspect_bundle(path: Path) -> dict:
    with open_bundle(path) as readers:
        hashes = {}
        for name, reader in readers.items():
            with reader() as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    evidence = json.loads(read_member(path, "evidence.json"))
    if not isinstance(evidence, dict) or not isinstance(evidence.get("video_id"), str):
        raise ValueError("invalid normalized evidence")
    if evidence.get("origin") == "local-asr":
        if hashes.get("audio.bin") != evidence.get("audio_sha256"):
            raise ValueError("retained audio does not match normalized evidence hash")
    return {"evidence": evidence, "hashes": hashes}


def compare(before: Path, after: Path) -> dict:
    left, right = inspect_bundle(before), inspect_bundle(after)
    if left["evidence"]["video_id"] != right["evidence"]["video_id"]:
        raise ValueError("cannot compare different video identities")
    names = sorted(set(left["hashes"]) | set(right["hashes"]))
    changed = [name for name in names if left["hashes"].get(name) != right["hashes"].get(name)]
    return {"schema": "flip-youtube-comparison/1", "video_id": left["evidence"]["video_id"],
            "changed": bool(changed), "evidence_changed": left["evidence"] != right["evidence"],
            "changed_members": changed, "before_sha256": left["hashes"], "after_sha256": right["hashes"],
            "scope": "retained artifacts and normalized evidence; no renewed platform access"}
