#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Source this to load SpectraCut secrets into the shell: `. scripts/secrets.sh`
# Secrets live OUTSIDE the repo (default ~/.config/spectracut/secrets.env, mode 600) so they can never be committed.
_sc_secrets="${SPECTRACUT_SECRETS:-$HOME/.config/spectracut/secrets.env}"
if [ -r "$_sc_secrets" ]; then set -a; . "$_sc_secrets"; set +a; else echo "spectracut: no secrets file at $_sc_secrets (mocks will be used)" >&2; fi
unset _sc_secrets
