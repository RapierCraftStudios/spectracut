// SPDX-License-Identifier: AGPL-3.0-or-later
// Journey: create a second project in the dashboard, switch between projects, and see per-project videos and
// approval queues; the selection survives a reload and settings edits persist. Real API + built bundle.
import { expect, test } from "@playwright/test";

test("the dashboard switches projects and shows per-project views", async ({ page, request }) => {
  const stamp = Date.now();
  const other = `Gaming ${stamp}`;
  const a = `Alpha video ${stamp}`;
  const b = `Beta video ${stamp}`;

  await page.goto("/");
  const switcher = page.getByRole("navigation", { name: "Project switcher" });
  await expect(switcher.getByRole("combobox")).toHaveValue("1");

  await page.getByLabel("Title").fill(a);
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByTestId("project-row").filter({ hasText: a })).toBeVisible();

  await switcher.getByRole("button", { name: "New project" }).click();
  await switcher.getByLabel("Project name").fill(other);
  await switcher.getByRole("button", { name: "Add project" }).click();
  await expect(page.getByText("No projects yet.")).toBeVisible();
  await expect(page.getByTestId("project-row").filter({ hasText: a })).toHaveCount(0);

  await page.getByLabel("Title").fill(b);
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByTestId("project-row").filter({ hasText: b })).toBeVisible();

  // The server agrees: each video sits under its own project.
  const workspaces = (await (await request.get("/api/projects")).json()) as { id: number; name: string }[];
  const second = workspaces.find((w) => w.name === other);
  if (!second) throw new Error("second project missing");
  const titles = async (id: number) =>
    ((await (await request.get(`/api/projects/${id}/videos`)).json()) as { title: string }[]).map((v) => v.title);
  expect(await titles(second.id)).toEqual([b]);
  expect(await titles(1)).toContain(a);

  // Approvals are scoped too: the new project has nothing waiting, and the choice survives a reload.
  await page.getByRole("link", { name: "Approvals", exact: true }).first().click();
  await expect(page.getByRole("combobox", { name: /^Project/ })).toHaveValue(String(second.id));
  await expect(page.getByText("Nothing waiting for approval")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("combobox", { name: /^Project/ })).toHaveValue(String(second.id));

  await page.getByRole("combobox", { name: /^Project/ }).selectOption("1");
  await expect(page.getByRole("combobox", { name: /^Project/ })).toHaveValue("1");

  // Settings edit the selected project.
  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Project settings" })).toBeVisible();
  await page.getByRole("combobox", { name: /^Project/ }).selectOption(String(second.id));
  await expect(page.getByLabel("Name")).toHaveValue(other);
  await page.getByLabel("Voice guide").fill("Deadpan and fast.");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByRole("status")).toHaveText("Settings saved");
  const stored = (await (await request.get(`/api/projects/${second.id}`)).json()) as { voice_guide: string };
  expect(stored.voice_guide).toBe("Deadpan and fast.");
});
