import { useState } from "react";
import { ApiError, proceed, regenerate, regenerateLine, type Voicing } from "../api";

const MAX_NOTE = 1000;

/** Regenerate + Proceed, under the audio player of the voice tab being viewed. */
export function ReviewButtons({
  jobId,
  version,
  voicing,
  chosen,
  busy,
  onStarted,
  onOpenLine,
}: {
  jobId: string;
  version: number;
  voicing: Voicing | null;
  chosen: boolean;
  busy: boolean;
  onStarted: () => void;
  onOpenLine: (index: number) => void;
}) {
  const [boxOpen, setBoxOpen] = useState(false);
  const [note, setNote] = useState("");
  const [redLines, setRedLines] = useState<{ index: number; text: string }[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const disabled = busy || working;

  async function run(fn: () => Promise<unknown>) {
    setWorking(true);
    setMessage(null);
    try {
      await fn();
      onStarted();
      return true;
    } catch (e) {
      const err = e as ApiError;
      if (err.detail?.code === "red_flags") setRedLines(err.detail.lines ?? []);
      else setMessage(err.message);
      return false;
    } finally {
      setWorking(false);
    }
  }

  const send = (instruction: string | null) =>
    run(() => regenerate(jobId, instruction, version)).then((ok) => {
      if (ok) {
        setBoxOpen(false);
        setNote("");
      }
    });

  const doProceed = (acknowledge: boolean) =>
    voicing && run(() => proceed(jobId, voicing.id, acknowledge)).then((ok) => ok && setRedLines(null));

  function startProceed() {
    if (!voicing) return;
    if (voicing.has_red_flags) {
      setRedLines(voicing.segments.filter((s) => s.flag === "red").map((s) => ({ index: s.index, text: s.text })));
      return;
    }
    doProceed(false);
  }

  return (
    <div className="mt-3 border-t border-stone-100 pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setBoxOpen((o) => !o)}
          disabled={disabled}
          aria-expanded={boxOpen}
          className="rounded-lg border border-stone-300 px-4 py-2 text-sm font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
        >
          Regenerate
        </button>
        <button
          type="button"
          onClick={startProceed}
          disabled={disabled || voicing?.status !== "done"}
          className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
          title={voicing?.status === "done" ? "Use this exact voice track" : "Choose a finished voice track first"}
        >
          {chosen ? "✓ Chosen — Proceed again" : "Proceed ▸"}
        </button>
        {busy && <span className="text-xs text-stone-500">Still working on the last request…</span>}
      </div>

      {boxOpen && (
        <div className="mt-3 rounded-xl bg-stone-50 p-3">
          <label htmlFor="regen-note" className="text-sm font-medium text-stone-700">
            Any specific requirement or instruction for me?
          </label>
          <textarea
            id="regen-note"
            rows={3}
            maxLength={MAX_NOTE}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="e.g. Make the opening about the pool, and keep it warmer"
            className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm"
          />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => send(note.trim() || null)}
              disabled={disabled || !note.trim()}
              className="rounded-lg bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              Send
            </button>
            <button
              type="button"
              onClick={() => send(null)}
              disabled={disabled}
              className="rounded-lg border border-stone-300 bg-white px-4 py-1.5 text-sm text-stone-700 hover:bg-stone-100 disabled:opacity-50"
              title="Write a clearly different version: different opening or angle, same facts"
            >
              Skip
            </button>
            <button type="button" onClick={() => setBoxOpen(false)} className="px-2 text-sm text-stone-500 hover:text-stone-800">
              Cancel
            </button>
            <span className="ml-auto text-xs text-stone-400">
              Send applies your note to v{version}. Skip writes a clearly different version.
            </span>
          </div>
        </div>
      )}

      {message && <p className="mt-2 text-sm text-red-600">{message}</p>}

      {redLines && (
        <div className="fixed inset-0 z-10 flex items-start justify-center bg-stone-900/40 p-4 sm:p-10">
          <div role="alertdialog" aria-modal="true" aria-labelledby="red-title" className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
            <h2 id="red-title" className="text-lg font-semibold text-red-700">⚑ A line was cut short</h2>
            <p className="mt-2 text-sm text-stone-600">
              In this voice track, the line below was still too long after every fix, so it fades out before it finishes.
            </p>
            <ul className="mt-3 space-y-2">
              {redLines.map((l) => (
                <li key={l.index} className="rounded-lg border border-red-200 bg-red-50 p-2 text-sm">
                  <span className="font-medium">Line {l.index}:</span> {l.text}
                </li>
              ))}
            </ul>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  if (redLines[0]) onOpenLine(redLines[0].index);
                  setRedLines(null);
                }}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
              >
                Regenerate that line
              </button>
              <button
                type="button"
                onClick={() => doProceed(true)}
                disabled={disabled}
                className="rounded-lg border border-stone-300 px-4 py-2 text-sm text-stone-700 hover:bg-stone-50 disabled:opacity-50"
              >
                Proceed anyway
              </button>
              <button type="button" onClick={() => setRedLines(null)} className="px-2 text-sm text-stone-500 hover:text-stone-800">
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** "Regenerate this line" on a segment card: optional note, then rewrite + re-voice that line only. */
export function LineRegenerate({
  jobId,
  voicingId,
  index,
  open,
  busy,
  onToggle,
  onStarted,
}: {
  jobId: string;
  voicingId: number;
  index: number;
  open: boolean;
  busy: boolean;
  onToggle: (open: boolean) => void;
  onStarted: () => void;
}) {
  const [note, setNote] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [working, setWorking] = useState(false);

  async function send() {
    setWorking(true);
    setMessage(null);
    try {
      await regenerateLine(jobId, voicingId, index, note.trim() || null);
      setNote("");
      onToggle(false);
      onStarted();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setWorking(false);
    }
  }

  if (!open)
    return (
      <button
        type="button"
        onClick={() => onToggle(true)}
        disabled={busy}
        className="mt-2 text-xs text-indigo-600 hover:underline disabled:text-stone-400 disabled:no-underline"
      >
        Regenerate this line
      </button>
    );

  return (
    <div className="mt-2 rounded-lg bg-stone-50 p-2">
      <label htmlFor={`line-note-${index}`} className="text-xs font-medium text-stone-700">
        Instruction for this line (optional)
      </label>
      <div className="mt-1 flex gap-2">
        <input
          id={`line-note-${index}`}
          value={note}
          maxLength={MAX_NOTE}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !busy && !working && send()}
          placeholder="e.g. Shorter, and mention the clubhouse"
          autoFocus
          className="min-w-0 flex-1 rounded-lg border border-stone-300 bg-white px-2 py-1 text-sm"
        />
        <button
          type="button"
          onClick={send}
          disabled={busy || working}
          className="rounded-lg bg-indigo-600 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {working ? "Sending…" : "Send"}
        </button>
        <button type="button" onClick={() => onToggle(false)} className="px-1 text-xs text-stone-500 hover:text-stone-800">
          Cancel
        </button>
      </div>
      {message && <p className="mt-1 text-xs text-red-600">{message}</p>}
    </div>
  );
}
