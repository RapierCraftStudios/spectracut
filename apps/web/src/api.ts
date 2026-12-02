// SPDX-License-Identifier: AGPL-3.0-or-later
export const PROJECT_FORMATS = ["long", "short", "vlog"] as const;
export type ProjectFormat = (typeof PROJECT_FORMATS)[number];

export interface Project {
  id: number;
  slug: string;
  title: string;
  format: ProjectFormat;
  status: string;
  target_publish_date: string | null;
  created_at: string;
}

export interface ProjectCreate {
  title: string;
  format: ProjectFormat;
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return (await response.json()) as T;
}

/** A brand workspace (the server's "project"); videos, publications and settings hang under it. */
export interface Workspace {
  id: number;
  slug: string;
  name: string;
  voice_guide: string;
  house_style: string;
  audience: string;
  goals: string;
  platform_accounts: string;
  sources: string;
  created_at: string;
}

export type WorkspaceSettings = Partial<Omit<Workspace, "id" | "slug" | "created_at">>;

export const WORKSPACE_KEY = "spectracut.workspace";

let workspaceId: number | null = null;

function storedWorkspaceId(): number | null {
  try {
    const n = Number(window.localStorage.getItem(WORKSPACE_KEY));
    return Number.isInteger(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

function storeWorkspaceId(id: number): void {
  try {
    window.localStorage.setItem(WORKSPACE_KEY, String(id));
  } catch {
    // storage disabled: the selection just lasts for this page load
  }
}

/** The workspace id last selected (synchronous, may be stale until `resolveWorkspaceId` validates it). */
export function selectedWorkspaceHint(): number | null {
  return workspaceId ?? storedWorkspaceId();
}

/** The workspace id resolved by `resolveWorkspaceId`; throws before the first resolution. */
export function currentWorkspaceId(): number {
  if (workspaceId === null) throw new Error("workspace not resolved yet");
  return workspaceId;
}

export async function listWorkspaces(): Promise<Workspace[]> {
  return json<Workspace[]>(await fetch("/api/projects"));
}

/** Pick the workspace every call is scoped to: the stored selection if it still exists, else the default, else the first. */
export async function resolveWorkspaceId(): Promise<number> {
  if (workspaceId === null) {
    const rows = await listWorkspaces();
    const stored = storedWorkspaceId();
    const row = rows.find((w) => w.id === stored) ?? rows.find((w) => w.slug === "default") ?? rows[0];
    if (!row) throw new Error("no project on the server");
    workspaceId = row.id;
    storeWorkspaceId(row.id);
  }
  return workspaceId;
}

/** Forget the cached workspace (tests, project switch). */
export function resetWorkspace(): void {
  workspaceId = null;
}

/** Make `id` the selected workspace; every later call is scoped to it. */
export function selectWorkspace(id: number): void {
  storeWorkspaceId(id);
  workspaceId = id;
}

export async function createWorkspace(name: string): Promise<Workspace> {
  return json<Workspace>(
    await fetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    }),
  );
}

export async function getWorkspace(): Promise<Workspace> {
  return json<Workspace>(await fetch(`/api/projects/${await resolveWorkspaceId()}`));
}

export async function updateWorkspace(body: WorkspaceSettings): Promise<Workspace> {
  return json<Workspace>(
    await fetch(`/api/projects/${await resolveWorkspaceId()}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

async function projectBase(): Promise<string> {
  return `/api/projects/${await resolveWorkspaceId()}`;
}

/** The videos of the current workspace project (named "projects" by the pre-workspace UI). */
export async function listProjects(): Promise<Project[]> {
  return json<Project[]>(await fetch(`${await projectBase()}/videos`));
}

export async function createProject(body: ProjectCreate): Promise<Project> {
  return json<Project>(
    await fetch(`${await projectBase()}/videos`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

export const CUE_TYPES = ["broll", "anim", "screen", "fact", "sfx", "music", "cut", "short"] as const;
export type CueType = (typeof CUE_TYPES)[number];

export interface Cue {
  type: CueType;
  payload: string;
  standalone: boolean;
  at: number;
  line: number;
  col: number;
  end_col: number;
}

export interface ScriptLine {
  kind: "spoken" | "cue" | "todo";
  text: string;
  line_no: number;
  cues: Cue[];
  adlibs: string[];
}

export interface Beat {
  slug: string;
  type: string;
  intent: string;
  index: number;
  line: number;
  lines: ScriptLine[];
}

export interface Todo {
  text: string;
  line: number;
  col: number;
}

export interface Script {
  front_matter: Record<string, unknown> | null;
  beats: Beat[];
  todos: Todo[];
}

export interface ScriptError {
  line: number;
  col: number;
  message: string;
}

export interface ScriptVersion {
  id: number;
  project_id: number;
  version: number;
  source: string;
  locked_at: string | null;
  created_at: string;
}

export interface ScriptDoc {
  version: ScriptVersion;
  locked: boolean;
  script: Script;
  errors: ScriptError[];
}

export interface ParseResult {
  script: Script;
  errors: ScriptError[];
}

/** A failed API call: HTTP status plus the parsed `detail` body (null for network failures). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (e) {
    throw new ApiError(0, null, `network error: ${String(e)}`);
  }
  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = ((await response.json()) as { detail?: unknown }).detail ?? null;
    } catch {
      detail = null;
    }
    const message =
      typeof detail === "string"
        ? detail
        : ((detail as { message?: string } | null)?.message ?? `${response.status} ${response.statusText}`);
    throw new ApiError(response.status, detail, message);
  }
  return (await response.json()) as T;
}

function jsonInit(method: string, body?: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  };
}

const scriptUrl = async (projectId: number | string) =>
  `${await projectBase()}/videos/${projectId}/script`;

export async function getScript(projectId: number | string): Promise<ScriptDoc> {
  return call<ScriptDoc>(await scriptUrl(projectId));
}

export async function putScript(projectId: number | string, source: string): Promise<ScriptDoc> {
  return call<ScriptDoc>(await scriptUrl(projectId), jsonInit("PUT", { source }));
}

export async function parseScript(projectId: number | string, source: string): Promise<ParseResult> {
  return call<ParseResult>(`${await scriptUrl(projectId)}/parse`, jsonInit("POST", { source }));
}

export async function lockScript(projectId: number | string): Promise<ScriptDoc> {
  return call<ScriptDoc>(`${await scriptUrl(projectId)}/lock`, jsonInit("POST"));
}

export async function listScriptVersions(projectId: number | string): Promise<ScriptVersion[]> {
  return call<ScriptVersion[]>(`${await scriptUrl(projectId)}/versions`);
}

/** Script writer endpoint, implemented by issue #5. */
export async function generateScript(projectId: number | string, topic: string): Promise<ScriptDoc> {
  return call<ScriptDoc>(`${await scriptUrl(projectId)}/generate`, jsonInit("POST", { topic }));
}

export interface TakeMarkCreate {
  kind: "retake";
  /** Version number of the locked script being read. */
  script_version: number;
  beat_slug: string;
  line_no: number;
  /** Device wall clock, ISO 8601 with timezone. */
  marked_at: string;
  /** Milliseconds since the reader pressed start. */
  offset_ms: number;
}

export interface TakeMark extends TakeMarkCreate {
  id: number;
  project_id: number;
  script_version_id: number;
  created_at: string;
}

const prompterUrl = async (projectId: number | string) =>
  `${await projectBase()}/videos/${projectId}/prompter`;

export async function postTakeMark(projectId: number | string, body: TakeMarkCreate): Promise<TakeMark> {
  return call<TakeMark>(`${await prompterUrl(projectId)}/marks`, jsonInit("POST", body));
}

export async function listTakeMarks(projectId: number | string): Promise<TakeMark[]> {
  return call<TakeMark[]>(`${await prompterUrl(projectId)}/marks`);
}

// --- Publishing behind approval (/api/projects/:id/publications) ------------------------------------------------

export type PublicationStatus = "draft" | "approved" | "scheduled" | "live" | "failed";

export interface PublicationDiff {
  field: string;
  before: unknown;
  after: unknown;
}

export interface Approval {
  id: number;
  approved_by: string;
  approved_at: string;
  payload_hash: string;
  action: "publish" | "schedule";
}

export interface QaFlag {
  kind: "music" | "personal_info" | "sensitive" | "off_topic" | string;
  start: number;
  end: number;
  reason: string;
  excerpt: string;
}

export interface Publication {
  id: number;
  project_id: number;
  render_id: number;
  platform: string;
  status: PublicationStatus;
  payload: Record<string, unknown>;
  payload_hash: string;
  remote_id: string | null;
  publish_at: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  approvals: Approval[];
  diff: PublicationDiff[];
  preview_url: string | null;
  qa_flags?: QaFlag[];
}

export interface PublicationUpdate {
  title?: string;
  description?: string;
  tags?: string[];
  thumbnail_path?: string | null;
  publish_at?: string | null;
  paid_promotion?: boolean;
  sponsor?: string | null;
}

export async function listPublications(status?: PublicationStatus): Promise<Publication[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return call<Publication[]>(`${await projectBase()}/publications${query}`);
}

export async function getPublication(id: number): Promise<Publication> {
  return call<Publication>(`${await projectBase()}/publications/${id}`);
}

export async function updatePublication(id: number, body: PublicationUpdate): Promise<Publication> {
  return call<Publication>(`${await projectBase()}/publications/${id}`, jsonInit("PUT", body));
}

/** Approve the exact payload hash that was shown; a stale hash is a 409. */
export async function approvePublication(id: number, approvedBy: string, payloadHash: string): Promise<Publication> {
  return call<Publication>(
    `${await projectBase()}/publications/${id}/approve`,
    jsonInit("POST", { approved_by: approvedBy, payload_hash: payloadHash }),
  );
}

export async function retryPublication(id: number): Promise<Publication> {
  return call<Publication>(`${await projectBase()}/publications/${id}/retry`, jsonInit("POST"));
}

// --- Voice profiles (/api/voices): host voiceprint, blind check, cut-off ----------------------

export interface VoiceSample {
  cluster_id: number;
  index: number;
  asset_id: number;
  start: number;
  end: number;
}

export interface VoiceProfile {
  id: number;
  name: string;
  status: "proposed" | "frozen" | "rejected";
  video_count: number;
  talk_s: number;
  confirmed_by: string | null;
  confirmed_at: string | null;
  frozen_at: string | null;
  cutoff: number;
  cutoff_validated: boolean;
  cutoff_accepted_by: string | null;
  quote_cutoff: number;
  precision: number | null;
  recall: number | null;
  samples: VoiceSample[];
  created_at: string;
}

export interface VoiceStatus {
  profile: VoiceProfile | null;
  transcribed_assets: number;
  analysed_assets: number;
  pending_jobs: number;
}

export type VoiceAnswer = "host" | "other" | "unsure";

/** A blind clip: the page never sees its similarity. */
export interface VoiceClip {
  id: number;
  asset_id: number;
  start: number;
  end: number;
  has_audio: boolean;
  answer: VoiceAnswer | null;
}

export interface VoiceCutoffPoint {
  cutoff: number;
  precision: number | null;
  recall: number | null;
  f1: number | null;
}

export interface VoiceReport {
  profile_id: number;
  clips: number;
  answered: number;
  population: number;
  points: VoiceCutoffPoint[];
  suggested: VoiceCutoffPoint | null;
  stored_cutoff: number;
  cutoff_validated: boolean;
}

export const voiceSampleUrl = (s: VoiceSample) => `/api/voices/samples/${s.cluster_id}/${s.index}/audio`;
export const voiceClipUrl = (profileId: number, clipId: number) =>
  `/api/voices/${profileId}/check/clips/${clipId}/audio`;

export async function getVoiceStatus(): Promise<VoiceStatus> {
  return call<VoiceStatus>("/api/voices/proposal");
}

export async function discoverVoices(): Promise<VoiceStatus> {
  return call<VoiceStatus>("/api/voices/discover", jsonInit("POST"));
}

export async function confirmVoice(profileId: number, confirmedBy: string): Promise<VoiceProfile> {
  return call<VoiceProfile>(
    `/api/voices/${profileId}/confirm`,
    jsonInit("POST", { confirmed_by: confirmedBy, heard: true }),
  );
}

export async function rejectVoice(profileId: number): Promise<VoiceStatus> {
  return call<VoiceStatus>(`/api/voices/${profileId}/reject`, jsonInit("POST"));
}

export async function startVoiceCheck(profileId: number): Promise<VoiceClip[]> {
  return call<VoiceClip[]>(`/api/voices/${profileId}/check`, jsonInit("POST"));
}

export async function listVoiceClips(profileId: number): Promise<VoiceClip[]> {
  return call<VoiceClip[]>(`/api/voices/${profileId}/check/clips`);
}

export async function answerVoiceClip(profileId: number, clipId: number, answer: VoiceAnswer): Promise<VoiceClip> {
  return call<VoiceClip>(`/api/voices/${profileId}/check/clips/${clipId}`, jsonInit("PUT", { answer }));
}

export async function getVoiceReport(profileId: number): Promise<VoiceReport> {
  return call<VoiceReport>(`/api/voices/${profileId}/check/report`);
}

export async function acceptVoiceCutoff(profileId: number, cutoff: number, acceptedBy: string): Promise<VoiceProfile> {
  return call<VoiceProfile>(
    `/api/voices/${profileId}/cutoff`,
    jsonInit("POST", { cutoff, accepted_by: acceptedBy }),
  );
}
