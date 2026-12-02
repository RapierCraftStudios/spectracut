// SPDX-License-Identifier: AGPL-3.0-or-later
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetWorkspace } from "../api";
import { ProjectSettingsRoute } from "./project-settings";

const WS = {
  id: 1,
  slug: "default",
  name: "Default",
  voice_guide: "Dry.",
  house_style: "",
  audience: "",
  goals: "[]",
  platform_accounts: "{}",
  sources: "[]",
  created_at: "2026-11-12T00:00:00Z",
};

function stub() {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PATCH") {
      return new Response(JSON.stringify({ ...WS, ...JSON.parse(String(init.body)) }), { status: 200 });
    }
    return new Response(JSON.stringify(url === "/api/projects" ? [WS] : WS), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  resetWorkspace();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ProjectSettingsRoute", () => {
  it("loads settings and PATCHes only the changed fields", async () => {
    const fetchMock = stub();
    render(<ProjectSettingsRoute />);
    const name = (await screen.findByLabelText("Name")) as HTMLInputElement;
    await waitFor(() => expect(name.value).toBe("Default"));
    fireEvent.change(name, { target: { value: "Gaming" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect((await screen.findByRole("status")).textContent).toBe("Settings saved");
    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(patch?.[0]).toBe("/api/projects/1");
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ name: "Gaming" });
  });

  it("blocks invalid JSON and wrong shapes without calling the API", async () => {
    const fetchMock = stub();
    render(<ProjectSettingsRoute />);
    const goals = (await screen.findByLabelText("Goals (JSON list)")) as HTMLTextAreaElement;
    await waitFor(() => expect(goals.value).toBe("[]"));
    fireEvent.change(goals, { target: { value: "{oops" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect((await screen.findByRole("alert")).textContent).toContain("is not valid JSON");
    fireEvent.change(goals, { target: { value: "{}" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect((await screen.findByRole("alert")).textContent).toContain("must be a JSON array");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(false);
  });
});
