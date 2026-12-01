// SPDX-License-Identifier: AGPL-3.0-or-later
import { configDefaults, defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    // apps/web has its own jsdom vitest config (npm test -w @spectracut/web).
    exclude: [...configDefaults.exclude, "apps/web/**"],
  },
});
