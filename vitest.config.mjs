// SPDX-License-Identifier: AGPL-3.0-or-later
import { configDefaults, defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    // apps/web has its own jsdom vitest config (npm test -w @spectracut/web).
    // imports/ holds code merged in from Reelwright with its own test setup (jsdom, Playwright).
    // It is wired into SpectraCut's tooling when it is folded in (#420); until then the root run skips it.
    exclude: [...configDefaults.exclude, "imports/**", "apps/web/**"],
  },
});
