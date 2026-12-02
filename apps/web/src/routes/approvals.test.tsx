// SPDX-License-Identifier: AGPL-3.0-or-later
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetWorkspace } from "../api";
import type { Publication } from "../api";
import { ApprovalsRoute } from "./approvals";

function publication(over: Partial<Publication> = {}): Publication {
  return {
    id: 1,
    project_id: 1,
    render_id: 1,
    platform: "youtube",
    status: "draft",
    payload: { title: "My video", description: "Body\n\nChapters\n0:00 Intro", privacy: "public", paid_promotion: false },
    payload_hash: "a".repeat(64),
    remote_id: null,
    publish_at: null,
    error: null,
    created_at: "2026-11-12T00:00:00Z",
    updated_at: "2026-11-12T00:00:00Z",
    approvals: [],
    diff: [
      { field: "title", before: null, after: "My video" },
      { field: "tags", before: ["a"], after: ["a", "b"] },
    ],
    preview_url: "/api/projects/1/publications/1/preview",
    ...over,
  };
}

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

const WORKSPACES = () => ok([{ id: 1, slug: "default", name: "Default" }]);

function stubFetch(handler: Handler) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => handler(url, init));
  // The workspace lookup stays out of the mock, so tests only see their own calls.
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
    url === "/api/projects" ? Promise.resolve(WORKSPACES()) : fetchMock(url, init),
  );
  return fetchMock;
}

const ok = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function calls(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls
    .map(([url, init]) => `${init?.method ?? "GET"} ${url}`);
}

function setOnline(value: boolean) {
  Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => value });
}

beforeEach(() => {
  resetWorkspace();
  window.localStorage.clear();
  window.localStorage.setItem("spectracut.approver", "yash");
  setOnline(true);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("ApprovalsRoute", () => {
  it("shows the empty state when nothing is waiting", async () => {
    stubFetch(() => ok([]));
    render(<ApprovalsRoute />);
    expect(await screen.findByText("Nothing waiting for approval")).toBeTruthy();
  });

  it("shows a loading skeleton while the list loads", () => {
    stubFetch(() => new Promise<Response>(() => {}));
    render(<ApprovalsRoute />);
    expect(screen.getByTestId("approvals-skeleton")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Publications" }).getAttribute("aria-busy")).toBe("true");
  });

  it("renders the preview and the metadata diff with text labels", async () => {
    stubFetch(() => ok([publication()]));
    render(<ApprovalsRoute />);
    const meta = await screen.findByRole("region", { name: "Metadata" });
    const rows = within(meta).getAllByRole("row");
    expect(rows.map((r) => r.textContent)).toEqual([
      "FieldChangeBeforeAfter",
      "titleAdded—My video",
      "tagsChangeda" + "a, b",
    ]);
    const preview = screen.getByRole("region", { name: "Preview" });
    expect(preview.querySelector("video")?.getAttribute("src")).toBe("/api/projects/1/publications/1/preview");
    expect(within(preview).getByRole("heading", { name: "My video" })).toBeTruthy();
  });

  it("shows QA flags on the card and in the detail, and nothing when there are none", async () => {
    const flagged = publication({
      qa_flags: [
        { kind: "music", start: 5, end: 65, reason: "music (caption), flag", excerpt: "" },
        { kind: "personal_info", start: 70, end: 72, reason: "phone number", excerpt: "call 555 0100" },
      ],
    });
    stubFetch(() => ok([flagged, publication({ id: 2, payload: { title: "Clean" } })]));
    render(<ApprovalsRoute />);
    const badge = await screen.findByTestId("flags-1");
    expect(badge.textContent).toContain("2 QA flags");
    expect(screen.queryByTestId("flags-2")).toBeNull();
    const list = screen.getByRole("list", { name: "QA flags" });
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Music 0:05–1:05 · music (caption), flag",
      "Personal info 1:10–1:12 · phone number “call 555 0100”",
    ]);
    fireEvent.click(screen.getByTestId("publication-2").querySelector("button") as HTMLElement);
    expect(screen.getByText("No QA flags")).toBeTruthy();
  });

  it("only approves after the confirm dialog, then moves the card to Live", async () => {
    const live = publication({ status: "live", remote_id: "mock-1", diff: [] });
    const fetchMock = stubFetch((url) => (url.endsWith("/approve") ? ok(live) : ok([publication()])));
    render(<ApprovalsRoute />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading").textContent).toBe("Publish on YouTube?");
    expect(calls(fetchMock)).toEqual(["GET /api/projects/1/publications"]); // nothing sent yet

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls(fetchMock)).toEqual(["GET /api/projects/1/publications"]);

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm publish" }));
    await waitFor(() => expect(calls(fetchMock)).toContain("POST /api/projects/1/publications/1/approve"));
    const body = JSON.parse(String(fetchMock.mock.calls[1][1]?.body)) as Record<string, string>;
    expect(body).toEqual({ approved_by: "yash", payload_hash: "a".repeat(64) });
    const liveGroup = screen.getByRole("region", { name: /^Live/ });
    const card = await within(liveGroup).findByTestId("publication-1");
    expect(card.className).toContain("card-moving");
    expect(card.textContent).toContain("mock-1");
    expect(screen.getByText("Nothing waiting for approval")).toBeTruthy();
  });

  it("schedules by PUTting publish_at first, then approving the returned hash", async () => {
    const rehashed = publication({ payload_hash: "b".repeat(64), publish_at: "2030-01-01T10:00:00Z" });
    const scheduled = { ...rehashed, status: "scheduled", remote_id: "mock-1" };
    const fetchMock = stubFetch((url, init) => {
      if (init?.method === "PUT") return ok(rehashed);
      if (url.endsWith("/approve")) return ok(scheduled);
      return ok([publication()]);
    });
    render(<ApprovalsRoute />);
    const input = (await screen.findByLabelText("Schedule for")) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "2030-01-01T10:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    expect(within(screen.getByRole("dialog")).getByRole("heading").textContent).toBe("Schedule on YouTube?");
    fireEvent.click(screen.getByRole("button", { name: "Confirm schedule" }));
    await waitFor(() => expect(calls(fetchMock)).toContain("POST /api/projects/1/publications/1/approve"));
    expect(calls(fetchMock).slice(1)).toEqual(["PUT /api/projects/1/publications/1", "POST /api/projects/1/publications/1/approve"]);
    const put = JSON.parse(String(fetchMock.mock.calls[1][1]?.body)) as { publish_at: string };
    expect(put.publish_at).toBe(new Date("2030-01-01T10:00").toISOString());
    const approve = JSON.parse(String(fetchMock.mock.calls[2][1]?.body)) as { payload_hash: string };
    expect(approve.payload_hash).toBe("b".repeat(64));
    const group = screen.getByRole("region", { name: /^Scheduled/ });
    expect((await within(group).findByTestId("publication-1")).className).toContain("card-moving");
  });

  it("shows the platform error per item and retries it", async () => {
    const failed = publication({ status: "failed", error: "quotaExceeded: daily upload limit reached" });
    const live = publication({ status: "live", remote_id: "mock-1" });
    const fetchMock = stubFetch((url) => (url.endsWith("/retry") ? ok(live) : ok([failed])));
    render(<ApprovalsRoute />);
    const card = await screen.findByTestId("publication-1");
    expect(within(card).getByRole("alert").textContent).toContain("quotaExceeded: daily upload limit reached");
    fireEvent.click(within(card).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(calls(fetchMock)).toContain("POST /api/projects/1/publications/1/retry"));
    const liveGroup = screen.getByRole("region", { name: /^Live/ });
    expect(await within(liveGroup).findByTestId("publication-1")).toBeTruthy();
  });

  it("goes read-only with a banner when offline and keeps the last list", async () => {
    window.localStorage.setItem("spectracut.workspace", "1");
    window.localStorage.setItem("spectracut.approvals.1", JSON.stringify([publication()]));
    setOnline(false);
    stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));
    render(<ApprovalsRoute />);
    expect(screen.getByRole("status").textContent).toBe("You are offline — approvals are read-only");
    expect(screen.getByTestId("publication-1")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(true);
    await screen.findByRole("alert"); // the failed refresh is reported, the cached list stays
    expect(screen.getByTestId("publication-1")).toBeTruthy();

    setOnline(true);
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(screen.queryByText("You are offline — approvals are read-only")).toBeNull();
    expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps the offline cache per project", async () => {
    window.localStorage.setItem("spectracut.workspace", "2");
    window.localStorage.setItem("spectracut.approvals.1", JSON.stringify([publication({ id: 7 })]));
    stubFetch(() => ok([]));
    render(<ApprovalsRoute />);
    expect(await screen.findByText("Nothing waiting for approval")).toBeTruthy();
    expect(screen.queryByTestId("publication-7")).toBeNull();
  });
});
