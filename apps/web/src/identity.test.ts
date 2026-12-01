// SPDX-License-Identifier: AGPL-3.0-or-later
/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import indexHtml from "../index.html?raw";
import packageJson from "../package.json?raw";
import approvals from "./routes/approvals.tsx?raw";

describe("web app identity (#426)", () => {
  it("uses the SpectraCut package name and page title", () => {
    expect(JSON.parse(packageJson).name).toBe("@spectracut/web");
    expect(indexHtml).toContain("<title>SpectraCut</title>");
  });

  it("keeps its localStorage keys under the spectracut namespace", () => {
    expect(approvals).toContain('"spectracut.approvals"');
    expect(approvals).toContain('"spectracut.approver"');
    expect(approvals.toLowerCase()).not.toContain(["reel", "wright"].join(""));
  });
});
