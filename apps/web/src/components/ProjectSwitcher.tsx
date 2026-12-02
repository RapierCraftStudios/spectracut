// SPDX-License-Identifier: AGPL-3.0-or-later
// The dashboard's project switcher: pick the workspace every view is scoped to, or start a new one.
import { type FormEvent, useEffect, useState } from "react";

import { createWorkspace, listWorkspaces, resolveWorkspaceId, selectWorkspace, type Workspace } from "../api";

interface Props {
  /** Called after the selection changed so the page can reload its data. */
  onChange?: (workspaceId: number) => void;
}

export function ProjectSwitcher({ onChange }: Props) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [current, setCurrent] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const [rows, id] = await Promise.all([listWorkspaces(), resolveWorkspaceId()]);
        if (!live) return;
        setWorkspaces(rows);
        setCurrent(id);
      } catch (e) {
        if (live) setError(`Could not load projects: ${String(e)}`);
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  function choose(id: number) {
    selectWorkspace(id);
    setCurrent(id);
    onChange?.(id);
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return;
    try {
      const created = await createWorkspace(name.trim());
      setWorkspaces((rows) => [...rows, created]);
      setName("");
      setAdding(false);
      setError(null);
      choose(created.id);
    } catch (e) {
      setError(`Could not create project: ${String(e)}`);
    }
  }

  return (
    <nav className="project-switcher" aria-label="Project switcher">
      <label>
        Project
        <select
          value={current ?? ""}
          onChange={(e) => choose(Number(e.target.value))}
          disabled={workspaces.length === 0}
        >
          {workspaces.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </select>
      </label>
      <a href="/settings">Settings</a>
      {adding ? (
        <form onSubmit={create} aria-label="New workspace">
          <label>
            Project name
            <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />
          </label>
          <button type="submit">Add project</button>
          <button type="button" onClick={() => setAdding(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <button type="button" onClick={() => setAdding(true)}>
          New project
        </button>
      )}
      {error && <p role="alert">{error}</p>}
    </nav>
  );
}
