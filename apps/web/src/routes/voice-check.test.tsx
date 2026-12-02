// SPDX-License-Identifier: AGPL-3.0-or-later
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { VoiceClip, VoiceProfile, VoiceReport, VoiceStatus } from "../api";
import { VoiceCheckRoute } from "./voice-check";

function profile(over: Partial<VoiceProfile> = {}): VoiceProfile {
  return {
    id: 1,
    name: "host",
    status: "proposed",
    video_count: 12,
    talk_s: 5400,
    confirmed_by: null,
    confirmed_at: null,
    frozen_at: null,
    cutoff: 0.32,
    cutoff_validated: false,
    cutoff_accepted_by: null,
    quote_cutoff: 0.55,
    precision: null,
    recall: null,
    samples: [{ cluster_id: 4, index: 0, asset_id: 9, start: 12, end: 13.5 }],
    created_at: "2026-12-02T00:00:00Z",
    ...over,
  };
}

const status = (p: VoiceProfile | null, over: Partial<VoiceStatus> = {}): VoiceStatus => ({
  profile: p,
  transcribed_assets: 3,
  analysed_assets: 0,
  pending_jobs: 0,
  ...over,
});

const clip = (id: number, answer: VoiceClip["answer"] = null): VoiceClip => ({
  id,
  asset_id: 9,
  start: 1,
  end: 3,
  has_audio: true,
  answer,
});

const report: VoiceReport = {
  profile_id: 1,
  clips: 2,
  answered: 2,
  population: 80,
  points: [
    { cutoff: 0.2, precision: 0.7, recall: 1, f1: 0.82 },
    { cutoff: 0.3, precision: 0.9, recall: 0.85, f1: 0.87 },
  ],
  suggested: { cutoff: 0.3, precision: 0.9, recall: 0.85, f1: 0.87 },
  stored_cutoff: 0.32,
  cutoff_validated: false,
};

type Handler = (url: string, init?: RequestInit) => Response;

function stubFetch(handler: Handler) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => handler(url, init));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const ok = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code });
const sent = (f: ReturnType<typeof stubFetch>) =>
  f.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${url} ${init?.body ?? ""}`.trim());

beforeEach(() => window.localStorage.setItem("spectracut.approver", "yash"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("VoiceCheckRoute", () => {
  it("offers discovery when there is no voice yet", async () => {
    let current = status(null);
    const f = stubFetch((url) => {
      if (url.endsWith("/discover")) current = status(null, { pending_jobs: 3 });
      return ok(current);
    });
    render(<VoiceCheckRoute />);
    fireEvent.click(await screen.findByRole("button", { name: "Find the host voice" }));
    expect(await screen.findByText(/Analysing 3 videos/)).toBeTruthy();
    expect(sent(f)).toContain("POST /api/voices/discover");
  });

  it("freezes the proposed voice only after the owner listened and named themself", async () => {
    let current = status(profile());
    const f = stubFetch((url) => {
      if (url.endsWith("/confirm")) {
        current = status(profile({ status: "frozen", confirmed_by: "yash" }));
        return ok(current.profile);
      }
      if (url.endsWith("/check/clips")) return ok([]);
      return ok(current);
    });
    render(<VoiceCheckRoute />);
    expect(await screen.findByText("Is this the host?")).toBeTruthy();
    expect(screen.getByLabelText("Sample from video 9").getAttribute("src")).toBe("/api/voices/samples/4/0/audio");
    const confirm = screen.getByRole("button", { name: "Yes, freeze this voice" }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/I listened/));
    fireEvent.click(confirm);
    expect(await screen.findByText("Host voice")).toBeTruthy();
    expect(sent(f)).toContain('POST /api/voices/1/confirm {"confirmed_by":"yash","heard":true}');
  });

  it("plays blind clips without any score and records the answer", async () => {
    let clips = [clip(5), clip(6)];
    const f = stubFetch((url, init) => {
      if (url.includes("/check/clips/5") && init?.method === "PUT") {
        clips = [clip(5, "host"), clip(6)];
        return ok(clips[0]);
      }
      if (url.endsWith("/check/clips")) return ok(clips);
      if (url.endsWith("/check/report")) return ok(report);
      return ok(status(profile({ status: "frozen", confirmed_by: "yash" })));
    });
    render(<VoiceCheckRoute />);
    const audio = await screen.findByLabelText("Blind clip");
    expect(audio.getAttribute("src")).toBe("/api/voices/1/check/clips/5/audio");
    expect(screen.getByText(/Clip 1 of 2/)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/similarity 0\./);
    fireEvent.click(screen.getByRole("button", { name: "Host" }));
    expect(await screen.findByText(/Clip 2 of 2/)).toBeTruthy();
    expect(sent(f)).toContain('PUT /api/voices/1/check/clips/5 {"answer":"host"}');
  });

  it("shows weighted precision and recall, suggests a cut-off and accepts it", async () => {
    const f = stubFetch((url) => {
      if (url.endsWith("/cutoff"))
        return ok(profile({ status: "frozen", cutoff: 0.3, cutoff_validated: true, cutoff_accepted_by: "yash", precision: 0.9, recall: 0.85 }));
      if (url.endsWith("/check/clips")) return ok([clip(5, "host"), clip(6, "other")]);
      if (url.endsWith("/check/report")) return ok(report);
      return ok(status(profile({ status: "frozen", confirmed_by: "yash" })));
    });
    render(<VoiceCheckRoute />);
    expect((await screen.findByTestId("voice-suggested")).textContent).toMatch(/0\.30.*precision 90%.*recall 85%/);
    expect(screen.getByText(/weighted to 80 lines/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Accept cut-off 0.30" }));
    await waitFor(() => expect(screen.getByText(/validated by yash/)).toBeTruthy());
    expect(sent(f)).toContain('POST /api/voices/1/cutoff {"cutoff":0.3,"accepted_by":"yash"}');
  });

  it("shows an error with a retry", async () => {
    stubFetch(() => ok({ detail: "boom" }, 500));
    render(<VoiceCheckRoute />);
    expect((await screen.findByRole("alert")).textContent).toContain("boom");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });
});
