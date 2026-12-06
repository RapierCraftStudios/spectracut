# Migrating a Reelwright install to SpectraCut

Reelwright was folded into SpectraCut and its name retired. This note is the only place that still names the old
identifiers. Existing M1 databases keep working: the `REELWRIGHT_*` variables are still read as a fallback
(`src/spectracut/db/legacy.py`), but deploys, units and paths now use the SpectraCut names.

> SpectraCut is a RapierCraft project and is **not affiliated with ReelWright** (https://reelwright.ai), an unrelated
> video production service that uses that name. The old name appears here only so existing installs can migrate.

## Dev server (systemd user units)

```sh
systemctl --user disable --now reelwright-api@prod reelwright-scheduler@prod \
  reelwright-api@staging reelwright-scheduler@staging reelwright-deploy.timer
rm ~/.config/systemd/user/reelwright-*

# Checkouts, data and secrets
mv ~/reelwright ~/spectracut
mkdir -p ~/.local/share/spectracut && cp -a ~/.local/share/reelwright/. ~/.local/share/spectracut/
for env in prod staging; do
  mv ~/.local/share/spectracut/$env/reelwright.sqlite ~/.local/share/spectracut/$env/spectracut.sqlite
done
mkdir -p ~/.config/spectracut && mv ~/.config/reelwright/secrets.env ~/.config/spectracut/secrets.env
chmod 600 ~/.config/spectracut/secrets.env
git -C ~/spectracut/prod remote set-url origin https://github.com/RapierCraftStudios/spectracut
git -C ~/spectracut/staging remote set-url origin https://github.com/RapierCraftStudios/spectracut
```

Then pull a branch that contains the renamed `deploy/` directory, and follow "One-time host setup" in
[deploy.md](deploy.md) from step 3. Keep the old data directory until the new health check passes; the migrations
run unchanged on the copied database.

## Renames

| Old | New |
|-----|-----|
| `rw <command>` | `spectracut <command>` |
| `REELWRIGHT_*` env vars | `SPECTRACUT_*` |
| `reelwright-{api,scheduler}@<env>`, `reelwright-deploy.{service,timer}` | `spectracut-...` |
| `~/.config/reelwright/secrets.env`, `REELWRIGHT_SECRETS` | `~/.config/spectracut/secrets.env`, `SPECTRACUT_SECRETS` |
| `workers/gpu/agent.py`, `workers/watcher/watch.py` | `spectracut-gpu-worker`, `spectracut-footage-watcher` |
| `workers/*/install.ps1` | `host/install/gpu-worker.ps1`, `host/install/footage-watcher.ps1` |

## Windows hosts (MrDubey, Legion)

Remove the old scheduled tasks `Reelwright worker <name>` and `Reelwright watcher <name>`
(`Unregister-ScheduledTask`), then rerun the new installers; they register `SpectraCut worker <name>` and
`SpectraCut watcher <name>`. The worker token variable `SPECTRACUT_WORKER_TOKEN` is unchanged.

## Finding Reelwright's history

Reelwright's full git history is in this repository, but `git log --follow` on a new path stops at the fold-in commit. The import (#374) was a subtree-style merge, and the fold-in (#424–#428) rewrote files as it moved them, so Git doesn't see the moves as renames. To follow a file back, take the old path from the map below, then look it up in the Reelwright side of the import merge:

```sh
# Original Reelwright commits for a file (paths as they were in Reelwright):
git log --oneline 6336536^2 -- src/reelwright/render/graph.py

# The file at the moment it was imported, and the fold-in that moved it:
git log --oneline -- imports/reelwright/src/reelwright/render/graph.py
```

`6336536` is the import commit, and `^2` is its Reelwright parent.

| Reelwright path | SpectraCut path |
|---|---|
| `src/reelwright/{api,audio,captions,cli,db,edit,ingest,prompter,providers,render,script}/` | `src/spectracut/` (same module names) |
| `src/reelwright/publish/` | `src/spectracut/distribution/` (`youtube.py`, `publish_queue.py`); routes in `src/spectracut/api/publish.py` |
| `apps/web/` | `apps/web/` |
| `workers/gpu/`, `workers/watcher/` | `host/spectracut_host/worker/` (`gpu.py`, `watcher.py`); installers in `host/install/` |
| `tests/e2e/` | `apps/web/e2e/` |

Unmerged Reelwright work, the DJI camera control for #405, is on branch `archive/reelwright-feat-issue-50-lean`, using the old paths.
