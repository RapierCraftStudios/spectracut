# Deploy: prod and staging on the dev server

SpectraCut runs live on the Arch dev server as systemd **user** services, reachable only over the tailnet
(spike § Runtime topology, § Security and privacy).

| Environment | Tracks    | Checkout                 | API port | Tailnet HTTPS front | Data (SQLite)                           |
|-------------|-----------|--------------------------|----------|---------------------|-----------------------------------------|
| prod        | `main`    | `~/spectracut/prod`      | 8480     | 8490                | `~/.local/share/spectracut/prod/`       |
| staging     | `staging` | `~/spectracut/staging`   | 8481     | 8491                | `~/.local/share/spectracut/staging/`    |

Each environment runs two units: `spectracut-api@<env>` (`spectracut serve`, bound to the machine's Tailscale IPv4) and
`spectracut-scheduler@<env>` (`spectracut scheduler`). Port and branch come from `deploy/env/<env>.env`; secrets, if any,
from `~/.config/spectracut/secrets.env` (never the repo). Upgrading an install from before the SpectraCut merge? See the migration note in this directory.

## How a deploy works

There is no self-hosted runner (the repo is public). `spectracut-deploy.timer` fires `spectracut-deploy.service`
every 2 minutes, which runs `deploy/deploy.sh staging` and then `deploy/deploy.sh prod` from the prod checkout. A push
is therefore live within about 2 minutes plus build time, well under 5 minutes.

For each environment `deploy.sh`:

1. **Checks free disk** on the checkout's filesystem and aborts, before changing anything, below 10 GB
   (`SPECTRACUT_DEPLOY_MIN_FREE_GB`). The dev server is ~95% full.
2. Fetches `origin/<branch>`; stops if already up to date.
3. Fast-forwards (`git merge --ff-only`), then `uv sync --locked` and builds the web bundle.
4. Copies the SQLite DB to `spectracut.sqlite.pre-deploy`, then runs `spectracut migrate`.
5. Restarts both units and polls `http://<tailscale ip>:<port>/healthz` (`SPECTRACUT_HEALTH_TIMEOUT`, default 60 s).
6. **On any failure after the fetch, rolls back**: `git reset --hard` to the previous commit, restores the DB backup,
   rebuilds, restarts, and exits non-zero (visible in `systemctl --user status spectracut-deploy`).

A lock (`~/.local/share/spectracut/<env>/deploy.lock`) prevents overlapping runs.

Knobs: `SPECTRACUT_DEPLOY_ROOT` (default `~/spectracut`), `SPECTRACUT_DATA_ROOT` (default
`~/.local/share/spectracut`), `SPECTRACUT_DEPLOY_MIN_FREE_GB` (10), `SPECTRACUT_HEALTH_URL`,
`SPECTRACUT_HEALTH_TIMEOUT` (60), `SPECTRACUT_HEALTH_INTERVAL` (2).

## One-time host setup

Needs `git`, `uv`, Node 22 + `pnpm`, `tailscale` (logged in) and `flock` on the dev server.

```sh
# 1. One checkout per environment
git clone -b main    https://github.com/RapierCraftStudios/spectracut ~/spectracut/prod
git clone -b staging https://github.com/RapierCraftStudios/spectracut ~/spectracut/staging
for env in prod staging; do (cd ~/spectracut/$env && uv sync --locked && pnpm install --frozen-lockfile \
  && pnpm --filter @spectracut/web build); mkdir -p ~/.local/share/spectracut/$env; done

# 2. Keep user services running without a login session
sudo loginctl enable-linger "$USER"

# 3. Install and enable the units (symlinked from the prod checkout, so deploys update them)
mkdir -p ~/.config/systemd/user
ln -sf ~/spectracut/prod/deploy/systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now spectracut-api@prod spectracut-scheduler@prod \
  spectracut-api@staging spectracut-scheduler@staging spectracut-deploy.timer

# 4. Tailnet-only HTTPS fronts (for the phone prompter's microphone, which needs HTTPS)
~/spectracut/prod/deploy/deploy.sh serve
```

`deploy/tailscale-serve.json` describes the fronts in the shape of `tailscale serve status --json`;
`deploy.sh serve` substitutes the Tailscale IP for `__TAILSCALE_IP__` and runs `tailscale serve --bg --https=<port>`
for each entry. It refuses a config that enables Funnel. Never use `tailscale funnel` for SpectraCut.

The `staging` branch must contain the app: promote the milestone branch to it (`staging`) and later to `main`.
Until then a deploy of that branch fails its health check and rolls back, which is harmless.

## Operations

- Logs: `journalctl --user -u spectracut-api@prod -f`, `journalctl --user -u spectracut-deploy`.
- Deploy now: `systemctl --user start spectracut-deploy` (or `~/spectracut/prod/deploy/deploy.sh staging`).
- Next run: `systemctl --user list-timers spectracut-deploy.timer`.
- Manual rollback: `git -C ~/spectracut/<env> reset --hard <sha>`, copy back `spectracut.sqlite.pre-deploy` if the
  DB was migrated, then `systemctl --user restart spectracut-api@<env> spectracut-scheduler@<env>`.

## Post-stream fast clips (#478)

The scheduler unit also runs the post-stream tick (`spectracut.live.post_stream.tick`) on every scheduler tick
(`spectracut scheduler --interval`, default 60 s), so no extra unit or timer is needed. Each tick:

- starts one run per scheduled live stream whose VOD reached `live_status = was_live` (`post_live` means YouTube is
  still processing and waits), only for a project with a YouTube handle while the YouTube adapter is configured;
- advances open runs: audio fetch, transcribe, audio_events, mining (chat replay and stream markers), then per top
  3-5 candidate a section fetch, a `short_gameplay` render and one **draft** in the approval queue. Every job is
  queued at priority 100, which workers claim before the normal (0) backfill queue;
- marks a run **missed** when it has fewer than 3 drafts 6 h after the stream ended, and logs
  `post-stream: MISSED run <id>` once.

By hand: `spectracut live post-stream-tick` runs one tick; `spectracut live post-stream-status` lists the runs with
state, deadline, drafts and jobs, and exits 1 when any run missed its deadline (usable from a monitor). The pipeline
only writes drafts: nothing is published until a human approves the exact payload in the approval queue.

## Verify

After setup, check the two manual acceptance criteria:

1. **Live within 5 minutes.** Push a trivial commit to `staging`; within 5 minutes
   `curl http://$(tailscale ip -4):8481/healthz` returns `{"status":"ok"}` and
   `git -C ~/spectracut/staging rev-parse HEAD` equals the pushed commit. Repeat for `main` on port 8480.
2. **Tailnet only.** From the dev server: `ss -ltnp | grep -E ':848[01]'` shows only the `100.x` Tailscale address
   (no `0.0.0.0`, `*` or LAN address). From a device that is not on the tailnet (e.g. phone on mobile data with
   Tailscale off), connecting to the dev server's LAN/public address on 8480, 8481, 8490 and 8491 fails, and
   `tailscale serve status` shows no Funnel.

Both checks are automated as post-deploy checks in `.forge/post-deploy-checks.json`, run from a checkout on the
dev server once the change reaches `main`:

- `deploy-push-live-within-5min`: `deploy.sh check-live staging && deploy.sh check-live prod`. Each env must run
  `origin/<branch>` (or its newest commit must be under 5 minutes old), and `/healthz` must answer on the Tailscale IP.
- `deploy-tailnet-only-refusal`: `deploy.sh check-tailnet`. Ports 8480/8481 must listen only on the Tailscale IP,
  `127.0.0.1` must be refused, and `tailscale serve status` must show no Funnel.
