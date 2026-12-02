// SPDX-License-Identifier: AGPL-3.0-or-later
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { currentWorkspaceId, resetWorkspace } from "../api";
import { ProjectSwitcher } from "./ProjectSwitcher";

const ws = (id: number, name: string, slug = name.toLowerCase()) => ({ id, slug, name });

function stub(rows = [ws(1, "Default"), ws(2, "Gaming")]) {
  const list = [...rows];
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      const created = ws(list.length + 1, (JSON.parse(String(init.body)) as { name: string }).name);
      list.push(created);
      return new Response(JSON.stringify(created), { status: 201 });
    }
    return new Response(JSON.stringify(list), { status: 200 });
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

describe("ProjectSwitcher", () => {
  it("lists projects, selecting the default first", async () => {
    stub();
    render(<ProjectSwitcher />);
    const select = (await screen.findByLabelText("Project")) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe("1"));
    expect(Array.from(select.options).map((o) => o.text)).toEqual(["Default", "Gaming"]);
  });

  it("switches, persists the choice and tells the page", async () => {
    stub();
    const onChange = vi.fn();
    render(<ProjectSwitcher onChange={onChange} />);
    const select = (await screen.findByLabelText("Project")) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe("1"));
    fireEvent.change(select, { target: { value: "2" } });
    expect(onChange).toHaveBeenCalledWith(2);
    expect(currentWorkspaceId()).toBe(2);
    expect(window.localStorage.getItem("spectracut.workspace")).toBe("2");
  });

  it("restores a stored selection and falls back to default when it is gone", async () => {
    window.localStorage.setItem("spectracut.workspace", "99");
    stub();
    render(<ProjectSwitcher />);
    const select = (await screen.findByLabelText("Project")) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe("1"));
  });

  it("creates a project and selects it", async () => {
    const fetchMock = stub();
    render(<ProjectSwitcher />);
    await screen.findByLabelText("Project");
    fireEvent.click(screen.getByRole("button", { name: "New project" }));
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Vlogs" } });
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    await waitFor(() => expect(currentWorkspaceId()).toBe(3));
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ name: "Vlogs" });
  });
});
