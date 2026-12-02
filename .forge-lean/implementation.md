forge-stamp: issue=416 contract=987a0c4e811b

### Approach
The earlier run's code (music_risk, content_flags, QAReport fields, publish `qa_flags`, the approvals UI) is kept. The missing part was production wiring: the worker's QA job only gets the final render path, so no flags were ever computed for a real render. Now, when a worker PUTs its QA report, the server adds the review flags:
1. It maps the edit's asset transcripts onto record time, using the same helper as the YouTube captions.
2. It adds `[Music]`/♪ caption spans, merged with any audio spans the worker sent.
3. It adds one flag for each edit clip that overlaps music.
4. It adds the LLM content flags through the injected `TextProvider`, which is the mock by default.

The verdict (`passed`, `issues`, `qa_status`) never changes. If the provider fails, the owner sees one "Not checked" (`review`) flag instead of the upload erroring and losing the verdict. No media is read; only the render's OTIO and the transcripts are used.

### Changes
- src/spectracut/qa/review_flags.py (new): `review_report`, `edit_clips`, `merge_music`.
- src/spectracut/api/render.py: `put_qa` injects `TextProviderDep` and stores `review_report(...)`; `qa_status` still comes from `body.passed`.
- src/spectracut/distribution/youtube.py: `edit_transcript_words()` extracted from `captions_srt`, whose output is unchanged.
- src/spectracut/api/publish.py: `qa_flags()` lists a music span only when no per-clip music flag already covers it, so one stretch of music shows once.
- apps/web/src/routes/approvals.tsx: label for the `review` kind ("Not checked").
- Tests:
  - tests/qa/test_review_flags.py (new)
  - tests/api/test_render_api.py (PUT qa adds flags, verdict unchanged)
  - tests/render/test_worker.py (QA job runs under the agent's low-priority policy)
- Unchanged from the earlier run: music_risk.py, content_flags.py, db/models.py, worker jobs/qa.py, api.ts, approvals.test.tsx, e2e/approvals.spec.ts, test_music_risk.py, test_content_flags.py, test_publish_api.py.

### Acceptance Criteria Status
- R1 ✅ src/spectracut/api/render.py:119, src/spectracut/qa/review_flags.py:75; tests/qa/test_review_flags.py:92, tests/api/test_render_api.py:174
- R2 ✅ src/spectracut/qa/review_flags.py:78, src/spectracut/qa/content_flags.py:87; tests/qa/test_review_flags.py:92,129
- R3 ✅ src/spectracut/qa/review_flags.py:76, src/spectracut/qa/music_risk.py:92,109; tests/qa/test_music_risk.py:61,74, tests/qa/test_review_flags.py:92
- R4 ✅ apps/web/src/routes/approvals.tsx:300-302,356; apps/web/e2e/approvals.spec.ts:141 (Playwright, passing), approvals.test.tsx
- R5 deferred per contract (bucket owner:record-content-id-claims-for-first-20-isd-uploads)
- R6, R7, R8: guidance, followed (non-blocking fields; spectracut paths; TextProvider)
- R9 ✅ tests/qa/test_music_risk.py
- R10 ✅ src/spectracut/qa/review_flags.py:7 (transcripts only); tests/qa/test_review_flags.py:92 (render media paths do not exist), tests/api/test_render_api.py:174
- R11 ✅ tests/render/test_worker.py:130 (QA job argv runs through the agent runner with the nice=True / RAM-cap ResourcePolicy)
- R12 ✅ src/spectracut/api/publish.py:69 (flags never touch payload or hash); tests/distribution/test_publish_api.py:224, tests/qa/test_review_flags.py:92

### Verification
- V1 `uv run pytest -q tests/qa/test_music_risk.py tests/qa/test_content_flags.py tests/qa/test_review_flags.py tests/qa/test_render_qa.py tests/test_layout.py`: pass (172).
- V2 `uv run pytest -q tests/api/test_render_api.py tests/distribution/test_publish_api.py tests/distribution/test_youtube.py`: pass (29).
- V3 `uv run pytest -q tests/render/test_worker.py tests/render/test_split.py`: pass (41).
- V4 vitest approvals.test.tsx: pass (8).
- V5 Playwright approvals.spec.ts: pass (3/3), on this host with the existing chromium_headless_shell-1234. Legion has no browser for this Playwright revision, and I may not install one.
- V6 ruff check/format: pass.
- G1: pass.
- `forgedock conformance check`: PASS.
- mypy on the changed Python modules: clean. tsc and eslint (scoped): pass.
- Red without the fix: tests/api/test_render_api.py::test_qa_upload_adds_music_and_content_flags_from_the_edit_transcripts FAILS with the base `render.py`. tests/qa/test_review_flags.py cannot import without the new module.
- Precheck: `tests/setup/test_manifest_urls.py` (CI job `network`, `SPECTRACUT_NETWORK=1`) fails here. GitHub release downloads for uv time out from this host, while every other URL returns 200. No setup or manifest file is in the diff, so this is left to CI.

### Notes
- Behaviour change: `PUT /api/projects/{id}/renders/{rid}/qa` now runs the LLM content pass on the server (mock by default via the providers registry). Reports may now carry extra `music` and `flags` entries. No new env vars, dependencies or migrations.
- An orphaned `spectracut serve` from this worktree held port 8765 and was stopped so V5 could bind.

### Visual Check
Rendered by the Playwright journeys with the existing local Chromium:
- "the grid shows QA flags per item": badge "2 QA flags", and the detail list shows "Music 0:05–1:05" and "Personal info 1:10–1:12 · phone number".
- "layouts at 360, 768 and 1280 in dark and light": stacked, two-column and three-column layouts and theme backgrounds all asserted.

No screenshot files were kept. Verdict: consistent (existing classes and tokens, no new CSS). No fixes needed.

### Precheck follow-up
Re-ran `SPECTRACUT_NETWORK=1 uv run pytest -q tests/setup/test_manifest_urls.py`: same result (6 passed, 1 failed, URLError timeout on GitHub uv release URLs from this host). Not caused by this branch (no setup/manifest files changed); recorded as an `environmental_check_failure` amendment in result.json and left to the CI network job.
