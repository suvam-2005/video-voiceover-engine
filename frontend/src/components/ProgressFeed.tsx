import { useEffect, useMemo, useState } from "react";
import { API, type EventStatus, type JobEvent } from "../api";

type StepStatus = EventStatus | "stopped";
type Step = { stage: string; status: StepStatus; message: string; detail: string | null; time: string };

/** One row per stage, showing that stage's latest event, in order of first appearance.
 *  A step still "started" when a later step failed is shown as stopped (it never finished). */
export function toSteps(events: JobEvent[]): Step[] {
  const order: string[] = [];
  const latest = new Map<string, JobEvent>();
  let lastFailedId = -1;
  for (const ev of events) {
    if (!latest.has(ev.stage)) order.push(ev.stage);
    latest.set(ev.stage, ev);
    if (ev.status === "failed") lastFailedId = Math.max(lastFailedId, ev.id);
  }
  return order.map((stage) => {
    const ev = latest.get(stage)!;
    const status: StepStatus = ev.status === "started" && ev.id < lastFailedId ? "stopped" : ev.status;
    return { stage, status, message: ev.message, detail: ev.detail, time: ev.time };
  });
}

function Icon({ status }: { status: StepStatus }) {
  if (status === "stopped")
    return (
      <svg aria-label="Stopped" viewBox="0 0 20 20" className="mt-0.5 h-4 w-4 shrink-0 text-stone-400" fill="currentColor">
        <path fillRule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM6.5 9a1 1 0 0 0 0 2h7a1 1 0 1 0 0-2h-7Z" clipRule="evenodd" />
      </svg>
    );
  if (status === "started")
    return (
      <span
        aria-label="In progress"
        className="mt-0.5 inline-block h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-indigo-200 border-t-indigo-600"
      />
    );
  if (status === "done")
    return (
      <svg aria-label="Done" viewBox="0 0 20 20" className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" fill="currentColor">
        <path
          fillRule="evenodd"
          d="M16.7 5.3a1 1 0 0 1 0 1.4l-8 8a1 1 0 0 1-1.4 0l-4-4a1 1 0 1 1 1.4-1.4L8 12.6l7.3-7.3a1 1 0 0 1 1.4 0Z"
          clipRule="evenodd"
        />
      </svg>
    );
  return (
    <svg aria-label="Failed" viewBox="0 0 20 20" className="mt-0.5 h-4 w-4 shrink-0 text-red-600" fill="currentColor">
      <path
        fillRule="evenodd"
        d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM8.3 7.3a1 1 0 0 0-1.4 1.4L8.6 10l-1.7 1.3a1 1 0 1 0 1.4 1.4L10 11.4l1.3 1.3a1 1 0 0 0 1.4-1.4L11.4 10l1.3-1.3a1 1 0 0 0-1.4-1.4L10 8.6 8.3 7.3Z"
        clipRule="evenodd"
      />
    </svg>
  );
}

export default function ProgressFeed({ jobId, onEvent }: { jobId: string; onEvent?: (ev: JobEvent) => void }) {
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [connected, setConnected] = useState(true);

  useEffect(() => {
    setEvents([]);
    const es = new EventSource(`${API}/jobs/${jobId}/events`);
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false); // the browser reconnects by itself
    es.onmessage = (msg) => {
      const ev: JobEvent = JSON.parse(msg.data);
      setEvents((prev) => (prev.some((p) => p.id === ev.id) ? prev : [...prev, ev]));
      onEvent?.(ev);
    };
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  const steps = useMemo(() => toSteps(events), [events]);

  return (
    <div className="rounded-2xl border border-stone-200 bg-white p-5">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-stone-700">Progress</h2>
        {!connected && <span className="text-xs text-amber-600">Reconnecting…</span>}
      </div>
      {steps.length === 0 ? (
        <p className="text-sm text-stone-500">Waiting for the first step…</p>
      ) : (
        <ol className="space-y-3">
          {steps.map((s) => (
            <li key={s.stage} className="flex gap-3">
              <Icon status={s.status} />
              <div className="min-w-0 flex-1">
                <p
                  className={`text-sm ${
                    s.status === "failed" ? "text-red-700" : s.status === "stopped" ? "text-stone-400" : "text-stone-800"
                  }`}
                >
                  {s.message}
                </p>
                {s.status === "stopped" && (
                  <p className="text-xs text-stone-400">Stopped because a later step failed</p>
                )}
                {s.detail && (
                  <details className="mt-1 text-xs text-stone-500">
                    <summary className="cursor-pointer select-none hover:text-stone-700">Details</summary>
                    <pre className="mt-1 whitespace-pre-wrap rounded-lg bg-stone-50 p-2 font-sans">{s.detail}</pre>
                  </details>
                )}
              </div>
              <time className="shrink-0 text-xs text-stone-400 tabular-nums">
                {new Date(s.time).toLocaleTimeString()}
              </time>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
