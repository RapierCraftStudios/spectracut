# Technical Spike: SpectraCut

> Written by /bootstrap on 2026-11-02. Every decision is followed by an ADR-style `**Rationale**:` line (the decision, why, and the rejected alternative).

SpectraCut is an agent-native video and ad engine. AI agents direct headless Blender on GPU render hosts, capture any live web product frame by frame, and assemble tutorials, explainers, ads in every aspect ratio, and cinematic trailers. Every render passes an automated QA gate and a vision critique loop before a human reviews it. It is product-agnostic ("it can market even a spelling checker") and ships as self-hosted open source (AGPL-3.0, dual-licensed commercially), plus a hosted cloud version.

**Vision and quality bar.** SpectraCut is an extremely high-quality media producer. Its primary job is to be the marketing engine for the products RapierCraft builds. It is also a product in its own right, released as open source. The target output is what a top product studio makes:
- photoreal 3D device mockups with the real, live UI on screen;
- full launch films with motion typography, editing, sound design, CGI effects and finishing (grade, lens, post);
- the same quality cut down into ads for every platform.

**First use and long-term aim:**
- **First:** all of AlterLab's marketing. That covers SaaS launch films, product demos and walkthroughs, feature announcements and ads.
- **Long-term:** an original cinematic universe of episodes and films sharing characters and worlds. Canon therefore spans productions, not just one film.
- **Long-term product:** a hosted service where anyone types a prompt and gets a finished video end to end, positioned as a better alternative to the whole video-generation market: higher quality, controllable, editable and reusable. See Hosted service.
- **The bar for both:** the output has to be that good, or none of the rest matters.

Nothing in the architecture caps it at short ads. Long-form and film-length work is a matter of scale (more shots, longer timelines), not a different system. Every quality decision is judged against "would this pass in a launch film from a top studio?"

It grows out of the AlterLab launch-trailer pipeline (RapierCraftStudios/AlterLab#38096), which proved each piece by hand:
- deterministic live-UI capture;
- a Blender crystal and devices on a single RTX 3070;
- ElevenLabs VO;
- Codex storyboards;
- a director's grammar for shot variety;
- a list of failure modes (haze, dim screens, static UI, real-brand leaks, the same push-in on every shot).

## Merged scope: one agent-native studio

> Merged 2026-12-01 (issue #419). The spike of the retired content engine (issue #375) is superseded by this document. Its name is retired (see the [migration note](../setup/migrating-from-reelwright.md)): its engine is now SpectraCut's content layer.

SpectraCut is **one agent-native studio**: essentially an agent-native DaVinci Resolve plus a content engine. Three jobs share one data model, one tool surface and one quality bar:
- **Make:** research, script, storyboard, CGI and Blender production, live-UI capture, creator footage and gameplay VODs.
- **Edit and finish:** timeline editing, colour, audio and the mix, motion graphics and compositing, delivery. All of it is driven by agents through typed MCP tools, and every step can be replayed from a recipe.
- **Publish and grow:** content projects (brands), multi-platform posting behind approval, community engagement, analytics and the learning loop.

The first content project is **ISD** (Indian Spearhead Division, an Arma 3 MilSim unit): about 209 mission live-stream VODs (about 400 h) turned into Shorts and recaps, posted across platforms, with recruitment and audience growth as goals. ISD is the test bed that makes the whole engine multi-project. Sections added or changed by the merge: Data model (content projects), Agent-native editor, Hybrid Resolve, No-slop quality bar, Sources, Compute, Guardrails, Credentials and Milestone plan.

**Rationale**: the two spikes described overlapping engines (both own an OTIO edit, a render queue, a GPU picker and a QA gate) with different data models, stacks and milestone plans. Running both would mean two schemas and two review paths for the same footage. Rejected: keeping the retired content engine as a separate product that calls SpectraCut, because every content step (cut, grade, mix, captions) is a SpectraCut stage and the learning loop needs edits and metrics in one model.

**History of moved files.** Issue #374 imported the retired content engine's code under `imports/` by merge, and later folds (#424, #425, #427, #428) move it with `git mv`; #428 removed `imports/`. Moved-file history is checked with `git log --follow -c <path>`, which reaches the #374 import commit. This supersedes the plain `git log --follow` check, which stops at the merge and returns nothing. Held children #425, #427 and #428 are unchanged by this.

**Rationale**: a merge import keeps full history but plain `--follow` does not cross it; `-c` shows the merge diff and reaches the pre-merge commits (255 entries for `apps/web/package.json`). Rejected: rewriting the import as a squash or filtered rebase, which would drop or rewrite the imported commits.

**Contract link for moved-file history.** The history requirement of a fold (R2, "git mv to keep history") links to `tests/test_layout.py`, whose no-copy test proves the moved module left nothing behind in the import tree, and to the `git log --follow -c` validate above. This supersedes the #430 link, which named `tests/render/test_render_graph.py`; no frozen validate named that file, so the engine found no evidence. No code changes. Held children #425, #427 and #428 keep their scope:

```forge-replan-dispositions
{
  "children": {
    "425": {
      "disposition": "unchanged"
    },
    "427": {
      "disposition": "unchanged"
    },
    "428": {
      "disposition": "unchanged"
    }
  }
}
```

**Rationale**: the engine matches evidence tests to requirements by file name in the validate commands, so the link must name a test file a validate runs. Rejected: adding a validate for `tests/render/test_render_graph.py`, because that file does not exist on this base and the no-copy test in `tests/test_layout.py` already runs.

### Contract conventions for conformance

Issue #451 (amending #375, from #416). A frozen contract is checked by the engine's conformance step, which matches each requirement to evidence by the test file named in a validate command. Two rules follow:
- A validate row names concrete test files, never a directory.
- Every deliver requirement, guardrail rows included (raw footage stays off the dev server, GPU jobs run low priority), links a test deliverable that a validate runs.

This supersedes the directory validate V1 of #416 (`uv run pytest -q tests/qa tests/test_layout.py`) and its R1, R10 and R11 links to source-only deliverables. No code changes. #416 is re-planned under these rules; the held children below are unchanged. The epic body of #375 only points at this spike, so it needs no edit.

```forge-replan-dispositions
{
  "children": {
    "376": {
      "disposition": "unchanged"
    },
    "381": {
      "disposition": "unchanged"
    },
    "382": {
      "disposition": "unchanged"
    },
    "383": {
      "disposition": "unchanged"
    },
    "384": {
      "disposition": "unchanged"
    },
    "385": {
      "disposition": "unchanged"
    },
    "386": {
      "disposition": "unchanged"
    },
    "387": {
      "disposition": "unchanged"
    },
    "388": {
      "disposition": "unchanged"
    },
    "389": {
      "disposition": "unchanged"
    },
    "390": {
      "disposition": "unchanged"
    },
    "391": {
      "disposition": "unchanged"
    },
    "392": {
      "disposition": "unchanged"
    },
    "393": {
      "disposition": "unchanged"
    },
    "394": {
      "disposition": "unchanged"
    },
    "395": {
      "disposition": "unchanged"
    },
    "396": {
      "disposition": "unchanged"
    },
    "397": {
      "disposition": "unchanged"
    },
    "398": {
      "disposition": "unchanged"
    },
    "399": {
      "disposition": "unchanged"
    },
    "400": {
      "disposition": "unchanged"
    },
    "401": {
      "disposition": "unchanged"
    },
    "402": {
      "disposition": "unchanged"
    },
    "404": {
      "disposition": "unchanged"
    },
    "405": {
      "disposition": "unchanged"
    },
    "408": {
      "disposition": "unchanged"
    },
    "409": {
      "disposition": "unchanged"
    },
    "410": {
      "disposition": "unchanged"
    },
    "411": {
      "disposition": "unchanged"
    },
    "412": {
      "disposition": "unchanged"
    },
    "413": {
      "disposition": "unchanged"
    },
    "414": {
      "disposition": "unchanged"
    },
    "415": {
      "disposition": "unchanged"
    },
    "418": {
      "disposition": "unchanged"
    }
  }
}
```

**Rationale**: a directory validate gives the engine no file name to match, and the contract cannot be edited after it is frozen, so the rule has to hold when the contract is written. Rejected: letting conformance accept a directory as evidence for every test inside it, because it cannot tell which requirement a test covers.

### Contract link for live-stream scheduling (#442)

Issue #480 (amending #442, from #476). The frozen contract of #476 (live-stream entities and scheduling, part 1 of #442) lists deliverable D6, `tests/live/test_live_schedule.py`, without R1 (the live-stream entity) and R14 (the documentation citations). Conformance matches a requirement to evidence by the test deliverable that links it, so R1 and R14 had none, although the test at `tests/live/test_live_schedule.py` already exercises R1 and a citation test can cover R14.

The re-planned #476 lists R1 and R14 in D6.requirements; R14 is covered by a citation test in `tests/live/test_live_schedule.py`. This supersedes the D6 link of #476, under the rule of the section above (every deliver requirement links a test deliverable that a validate runs). No code changes. The epic body of #442 only lists files and acceptance criteria, so it needs no edit. #477, #478 and #479 are held until this merges and keep their scope:

```forge-replan-dispositions
{
  "children": {
    "477": {
      "disposition": "unchanged"
    },
    "478": {
      "disposition": "unchanged"
    },
    "479": {
      "disposition": "unchanged"
    }
  }
}
```

**Rationale**: #476's contract cannot be edited once frozen, so the spike records the corrected link and #476 is re-planned with it. Rejected: a new amendment kind to link requirements, because the existing kinds cannot express it.

## Assumptions

- **Users:** marketers and founders who want product videos without a studio; developers and agents that generate video through the MCP server; operators of render hosts. Admins run the hosted cloud.
- **Core jobs:**
  - brief → storyboard → animatic → approved renders;
  - capture a live product;
  - generate an ad matrix (hook × visual × CTA × aspect);
  - review and approve;
  - export to platforms;
  - learn from performance.
- **Scope:** the full product in one plan. AlterLab's launch film comes first (owner decision, 2026-11-04), with ads and demos as cut-downs of it; then premium and cinema depth; then long-form, review, distribution and cloud.
- **Platforms:**
  - a CLI;
  - an MCP server;
  - a local web review UI;
  - a hosted web app for the cloud;
  - render hosts on Windows or Linux with NVIDIA GPUs.
- **Stack:** Python core (closest to the "Python API" preset) plus TypeScript for capture and the web UI; see Stack.
- **Auth:**
  - local mode needs none; it binds to localhost and keeps a token for the MCP and HTTP API;
  - cloud mode uses email magic link plus Google (Auth.js) and API keys for agents.
- **Data and tenancy:**
  - local: SQLite plus the filesystem;
  - cloud: Postgres with row-level security per workspace, and S3-compatible object storage for media.
- **Integrations:**
  - ElevenLabs (final VO only);
  - AI through the user's own subscriptions: ChatGPT through the official Codex CLI sign-in (text, image generation) and Claude through the official Claude Code sign-in (text, vision, agents). OAuth means no API keys, with keys as an optional fallback;
  - Playwright;
  - Blender 4.5 LTS;
  - ffmpeg;
  - platform exports (YouTube, Meta, TikTok, X, LinkedIn, Reddit);
  - Stripe for the cloud;
  - optional, off by default: tokenbaton (AI capacity across several Claude accounts), computeshare (jobs on spare tailnet machines, including whole-GPU leases) and ForgeDock (skills and failure issues). See Optional integrations.

  Every credentialed integration has a mock provider.
- **Payments:** the cloud uses Stripe usage-based billing (render minutes plus generations) behind a mock in dev. The OSS edition is free; commercial licences are sold off-platform.
- **i18n:** English UI with i18n-ready strings. Captions and VO are multi-language capable later.
- **Compliance:**
  - privacy by default; no end-user PII beyond accounts;
  - uploaded brand assets are customer-owned and deletable;
  - every generated media asset carries licence metadata (voice, music, imagery).
- **Design:** polished brand. The review UI uses shadcn/ui with a dark-first token theme. The marketing site hero routes to `/design`.
- **Deployment:**
  - OSS: PyPI and npm packages plus Docker images on GHCR;
  - cloud: Docker on a VPS for the control plane, with GPU workers (registered hosts or rented GPUs);
  - a staging → main flow.
- **Scale (year one):** tens of self-hosted installs and early cloud workspaces. Rendering is the bottleneck, not the control plane.
- **Budget:** free or hobby tiers until the cloud launch. GPU rendering on owner hardware (legion) for development.
- **Team:** solo maintainer with ForgeDock agents.
- **Timeline:** no hard date; milestones in build order. AlterLab is the first customer (its ads).

## Guardrails

- **Rendering runs only on registered render hosts.** The control plane never imports `bpy` or launches Blender locally. A host guard refuses unregistered execution.
- **No real third-party brands, logos, customer names or OEM marks** (e.g. a laptop maker's logo) in any generated frame unless the brief's owner explicitly supplies and licenses them. The QA gate enforces this.
- **Copy safety:** every on-screen claim and number traces to a source in the brief. Per-brand forbidden words are enforced. No competitor disparagement beyond sourced comparisons.
- **Clarity over atmosphere** by default:
  - legible screens exposed for the UI;
  - no haze or veiling glow;
  - minimal grain;
  - one readable subject per shot.

  A look (see Production pipeline) may add bloom, grain, lens effects or atmosphere, but only within that look's QA thresholds, and UI legibility always wins over the look.
- **Commercial licensing:** media is marked "commercial-safe" only when every voice, music, SFX and image source carries a commercial licence. Exports for paid ads require commercial-safe.
- **Secrets** live only in environment or secret stores; never in specs, recipes, logs or renders.
- **Nothing is published, posted, replied or sent without a recorded human approval.** Uploads, posts, comment replies and sponsor emails are drafted and queued; a human approves each in the review page or dashboard, and scheduled publishing only runs approved items. Below-bar output never reaches that queue (see No-slop quality bar).
- **Raw footage and VODs stay off the control-plane disk.** Only proxies, transcripts, audio stems and small assets are stored there, behind a free-disk check before every write.
- **The owner's work PC is lent, never taken.** GPU jobs there run at low priority with a RAM cap and yield to full-screen or heavy GPU use; lanes are never resized or added.
- **Only licensed or original music and SFX** in final videos; no AI-generated music in published content (Content ID and copyright risk). Facts in scripts carry a source. Sponsor and affiliate content always gets the platform paid-promotion flag and a disclosure.
- **Every automated edit is reversible:** each cut exports OTIO so a human can finish it in an NLE or in Resolve.
- **AGPL-3.0-or-later** for all code, with a CLA on every contribution so dual licensing stays possible. Brand kits and customer assets are not part of the codebase.

## Stack

**Core (`spectracut` Python package):**
- Python 3.12 with uv, Typer (CLI), Pydantic v2 (spec and recipe schemas), FastAPI (local and cloud API), SQLAlchemy plus Alembic (SQLite locally, Postgres in the cloud).
- The official MCP Python SDK for the agent harness. structlog for logging.

**Render host agent (`spectracut-host`):**
- A small Python service installed next to Blender 4.5 LTS on each GPU host.
- It runs Blender headless (`blender -b --factory-startup -P`) with SpectraCut's bpy runtime, and pulls jobs over an authenticated channel: SSH for self-hosted, HTTPS long-poll in the cloud.

**Other components:**
- **Capture (`@spectracut/capture`):** TypeScript and Playwright (Chromium or Edge) with a virtual clock (`page.clock`), producing PNG sequences and DOM-layer exports.
- **Review page (`apps/review`):** a small local page served by `spectracut serve`: the gate queue, a frame-accurate player with audio, approve/reject and frame-pinned comments. No accounts, localhost only. Productions are started and steered from Claude Code (MCP) and the CLI.
- **Web app (`apps/web`):** Vite and React with react-router: script editor, teleprompter, projects and approvals, served by the API. Accounts and billing for the hosted service (M5) are added on top of it later.
- **Media:** ffmpeg for encode and mux, pyloudnorm for loudness, OpenCV and Pillow for QA metrics, and Tesseract (local) for OCR.
- **Local models:** a model runtime on the render hosts' GPUs for every AI job that isn't Claude, ChatGPT or ElevenLabs (see Cost and external dependencies).

**Rationale**:
- Python is where Blender (bpy), the MCP SDK and the media tooling all live. Playwright and the web UI are strongest in TypeScript.
- Rejected: an all-TypeScript core, which would need a Python bridge for every Blender call; and an Electron app, which is heavy and blocks agent and CLI use.

## Repo layout

```
spectracut/
  pyproject.toml                 # uv workspace (core + host)
  src/spectracut/
    cli/                         # Typer commands: plan, board, render, review, serve, hosts, export
    spec/                        # Pydantic schemas: Spec, BrandKit, Brief, Recipe, Shot, Variant
    harness/                     # MCP server + typed tool layer (scene, camera, light, material, screen, inspect, preview)
    recipes/                     # replayable scene recipes, (de)serialisation, hashing
    studio/                      # production graph, departments (subagents), Producer, gates, quality profiles, step ledger
    canon/                       # story bible, universe canon, continuity checks
    edit/                        # Edit timeline model, OpenTimelineIO import/export, conform
    finishing/                   # color management, Looks, compositing graphs, motion typography
    queue/                       # job queue, executors (host pool, computeshare), cache, host registry
    templates/                   # shot template library (Python definitions + assets manifest)
    skills/                      # cinematography + Blender skill pack (markdown prompts, recipes, rubrics, failure corpus)
    storyboard/                  # treatment, boards (image providers), blocking animatic, spec bridge
    critique/                    # vision judge, rubric scoring, revise loop
    writer/                      # brief -> hooks/scripts/VO/shot lists, copy gate
    audio/                       # AudioRecipe, Ardour session writer, SuperCollider cues, music editing, mix, audio critic, captions
    formats/                     # tutorial, explainer, ad, trailer assemblers + edit-rule linter
    qa/                          # automated QA checks + report
    distribution/                # export presets, UTMs, metrics ingest, variant ranking, publish queue + YouTube adapter
    ingest/                      # footage watcher manifests, Asset records, disk-budgeted proxies, transcripts
    clips/                       # gameplay clip mining: audio events, chat replay, highlight miner
    prompter/                    # voice-following teleprompter: streaming ASR aligned to the locked script
    providers/                   # pluggable providers (+ mocks): tts, sfx, image, vision, storage
    api/                         # FastAPI app (local + cloud)
    cloud/                       # tenancy, billing (Stripe), workers, quotas
    render/                      # render graph and placement, GPU worker queue, picker, worker agent
    captions/                    # caption cues and styles, SRT/VTT/ASS export
    db/                          # SQLModel tables, Alembic migrations (db/migrations), session; legacy.py holds pre-merge names
    script/                      # script markdown format and parser
  host/                          # spectracut-host (render host agent) + bpy runtime (runs inside Blender only)
    spectracut_host/
    bpy_runtime/
  packages/capture/              # @spectracut/capture (TypeScript, Playwright)
  integrations/forgedock/        # optional ForgeDock skills (demo, release) and failure-issue writer
  apps/review/                   # local review page (gates, player, comments)
  apps/web/                      # web app (script editor, prompter, approvals)
  site/                          # static marketing site
  brands/examples/spellwise/     # fictional demo brand kit + demo app for acceptance
  docs/engineering/              # this spike, ADRs
  docs/setup/                    # credentials / host setup guides
  tests/                         # pytest (unit, integration with mock providers)
  .github/workflows/             # ci.yml, release.yml, deploy-staging.yml
```

**Rationale**: one repo holds the engine, the host agent, capture and the UI, so a spec change ships atomically across them. The bpy runtime is isolated under `host/`, so the control plane cannot import Blender (a guardrail). Rejected: separate repos per component, whose coordination cost is too high for a solo maintainer.

## Runtime topology

**Self-hosted (day one).** Blender jobs are dispatched by Flamenco (see Built on proven open source); the rest of this section describes SpectraCut's own pieces around it.

**Self-hosted, components:**
- `spectracut serve` on a workstation runs the API, the MCP server, the queue (SQLite) and the review UI on localhost.
- One or more render hosts run `spectracut-host`, registered by SSH key, and pull jobs one GPU job at a time.
- Media lives on local disk, with a content-addressed frame cache keyed by recipe hash.

**Cloud, next step:**
- A control plane (API, web, queue on Postgres, Redis for job leases) on a VPS.
- GPU workers: customers' registered hosts, or a managed pool of rented GPU instances.
- Media in S3-compatible storage (Cloudflare R2), served by a CDN.

**At scale:**
- Worker autoscaling on queue depth.
- Per-workspace render quotas.
- Regional storage buckets.

**Rationale**:
- Rendering dominates cost and latency, so the design centres on a pull-based GPU worker pool that works the same with one home GPU or a fleet. The control plane stays small.
- Rejected:
  - push-based SSH-only execution, which can't cross NAT for customer hosts in the cloud;
  - serverless GPU, which has cold starts too slow for interactive preview loops.

## Data model

| Entity | What it is |
|---|---|
| **Workspace** | cloud tenant; local mode has one implicit workspace |
| **User**, **Membership** | cloud only |
| **ApiKey** | agents and CLI |
| **BrandKit** | palette, type, hero object mesh, logo, tone, forbidden words, claim sources, voice choice |
| **Brief** | product, audience, proof points with sources, offer, CTA |
| **Project** | one campaign or film |
| **Treatment** | concept, acts, logline |
| **Shot** | template id, slots, camera, duration in beats, notes |
| **Board** | image per shot, provider, status: concept, approved, real render |
| **Spec** | format, length, aspects, shots, VO, captions, music, CTA, variant_id |
| **Recipe** | replayable tool-call log for a scene; content hash |
| **Job** | kind: capture, preview, final, mix, export; host; status; timings; cost |
| **Render** | frames, video, sheet; QA report; critique scores |
| **Variant** | spec plus renders plus export ids/UTMs |
| **MetricSample** | platform, variant, views, retention, CTR, cost, signups |
| **Comment** | frame-accurate, on a render or board |
| **LicenseRecord** | per asset: source, licence, commercial-safe |
| **Production** | one film or campaign run through the studio; quality profile, budget, gate settings |
| **CreativeBrief** | the approved output of Discovery: message, audience, proof points, tone, success measure |
| **AudienceProfile** | personas, prior knowledge, objections, platform expectations |
| **Node** | one artifact in the production graph: department, inputs, content hash, status, tier |
| **Gate** | review on a node: Critic scores, human decision, comments |
| **Asset** | modeled object, material, rig, Look, sound or effect recipe; versioned and reusable across productions |
| **StepRecord** | step ledger entry: department, step, cost, duration, scores before and after, accepted |

Relations:
- Workspace 1–n everything.
- Project 1–n Spec; Spec 1–n Shot; Shot 1–n Recipe version.
- Render n–1 Job; Variant 1–n MetricSample.

Retention: media is kept until the project is deleted; caches are evicted LRU by quota.

**Rationale**: specs and recipes are the source of truth and renders are derived and cacheable, so anything approved can be re-rendered exactly. Rejected: storing `.blend` files as the source, which can't be diffed or replayed and drifts from intent.

### Content projects: the merged data model

One hierarchy, from brand down to the metrics that flow back up:

**Project** (a content brand) → **Videos** and **Films** → shots, takes and clips → **Edit** (OTIO) → **Renders** → **Publications**, **Comments** and **Metrics**.

| Entity | What it is |
|---|---|
| **Project** (content brand) | identity (voice guide, tone, house style, audience), goals (for example subscribers, recruitment applications), platform accounts, sources, voice profiles, community channels and its own learning data. Replaces the campaign-level `Project` above, which becomes a Film or Video under it. |
| **Video**, **Film** | one piece of content under a Project: a long video, a Short, a vlog, an ad or a launch film. Owns a Script (versioned markdown with typed Beats and cues), a Production and its Edits |
| **Source** | local footage, live-UI capture, CGI or a YouTube channel (VOD list, audio first, on-demand section download); see Sources |
| **Take**, **Clip** | a span of a source aligned to a Beat or shot, with quality scores; a Clip adds a virality score with reasons and platform variants |
| **Edit** | an OTIO timeline plus a version; the single editable truth for cut, colour, audio and motion decisions |
| **VoiceProfile** | host voiceprint and per-word speaker labels used by ingest and captions |
| **Publication** | platform, status (draft, approved, scheduled, live), remote id, approval record, per-platform variant |
| **Comment** | platform comment with triage label, draft reply and approval (extends the frame-accurate review comment) |
| **Metric**, **BeatInsight** | per-publication views, watch time, CTR and retention curve; retention-to-beat deltas learned per Project |

Tenancy: a Workspace holds many Projects; local mode has one workspace. Retention: proxies are deleted 30 days after publish; transcripts, edits and metrics are kept for good because they are the learning data.

**Migration from the retired content engine.** Existing rows of the retired content engine ([migration note](../setup/migrating-from-reelwright.md)) map onto the merged model, and Alembic migrations (made with the generator) carry them over:

| Retired content engine | Merged model |
|---|---|
| Project (one video) | Video under a default content Project (the creator's channel) |
| Script, Beat, Cue | Script, Beat, Cue on the Video (unchanged) |
| Asset | Source file; the Recordly event log stays attached |
| Take, Edit (OTIO), RenderJob | Take, Edit, Job and Render |
| Clip | Clip |
| Publication, Metric, BeatInsight, Comment | Publication, Metric, BeatInsight, Comment, now scoped by Project |
| Sponsor and Affiliate | records on the Project |

Its M1 databases keep working: the migration chain under `db/migrations` keeps its revision ids, and the old settings prefix and database path are still read, through `db/legacy.py` only (`SPECTRACUT_*` wins).

Steps: create one Project per existing channel, set `project_id` on every Video, Source, Publication, Comment and Metric, then drop the single-tenant assumptions. The migration is reversible until the old tables are dropped in a later release.

**Rationale**: the Project above the Video is what makes the engine multi-brand and keeps learning data from leaking between brands, and Script and Beat remain the source of truth so retention maps back to intent. Rejected: a free-form timeline as the source of truth (analytics could not map back to intent), and a separate schema under the retired name (two models for one footage).

## Security and privacy

- Local mode binds to 127.0.0.1 with a generated token. The cloud uses Auth.js sessions plus scoped API keys with per-key render quotas.
- Render hosts authenticate with per-host keys. Jobs are signed. Hosts execute only SpectraCut's bpy runtime with recipe data, never arbitrary Python from the network, and run with no network access during renders.
- **Postgres RLS by workspace** (cloud). Media URLs are signed and short-lived.
- Secrets come from env or a secret manager only. Captures mask configured selectors (API keys, emails).
- Brand assets are customer-owned, deletable with the project, and never used to train anything.
- No customer data leaves for third-party providers beyond what each provider call needs (VO text, board prompts). This is disclosed in the docs.

**Rationale**: the dangerous surface is remote code execution on GPU hosts and leaking customer brand material, so execution is limited to a fixed runtime fed declarative recipes. Rejected: letting agents send raw bpy code to hosts, which is flexible but unsafe and non-replayable.

## Design system and quality gates

- **Web UI:**
  - shadcn/ui plus Tailwind with a dark-first token theme (the media review reads best on dark);
  - WCAG 2.2 AA;
  - reduced-motion support;
  - frame-accurate players.
- **Video output quality** is a first-class gate: the QA checks (legibility, brand safety, copy, haze, grain, flicker, loudness, safe areas, shot repetition) and the critique rubric.
- **CI:**
  - Python: ruff, mypy, pytest with mock providers;
  - TypeScript: tsc, ESLint, Vitest;
  - a Playwright smoke test of the review UI;
  - a recipe-replay determinism test (headless Blender in CI on CPU at tiny resolution, using the Eevee/Workbench fallback);
  - a schema compatibility check.

**Rationale**: the product's value is the quality of the output, so output quality gets automated gates, not just code quality. Rejected: relying on human review alone, which the AlterLab trailer showed catches problems late and costs many render rounds.

## Route/API map

| Route or endpoint | Purpose | Auth |
|-------------------|---------|------|
| MCP `spectracut` server: `scene.*`, `camera.*`, `light.*`, `material.*`, `screen.*`, `inspect.*`, `preview.*`, `queue.*`, `board.*`, `critique.*` | Agent harness tools | local token / API key |
| `POST /v1/briefs`, `GET /v1/briefs/{id}` | Briefs | session / API key |
| `POST /v1/projects/{id}/plan` | Writer → treatment, specs | session / API key |
| `POST /v1/projects/{id}/boards` | Storyboard frames | session / API key |
| `POST /v1/specs/{id}/render` (preview/final) | Queue renders | session / API key |
| `GET /v1/jobs/{id}`, `GET /v1/jobs?status=` | Queue status | session / API key |
| `POST /v1/captures` | Live-UI capture job | session / API key |
| `GET /v1/renders/{id}` (+ `/qa`, `/critique`) | Render, QA report, critique | session / API key |
| `POST /v1/renders/{id}/comments`, `POST /v1/variants/{id}/approve` | Review | session |
| `POST /v1/variants/{id}/export` | Platform exports | session / API key |
| `POST /v1/metrics/ingest` | Performance data | API key |
| `POST /v1/hosts/register`, `POST /v1/hosts/lease`, `POST /v1/hosts/jobs/{id}/result` | Render host protocol | host key |
| `/` (marketing), `/app/*` (review UI, cloud dashboard), `/settings/billing` | Web | public / session |
| `POST /v1/billing/webhook` | Stripe (cloud) | Stripe signature |

**Rationale**:
- The MCP tools are the primary interface for agents, and the HTTP API mirrors them for the CLI and UI, so every action is scriptable.
- The host protocol is pull-based so it works behind NAT.
- Rejected: GraphQL, which is more complexity than one client set needs.

## Credentials

| Credential or account | Env var(s) | needs-human issue | Mock in dev/CI |
|-----------------------|------------|-------------------|----------------|
| ElevenLabs API (paid plan, commercial licence) | `ELEVENLABS_API_KEY` | ElevenLabs paid plan and API key | `providers/mock_tts.py` (silent WAV with timed markers) |
| AI providers: ChatGPT (images, text) and Claude (vision, text, agents) | none by default: the user's subscription sign-in via the official Codex CLI and Claude Code (OAuth); optional `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` fallback | none (the AI provider layer issue) | `providers/mock_image.py`, `providers/mock_vision.py` |
| Domain + DNS (spectracut.com, .dev, .io) | `CLOUDFLARE_API_TOKEN` | Domains and DNS | n/a (localhost) |
| Cloud VPS + GPU worker account | `DEPLOY_SSH_KEY`, `GPU_PROVIDER_API_KEY` | Cloud hosting and GPU account | local host agent |
| Object storage (R2) | `S3_ENDPOINT`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Object storage bucket | local filesystem storage |
| Stripe (cloud billing) | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Stripe account | mock billing provider |
| Google OAuth (cloud sign-in) | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google OAuth client | magic-link dev mailer |
| Package publishing (PyPI, npm trusted publishing) | `PYPI_TRUSTED_PUBLISHING`, `NPM_TOKEN` | Package registry publishing | `--dry-run` builds |
| CLA bot + trademark clearance | `CLA_ASSISTANT_GIST_URL` | CLA and trademark | n/a |
| Ad platform accounts (YouTube, Meta, TikTok, X, LinkedIn, Reddit) | `YOUTUBE_API_KEY`, `META_ACCESS_TOKEN` | Ad and analytics platform accounts | `providers/mock_metrics.py` |
| Google Cloud OAuth client (YouTube Data and Analytics API) | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | YouTube API OAuth client | `providers/mock_youtube.py` (records uploads, canned analytics) |
| AlterLab Hands sessions for X, Instagram, Facebook and TikTok (sign-in once per site; SpectraCut never sees cookies or passwords) | `ALTERLAB_API_KEY` (scopes `hands:read`, `hands:write`) | Connect social accounts to AlterLab Hands | `providers/mock_hands.py` |
| Licensed music and SFX library | `MUSIC_LIBRARY_API_KEY` | Licensed music library | bundled CC0 test tracks |
| Resolve Studio licence on a bridge host (optional) | none (local scripting API) | none (optional backend) | built-in engine |

**Rationale**: AI calls ride the user's existing ChatGPT and Claude subscriptions through the official CLIs' OAuth sign-in, so a new user needs no API keys and SpectraCut never stores AI tokens. For the hosted cloud, provider terms are checked before subscription sign-in is offered; until then the cloud uses each workspace's own keys. Each remaining external input is something agents cannot create (accounts, payments, legal). Mocks keep every code path testable in dev and CI, so no build issue blocks on a human.

## The studio: a production graph run by agent departments

SpectraCut works the way a CGI studio makes a film entirely in Blender, from understanding what the client wants through to final delivery. Every role is a specialised subagent instead of a person, and independent work runs in parallel. A person can step in at any stage but doesn't have to.

**Positioning: process-driven, not outcome-driven.**
- **Video generation** iterates on outcomes. Each attempt regenerates a whole clip and hopes it comes out right, and fixing one detail usually means regenerating everything.
- **SpectraCut** iterates on the process:
  - direction is settled at the cheap stages (brief, script, boards, animatic, previs) before expensive rendering;
  - every artifact is kept and reused (assets, looks, rigs, sounds);
  - a late change re-runs only what depends on it: re-grade one shot, swap one line of VO, re-render one asset's shots.

  This should make a finished film far cheaper and far more controllable. The claim is measured, not assumed: every production records its GPU minutes, AI usage and revisions, and the benchmark films compare total cost against a video-generation baseline.

**Stages** (what a studio does; each produces reviewable artifacts):

1. **Discovery: what are we making, and for whom?**
   - **Intake:** interview the user about goal, product, offer, deadline and where the video will run.
   - **Product understanding:** read the product's site and docs, and capture the live product.
   - **Audience research:** who exactly is watching (personas), what they already know, what they care about, what they distrust (e.g. developers distrust hype), and what each platform's viewers expect (pace, length, sound-off viewing, hook in the first seconds).
   - **Reference analysis:** break down reference videos the user likes, or category examples, into structure, pacing, shot types and sound.
   - **Style references are briefs.** "Make it feel like Star Wars", "a Warhammer-style episode", "sound like a Nolan trailer": SpectraCut treats a named film, franchise or artist as a style direction, the way a director briefs a crew. The Director and department agents translate it into concrete attributes (e.g. a brass-led orchestral fanfare with leitmotifs, organic-mechanical sci-fi sound design, gothic grimdark production design, low-key lighting with a grit-heavy Look), then make original material with that feel. No lecturing and no refusing a reference.
   - **Output: the creative brief.** One core message, proof points with sources, tone, audience, success measure, constraints. Approved before anything else.
2. **Development: the idea.**
   - Several concepts and treatments written in parallel, each with a logline, a structure and why it fits this audience.
   - The chosen concept becomes a script: VO, on-screen text, beats.
3. **Pre-production: how it will look.**
   - **Mood board and art direction:** palette, lighting mood, materials, typography and the Look.
   - **Style frames:** a few finished-quality key stills (rendered in Blender, with image-generation concepts as a starting point) that fix the look before any animation. These are the "scene mockups."
   - **Storyboard:** a frame per shot, with camera, action and notes.
   - **Animatic:** boards cut to temp VO and music on the edit timeline, to lock timing.
   - **Previs and layout:** grey-box 3D blocking with real cameras and lenses at the locked timing.
   - **Breakdown:** the asset list and shot list. This is the production plan the Producer schedules.
4. **Production: building and shooting it in Blender.**
   - **Assets:** modeling (procedural, geometry nodes, kitbash libraries, device models), materials and look development, rigs.
   - **Shots:** layout, animation (blocking → spline → polish), lighting, CGI effects and simulations.
   - **Live UI:** captures for every screen.
   - **Render:** at the tier the stage needs.
5. **Post-production:** edit, compositing, grade, motion typography, sound design and mix, finishing (see Production pipeline and Sound design and mix).
6. **Delivery and learning:** masters and cut-downs for every platform and aspect, review, distribution, then performance data fed back into Discovery for the next video.

**Departments are subagents.** Each department is an agent with its own skill pack (craft knowledge, recipes, rubric, failure corpus):

| Group | Departments |
|---|---|
| Strategy | Strategist, Audience researcher |
| Story | Writer, Director |
| Art | Art director, Storyboard artist, Editor |
| Production | Previs/layout, Modeler, Look-dev artist, Animator, Lighter, FX artist |
| Post | Compositor, Colorist, Motion designer, Sound designer, Mixer |
| Running the show | Producer, Critic/QA |

- **The Producer** turns the breakdown into a production graph, schedules it, and keeps it within budget.
- **The Director** keeps every department consistent with the brief and the chosen concept.
- **The Critic** reviews every artifact against its rubric before it moves on.

**The production graph works like a build system.**
- Every artifact (brief, script, board, asset, shot, render, mix) is a node with typed inputs, a content hash, and the department that makes it.
- **Parallelism comes from the graph:** independent assets, shots and departments run at once, limited only by GPU leases (computeshare) and AI capacity (tokenbaton).
- **Changes propagate like a build:** changing an asset marks only the shots that use it as dirty; changing the grade re-runs only compositing. Nothing clean is redone.
- **Each stage has a gate:** Critic review, plus optional human approval. By default people approve at the cheap, high-leverage points (brief, concept, style frames, animatic) and the final. Any gate can be set to automatic, or to require a person.

**Quality profiles choose the steps.** How many stages run, how many review loops each gets, and at what render tier depend on the quality wanted:

| Profile | Use | What it adds |
|---|---|---|
| `draft` | quick social posts, internal | brief, script, template shots, preview tier, auto gates |
| `standard` | ads, product updates | + storyboard, animatic, style frames, final tier, sound design |
| `premium` | launch videos | + audience research, multiple concepts, previs, custom assets, animation polish, CGI effects, full grade and mix |
| `cinema` | flagship launch films, long-form | + reference analysis, extra critique rounds per department, hero tier, immersive mix |

Every production shows an estimate before it starts (GPU hours, AI usage, wall time, gates waiting on people), and the user can add or drop individual steps.

**Learning which steps add quality.**
- **Step ledger:** every step records its cost, time, the Critic's rubric scores before and after, and whether people accepted or rejected the result.
- **Over many productions** this shows which steps actually raise quality for which kind of video, and which only add cost.
- **Using it:** the Producer uses the ledger to suggest steps for a quality target and budget ("for launch videos, previs plus a second lighting pass raised scores most per GPU hour").
- **Safety:** profiles start hand-written from studio practice. Learned changes are proposed, checked against the benchmark films, and only then adopted. A change that lowers a benchmark score is rejected.

**Rationale**: studio pipelines exist because fixing a problem gets more expensive at every later stage. Encoding that pipeline as a content-addressed graph gives agents the same advantage: cheap decisions early, local changes late, and reuse everywhere. Making departments separate subagents with their own skills and rubrics keeps each one expert and lets them work in parallel. Rejected:
- one general agent doing everything in sequence: slow, shallow per craft, and a mistake late on forces a full redo;
- end-to-end video generation as the core: outcome-only iteration, weak control over brand, UI legibility and exact text, and no reusable assets.

## Long-form work and the quality strategy

Output quality is the only thing that makes SpectraCut worth using. Everything else (cost, speed, automation) matters only once the result is something a top studio would be proud of. This section sets how SpectraCut gets there, for a 30 s ad and for a 13-minute episode alike.

### From one request to compartmentalised units and back

A request such as "a 13-minute episode, and these things must happen in the story" is broken down top-down and consolidated bottom-up:

```
Production ─ canon (story bible) ─ Episode
   └─ Acts ─ Sequences ─ Scenes ─ Shots ─ department tasks (layout, anim, lighting, FX, comp, sound…)
consolidation:  tasks → shot renders → scene edits → sequence conform → episode master + stems
```

- **Breakdown:**
  - the Writer and Director turn the request into a beat sheet, then a script with scene headings;
  - the Producer breaks scenes into shots, and shots into department tasks, each a node in the production graph with an estimate.
  - A 13-minute episode is roughly 150–300 shots.
- **Canon keeps a long film, and a whole universe, consistent.** Canon can belong to one production or to a universe shared by many productions (characters, worlds, timeline). Each production pins the canon version it uses, so later episodes can't silently change earlier ones. A shared story bible holds everything that must stay the same everywhere: character sheets (model, rig, wardrobe states, voice), environments, props, the Look, the music themes, and per-scene continuity (time of day, damage, who holds what). Every task reads canon instead of re-describing it, and the Critic checks shots against it. Continuity breaks are the main failure in long agent-made films, so canon is a first-class artifact, versioned like code.
- **Consolidation:**
  - shot renders conform into scene edits on the edit timeline, scenes into sequences, sequences into the episode;
  - sound is mixed per scene, then re-recorded for the episode (stems, M&E, loudness for the delivery spec);
  - every level is a node, so a fix in one shot flows up to the master without redoing anything else.

### How quality is reached

1. **Explore wide, commit narrow.** Generate many options where they are cheap (concepts, beats, boards, style frames, previs camera options), score them, keep the best, and only then spend GPU time. The stages a person reviews are the ones where a choice changes the whole film.
2. **Quality comes mostly from assets, not generation.**
   - Agents direct, assemble, light, animate and finish; they don't sculpt hero characters from nothing.
   - SpectraCut keeps a growing asset library: open, commercially usable libraries (e.g. Poly Haven, CC0; Blender Studio open-movie assets, CC-BY), licensed kits, and assets built for earlier productions.
   - New assets are made by look-dev and modeling departments, using procedural modeling and image-to-3D models where their licences allow, and are reviewed before they go into the library.
   - Every asset carries its `LicenseRecord`.
3. **Craft knowledge is encoded, not improvised.** Each department's skill pack holds studio practice: shot grammar, lighting setups, animation principles, editing rules, mix practice. Each also holds a failure corpus of what went wrong before, and reference examples of the target quality (taste anchors).
4. **The Critic is the most important agent.**
   - It reviews frames, contact sheets and short frame sequences (for motion problems) against the department's rubric and the taste anchors, and it judges against the canon and the brief.
   - Its scores are regularly checked against human ratings. Where the two disagree, the rubric is fixed, because a critic that can't tell good from great caps the whole system.
5. **Benchmarks are the definition of quality.** Each capability has reference pieces and a target score, rated by the Critic and by people. Nothing counts as done until it beats its benchmark, and no change ships that lowers one.

### The capability ladder: what is hard

Not all film is equally hard for agents. SpectraCut climbs this ladder, reaching benchmark quality on each rung before relying on the next:

| Rung | Kind of film | Main difficulty | Status of the tools |
|---|---|---|---|
| 1 | Product and device films, UI, typography, abstract CGI | lighting, materials, camera, finishing | achievable at top quality now; the primary use case |
| 2 | Environments, vehicles, machines, space, effects-heavy sequences | asset quality, simulation, scale | achievable with good assets and simulation |
| 3 | Creatures and armoured figures in action, little facial acting | body animation | needs motion libraries and AI motion models plus heavy critique |
| 4 | Character drama with dialogue, faces and acting | facial performance, lip sync, acting over long scenes | the hardest problem; tools are improving fast but are not yet at film quality without people |

A 13-minute narrative episode lives mostly on rungs 3–4. The architecture (graph, canon, departments, consolidation) supports it from the start. Its quality depends on character animation, which is the area to invest in and benchmark hardest:
- motion libraries and AI motion generation;
- facial animation driven from VO;
- a human-in-the-loop animation polish gate for `cinema` productions until the benchmarks show agents can match it.

**Render budget for long-form.** 13 minutes at 24 fps is 18,720 frames.
- At about 2 GPU-minutes per final Cycles frame that's about 620 GPU-hours, or roughly 13 days on two cards.
- With Eevee-based looks at about 10 s per frame it's about 50 GPU-hours.

So long-form productions:
- choose looks partly by render cost;
- render previews and the animatic on Eevee;
- spend Cycles time only on approved shots;
- if a deadline ever needs more, the same executor interface could take extra GPUs, but nothing depends on that: the plan is sized for the cards on the tailnet.

**Style references are welcome.** "An episode that feels like Warhammer" is a style brief: SpectraCut builds an original setting, characters and sound with that aura (see Discovery). What it makes is new material in the spirit of the reference, not copies of a franchise's actual characters, logos, melodies or recordings. Long-form test pieces and the cinematic universe use original worlds built this way.

**Rationale**: long films fail on consistency and character performance more than on single-frame beauty. A versioned canon, hierarchical consolidation and a calibrated Critic target the first. Assets plus motion tools plus a human polish gate target the second until the tools close the gap. Climbing the ladder from product films keeps SpectraCut useful and ground-breaking on the work RapierCraft needs now, while building toward narrative film. Rejected:
- promising narrative-film quality before the benchmarks show it;
- generating characters and acting end to end with video models, which loses continuity, control and reuse across a 13-minute episode.

## Production pipeline: from shots to a finished film

The harness, templates and capture make shots. A launch film also needs the stages a studio runs after that. Each stage is declarative (part of the spec or recipe), so a finished film can be re-rendered exactly and revised by an agent or a person.

```
brief → script/VO → storyboard → animatic (edit timeline)
      → shots: 3D (Blender) + live UI (capture) + motion type + CGI effects
      → render passes (beauty, AOVs, cryptomatte, depth, motion vectors)
      → comp + finishing (lens, grade, grain)  → sound design + mix
      → conform to timeline → masters (per aspect, HDR/SDR) → QA + critique → review
```

- **Edit timeline as a first-class model.** The edit is an `Edit` object: tracks of clips with in/out points, transitions, speed ramps, J/L audio cuts and markers. It starts in the animatic and stays the single timeline through finishing. It imports and exports **OpenTimelineIO**, so a cut can round-trip to DaVinci Resolve or Premiere for human finishing and come back. Editing rules (cut on motion and beat, shot-scale variety, pacing curves per format) live in the edit-rule linter and the skill pack.
- **Look development and color.**
  - Scene-referred color end to end: Blender renders linear EXR, and the view transform is AgX, or ACES 2 where a project needs it.
  - A **Look** is a versioned preset: grade (a CDL or LUT per look), lens (chromatic aberration, vignette, distortion, halation), bloom, grain, motion blur and depth of field rules. Brand kits pick looks.
  - Masters are SDR Rec.709 by default, with optional HDR (Rec.2100 PQ) for platforms that take it.
  - QA reads each look's thresholds (grain, haze, bloom) instead of one global limit.
- **Render passes and compositing.** Final renders write multilayer EXR with AOVs (diffuse, glossy, emission), cryptomatte, depth and motion vectors. Compositing is a declarative node graph per shot: screen glow kept separate from the scene, UI sharpening, glints, light wraps, relighting tweaks without re-rendering. It runs in Blender's compositor on the render host. Changing the grade or comp re-runs only compositing, not the render.
- **Motion typography.** A typography engine for titles, kinetic type, lower thirds, UI callouts and end cards:
  - type in 3D (extruded, depth-of-field aware) and 2D (crisp, pixel-aligned overlays);
  - animated by named presets (tracking reveals, mask wipes, per-glyph staggers, match cuts from UI text to titles) with easing curves;
  - brand fonts from the brand kit, with licence checks;
  - every on-screen word still passes the copy gate.
- **CGI effects.** A library of effect recipes: particles and dust, light streaks and sweeps, glass and refraction, liquid and simulations with baked caches, UI elements dissolving into particles, holographic or volumetric beams. Each is a parameterised recipe with a render-cost estimate and a QA profile. Simulations are baked once and cached by recipe hash, so finals replay them identically.
- **Sound design and mix:** a full post-production sound department built on open-source tools. See Sound design and mix.
- **Quality tiers.** Each render runs at a tier:
  - `preview`: Eevee/Workbench, half resolution, warm GPU session, seconds per frame;
  - `review`: Eevee or low-sample Cycles at full resolution;
  - `final`: Cycles with denoising, full passes, comp and finishing;
  - `hero`: higher samples, 4K masters, ProRes 4444 or EXR deliverables.

  Approval at one tier unlocks the next, so final and hero GPU time is spent only on approved shots.
- **Benchmark films.** Quality is tracked against a set of reference pieces: a device launch, an app walkthrough, a 30 s ad, a title sequence. Each has a rubric scored by the critique loop and by a human. A change that lowers a benchmark score is a regression, like a failing test.

**Rationale**: the gap between "a correct render" and "a launch film" is finishing: edit, color, comp, type, effects and sound. Building these as declarative, cached stages keeps every film reproducible, lets agents revise one stage without redoing the others, and lets a person take over in Resolve through OpenTimelineIO at any point. Rejected:
- baking the look into the render, which forces a re-render for every grade change;
- a closed internal timeline format, which locks out human editors;
- one global "clarity" threshold for every style, which would forbid deliberate cinematic looks.

## Sound design and mix

Target: film-grade sound, built the way a feature-film post sound team works, on open-source tools that SpectraCut drives from code. Sound is declarative like picture: an `AudioRecipe` attached to the edit timeline describes every cue, layer, bus and automation curve, renders deterministically, and can be opened by a human sound designer in a real DAW.

**The departments SpectraCut covers:**
- **Dialogue/VO:** clean-up (noise, de-ess, de-click, room tone), level riding, timing to picture, and alternate-language VO.
- **Hard effects and designed sounds:** hits, impacts, whooshes, risers, drops, braams, glitches, UI sounds, built in layers (sub, body, transient, air/tail).
- **Foley-style detail:** clicks, taps, typing, scrolls, device handling, glass and metal touches, synced to the exact frame.
- **Backgrounds and ambiences:** room tones, abstract beds and textures under scenes.
- **Music editing:** the music cut to picture (re-edited at bar and beat boundaries, time-stretched where needed, stingers and endings landed on the end card), working from stems where available.
- **Re-recording mix:** dialogue, music and effects buses, ducking and sidechain, EQ to stop music masking VO, reverbs that match each shot's space, automation following picture.
- **Deliverables:** stereo master, stems (DX/MX/FX), an M&E track (music and effects with no dialogue, for other languages), and a 5.1 and object-based immersive (7.1.4) master for film work.

**Where cues come from (the advantage over a normal sound team):** SpectraCut knows exactly what happens on screen, so most cue placement needs no guessing:
- the edit timeline gives cuts, transitions and speed ramps;
- recipes give camera moves (speed, distance), object motion, impacts, and effects such as particle bursts;
- live-UI capture gives every click, keystroke, scroll and page change, with frame times;
- motion typography gives each title's reveal and hit.

A sound-design agent (with a sound-design skill pack and rubric) turns those events into cues: which sound family, how big, what layers, what pitch and timing offsets. Event parameters drive the sound: a faster camera move gives a longer, brighter whoosh; a bigger title gives a heavier hit.

**Open-source stack:**

| Job | Tool | Why |
|---|---|---|
| Mix engine and human hand-off | **Ardour** (GPL) | A full DAW with buses, automation, LV2/VST3 plugins and Lua scripting. SpectraCut writes an Ardour session from the `AudioRecipe` and renders it headless, so a person can open the exact mix and keep working. |
| Procedural sound design | **SuperCollider** (GPL), non-real-time rendering | Synthesises whooshes, risers, impacts, drones and UI tones from parameters, deterministically and offline, with no sample library needed. |
| Clip processing in Python | **Pedalboard** (GPL) | Applies EQ, compression, reverb, pitch and time effects and hosts VST3 plugins from Python, for per-clip prep and quick previews. |
| Pro processing plugins | **LSP Plugins**, **x42**, **Airwindows**, **Dragonfly Reverb** | Mastering-grade EQs, compressors, limiters, convolution and algorithmic reverbs, true-peak limiting and loudness meters. |
| Synths for designed sounds | **Surge XT** (GPL) | Presets for risers, pads, impacts and textures, driven by the cue parameters. |
| Time-stretch and pitch | **Rubber Band** (GPL) | High-quality stretching so music and effects fit picture exactly. |
| Music analysis and stems | **librosa**, **Essentia** (AGPL), **Demucs** (MIT) | Beats, bars, downbeats and sections for cutting music to picture; stem separation when the licensed track has no stems. |
| Dialogue clean-up | **DeepFilterNet**, **RNNoise** | Noise removal on recorded or synthetic VO. |
| Immersive and surround | **EBU ADM Renderer / EAR Production Suite**, **IEM Plugin Suite** | Object-based mixes and ADM BWF deliverables; ambisonic beds and spatial reverbs. |
| Loudness and QA metrics | **pyloudnorm**, ffmpeg `ebur128`, x42 meters | Integrated and short-term loudness, true peak, loudness range. |
| Sound library search | **CLAP** audio-text embeddings | Search the local library by description ("glassy short whoosh, rising"). |

The exact versions, and whether each tool's headless mode works as needed (especially Ardour's headless render from its Lua tool), are confirmed in the first audio issue before the design depends on them. Every tool runs as a separate program or library call. None of them is copied into SpectraCut's code, so their licences stay compatible with AGPL distribution.

**Where the sounds come from:**
- **Generative audio is a main source, not a fallback.** AI audio models produce the bulk of designed sound and score: original, high-quality, and owned by the user under the model's commercial terms.
  - **Sound effects and designed layers:** local text-to-audio models generate impacts, whooshes, textures and ambiences from each cue's description.
  - **Foley:** video-to-audio models generate sound matched to the rendered picture.
  - **Score:** local music-generation models on a render-host GPU generate music from a brief written by the sound-design agent, in stems where possible, then cut to picture.
  - Generations are prompted from the cue (event type, size, duration, the Look's sonic palette), several candidates are generated in parallel, and the audio critic picks the best. The DAW then handles exact timing, layering and the mix, which generation alone can't do frame-accurately.
- **Procedural** (SuperCollider, Surge XT) for precisely shaped elements: risers that must peak on an exact frame, UI tones, sub drops.
- **Libraries** the user owns (e.g. the Sonniss GDC bundles, paid libraries), indexed locally and searchable.
- **Bookkeeping, not friction:** every sound records where it came from (model and plan, library, procedural). That's automatic, so the user can show provenance for any master; it never interrupts the creative process. The one hard rule: material from sources marked non-commercial (e.g. BBC Sound Effects) doesn't end up in a master you publish.

**Delivery specs** (per-platform loudness presets):
- streaming and social: −14 LUFS integrated, ≤ −1 dBTP;
- broadcast: EBU R128 −23 LUFS, or ATSC A/85 −24 LKFS;
- film and streaming-service masters: dialogue-gated targets (e.g. −27 LKFS) with the delivery stems.

**Audio QA:**
- **Metric checks:** loudness and true peak per delivery spec; no clipping; stereo phase correlation and mono compatibility; VO intelligibility (music and effects kept below VO in the speech band); sync (every cue within one frame of its event); no unintended silence or abrupt cut-offs; and repetition, meaning the same sample not reused too close together.
- **Critique: an audio critic that actually listens.** Text-and-image models can't hear, so the audio critic is a stack of models that do. Each layer covers what the one below can't:
  1. **Exact metrics** (above): loudness, peaks, phase, sync, masking, repetition. Cheap, deterministic, run on everything.
  2. **Learned quality predictors** score each stem and the mix without a prompt:
     - Meta's **Audiobox Aesthetics** (CC-BY 4.0) scores production quality, production complexity, enjoyment and usefulness for speech, music and sound effects;
     - speech MOS predictors such as **UTMOS** and **DNSMOS** score VO.
     These catch thin, muddy or badly produced audio. Known biases (an independent review found it can rate low-bitrate audio too highly, and it favours some vocal styles) mean they flag problems rather than decide on their own.
  3. **An omni model that listens:** an audio-native model hears the mix, or the video with its sound, and answers the rubric questions: does every major cut land on a transition sound, does the riser peak on the title, does the music's energy match the edit, is the VO always clear, does anything sound cheap or out of place.
     - Runs locally: an open omni model on a render-host GPU. Qwen3-Omni's Q4 quantisation needs about 19 GB of VRAM, more than the 4070 Ti's 12 GB, so the audio tool check picks between a smaller omni model that fits in 12 GB and splitting a larger one across both cards.
  4. **Calibration against people:** the stack's scores are checked against your ratings of the same mixes, and weighted by how well each layer agrees with you.

  Human approval of `final` audio stays on until calibration shows the critic agrees with people on the benchmark mixes; then it becomes a setting like every other gate. Commercial music generators (e.g. Suno) don't publish their internal quality models, so SpectraCut doesn't depend on them.

**Rationale**: a film-grade result needs a full mix environment, not a chain of ffmpeg filters. Generating an Ardour session keeps the mix inspectable and lets a human sound designer take over at any point, just as OpenTimelineIO does for the picture edit. Procedural design in SuperCollider gives a large range of owned, commercial-safe sounds from parameters, and suits cues driven by exact on-screen events. Rejected:
- ffmpeg filter graphs as the mix engine: no plugin hosting, buses or automation, and no human hand-off;
- a closed DAW such as Reaper (scriptable but not open source) as the required engine; it can be added later as an optional export target;
- generative audio with no DAW behind it: models give great raw sound, but frame-exact timing, layering and a real mix need the session.

## Cost and external dependencies

Cost has to be absolutely low. SpectraCut uses exactly three external services; everything else runs on the user's own GPUs or inside SpectraCut.

| External service | Used for | How cost stays low |
|---|---|---|
| **Claude** (Claude Code sign-in) | agent departments, Critic (vision), writing | subscription, not per-token; spread over accounts with tokenbaton; minimal per-call context; results cached by content hash |
| **ChatGPT** (Codex sign-in) | text, concept images and boards | subscription; local image models do bulk exploration, ChatGPT is used where it's clearly better |
| **ElevenLabs** | final VO only: it's the one thing local models can't match yet | temp VO for boards and animatics is generated locally; ElevenLabs runs once per line after the script is locked; cached by text, voice and settings, so only changed lines are regenerated |

**Everything else is local**, as models on the render hosts' GPUs (4070 Ti, 12 GB; 3070 Laptop, 8 GB) or as code in SpectraCut:

| Job | Local approach |
|---|---|
| sound effects, designed layers, ambiences | local text-to-audio models, plus procedural synthesis |
| foley matched to picture | local video-to-audio model |
| score and music | local music-generation model, cut to picture in the DAW |
| temp VO, scratch dialogue | local text-to-speech |
| listening audio critic | local omni model plus Audiobox Aesthetics and speech MOS predictors |
| captions and alignment | local Whisper |
| stems, beat analysis, dialogue clean-up | Demucs, librosa and Essentia, DeepFilterNet |
| image exploration, textures, style-frame variations | local diffusion model |
| 3D assets from concept images | local image-to-3D model |
| character and creature motion | local motion-generation models plus motion libraries |
| OCR for copy QA | Tesseract |
| sound library search | local CLAP embeddings |

Rules:
- **Model choice:** each local model is picked in a tool check that measures quality on the benchmarks, VRAM fit (12 GB and 8 GB cards) and speed. Models are swappable providers with mocks, so a better open model can replace one without touching the pipeline. Only models whose output can be used commercially are eligible; that's checked once at selection and never comes up again in use.
- **Sharing GPUs between models and Blender:** model jobs take GPU leases like renders do. The Producer batches model work (e.g. all sound-effect generation for a scene at once) so models load once, and keeps warm model sessions just like warm Blender sessions.
- **A cost ledger per production:** ElevenLabs characters used, AI subscription usage per account, GPU hours per card. A production shows its estimate before it starts and can carry a hard cap on external usage.
- **Infrastructure for the hosted cloud edition is separate.** The cloud (later) needs its own hosting, storage, payments and sign-in. Those are costs of running a service, not of making a film, and the self-hosted studio never needs them.

**Rationale**: the user already pays for Claude and ChatGPT subscriptions and owns the GPUs, so the marginal cost of a film should be close to electricity plus ElevenLabs characters for the final VO. Open models now cover sound effects, music, speech recognition, image exploration and analysis well enough when paired with a strong critic and a real DAW. Rejected:
- paid APIs per capability (music licensing, stock sound, hosted image or audio models): each adds a bill per film and a dependency;
- ElevenLabs for sound effects and temp VO: it would spend paid characters on work that local models do well enough.

## Built on proven open source, folded into one install

SpectraCut starts where the best open-source Blender work ends instead of rebuilding it. Everything below is **folded into SpectraCut**: `spectracut setup` installs, configures, versions and updates each piece on the control plane and render hosts, so the user installs one product and never configures Flamenco, Ardour, models or asset packs by hand. Components run as separate processes or bundled add-ons, pinned to tested versions. SpectraCut writes its own code only where nothing good exists or where it's the core of the product: the production graph, recipes, departments, the Critic, device mockups, motion typography and finishing node groups.

**Infrastructure:**

| Component | What it gives SpectraCut | How it's folded in |
|---|---|---|
| **Flamenco** (Blender's render farm manager, GPL) | proven Manager/Worker job dispatch, native Windows and Linux workers, worker tags per GPU, REST API | replaces our own host agent and Blender queue. SpectraCut runs the Manager on the control plane and installs native Workers on render hosts, so Eevee gets full GPU access on Windows. A custom `spectracut-shot` job type compiles recipes into tasks; workers run our recipe runner. Needs shared storage: a Samba share on the control plane, mapped on each host over Tailscale, to be proven first. No warm sessions in Flamenco, so preview sessions stay our own service. |
| **OpenTimelineIO** | the industry timeline model and adapters | the `Edit` *is* an OTIO Timeline, with our shot hashes in metadata; no custom timeline format |
| **OpenColorIO** (ships in Blender) | AgX and ACES configs, looks and transforms | Looks are OCIO looks plus CDL/LUTs; review playback uses the same config |
| **Kitsu / Zou data model** (AGPL) | the studio-standard model of episodes, sequences, shots, assets, tasks, casting, versions and review states | SpectraCut mirrors this model in its own tables (no extra server to run). An optional Kitsu sync lets a human team track and review in Kitsu |
| **OpenAssetIO, AYON, Blender Studio tools** | asset references, publish and version handling | design reference for the asset library and publishing |

**Agents driving Blender:**

| Project | What SpectraCut takes |
|---|---|
| **Blender Lab MCP** (official, GPL) | fork as the base of the harness: one module per tool, a headless `_for_cli` path, and **API and manual docs-search tools**, so agents look up exact bpy signatures instead of guessing. SpectraCut adds its typed scene, camera, light, material, screen and preview tools and recipe logging on top, plus a real sandbox (hosts run recipes, not arbitrary code) |
| **VIGA** (MIT) | the Critic loop: a mandatory plan first, generate → render → separate verifier → revise, a sliding window of recent plans, diffs and renders with the recipe as the full state, undo, and best-of-N candidates |
| **BlenderGym** (research) | the verifier-agreement protocol for calibrating the Critic against people, and the budget rule: with few iterations, spend more on generating candidates; with many, spend more on verifying |
| **BlenderAlchemy** (research) | pairwise comparison: the Critic picks between two candidates rather than only scoring each, which judges more reliably |
| **Frugal Blender MCP, ahujasid/blender-mcp** (MIT) | keep tool context small (a `discover` tool instead of loading every schema), a multi-view `look` tool (solid, material, rendered, wireframe, auto-framed angles) |
| **SceneActBench, 3DCodeBench, BlenderWorld** (MIT/Apache) | harnesses to seed SpectraCut's benchmark runner: headless Blender tasks scored against hidden ground truth |

**Craft building blocks:**

| Area | Adopted | Role |
|---|---|---|
| Environments | **Infinigen** (BSD) | procedural terrain, nature, weather, creatures and materials, seeded and headless, wrapped as typed tools (`world.generate(biome, seed)`) |
| Assets and lighting | **Poly Haven** (CC0) and its API, **ambientCG** (CC0), **Kenney** (CC0), **BlenderKit** (per-asset tracking) | seed the asset library: HDRIs, PBR materials, models |
| Camera | **Camera Shakify** (CC0 shake data) | real handheld camera motion, baked to keyframes in recipes |
| Characters | **MPFB2** (MakeHuman), **Rigify** | generated humans with standard rigs, as the base for look-dev |
| Motion | **Rokoko retargeting**, **CMU mocap**, Rokoko's free library, own capture | retarget motion to any rig; motion models trained only on data usable for commercial output |
| Lip sync and faces | **Rhubarb Lip Sync** now, **NVIDIA Audio2Face-3D** next | visemes from VO on CPU today; higher-quality local facial animation via a Blender port |
| Liquids | **FLIP Fluids** (optional paid licence) | hero liquid simulations when a production needs them; Mantaflow otherwise |

**Built by SpectraCut, because nothing good exists:** the device mockup rig (screen node group with a moire-free pixel grid, glass and bezel layers, live UI as a video texture), motion typography (typed presets on drivers and shader nodes), finishing node groups (glare, lens distortion, halation, grain, chromatic aberration), and agent cinematography (no open work does camera direction or animation timing well; the skill packs and Critic carry it).

**Rationale**: these projects are maintained by Blender's own developers, the ASWF and serious research groups, and they already solved hard problems (job dispatch on mixed Windows/Linux GPUs, timelines, color, procedural worlds, agent-Blender loops). Folding them into one install keeps SpectraCut simple to run while starting far above zero. Rejected: writing our own render farm, timeline, color pipeline or procedural nature; and requiring users to install and wire up each tool themselves.

## Optional integrations: tokenbaton, computeshare, ForgeDock

SpectraCut works fully without these three. Each is off by default, turned on by one config block, and detected at startup; `spectracut doctor` reports which are on and whether they're healthy. None of them changes a spec, a recipe or a render: they only change where work runs, which account pays for AI calls, and who gets told about failures.

```
                  ┌──────────── ForgeDock ────────────┐
                  │ skill: spectracut demo / release  │◄── issues for repeated QA/critique failures
                  └───────────────┬───────────────────┘
                                  │ CLI / MCP
                                  ▼
  AI providers ◄── provider layer ── spectracut (control plane: API, MCP, queue)
  (claude via                          │ executors
   tokenbaton-exec)        ┌───────────┴─────────────┐
                           ▼                         ▼
                  spectracut-host (pull)     computeshare router (push)
                  registered GPU boxes        └─ sandbox: spectracut-host --once
                                                 (CPU slice or GPU slice)
```

### tokenbaton: more AI capacity across several Claude accounts

- **Command:** the Claude provider runs `ai.claude_bin` (default `claude`). Locally it points at `tokenbaton-exec`, which picks the account with the most room on every call. The interactive `claude-go` / `tokenbaton` launcher is not used for headless calls.
- **Capacity check:** before starting a job that makes many AI calls (critique loop, ad matrix writing), the queue asks the provider for capacity. With tokenbaton present that's `tokenbaton --pick`; without it, it's the last rate-limit response seen. When no account has room, the job waits in a `waiting_for_ai` state and resumes when the reset time passes, instead of failing halfway through a revise loop.
- **Rate-limit errors** from any Claude or Codex call are parsed into a typed `ProviderExhausted(reset_at)` error, so the same waiting logic works for single-account users.
- **Isolation:** provider calls run with a minimal config (no user plugins, MCP servers or hooks), which matters more when tokenbaton spreads the overhead across accounts.

**Rationale**: the bottleneck for agent-heavy formats is subscription usage, not GPUs. Making "out of AI capacity" a normal queue state helps every user; tokenbaton is then just a better capacity source. Rejected: building account rotation into SpectraCut, which duplicates tokenbaton and doesn't belong in a distributed product.

### computeshare: run jobs on spare machines on the tailnet

computeshare already places Docker sandboxes on enrolled hosts by reserved CPU and memory, renews leases, and cleans up. SpectraCut uses it as a second **executor** next to directly registered `spectracut-host` machines.

- **Executor interface:** the queue hands a job to an executor. `HostPoolExecutor` (default) leaves it for registered hosts to pull. `ComputeshareExecutor` calls the router's `POST /sandboxes` with a SpectraCut image and the job id, keeps the lease alive by polling `GET /sandboxes/:id`, and deletes the sandbox when the job ends or is cancelled.
- **Same protocol inside the sandbox:** the sandbox runs `spectracut-host --once --job <id>`, which pulls that one job over the normal host protocol, then uploads results to the control plane's storage. So signing, the execution guard and the recipe-only runtime are identical on both paths, and large frame sequences never pass through the router.
- **Job routing:**
  - CPU jobs (capture, ffmpeg mux, QA checks, audio mix) can go to CPU slices today.
  - Blender jobs need GPU slices (below), or fall back to registered hosts.
  - Each job kind declares `cpus`, `mem_gb`, `gpus` and `vram_gb`; the executor only offers it to a backend that can meet them.
- **Images:** computeshare today pre-pulls one lane image. It gains a per-client allow-list of images (`spectracut-worker:cpu`, plus GPU images if the Docker path is kept), pre-pulled at enrollment, never pulled during a launch.
- **Auth:** SpectraCut gets its own router client token, separate from ForgeDock's, with its own concurrency cap, so renders can't starve ForgeDock lanes or the reverse.

**Rationale**: computeshare already solves placement, capacity reservation and cleanup on a mixed Windows/Linux fleet. Reusing it means one pool of spare machines serves both ForgeDock lanes and SpectraCut renders. Running `spectracut-host` for every job keeps one execution path to secure and test. Rejected: SpectraCut talking to computeshare agents directly (duplicates the router), and passing frames through the router's result endpoint (it's built for small JSON results, not gigabytes of PNGs).

### computeshare GPUs: whole cards for renders, previews and other GPU work

The target fleet today: `archlinux` (control plane and computeshare router, no GPU), `legion` (RTX 3070 Laptop, 8 GB) and `mrdubey-1` (RTX 4070 Ti, 12 GB), both Windows. The goal is that SpectraCut can use both cards fully, through computeshare, for final renders, fast previews and mockups, and other GPU work.

- **Whole-GPU leases.** A GPU is reserved as a unit, never sliced: Blender, NVENC and local models all expect the whole card. Agents advertise each card (model, VRAM, driver, capabilities: `cuda`, `optix`, `opengl`, `vulkan`, `nvenc`), detected with `nvidia-smi` on the Windows side. The router places a GPU job only on a free card that meets its `vram_gb` and capabilities, and prefers the bigger card for heavy jobs.
- **Blender runs natively through Flamenco; computeshare manages the fleet.** Eevee and Workbench (fast previews and mockups) need full OpenGL/Vulkan on the NVIDIA driver, which WSL2 doesn't reliably give, so Blender runs as a **native Flamenco Worker** on each Windows host. computeshare installs and updates that worker, tags it per GPU (model, VRAM, capabilities), and applies the host's lending mode by putting the worker to sleep or waking it through Flamenco's API. computeshare's own Docker sandboxes keep running CPU jobs, local models and ForgeDock lanes. A benchmark on `legion` (Cycles, Eevee, Workbench and NVENC, WSL vs native) confirms the split before it's relied on.
- **Warm GPU sessions for speed** (SpectraCut's own preview service; Flamenco starts a fresh Blender per task). Start-up dominates short preview renders: launching Blender and loading the scene often takes longer than rendering a preview frame. SpectraCut can hold a **session lease** on a card. Blender stays running with the scene loaded, and each preview or mockup only applies recipe changes and renders. The lease ends after an idle timeout (default 10 min) or when the session ends. Final renders use fresh one-shot jobs so they stay reproducible.
- **Using both cards at once:**
  - finals are split **by shot** across cards, so every frame of one shot comes from one machine;
  - previews may be split **by frame** across cards for speed;
  - the frame cache key includes the render profile (Blender version, GPU model, driver), so frames from different machines are never mixed in a final shot.
- **Other GPU work ("whatever"):** the same lease runs allow-listed GPU job kinds besides Blender:
  - NVENC encodes for review proxies and fast exports;
  - local image, audio, music, 3D and motion models (see Cost and external dependencies);
  - local speech models (e.g. Whisper) for caption timing.

  Each is a provider with a mock, like every other integration.
- **Your machines stay yours.** Each GPU host has a lending mode, set per host and switchable from the tray or `computeshare` CLI:
  - `dedicated`: always lend the card;
  - `when-idle`: stop taking new GPU jobs while you're at the machine or a full-screen app or another heavy GPU process is running; a running job finishes its current frame, then the rest of the shot moves to another card;
  - `off`.

  Laptops (`legion`) only take GPU jobs on AC power, and hosts report GPU temperature so the router can back off a hot card.

**Rationale**: renders and fast previews are where SpectraCut's time goes, and two consumer cards on the tailnet are enough for real speed if both are used fully and Blender stays warm between previews. A native runner is expected because Eevee and Workbench need full OpenGL/Vulkan, which WSL2 doesn't reliably provide; measuring first avoids building it if WSL turns out good enough. Rejected:
- fractional GPU slices, which Blender can't use well;
- splitting final shots by frame across different GPUs, which risks visible differences between machines;
- a cloud GPU for development, since the owner's cards are free and on the tailnet.

### ForgeDock: SpectraCut as a tool in the dev pipeline

- **Skills shipped from this repo** (`integrations/forgedock/`), installed only if ForgeDock is present:
  - `spectracut-demo`: after a PR deploys to staging, capture a short clip of the changed flow (live-UI capture plus mux, no Blender) and attach it to the PR. The flow comes from a `demo:` block in the issue or a recorded interaction script.
  - `spectracut-release`: turn the release notes ForgeDock already writes into a 30–60 s release video (and 9:16 cut), queued for human review, never auto-published.
  - `/design` hand-off: ForgeDock's render-critique loop can call SpectraCut's critique tools (`critique.*` over MCP) to score a rendered page against a rubric.
- **Failure issues:** when a shot fails QA or the critique loop after `max_revisions`, SpectraCut can file a GitHub issue in ForgeDock's issue format: the failing check, the template and recipe hash, the worst frames attached, and the guardrail involved. Off by default; rate-limited to one issue per template and failure kind; deduplicated against open issues.
- **No dependency the other way:** SpectraCut never imports ForgeDock or reads its state; the integration is a skill pack calling SpectraCut's CLI and MCP, plus issues written through `gh`.

**Rationale**: SpectraCut's CLI and MCP server already make it scriptable, so ForgeDock support is mostly packaging: skills plus an issue writer. PR demo clips need only capture and mux, so they're the earliest useful piece. Rejected: running SpectraCut's agent work as ForgeDock lanes; lanes are built for long repo-changing jobs, while SpectraCut makes many short AI calls that its own queue handles better.

## Hosted service: prompt to finished video (M5)

The long-term product: anyone types a prompt and gets a finished video, better than any video-generation model, because it's made by a studio pipeline rather than sampled in one pass. Nothing here is built before M5, but the earlier milestones must not block it.

- **Same studio, fully automatic.** The service runs the same production graph with every gate set to the Critic instead of a person. Discovery works from the prompt alone, asking at most a couple of clarifying questions. The user can still step in at style frames or the animatic if they want control, which video generation can't offer.
- **Service tiers map to quality profiles:**
  - `fast`: draft profile, templates, Eevee, minutes;
  - `standard` and `premium`: hours;
  - `cinema`: long-form, days, with an optional human polish pass.

  The cost ledger prices each tier from real GPU and AI usage.
- **Why it can win:**
  - exact text and UI;
  - consistent characters and products across shots and episodes;
  - edits that change one thing without regenerating everything;
  - real sound design and a real mix;
  - any length;
  - reusable assets;
  - deliverables (stems, OTIO, masters) a professional can take further.
- **Proof:** a standing benchmark compares SpectraCut against leading video-generation models on the same prompts, scored by the Critic and by blind human raters. The marketing claim is whatever that benchmark shows.
- **What changes for a public service:**
  - **AI:** provider API keys under the service's own account, not personal subscription sign-in. AI cost becomes a per-production cost and goes into pricing.
  - **GPUs:** a cloud GPU fleet (rented or owned) next to customers' own registered hosts. Flamenco is designed for about 100 machines, so the executor interface allows a larger dispatcher later.
  - **Tenancy:** workspaces, isolated storage per customer, quotas, and Stripe billing per minute rendered and per production tier.
  - **Content policy and moderation:** a public prompt box needs a usage policy and screening of prompts and outputs, e.g. sexual content involving minors, impersonation of real people, and harassment.
- **Local-first stays:** the self-hosted studio keeps its three-external-services rule and zero hosting costs. The hosted service is a separate deployment of the same code.

**Rationale**: a studio pipeline beats one-pass generation on control, consistency, editability, sound and length, and its quality improves with every asset, skill and benchmark added. Building the service last means selling a product already proven on RapierCraft's own films. Rejected: building the hosted web app and cloud early, which would spend the first milestones on accounts and billing instead of output quality.

## Agent-native editor: the Resolve stages as tools

SpectraCut covers what DaVinci Resolve's pages do, but every stage is a set of typed MCP tools over the same `Edit`, and every call lands in a replayable recipe (content hash, replay gives the same result). Stages and their tool families:

| Stage (Resolve page) | What it does | Typed MCP tools (examples) | Recipe |
|---|---|---|---|
| **Edit** (Cut, Edit) | OTIO timeline operations: ingest, rough cut from takes and Beats, trim, ripple, roll, slip, split, L and J cuts, markers, speed ramps, conform | `edit.add_clip`, `edit.trim`, `edit.ripple_delete`, `edit.cut_on_action`, `edit.export_otio` | ordered OTIO operation log |
| **Colour** (Color) | OCIO colour-managed pipeline, LUTs, grade nodes (primary, secondary, curves, qualifiers), shot matching to a reference, Looks | `color.set_transform`, `color.apply_lut`, `color.grade_node`, `color.match_shot` | node graph plus OCIO config hash |
| **Audio** (Fairlight) | dialogue clean-up, mix buses, loudness targets, music ducking, stems | `audio.clean_dialogue`, `audio.route_bus`, `audio.duck_music`, `audio.normalize` | `AudioRecipe` (Ardour session writer) |
| **Motion and comp** (Fusion) | HTML scene runtime for motion graphics and titles, Blender compositing for CGI and passes | `motion.render_scene`, `comp.add_layer`, `comp.apply_pass_graph` | scene and compositing graph |
| **Deliver** | platform presets, captions, aspect reframing, QA, export | `deliver.preset`, `deliver.captions`, `deliver.reframe`, `deliver.qa` | preset id plus encoder settings |

- Every tool validates its arguments against a Pydantic schema, is idempotent for a given recipe version and returns a diff of the Edit so a Critic can review the change, not the whole film.
- Stages run in any order but the graph tracks dirty state: a trim re-runs only the grade, mix and deliver nodes that depend on it.
- Each stage has a Critic (see No-slop quality bar). Tools never write the OTIO file directly; they go through the edit model in `src/spectracut/edit/` and `finishing/`.

**Rationale**: a typed tool per operation is what lets an agent edit reliably, lets humans review diffs and lets any step replay. Rejected: scripting a GUI editor by screen control (not replayable, not headless) and free-form ffmpeg command lines as the edit model.

## Hybrid Resolve: built-in engine by default, Resolve Studio as an option

- **Built-in engine (default).** The stages above run headless on any GPU host with no Resolve licence, through the render host agent. All acceptance and benchmark runs use it.
- **Resolve Studio bridge (optional backend).** On a licensed host, SpectraCut drives Resolve Studio through its Python scripting API for two stages: the **colour grade** and the **Fairlight mix**. The bridge takes the OTIO `Edit` and the recipe, builds the Resolve project, applies the grade and mix, renders and returns the result as a new Edit version. The backend is picked per stage and per host in config; if the bridge is unavailable the built-in engine runs.
- **Owner hand-off with a round trip.** The owner can open any Edit in Resolve (OTIO plus media and the grade or mix recipe), polish it by hand, and send it back: SpectraCut re-imports the OTIO, diffs it against the last agent version, records the human changes as a version and lets the learning data note them. Agents never overwrite a human-owned version.

**Rationale**: agent-first means the default path has no licence, GUI or interactive host. Resolve Studio is the best grade and mix tool, so it is offered where a licence exists. Rejected: making Resolve required, which blocks headless and hosted use, and Resolve-only automation, which cannot be replayed on other hosts.

## No-slop quality bar

Nothing ships because it was generated; it ships because it cleared a bar.

- **A critic per stage.** Every stage (research, script, storyboard, edit, colour, audio, motion and comp, deliver, packaging) has a Critic with a written rubric (`benchmarks/rubrics/<rubric>.json`) and reference benchmarks (`benchmarks/sets/`, see `benchmarks/README.md`). Output below the bar is **revised** (bounded loop) or **rejected**, never shipped.
- **Human approval before publishing.** A final human approval is required before anything is published. The Critic can only block or pass to review; it can never publish.
- **Measurable gates per format.** The same gates apply to long videos, Shorts, ads and films, with thresholds per format profile:

| Gate | Measured by |
|---|---|
| Pacing | shot-length distribution and dead-air ratio against the format's reference set |
| Cut on action and dialogue | cuts land on motion peaks or phrase boundaries; no cut mid-word |
| Mix loudness and intelligibility | integrated LUFS and true peak per platform target; dialogue-to-music ratio and an intelligibility score |
| Colour consistency | shot-to-shot colour distance after the grade; skin and neutral checks |
| Caption legibility | contrast, size, safe area, reading speed, sync error |
| Motion craft | easing, hierarchy and brand-style checks on rendered frame sequences |
| Story structure | Beats present and ordered (hook, setup, payoff), checked against the Script |

- **Calibration.** Critic scores are calibrated against human ratings (`ratings.jsonl`); a change that lowers a benchmark score does not merge.

**Rationale**: volume without a bar produces slop, which is the thing this studio exists not to make. Rejected: a single end-of-pipeline QA pass (too late and too coarse) and publishing on Critic approval alone.

## Sources

Every Video draws on one or more Sources, all of them per Project:
- **Local footage:** creator camera and screen takes, b-roll; proxies and transcripts are stored, raw files stay on the owner's machine.
- **Live-UI capture:** deterministic Playwright capture of a running product (`@spectracut/capture`).
- **CGI:** Blender scenes and assets produced by the studio.
- **YouTube channel VODs:** list a channel's VODs, fetch the **audio first** (cheap), transcribe and mine it for highlights, then download only the **section** of video needed for a chosen Clip, on demand. For ISD this keeps 209 VODs (about 400 h) off disk while still searchable.

The gameplay pipeline runs on these: highlight mining, then a Short or recap edit, 9:16 or 16:9 render, packaging per platform, a private or draft Publication, batch approval, scheduled cross-posting, engagement, Metrics and learning. Platform limits are tracked per Project and platform (for example YouTube uploads cost 1,600 of the default 10,000 daily quota units, about 6 uploads a day per Google project), and a planner spreads posts within them.

## Compute: one GPU placement layer

All GPU work (Blender renders, previews, NVENC, local models, ASR, reframing) goes through **one placement layer** with one interface. Its primary backend is **computeshare leases** (see computeshare GPUs above; computeshare#2, #4 and #7, SpectraCut issue #415). The existing heartbeat picker over registered `spectracut-host` agents stays as the **fallback** when computeshare is off or has no free card. Callers never name a host. The owner's work PC keeps its lending mode and low-priority rules in both backends.

**Rationale**: two ways to pick a GPU would split scheduling rules and lending modes. Rejected: dropping the heartbeat picker, which is the only path for self-hosters without computeshare.

## Milestone plan

### One ordered plan (merged)

SpectraCut M2–M5, the Content milestones (formerly the retired content engine's M1–M4) and the ISD gameplay test bed form one sequence. ISD is the first content project.

| Order | Milestone | Scope |
|---|---|---|
| 1 | **M1 Foundation** (done) | skeleton, schemas, production graph, host agent, harness |
| 2 | **ISD gameplay test bed** | content Project model, YouTube VOD source, voice profiles, highlight miner, 9:16 Shorts, mission recap, per-project publishing and community, computeshare placement; ISD is the first Project |
| 3 | **M2 First film** plus **Content M1** (first video) | AlterLab launch film at `standard`; creator footage ingest, best-take rough cut, captions, loudness QA, upload behind approval |
| 4 | **Content M2** (look and Shorts) | motion engine and component library, cue-driven b-roll, music and SFX with ducking, multi-platform publishing, render critique |
| 5 | **M3 Premium and cinema** plus **Content M3** (growth loop) | departments in depth, Critic calibration; analytics ingest, retention-to-beat learning, outlier research, fact check, community triage |
| 6 | **M4 Long-form, distribution and open source** plus **Content M4** (business and release) | long-form, HDR and immersive; affiliate and sponsor handling, one-command install and creator docs |
| 7 | **M5 Hosted service** | prompt to finished video, accounts, billing, cloud fleet |

**Rationale**: the test bed comes right after the foundation because it forces the multi-project model and the VOD pipeline early, on real footage with a real goal. Content milestones are folded into the SpectraCut ones they share stages with, so no stage is built twice. Rejected: finishing every SpectraCut milestone before any content work, which delays the learning data the quality loop needs.

### SpectraCut milestone detail

Each milestone ends with a real AlterLab deliverable judged against its benchmark, so quality is proven on real work, not on demos.

1. **M1 Foundation: the studio's skeleton.**
   - repo scaffold, CI, release and staging slice;
   - schemas: brief, brand kit, canon, spec, recipe, `Edit` timeline (OpenTimelineIO import and export);
   - the production graph engine: nodes, content hashes, dirty propagation, gates, quality tiers;
   - the render host agent, job queue and frame cache, behind the executor interface;
   - the harness core (MCP: scene, camera, light, material, preview);
   - the AI provider layer (subscription sign-in, configurable `ai.claude_bin`, `waiting_for_ai`);
   - the CLI.

   **Deliverable:** a single device shot of AlterLab rendered from a recipe, replayed identically.
2. **M2 First film: AlterLab's SaaS launch film at the `standard` profile.**
   - Discovery (intake, product understanding, creative brief) and Development (concepts, script);
   - storyboard, style frames, animatic;
   - live-UI capture and brand-kit device, hero object and typography templates;
   - color management and Looks, render passes and compositing, the motion typography engine;
   - sound: tool check, `AudioRecipe` and Ardour session writer, event-driven cues, procedural design, music cut to picture, stereo mix with stems, audio QA with metrics and learned predictors;
   - QA gate and Critic v1, the Producer and departments v1;
   - ads and demos as cut-downs of the same production;
   - computeshare GPU work (benchmark, whole-GPU leases, native runner, `mrdubey-1`) so both cards render;
   - the ForgeDock `spectracut-demo` skill (PR demo clips);
   - the local review page for gates.

   **Deliverable:** the AlterLab launch film, plus its 15 s and 30 s ads in every aspect, beating the first benchmark films.
3. **M3 Premium and cinema: depth across every department.**
   - audience research and reference analysis, multiple concepts, previs and layout;
   - asset library and look-dev, animation (motion libraries, AI motion), lighting and FX departments;
   - CGI effects library;
   - the sound-design skill pack and agent, sound library search, dialogue clean-up, M&E;
   - the listening audio critic (omni model) and Critic calibration against human ratings;
   - the step ledger and step suggestions;
   - tutorial, explainer and demo-walkthrough formats;
   - ForgeDock failure issues and `/design` critique hand-off.

   **Deliverable:** an AlterLab product walkthrough and a `premium` launch piece, scored above the `standard` film on the same rubric.
4. **M4 Long-form, distribution and open-source launch.**
   - long-form: hierarchical breakdown and consolidation, universe canon, continuity checks, character animation track (facial animation from VO, human polish gate);
   - distribution exports and the performance loop;
   - HDR, `hero` deliverables, 5.1 and immersive mixes;
   - static marketing site, `spectracut-release` skill, optional Kitsu sync;
   - the Spellwise product-agnostic acceptance.

   **Deliverable:** a short original narrative piece (rung 2–3 of the capability ladder) in an original universe, plus the open-source release.
5. **M5 Hosted service: prompt to finished video.**
   - fully automatic productions from a single prompt, with service tiers;
   - hosted web app, accounts, workspaces, billing;
   - the cloud GPU fleet and storage;
   - content policy and moderation for public use.

   **Deliverable:** a public beta where a prompt returns a finished video that beats leading video-generation output on the benchmark rubric.

**Rationale**:
- The production graph sits in M1 because every stage, department and gate is a node in it; building formats first and the graph later would mean rewriting them.
- A whole film in M2, not ads first: AlterLab's launch film is the primary use, and ads at this quality are cut-downs of a well-made film, not a separate product.
- Depth (M3) before breadth (M4 long-form, cloud) because output quality is the only thing that makes SpectraCut useful.
- Long-form narrative comes last and climbs the capability ladder; its hardest part (character performance) gets the most benchmarking.
- Every milestone ships a real deliverable and the release slice, so the project is always usable.
