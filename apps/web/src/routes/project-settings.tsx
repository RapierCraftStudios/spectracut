// SPDX-License-Identifier: AGPL-3.0-or-later
// Settings of the selected project: name, voice and audience, plus the JSON documents the pipeline reads.
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { getWorkspace, updateWorkspace, type Workspace, type WorkspaceSettings } from "../api";
import { ProjectSwitcher } from "../components/ProjectSwitcher";

const TEXT_FIELDS = [
  ["name", "Name"],
  ["voice_guide", "Voice guide"],
  ["house_style", "House style"],
  ["audience", "Audience"],
] as const;
const JSON_FIELDS = [
  ["goals", "Goals (JSON list)", "array"],
  ["platform_accounts", "Platform accounts (JSON object)", "object"],
  ["sources", "Sources (JSON list)", "array"],
] as const;

type Form = Record<string, string>;

function toForm(w: Workspace): Form {
  const form: Form = {};
  for (const [k] of [...TEXT_FIELDS, ...JSON_FIELDS]) form[k] = String(w[k]);
  return form;
}

function jsonProblem(text: string, shape: "array" | "object"): string | null {
  try {
    const value: unknown = JSON.parse(text);
    const isArray = Array.isArray(value);
    if (shape === "array" ? isArray : typeof value === "object" && value !== null && !isArray) return null;
    return `must be a JSON ${shape}`;
  } catch {
    return "is not valid JSON";
  }
}

export function ProjectSettingsRoute() {
  const [saved, setSaved] = useState<Workspace | null>(null);
  const [form, setForm] = useState<Form>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setSaved(null);
    setNotice(null);
    try {
      const w = await getWorkspace();
      setSaved(w);
      setForm(toForm(w));
      setError(null);
    } catch (e) {
      setError(`Could not load settings: ${String(e)}`);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!saved) return;
    setNotice(null);
    for (const [k, label, shape] of JSON_FIELDS) {
      const problem = jsonProblem(form[k] ?? "", shape);
      if (problem) return setError(`${label} ${problem}`);
    }
    if (!form.name?.trim()) return setError("Name is required");
    const before = toForm(saved);
    const changed: Record<string, string> = {};
    for (const k of Object.keys(form)) if (form[k] !== before[k]) changed[k] = form[k] as string;
    if (Object.keys(changed).length === 0) return setNotice("Nothing to save");
    setBusy(true);
    setError(null);
    try {
      const w = await updateWorkspace(changed as WorkspaceSettings);
      setSaved(w);
      setForm(toForm(w));
      setNotice("Settings saved");
    } catch (e) {
      setError(`Could not save settings: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  }

  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }));

  return (
    <main className="settings-page">
      <header>
        <h1>Project settings</h1>
        <a href="/">Projects</a> <a href="/approvals">Approvals</a>
      </header>
      <ProjectSwitcher onChange={() => void load()} />
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {saved ? (
        <form onSubmit={onSubmit} aria-label="Project settings" className="settings-form">
          {TEXT_FIELDS.map(([k, label]) => (
            <label key={k}>
              {label}
              {k === "name" ? (
                <input value={form[k] ?? ""} onChange={(e) => set(k, e.target.value)} required maxLength={200} />
              ) : (
                <textarea rows={4} value={form[k] ?? ""} onChange={(e) => set(k, e.target.value)} />
              )}
            </label>
          ))}
          {JSON_FIELDS.map(([k, label]) => (
            <label key={k}>
              {label}
              <textarea rows={3} spellCheck={false} value={form[k] ?? ""} onChange={(e) => set(k, e.target.value)} />
            </label>
          ))}
          <button type="submit" disabled={busy}>
            Save settings
          </button>
        </form>
      ) : (
        !error && <p>Loading settings…</p>
      )}
    </main>
  );
}
