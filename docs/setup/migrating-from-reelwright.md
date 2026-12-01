# Migrating a Reelwright install to SpectraCut

Reelwright was folded into SpectraCut and its name retired. This note is the only place that still names the old
identifiers. Existing M1 databases keep working: the `REELWRIGHT_*` variables are still read as a fallback
(`src/spectracut/db/legacy.py`), but deploys, units and paths now use the SpectraCut names.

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
