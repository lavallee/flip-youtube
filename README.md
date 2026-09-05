# flip-youtube

Make timestamped transcript evidence bundles using established video tools. The Python
API and CLI work independently of Flip; the plugin adds a capture-and-verification workflow.
Version 0.1.0 is an initial local implementation, not a guarantee of YouTube availability.

## Install and capture

```sh
pip install '.[captions]'
flip-youtube 'https://www.youtube.com/watch?v=VIDEO_ID_HERE' ./capture --languages en,en-US
flip-youtube --doctor
```

Replace VIDEO_ID_HERE with an actual eleven-character id. `youtube-transcript-api` owns
caption retrieval. We select manual tracks in requested languages before automatic ones;
we do not translate silently or infer origin from a caption filename. IP blocking,
missing captions, and backend failures exit nonzero without a success bundle.
`--doctor` checks installation, not network access.

The bundle contains `backend.json` (the API's returned structured transcript, not raw
YouTube HTTP bytes), `evidence.json` (normalized segments, origin, language and coverage),
`transcript.txt` (readable timestamps), and `flip.json` (Flip capture envelope plus acquisition receipt).
An unchanged transcript and backend payload produce identical file bytes; no wall-clock
time or backend version is injected into normalized evidence. The receipt retains the
adapter version, backend version when known, and hashes of backend/evidence JSON. Live
caption retrieval records the installed backend version; imports record a producer-declared
`backend_version` or null when unknown. Flip records acquisition time separately.
Existing nonempty destinations are refused. Refresh into a new directory.

Manual captions are classified by the backend: they do not establish publisher authorship
or exact speech. Every transcript remains unverified against audio. Coverage means one
selected track, not every spoken word, visual, comment, or language in the video.

## Optional local ASR

Use an independent tool such as yt-dlp to obtain audio and an ASR engine such as
faster-whisper to transcribe it. Models, GPU libraries and private services are not dependencies.
No download or model execution happens implicitly. Export this small JSON contract:

```json
{"video_id":"abcDEF123_-","origin":"local-asr","backend":"faster-whisper","model":"small.en","language":"en","segments":[{"start":0.0,"duration":2.4,"text":"Example speech."}]}
```

```sh
flip-youtube abcDEF123_- ./asr-capture --import-json result.json --audio recording.wav
```

The original JSON bytes and input audio are retained; evidence records the audio SHA-256
and declared model. Imports use capture method `copy`, including synthetic fixtures;
they do not claim that this command retrieved media. Original caption/ASR origin and
backend version are retained as producer assertions, not independently attested.
The adapter validates the video id and segment structure but cannot prove audio belongs to
that video. No ASR accuracy or performance claim is made.

## Flip integration

Install the CLI separately from Flip. Add this operator-owned lane to your Flip config:

```toml
[fetchers.talk]
youtube = "flip-youtube {url} {dest}"
```

```sh
flip plugin doctor "$(flip-youtube --plugin-path)"
flip plugin link "$(flip-youtube --plugin-path)"
flip add-source 'https://www.youtube.com/watch?v=VIDEO_ID_HERE' --kind talk --via youtube
```

The plugin has definition exports only; linking does not configure a fetcher. The wheel
includes the CLI, plugin manifest, workflow, skill, license and example.
`flip-youtube --plugin-path` locates these installed assets without a source checkout. Capture through Flip,
read what landed, grade it, and check quotations against audio before citing them.

## Why these backends

[YouTube Transcript API](https://github.com/jdepoix/youtube-transcript-api) provides explicit
manual/generated track metadata and timestamped segments under MIT. Adopt that public API
instead of maintaining YouTube request internals. Its documentation also identifies IP
blocking: availability is a live dependency, not established by our fixtures.
[yt-dlp](https://github.com/yt-dlp/yt-dlp) is the broader media acquisition tool (Unlicense
for its source; packaged dependencies have their own terms); keep it outside this adapter.
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) is an optional MIT ASR candidate;
keep model selection and execution with the caller. These decisions concern mechanisms,
not benchmark validation. No upstream implementation was copied.

## Verify

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
flip-youtube abcDEF123_- ./example-capture --import-json examples/manual.json --synthetic
```

The fixture is original synthetic material. It tests provenance, preservation, timing and
failure handling; it does not establish live platform access or transcription correctness.

Flip 0.22 chooses the largest captured file as primary. That can be `evidence.json`,
`backend.json`, or retained ASR audio. To derive text through Flip while recording its
lineage, configure this adapter's bundle-aware extractor for relevant primary formats:

```toml
[extractors.json]
youtube = "flip-youtube --extract {src} --out {out}"
[extractors.bin]
youtube = "flip-youtube --extract {src} --out {out}"
```

Then run `flip extract T1 --via youtube --method transcript`. The extractor reads the
captured sibling `evidence.json`, so it works even when audio is primary. Extraction
creates a new output exclusively and refuses existing files or aliases to captured input.
For rechecking
URL sources in Flip 0.22, also define the same `youtube` command under `[fetchers.web]`
and use `flip source recheck T1 --via youtube`; current recheck URL routing uses `web`.

**Recheck covers only Flip's selected primary file, not the whole bundle.** In an ASR
bundle where audio is largest, a changed transcript with identical audio can report
`unchanged`. This also applies to changes confined to any non-primary file. For transcript
freshness, make a new capture and compare `evidence.json` (or its SHA-256 in the receipt);
do not use audio-primary recheck to clear doubts about transcript text. An opt-in actual
Flip test demonstrates this limitation with unchanged audio and changed transcript.
Run it with `FLIP_TEST_COMMAND=/path/to/flip`; otherwise it is skipped.

Local validation: eleven offline tests plus the actual Flip boundary test, built wheel installed in an empty environment,
real Flip capture/extraction, plugin validation and an unchanged recheck passed. The tiny
synthetic fixture triggers Flip's size-based thin-capture warning; it is deliberately
short, not a real video. One directed live probe using youtube-transcript-api 1.2.4
returned `IpBlocked`; successful live capture and any ASR engine execution remain unverified.
