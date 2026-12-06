import { useEffect, useState } from "react";
import { listApiJobs, type ApiJobRow, type Job } from "../api";

const STATE: Record<string, { label: string; cls: string }> = {
  queued: { label: "Queued", cls: "bg-stone-100 text-stone-700" },
  done: { label: "Done", cls: "bg-emerald-50 text-emerald-700" },
  failed: { label: "Failed", cls: "bg-red-50 text-red-700" },
  cancelled: { label: "Cancelled", cls: "bg-stone-100 text-stone-500" },
};
const working = { label: "Working", cls: "bg-indigo-50 text-indigo-700" };

/** Console home: jobs your orchestrator sent through the API (view-only here). */
export function ApiJobsList() {
  const [rows, setRows] = useState<ApiJobRow[] | null>(null);
  useEffect(() => {
    const load = () => listApiJobs().then(setRows).catch(() => setRows([]));
    load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, []);
  if (!rows || rows.length === 0) return null;
  return (
    <section className="rounded-2xl border border-stone-200 bg-white p-5">
      <h2 className="mb-3 text-sm font-semibold text-stone-700">Recent API jobs</h2>
      <ul className="divide-y divide-stone-100">
        {rows.map((r) => {
          const st = STATE[r.state] ?? working;
          return (
            <li key={r.id}>
              <a href={`?job=${r.id}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-2 py-2 text-sm hover:bg-stone-50">
                <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${st.cls}`}>{st.label}</span>
                <span className="font-medium text-stone-800">{r.client_reference || r.id.slice(0, 8)}</span>
                <span className="text-xs text-stone-500">
                  {r.client} · {r.language} · {r.icp}
                  {r.error_code && ` · ${r.error_code}`}
                </span>
                <span className="ml-auto text-xs tabular-nums text-stone-400">
                  ${r.cost_usd.toFixed(4)} · {new Date(r.created_at).toLocaleString()}
                </span>
              </a>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Job page for an API job: what was asked, where it stands, and the webhook attempts. */
export function ApiJobPanel({ job }: { job: Job }) {
  const api = job.api!;
  return (
    <section className="space-y-3 rounded-2xl border border-indigo-200 bg-indigo-50/50 p-5 text-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold text-indigo-900">API job · view-only</h2>
        <span className="text-xs text-indigo-800">
          {api.client}
          {api.client_reference && ` · ${api.client_reference}`}
        </span>
      </div>
      <p className="text-xs text-indigo-900/80">
        Sent by your orchestrator. It runs automatically; buttons that would change it are hidden here.
      </p>
      {api.queue_position && <p className="text-indigo-900">Queued — position {api.queue_position}</p>}
      {api.error_code && (
        <p className="rounded-lg bg-red-50 px-3 py-2 text-red-700">
          {api.error_code}: {job.error}
        </p>
      )}
      {api.warnings.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-amber-800">
          {api.warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}
      {api.callback_url && (
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-indigo-900/70">Webhook</h3>
          <p className="break-all text-xs text-stone-600">{api.callback_url}</p>
          {api.webhooks.length === 0 ? (
            <p className="text-xs text-stone-500">Not sent yet.</p>
          ) : (
            <ul className="mt-1 space-y-0.5 text-xs">
              {api.webhooks.map((w, i) => (
                <li key={i} className={w.ok ? "text-emerald-700" : "text-red-700"}>
                  {new Date(w.time).toLocaleTimeString()} · {w.event} v{w.version ?? "-"} · attempt {w.attempt} ·{" "}
                  {w.ok ? `delivered (${w.status_code})` : `failed: ${w.error}`}
                  {w.next_attempt_at && ` · next try ${new Date(w.next_attempt_at).toLocaleTimeString()}`}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <details>
        <summary className="cursor-pointer select-none text-xs font-medium text-indigo-900">Original request</summary>
        <pre className="mt-2 max-h-80 overflow-auto rounded-lg bg-white p-3 text-xs text-stone-700">
          {JSON.stringify(api.request, null, 2)}
        </pre>
      </details>
    </section>
  );
}
