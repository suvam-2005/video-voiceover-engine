import { useEffect, useRef, useState, type ReactNode } from "react";
import { io, type Socket } from "socket.io-client";
import { API } from "../api";

/**
 * API tester: use the public /v1 API exactly as an AI orchestrator would, without writing code.
 * Key → upload → pick an example → Validate / Send → live Socket.IO progress → final result with links.
 */

type Example = { label: string; body: Record<string, unknown> };
type Progress = { event_id: number; stage: string; status: string; message: string; detail: string | null; time: string };
type Reply = { status: number; body: unknown };

const KEY_STORE = "vo_api_tester_key"; // this browser tab only (sessionStorage)

async function call(path: string, key: string, init: RequestInit = {}): Promise<Reply> {
  const headers = new Headers(init.headers);
  if (key) headers.set("X-API-Key", key);
  try {
    const res = await fetch(`${API}${path}`, { ...init, headers });
    return { status: res.status, body: await res.json().catch(() => null) };
  } catch {
    return { status: 0, body: { error: { message: "Couldn't reach the server. Is it running?" } } };
  }
}

export default function ApiTester({ onClose }: { onClose: () => void }) {
  const [key, setKey] = useState(() => sessionStorage.getItem(KEY_STORE) ?? "");
  const [examples, setExamples] = useState<Record<string, Example>>({});
  const [chosen, setChosen] = useState("hinglish");
  const [text, setText] = useState("");
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [reply, setReply] = useState<{ what: string } & Reply | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [events, setEvents] = useState<Progress[]>([]);
  const [final, setFinal] = useState<{ ok: boolean; body: unknown } | null>(null);
  const [live, setLive] = useState<"off" | "connecting" | "on" | "error">("off");
  const socket = useRef<Socket | null>(null);

  useEffect(() => {
    call("/v1/examples", "").then((r) => {
      if (r.status === 200) {
        const ex = r.body as Record<string, Example>;
        setExamples(ex);
        setText(JSON.stringify(ex.hinglish?.body ?? Object.values(ex)[0]?.body ?? {}, null, 2));
      }
    });
    return () => {
      socket.current?.disconnect();
    };
  }, []);

  useEffect(() => sessionStorage.setItem(KEY_STORE, key), [key]);

  let parsed: Record<string, unknown> | null = null;
  let parseError: string | null = null;
  try {
    parsed = text.trim() ? JSON.parse(text) : null;
  } catch (e) {
    parseError = (e as Error).message;
  }

  function setField(k: string, v: unknown) {
    if (!parsed) return;
    const next = { ...parsed, [k]: v };
    if (k === "upload_id") delete next.video_url;
    setText(JSON.stringify(next, null, 2));
  }

  function pickExample(name: string) {
    setChosen(name);
    const body = { ...(examples[name]?.body ?? {}) };
    if (uploadId) body.upload_id = uploadId;
    setText(JSON.stringify(body, null, 2));
  }

  async function upload(file: File) {
    setUploading(true);
    const form = new FormData();
    form.append("file", file);
    const r = await call("/v1/uploads", key, { method: "POST", body: form });
    setUploading(false);
    setReply({ what: "Upload", ...r });
    const id = (r.body as { upload_id?: string } | null)?.upload_id;
    if (r.status === 201 && id) {
      setUploadId(id);
      setField("upload_id", id);
    }
  }

  async function send(path: string, what: string) {
    if (!parsed) return;
    setBusy(what);
    const r = await call(path, key, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(parsed),
    });
    setBusy(null);
    setReply({ what, ...r });
    return r;
  }

  async function start() {
    const r = await send("/v1/voiceovers", "Send");
    const id = (r?.body as { id?: string } | null)?.id;
    if (!r || !id || (r.status !== 202 && r.status !== 200)) return;
    setJobId(id);
    setEvents([]);
    setFinal(null);
    setPreview(null);
    watch(id);
  }

  const [preview, setPreview] = useState<{ preview?: { audio_url?: string; version?: number } } | null>(null);

  async function approve() {
    if (!jobId) return;
    const r = await call(`/v1/voiceovers/${jobId}/approve`, key, { method: "POST" });
    setReply({ what: "Approve", ...r });
    if (r.status === 202) setPreview(null);
  }

  async function regenerate() {
    if (!jobId) return;
    const instruction = regenNote.trim();
    const r = await call(`/v1/voiceovers/${jobId}/regenerate`, key, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(instruction ? { instruction } : {}),
    });
    setReply({ what: "Regenerate", ...r });
    if (r.status === 202) { setPreview(null); setFinal(null); setRegenNote(""); }
  }
  const [regenNote, setRegenNote] = useState("");

  function watch(id: string) {
    socket.current?.disconnect();
    setLive("connecting");
    const s = io({ path: "/socket.io", auth: { api_key: key }, transports: ["websocket", "polling"] });
    socket.current = s;
    s.on("connect", () => {
      setLive("on");
      s.emit("voiceover:subscribe", { id }, (ack: { ok: boolean; voiceover?: { status?: string } }) => {
        const st = ack?.voiceover?.status;
        if (ack?.ok && (st === "done" || st === "failed" || st === "cancelled")) setFinal({ ok: st === "done", body: ack.voiceover });
        if (ack?.ok && st === "preview_ready") setPreview(ack.voiceover as typeof preview);
      });
    });
    s.on("connect_error", () => setLive("error"));
    s.on("voiceover:progress", (ev: Progress & { id: string }) => {
      if (ev.id !== id) return;
      setEvents((prev) => (prev.some((p) => p.event_id === ev.event_id) ? prev : [...prev, ev]));
    });
    s.on("voiceover:done", (res: { id: string }) => res.id === id && setFinal({ ok: true, body: res }));
    s.on("voiceover:preview_ready", (res: { id: string }) => res.id === id && setPreview(res as typeof preview));
    s.on("voiceover:failed", async (res: { id: string }) => {
      if (res.id !== id) return;
      const full = await call(`/v1/voiceovers/${id}`, key);
      setFinal({ ok: false, body: full.status === 200 ? full.body : res });
    });
  }

  async function cancel() {
    if (!jobId) return;
    const r = await call(`/v1/voiceovers/${jobId}/cancel`, key, { method: "POST" });
    setReply({ what: "Cancel", ...r });
  }

  const hasIdem = typeof parsed?.idempotency_key === "string";
  const btn = "rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-50";

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-black/30 p-4" role="dialog"
         aria-modal="true" aria-label="API tester">
      <div className="w-full max-w-4xl rounded-2xl bg-white p-5 shadow-xl">
        <div className="mb-1 flex items-baseline justify-between">
          <h2 className="text-base font-semibold text-stone-800">API tester</h2>
          <button type="button" onClick={onClose} className="text-sm text-stone-500 hover:text-stone-800">Close</button>
        </div>
        <p className="mb-4 text-xs text-stone-500">
          Uses the public API (/v1) exactly as an AI orchestrator does. Full field list: README.md · Swagger:{" "}
          <a href="http://localhost:8000/docs" target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">localhost:8000/docs</a>
        </p>

        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-sm">
            <span className="font-medium text-stone-700">1. API key</span>
            <input type="password" value={key} onChange={(e) => setKey(e.target.value.trim())} autoComplete="off"
                   placeholder="One of the keys in API_KEYS (.env)"
                   className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-2 font-mono text-sm" />
            <span className="mt-1 block text-xs text-stone-500">Kept only in this browser tab.</span>
          </label>
          <label className="text-sm">
            <span className="font-medium text-stone-700">2. Video</span>
            <input type="file" accept="video/*" disabled={!key || uploading}
                   onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
                   className="mt-1 block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-stone-100 file:px-3 file:py-2" />
            <span className="mt-1 block text-xs text-stone-500">
              {uploading ? "Uploading…" : uploadId ? <>Uploaded: <code>{uploadId}</code> (filled in below)</> :
                "Uploads with POST /v1/uploads and fills in upload_id."}
            </span>
          </label>
        </div>

        <div className="mt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-medium text-stone-700">3. Request</span>
            <select value={chosen} onChange={(e) => pickExample(e.target.value)} aria-label="Ready examples"
                    className="rounded-lg border border-stone-300 px-2 py-1.5 text-sm">
              {Object.entries(examples).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select>
          </div>
          <textarea value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} rows={16}
                    aria-label="Request JSON"
                    className={`mt-2 w-full rounded-lg border px-3 py-2 font-mono text-xs leading-5 ${
                      parseError ? "border-red-400" : "border-stone-300"}`} />
          {parseError && <p className="text-xs text-red-600">Not valid JSON: {parseError}</p>}
          {hasIdem && (
            <p className="text-xs text-amber-700">
              This request has an idempotency_key: sending it again returns the earlier job. Change the key to start a new one.
            </p>
          )}
          {typeof parsed?.contact === "string" && parsed.contact.replace(/\D/g, "").endsWith("9000000000") && (
            <p className="text-xs text-amber-700">⚠ The contact is the TEST number. Replace it before any real use.</p>
          )}
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" disabled={!key || !parsed || !!busy} onClick={() => send("/v1/voiceovers/validate", "Validate")}
                  className={`${btn} border border-stone-300 text-stone-700 hover:bg-stone-50`}>
            {busy === "Validate" ? "Checking…" : "Validate (free)"}
          </button>
          <button type="button" disabled={!key || !parsed || !!busy} onClick={start}
                  className={`${btn} bg-indigo-600 text-white hover:bg-indigo-700`}>
            {busy === "Send" ? "Sending…" : "Send (starts a real job, about $0.02–0.04)"}
          </button>
          {jobId && !final && !preview && (
            <button type="button" onClick={cancel} className={`${btn} text-red-700 hover:bg-red-50`}>Cancel job</button>
          )}
        </div>

        {reply && (
          <div className="mt-4">
            <h3 className="text-sm font-medium text-stone-700">
              {reply.what} — HTTP {reply.status || "no answer"}
              {reply.status >= 200 && reply.status < 300 ? " ✓" : ""}
            </h3>
            <JsonView value={reply.body} />
          </div>
        )}

        {jobId && (
          <div className="mt-4">
            <h3 className="text-sm font-medium text-stone-700">
              4. Live progress (Socket.IO): <code className="text-xs">{jobId}</code>{" "}
              <span className="text-xs font-normal text-stone-500">
                {live === "connecting" ? "connecting…" : live === "on" ? "connected" : live === "error" ? "couldn't connect (check the key)" : ""}
              </span>
            </h3>
            <ol className="mt-2 max-h-72 space-y-1 overflow-y-auto rounded-lg bg-stone-50 p-3 text-xs">
              {events.length === 0 && <li className="text-stone-500">Waiting for events…</li>}
              {events.map((e) => (
                <li key={e.event_id} title={e.detail ?? undefined}>
                  <span className="tabular-nums text-stone-400">{new Date(e.time).toLocaleTimeString()}</span>{" "}
                  <span className={e.status === "failed" ? "text-red-600" : e.status === "done" ? "text-emerald-700" : "text-stone-600"}>
                    {e.status === "done" ? "✓" : e.status === "failed" ? "✗" : "…"}
                  </span>{" "}
                  {e.message}
                </li>
              ))}
            </ol>
          </div>
        )}

        {preview && (
          <div className="mt-4">
            <h3 className="text-sm font-medium text-indigo-700">
              5. Preview ready (version {preview.preview?.version}) — listen, then approve or regenerate
            </h3>
            {preview.preview?.audio_url && <audio controls src={preview.preview.audio_url} className="mt-2 w-full" />}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" onClick={approve} className={`${btn} bg-indigo-600 text-white hover:bg-indigo-700`}>
                Approve (make the final video)
              </button>
              <input value={regenNote} onChange={(e) => setRegenNote(e.target.value)} aria-label="Regenerate instruction"
                     placeholder="Optional instruction for the new version"
                     className="min-w-0 flex-1 rounded-lg border border-stone-300 px-3 py-2 text-sm" />
              <button type="button" onClick={regenerate} className={`${btn} border border-stone-300 text-stone-700 hover:bg-stone-50`}>
                Regenerate
              </button>
            </div>
            <JsonView value={preview} />
          </div>
        )}

        {final && (
          <div className="mt-4">
            <h3 className={`text-sm font-medium ${final.ok ? "text-emerald-700" : "text-red-700"}`}>
              5. {final.ok ? "Done — result (links are clickable)" : "Failed or cancelled — result"}
            </h3>
            <JsonView value={final.body} />
          </div>
        )}
      </div>
    </div>
  );
}

/** JSON with clickable http(s) links. */
function JsonView({ value }: { value: unknown }) {
  return (
    <pre className="mt-2 max-h-96 overflow-auto rounded-lg bg-stone-900 p-3 text-xs leading-5 text-stone-100">
      {render(value, 0)}
    </pre>
  );
}

function render(v: unknown, depth: number): ReactNode {
  const pad = "  ".repeat(depth + 1);
  const end = "  ".repeat(depth);
  if (typeof v === "string") {
    if (/^https?:\/\//.test(v)) {
      return <a href={v} target="_blank" rel="noreferrer" className="text-sky-300 underline">"{v}"</a>;
    }
    return <span className="text-amber-200">{JSON.stringify(v)}</span>;
  }
  if (v === null || typeof v !== "object") return <span className="text-sky-200">{JSON.stringify(v)}</span>;
  if (Array.isArray(v)) {
    if (!v.length) return "[]";
    return <>[{"\n"}{v.map((x, i) => <span key={i}>{pad}{render(x, depth + 1)}{i < v.length - 1 ? "," : ""}{"\n"}</span>)}{end}]</>;
  }
  const entries = Object.entries(v as Record<string, unknown>);
  if (!entries.length) return "{}";
  return (
    <>
      {"{"}{"\n"}
      {entries.map(([k, x], i) => (
        <span key={k}>{pad}<span className="text-stone-400">{JSON.stringify(k)}</span>: {render(x, depth + 1)}
          {i < entries.length - 1 ? "," : ""}{"\n"}</span>
      ))}
      {end}{"}"}
    </>
  );
}
