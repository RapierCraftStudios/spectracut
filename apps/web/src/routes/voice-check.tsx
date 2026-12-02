// SPDX-License-Identifier: AGPL-3.0-or-later
// Voice check: confirm the host's voice by ear, then a blind 60-clip check that measures
// population-weighted precision and recall and suggests the cut-off for speaker labels.
import { useCallback, useEffect, useState } from "react";

import {
  acceptVoiceCutoff,
  answerVoiceClip,
  ApiError,
  confirmVoice,
  discoverVoices,
  getVoiceReport,
  getVoiceStatus,
  listVoiceClips,
  rejectVoice,
  startVoiceCheck,
  type VoiceAnswer,
  type VoiceClip,
  type VoiceProfile,
  type VoiceReport,
  type VoiceStatus,
  voiceClipUrl,
  voiceSampleUrl,
} from "../api";

const NAME_KEY = "spectracut.approver";
// Same 0.75rem rhythm as .panel padding and .banner spacing in theme.css.
const STACK = { display: "grid", gap: "0.75rem" } as const;

const ANSWERS: { value: VoiceAnswer; label: string }[] = [
  { value: "host", label: "Host" },
  { value: "other", label: "Not host" },
  { value: "unsure", label: "Unsure" },
];

const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const minutes = (s: number) => `${Math.round(s / 60)} min`;
const span = (start: number, end: number) => `${start.toFixed(1)}–${end.toFixed(1)} s`;

function message(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

function storedName(): string {
  try {
    return window.localStorage.getItem(NAME_KEY) ?? "";
  } catch {
    return "";
  }
}

function useName(): [string, (v: string) => void] {
  const [name, setName] = useState(storedName);
  const update = (v: string) => {
    setName(v);
    try {
      window.localStorage.setItem(NAME_KEY, v);
    } catch {
      // private mode: keep it for this page only
    }
  };
  return [name, update];
}

function Discover({ status, busy, onDiscover }: { status: VoiceStatus; busy: boolean; onDiscover: () => void }) {
  const waiting = status.transcribed_assets - status.analysed_assets;
  return (
    <section className="empty-state" aria-label="Discover">
      <h2>No host voice yet</h2>
      <p>
        {status.transcribed_assets === 0
          ? "Transcribe some videos first: discovery looks for the voice present in the most videos."
          : `${status.analysed_assets} of ${status.transcribed_assets} transcribed videos analysed.`}
      </p>
      {status.pending_jobs > 0 && <p>Analysing {status.pending_jobs} videos on the workers. Refresh in a few minutes.</p>}
      <div className="empty-actions">
        <button type="button" onClick={onDiscover} disabled={busy || status.transcribed_assets === 0}>
          {waiting > 0 ? "Find the host voice" : "Refresh"}
        </button>
      </div>
    </section>
  );
}

function Proposal({
  profile,
  busy,
  onConfirm,
  onReject,
}: {
  profile: VoiceProfile;
  busy: boolean;
  onConfirm: (name: string) => void;
  onReject: () => void;
}) {
  const [name, setName] = useName();
  const [heard, setHeard] = useState(false);
  return (
    <section className="panel" aria-label="Proposed voice">
      <h2>Is this the host?</h2>
      <dl className="approvals-facts">
        <dt>Videos</dt>
        <dd>{profile.video_count}</dd>
        <dt>Talk time</dt>
        <dd>{minutes(profile.talk_s)}</dd>
      </dl>
      {profile.samples.length === 0 ? (
        <p>Samples are still being cut on the workers.</p>
      ) : (
        <ul aria-label="Samples">
          {profile.samples.map((s) => (
            <li key={`${s.cluster_id}-${s.index}`}>
              <audio controls preload="none" src={voiceSampleUrl(s)} aria-label={`Sample from video ${s.asset_id}`} />{" "}
              video {s.asset_id}, {span(s.start, s.end)}
            </li>
          ))}
        </ul>
      )}
      <p>
        <label>
          <input type="checkbox" checked={heard} onChange={(e) => setHeard(e.target.checked)} /> I listened to the
          samples
        </label>
      </p>
      <div className="approvals-actions">
        <label>
          Confirmed by
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={128} />
        </label>
        <button type="button" onClick={() => onConfirm(name.trim())} disabled={busy || !heard || !name.trim()}>
          Yes, freeze this voice
        </button>
        <button type="button" onClick={onReject} disabled={busy}>
          No, try the next voice
        </button>
      </div>
    </section>
  );
}

function Report({
  report,
  busy,
  onAccept,
}: {
  report: VoiceReport;
  busy: boolean;
  onAccept: (cutoff: number, name: string) => void;
}) {
  const [name, setName] = useName();
  const suggested = report.suggested;
  return (
    <section className="panel" aria-label="Report">
      <h2>Precision and recall</h2>
      <p>
        {report.answered} of {report.clips} clips answered, weighted to {report.population} lines.
      </p>
      {suggested ? (
        <p data-testid="voice-suggested">
          Suggested cut-off <strong>{suggested.cutoff.toFixed(2)}</strong>: precision {pct(suggested.precision)},
          recall {pct(suggested.recall)}.
        </p>
      ) : (
        <p>Answer more clips to get a suggestion.</p>
      )}
      <table className="diff-table">
        <caption>Population-weighted, per cut-off</caption>
        <thead>
          <tr>
            <th scope="col">Cut-off</th>
            <th scope="col">Precision</th>
            <th scope="col">Recall</th>
            <th scope="col">F1</th>
          </tr>
        </thead>
        <tbody>
          {report.points
            .filter((p) => p.precision !== null)
            .map((p) => (
            <tr key={p.cutoff} aria-current={p.cutoff === suggested?.cutoff ? "true" : undefined}>
              <th
                  scope="row"
                  title={p.cutoff === suggested?.cutoff ? "Suggested cut-off" : undefined}
                  style={{ fontWeight: p.cutoff === suggested?.cutoff ? 700 : 400 }}
                >
                {p.cutoff.toFixed(2)}
              </th>
              <td>{pct(p.precision)}</td>
              <td>{pct(p.recall)}</td>
              <td>{pct(p.f1)}</td>
            </tr>
            ))}
        </tbody>
      </table>
      {suggested && (
        <div className="approvals-actions">
          <label>
            Accepted by
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={128} />
          </label>
          <button type="button" onClick={() => onAccept(suggested.cutoff, name.trim())} disabled={busy || !name.trim()}>
            Accept cut-off {suggested.cutoff.toFixed(2)}
          </button>
        </div>
      )}
    </section>
  );
}

function Check({ profile }: { profile: VoiceProfile }) {
  const [clips, setClips] = useState<VoiceClip[] | null>(null);
  const [report, setReport] = useState<VoiceReport | null>(null);
  const [stored, setStored] = useState<VoiceProfile>(profile);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const list = await listVoiceClips(profile.id);
      setClips(list);
      setReport(list.some((c) => c.answer) ? await getVoiceReport(profile.id) : null);
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, [profile.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const next = clips?.find((c) => c.answer === null) ?? null;
  const done = clips ? clips.filter((c) => c.answer !== null).length : 0;
  return (
    <>
      <section className="panel" aria-label="Host voice">
        <h2>Host voice</h2>
        <dl className="approvals-facts">
          <dt>Confirmed by</dt>
          <dd>{stored.confirmed_by}</dd>
          <dt>Cut-off</dt>
          <dd>
            {stored.cutoff.toFixed(2)} {stored.cutoff_validated ? `(validated by ${stored.cutoff_accepted_by})` : "(not validated)"}
          </dd>
          <dt>Precision / recall</dt>
          <dd>
            {stored.cutoff_validated ? `${pct(stored.precision)} / ${pct(stored.recall)}` : "not measured yet"}
          </dd>
          <dt>Quote grade</dt>
          <dd>similarity ≥ {stored.quote_cutoff.toFixed(2)}</dd>
        </dl>
      </section>
      {error && (
        <div className="banner banner-error" role="alert">
          {error}
        </div>
      )}
      <section className="panel" aria-label="Blind check">
        <h2>Blind check</h2>
        {clips === null ? (
          <div className="skeleton" aria-label="Loading clips" />
        ) : clips.length === 0 ? (
          <div className="empty-actions">
            <button type="button" disabled={busy} onClick={() => void act(() => startVoiceCheck(profile.id))}>
              Start blind check (60 clips)
            </button>
          </div>
        ) : next ? (
          <div>
            <p>
              Clip {done + 1} of {clips.length}: is the host speaking?
            </p>
            {next.has_audio ? (
              <audio key={next.id} controls autoPlay src={voiceClipUrl(profile.id, next.id)} aria-label="Blind clip" />
            ) : (
              <p>
                This clip&apos;s audio is still being cut on a worker.{" "}
                <button type="button" onClick={() => void load()}>
                  Refresh
                </button>
              </p>
            )}
            <div className="approvals-actions">
              {ANSWERS.map((a) => (
                <button
                  key={a.value}
                  type="button"
                  disabled={busy}
                  onClick={() => void act(() => answerVoiceClip(profile.id, next.id, a.value))}
                >
                  {a.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="approvals-actions">
            <p>All {clips.length} clips answered.</p>
            <button type="button" disabled={busy} onClick={() => void act(() => startVoiceCheck(profile.id))}>
              New blind check
            </button>
          </div>
        )}
      </section>
      {report && (
        <Report
          report={report}
          busy={busy}
          onAccept={(cutoff, name) =>
            void act(async () => setStored(await acceptVoiceCutoff(profile.id, cutoff, name)))
          }
        />
      )}
    </>
  );
}

export function VoiceCheckRoute() {
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setStatus(await getVoiceStatus());
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const profile = status?.profile ?? null;
  return (
    <main className="approvals-page">
      <header className="approvals-header">
        <h1>Voice check</h1>
        <a href="/">Projects</a>
      </header>
      <p>Who is speaking: confirm the host&apos;s voice by ear, then measure the speaker labels blind.</p>
      {error && (
        <div className="banner banner-error" role="alert">
          {error}{" "}
          <button type="button" onClick={() => void load()}>
            Retry
          </button>
        </div>
      )}
      {status === null && !error && <div className="skeleton skeleton-card" aria-label="Loading" />}
      {status && !profile && <Discover status={status} busy={busy} onDiscover={() => void act(discoverVoices)} />}
      {profile?.status === "proposed" && (
        <Proposal
          profile={profile}
          busy={busy}
          onConfirm={(name) => void act(() => confirmVoice(profile.id, name))}
          onReject={() => void act(() => rejectVoice(profile.id))}
        />
      )}
      {profile?.status === "frozen" && (
        <div style={STACK}>
          <Check profile={profile} />
        </div>
      )}
    </main>
  );
}
