forge-stamp: issue=416 contract=-

**Verdict**: CONFIRMED
**Confidence**: high
**Severity**: medium (P1 label; missing feature, no regression)
**Task Type**: feature

### What Was Claimed
Media QA checks only loudness and format. Nothing flags or mutes copyrighted music, or flags personal information, before a render reaches the approval queue, so uploads risk Content ID claims. The issue's paths say `src/reelwright/...`; since the Reelwright merge they are `src/spectracut/qa/...`.

### What We Found
Checked against `origin/milestone/isd-gameplay-test-bed` (f10787c), plus the lane branch (cfb5f54, 3 commits from the earlier run).
- On the base, `src/spectracut/qa/render_qa.py:1-163` runs only black, frozen, silence and loudness checks. Any entry in `issues` fails QA and blocks drafting (`render_qa.py:157-163`).
- The lane branch already adds:
  - `src/spectracut/qa/music_risk.py` (caption-tag spans, injectable classifier, merge, clip overlap flags, `mute_filter`)
  - `src/spectracut/qa/content_flags.py:87-91` (`flag_transcript` over a `TextProvider`)
  - `QAMusicSpan`/`QAFlag` models, plus `QAReport.music`/`flags` and `PublicationRead.qa_flags` (`src/spectracut/db/models.py`)
  - `qa_flags()` in `src/spectracut/api/publish.py:69-79`
  - a `--transcript` option on `host/spectracut_host/worker/jobs/qa.py`
  - the approvals card badge and flag list, with vitest and Playwright specs
  All the earlier validates passed.
- **Production gap:** the flags are never computed for a real render.
  - The QA executor builds `--input/--output` only (`src/spectracut/render/worker.py:107-113`).
  - The QA job payload has no transcript (`src/spectracut/render/split.py:271-280`).
  - The worker never sees edit-time words: transcripts are per source asset, in source seconds.
  - So `--transcript` is unreachable from the queue, and `put_qa` (`src/spectracut/api/render.py:102-111`) stores the report without flags.
- The server already maps asset transcripts onto the edit's record time for captions: `captions_srt` (`src/spectracut/distribution/youtube.py:70-84`) uses `edit_words` (`src/spectracut/captions/build.py:53-97`). The same words give render-time `[Music]` tags and the content-flag input, with no media access.
- The LLM provider is available on the server through `get_text_provider`/`TextProviderDep` (`src/spectracut/api/script.py:149-155`), which defaults to the mock.
- The design was invalidated by #451 (merged as bc42ad4, in the base). `docs/engineering/technical-spike.md` ("Contract conventions for conformance") now requires:
  - validates that name concrete test files, never a directory;
  - a linked test deliverable for every deliver row (R1, R10, R11 included).
- No route is added (`put_qa` already exists), and no ingress or `prod_parity` surface is touched.

### Root Cause
No music-risk or content-flag stage existed (base). The branch's stage is not wired into the render → QA → approval path, because no edit-time transcript reaches QA.

### Affected Files
- Already on the branch: `src/spectracut/qa/music_risk.py`, `src/spectracut/qa/content_flags.py`, `src/spectracut/db/models.py`, `src/spectracut/api/publish.py`, `host/spectracut_host/worker/jobs/qa.py`, `apps/web/src/api.ts`, `apps/web/src/routes/approvals.tsx`, and the tests.
- New in this run:
  - `src/spectracut/qa/review_flags.py`
  - `src/spectracut/api/render.py` (`put_qa`)
  - `src/spectracut/distribution/youtube.py` (extract the edit-words helper)
  - tests `tests/qa/test_review_flags.py`, `tests/api/test_render_api.py`, `tests/render/test_worker.py`

### Sibling Sweep
- `require_publishable` (`render_qa.py:157`) is the only other QA gate.
- `captions_srt` (`youtube.py:70`) is the only other consumer of edit-time words; it will share the helper.
- Nothing else handles music.

### History
- `render_qa.py` came with migration 0010 (render QA, ex-Reelwright #14, imported in #424/#425).
- Earlier run: commits 2ef2be1, f02d463 and cfb5f54. Conformance then failed only on the contract's shape (directory validate, unlinked R1/R10/R11), which led to amendment #451.

### Recommendation
- Keep the branch's code. Add `qa/review_flags.py: review_report(session, render, report, provider) -> QAReport`. It:
  1. builds edit-time words from the render's OTIO and its assets' transcripts (shared helper extracted from `captions_srt`);
  2. merges caption music spans into `report.music`, keeping the worker's audio spans;
  3. adds `flag_clips` flags for edit clips that overlap music;
  4. adds `flag_transcript` content flags.
- A provider failure becomes one visible `review` flag and never a 500, so the verdict is never lost.
- `put_qa` calls it with the injected `TextProvider`.
- `passed`, `issues` and `qa_status` stay unchanged (non-blocking).
- Every validate names test files.

### Related Issues
Parent #375; amendment #451 (merged); media QA ex-reelwright#14.

### Test plan
- **R1:** `tests/qa/test_review_flags.py`. A render whose asset transcript has a `[Music]` word gets a music span on record time after `PUT .../qa`, with `passed` unchanged. Also `tests/api/test_render_api.py`.
- **R2, R12:** `tests/qa/test_content_flags.py` and `tests/qa/test_review_flags.py` (stub provider flags personal info; a provider error becomes a review flag). `tests/distribution/test_publish_api.py` shows the payload hash and approval are unchanged.
- **R3:** `tests/qa/test_music_risk.py` (overlap flag, mute filter) and `tests/qa/test_review_flags.py` (per-clip flag from the edit).
- **R4:** `apps/web/src/routes/approvals.test.tsx` (vitest) and `apps/web/e2e/approvals.spec.ts` (Playwright on the real API and built bundle). Also `tests/distribution/test_publish_api.py`.
- **R10:** `tests/qa/test_review_flags.py`. Review runs with the render's `output_path` and `target_path` pointing at files that do not exist, so no media is read; only JSON and transcripts are used.
- **R11:** `tests/render/test_worker.py`. The QA job (now also doing music and content analysis via `--transcript`) runs through the agent's low-priority `ResourcePolicy` runner.
