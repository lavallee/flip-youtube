---
name: youtube-evidence
description: Capture a named YouTube video transcript and verify relied-upon speech against audio.
---

1. Start a Flip session and identify the video and requested language.
2. Run `flip add-source URL --kind talk --via youtube` after operator configuration.
   Read backend.json, evidence.json, and transcript.txt inside bundle.zip.
   Use `flip-youtube --extract CAPTURE/bundle.zip --out NEW.txt` or the zip extractor lane. No automatic fallback translates
   languages or switches to ASR. A failure is not evidence of an empty video.
3. Separate manual captions (backend classification), YouTube automatic captions, and
   local ASR. None establishes verbatim speech. One track is not verified video coverage;
   gaps, non-speech, images and on-screen text remain outside the transcript.
4. For ASR, retain input audio and model identity using the documented import contract.
   Imports record copy acquisition and producer-declared origin/version. Add that bundle
   through Flip, never hand-write raw notebook files.
5. Grade after reading. Verify names, numbers, quotations and relevant context against audio
   at the timestamps. Record the check and any missing material rather than smoothing it over.
6. Refresh with the configured backend. New archives make Flip recheck cover all retained
   artifacts; use `flip-youtube --compare OLD NEW` to distinguish normalized evidence
   changes from backend metadata changes. Existing loose captures remain readable.
7. Promote claims, run doctor, and close the session. A backend refusal is not evidence
   of absent captions; do not silently change language, identity, or acquisition backend.
   Flip recheck compares only its selected primary file. If ASR audio is primary, unchanged
   audio can hide transcript changes; compare fresh evidence.json or its receipt hash.
   Extraction requires a new output path and refuses overwriting custody or derivatives.
