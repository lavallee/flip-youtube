# flip-youtube

Make timestamped transcript evidence bundles using established video tools. The Python
API and CLI work independently of [Flip](https://lavallee.github.io/flip/)
([`lavallee/flip`](https://github.com/lavallee/flip)); the plugin adds capture and quote-verification guidance.
Version 0.2.0 adds an explicit yt-dlp caption backend and deterministic archive captures.

## Install and capture

Install with `uv tool install 'flip-youtube[captions] @ git+https://github.com/lavallee/flip-youtube'`
(or from a local checkout with `uv tool install '.[captions]'` / `pip install '.[captions]'`).
The optional extra supplies `youtube-transcript-api`; imports need no third-party packages.

```sh
flip-youtube 'https://www.youtube.com/watch?v=VIDEO_ID_HERE' ./capture --languages en,en-US
flip-youtube --doctor
```

Replace VIDEO_ID_HERE with an actual eleven-character id. The default backend selects
manual tracks in requested languages before automatic tracks. It does not translate
silently or infer origin from filenames. Missing captions and backend failures exit
nonzero without a success bundle. `--doctor` checks installation, not platform access.

For the separately installed [yt-dlp](https://github.com/yt-dlp/yt-dlp) command:

```sh
flip-youtube VIDEO_ID_HERE ./capture --backend yt-dlp --languages en,en-US
```

This explicit backend first checks the returned video identity and available track metadata,
then requests exactly one original JSON3 caption track. Manual and automatic tracks use
separate download flags; translated tracks and live chat are excluded. It retains the
original JSON3 bytes and the backend metadata response. It disables implicit configuration,
uses bounded calls, and does not retry a refused request, switch identities, or claim a
partially written file is successful. No audio download or ASR execution happens implicitly.

## What lands

`bundle.zip` is a deterministic, uncompressed archive containing:

- `backend.json`: the selected backend's structured transcript, or exact imported JSON bytes.
- `evidence.json`: normalized segments, language, origin, coverage and optional video metadata.
- `transcript.txt`: readable timestamps.
- `metadata.json` and `caption.json3`: original yt-dlp artifacts, when that backend is used.
- `audio.bin`: retained input audio for local ASR imports.

`flip.json` contains the capture envelope and acquisition receipt, including backend version,
origin basis, and archive/evidence hashes. The archive uses stable member order, timestamps,
and permissions; it adds no capture time. Audio is copied in bounded chunks. Existing
nonempty destinations are refused. Refresh into a new directory.

```sh
unzip -p capture/bundle.zip evidence.json
flip-youtube --extract capture/bundle.zip --out transcript.txt
flip-youtube --compare old-capture new-capture
```

Extraction creates new output exclusively and refuses aliases or existing files. Comparison
accepts v0.1 loose bundles and v0.2 archives, hashes retained artifacts, and reports
`changed`, `evidence_changed`, and `changed_members`. It rejects mismatched video ids and
ASR audio that does not match its recorded hash. Both changed and unchanged comparisons
exit zero; invalid inputs exit nonzero. Comparison does not renew platform access.

Raw backend changes can occur without normalized evidence changes, for example signed URLs
in video metadata or a backend version update. Those still change the archive's bytes;
comparison distinguishes them from changed transcript, origin, or normalized metadata.
Raw backend artifacts may contain signed/private URLs; inspect before sharing captures.

Manual captions are classified by the backend; that does not establish publisher authorship
or exact speech. Every transcript remains unverified against audio. Coverage means one
selected track, not every spoken word, visual, comment or language in the video. No
transcript truncation or generated highlights are substituted for captured text.

## Optional local ASR

Use a separate media acquisition tool and an ASR engine such as faster-whisper. Export:

```json
{"video_id":"abcDEF123_-","origin":"local-asr","backend":"faster-whisper","model":"small.en","language":"en","segments":[{"start":0.0,"duration":2.4,"text":"Example speech."}]}
```

```sh
flip-youtube abcDEF123_- ./asr-capture --import-json result.json --audio recording.wav
```

The original JSON and audio are retained; normalized evidence records audio SHA-256 and
model. Imports use `copy` acquisition and record producer-declared caption/ASR origin and
backend version (or null when unknown). They do not claim this command retrieved media.
The adapter cannot prove the audio belongs to the declared video. Models, GPU libraries,
and private services are not dependencies. No ASR accuracy or performance claim is made.

## Flip integration

Install [Flip](https://lavallee.github.io/flip/) separately (`uv tool install flip-notebook`). The installed wheel includes the plugin manifest, workflow,
skill, license, examples and documentation.

```sh
flip plugin doctor "$(flip-youtube --plugin-path)"
flip plugin link "$(flip-youtube --plugin-path)"
```

Configure operator-owned lanes:

```toml
[fetchers.talk]
youtube = "flip-youtube {url} {dest}"
youtube-ytdlp = "flip-youtube {url} {dest} --backend yt-dlp"
[fetchers.web]
youtube = "flip-youtube {url} {dest}"
youtube-ytdlp = "flip-youtube {url} {dest} --backend yt-dlp"
[extractors.zip]
youtube = "flip-youtube --extract {src} --out {out}"
```

```sh
flip add-source 'https://www.youtube.com/watch?v=VIDEO_ID_HERE' --kind talk --via youtube
flip extract T1 --via youtube --method transcript
flip source recheck T1 --via youtube
```

Use the returned source id. The web lane supports Flip 0.22's canonical-URL recheck
routing. Linking definitions does not configure these fetchers or enable handlers.
The archive is the sole non-envelope file: Flip recheck now detects a transcript change
even when the same retained audio is much larger. No Flip core change is required.
A first refresh of a v0.1 loose capture changes its storage representation; subsequent
v0.2 captures compare the full archive. Do not rewrite old custody to migrate it.

Old v0.1 bundle extraction remains supported through `[extractors.json]` or
`[extractors.bin]` using the same extractor command. New captures use `[extractors.zip]`.

## Tool choices and validation

[YouTube Transcript API](https://github.com/jdepoix/youtube-transcript-api) provides
manual/generated metadata and timed segments. [yt-dlp's subtitle implementation](https://github.com/yt-dlp/yt-dlp/blob/2026.07.04/yt_dlp/YoutubeDL.py)
provides the second explicit acquisition mechanism. [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
remains an optional external ASR producer.

We also inspected the [last30days YouTube module at a pinned revision](https://github.com/mvanhorn/last30days-skill/blob/56ba5ace27e4697aedc60aa0b1e1bfdcd592ff20/skills/last30days/scripts/lib/youtube_yt.py).
Its distinction between acquisition errors and unavailable captions is useful. Its
multi-language salvage, cleaned/truncated plaintext and discovery highlights serve a
different purpose from custody. We retain timing, exact artifacts and full returned text;
we do not adopt its SSH routing, identity defaults, paid fallback, or ranking as source grade.
No upstream implementation was copied. The assessed last30days code is MIT licensed.

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
FLIP_TEST_COMMAND=/path/to/flip PYTHONPATH=src python -m unittest discover -s tests -v
flip-youtube abcDEF123_- ./example-capture --import-json examples/manual.json --synthetic
```

Tests cover deterministic archives, legacy reads, raw retention, origin selection,
refused/partial backend results, extraction safety, comparison and actual Flip zip
extraction plus unchanged/changed transcript rechecks with identical audio. Fixtures are
original synthetic material. Live transcript-api access returned `IpBlocked`; a bounded
changed-backend yt-dlp test returned HTTP 429. Successful live acquisition and ASR engine
execution remain unverified. Neither failure is evidence that the video lacks captions.
