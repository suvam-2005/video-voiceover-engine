import { useState } from "react";
import { audioUrl, mergeVoice, type Job, type Output } from "../api";

const FORM_LABEL: Record<string, string> = { spoken: "Devanagari mix", spoken_roman: "All Roman" };

function mb(bytes: number | null) {
  return bytes ? `${(bytes / 1_048_576).toFixed(1)} MB` : "";
}

function describe(o: Output, hinglish: boolean) {
  return [
    `v${o.version}`,
    o.voice + (hinglish ? ` (${FORM_LABEL[o.form]})` : ""),
    o.keep_original_audio ? "original sound kept" : "voice only",
    o.video_mode === "reencode" ? "re-encoded to H.264" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function Downloads({ o }: { o: Output }) {
  const link = "rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-sm text-stone-700 hover:bg-stone-50";
  return (
    <div className="flex flex-wrap gap-2">
      <a href={audioUrl(o.download_video_url!)} download className={`${link} font-medium`}>
        Download video (MP4)
      </a>
      <a href={audioUrl(o.download_voice_url!)} download className={link}>
        Download voice (MP3)
      </a>
      <a href={audioUrl(o.download_script_url!)} download className={link}>
        Download script (TXT)
      </a>
    </div>
  );
}

/** Phase 6: Ready to merge → sound setting → add the voice → watch and download. */
export default function MergePanel({
  job, busy, onStarted, readOnly = false,
}: { job: Job; busy: boolean; onStarted: () => void; readOnly?: boolean }) {
  // Change 2: a reel with music replaces the original sound by default.
  const chosenVoicing = job.script?.voicings.find((v) => v.id === job.chosen?.voicing_id);
  const withMusic = !!chosenVoicing?.music;
  const [keep, setKeep] = useState(!withMusic);
  const [message, setMessage] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const chosen = job.chosen!;
  const hinglish = job.script?.language === "hinglish";
  const latest = job.outputs[0] ?? null;
  const shown = job.outputs.find((o) => o.status === "done") ?? null;
  const earlier = job.outputs.filter((o) => o.status === "done" && o.id !== shown?.id);
  const merging = job.state === "merging";

  async function start() {
    setStarting(true);
    setMessage(null);
    try {
      await mergeVoice(job.id, keep && !!job.has_audio);
      onStarted();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  if (job.files_removed_at)
    return (
      <div className="rounded-2xl border border-stone-200 bg-stone-50 px-5 py-3 text-sm text-stone-600">
        This video's files were removed after the cleanup period. The scripts and history are still here; upload the
        video again to make a new one.
      </div>
    );

  return (
    <section className="space-y-4 rounded-2xl border border-emerald-200 bg-emerald-50/60 p-5">
      <div>
        <p className="text-sm font-medium text-emerald-800">
          Chosen: version {chosen.version} · {chosen.voice}
          {hinglish && ` · ${FORM_LABEL[chosen.form]}`}
        </p>
        {chosen.red_flags_acknowledged && (
          <p className="mt-0.5 text-xs text-emerald-800">You proceeded although a line was cut short.</p>
        )}
      </div>

      {job.has_audio && !readOnly && (
        <fieldset>
          <legend className="text-sm font-medium text-stone-700">Original sound</legend>
          <div className="mt-1 flex flex-wrap gap-2">
            {[
              { v: true, label: withMusic ? "Keep, very low under the voice and music" : "Keep, quietly under the voice" },
              { v: false, label: "Remove" },
            ].map((opt) => (
              <label
                key={String(opt.v)}
                className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-sm ${
                  keep === opt.v ? "border-emerald-600 bg-white font-medium" : "border-stone-300 bg-white/60"
                }`}
              >
                <input type="radio" name="keep-sound" checked={keep === opt.v} onChange={() => setKeep(opt.v)} />
                {opt.label}
              </label>
            ))}
          </div>
          <p className="mt-1 text-xs text-stone-500">
            {withMusic
              ? "Kept sound is levelled, then stays at about 8% under the voice and music."
              : "Kept sound is levelled, then sits at 20% while the voice speaks and rises to about 40% in the pauses."}
          </p>
        </fieldset>
      )}

      {!readOnly && <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={start}
          disabled={busy || starting}
          className="rounded-lg bg-emerald-600 px-5 py-2 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
        >
          {merging ? "Adding the voice…" : shown ? "Merge again" : "Add the voice to my video"}
        </button>
        {merging && <span className="text-xs text-stone-500">Follow the steps above.</span>}
        {latest?.status === "failed" && !merging && <span className="text-xs text-red-600">{latest.error}</span>}
        {message && <span className="text-xs text-red-600">{message}</span>}
      </div>}

      {shown && (
        <div className="space-y-3 rounded-xl border border-stone-200 bg-white p-3">
          <video key={shown.id} controls preload="metadata" src={audioUrl(shown.video_url!)} className="max-h-[70vh] w-full rounded-lg bg-black" />
          <p className="text-xs text-stone-500">
            {describe(shown, hinglish)} · {shown.duration_s?.toFixed(2)} s · {mb(shown.size_bytes)} ·{" "}
            <span className="font-mono">{shown.file_base}.mp4</span>
          </p>
          <Downloads o={shown} />
        </div>
      )}

      {earlier.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer select-none text-stone-600">Earlier results ({earlier.length})</summary>
          <ul className="mt-2 space-y-3">
            {earlier.map((o) => (
              <li key={o.id} className="rounded-lg border border-stone-200 bg-white p-2">
                <p className="text-xs text-stone-600">
                  {describe(o, hinglish)} · {mb(o.size_bytes)} ·{" "}
                  <a href={audioUrl(o.video_url!)} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">
                    Play
                  </a>
                </p>
                <div className="mt-2">
                  <Downloads o={o} />
                </div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
