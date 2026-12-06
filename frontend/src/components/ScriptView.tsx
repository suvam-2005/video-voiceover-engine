import { useEffect, useMemo, useRef, useState } from "react";
import { audioUrl, getVoices, musicUrl, voiceAgain, type HinglishStyle, type Script, type VoiceOption, type VoiceSegment, type Voicing } from "../api";
import { LineRegenerate, ReviewButtons } from "./ReviewControls";
import { voiceLabel } from "./SettingsDialog";

const COMPONENT_LABEL: Record<string, string> = {
  hook: "Hook",
  audience_connection: "Audience connection",
  project_introduction: "Project introduction",
  value_demonstration: "Value",
  proof_and_reassurance: "Proof",
  call_to_action: "Call to action",
  // Change 2: reel parts
  offer: "Offer",
  proof: "Proof",
  location: "Location",
  aside: "Aside",
  kicker: "Kicker",
  tagline: "Tagline",
  cta: "Call to action",
};

const LANGUAGE_LABEL: Record<string, string> = { english: "English", hindi: "Hindi", hinglish: "Hinglish" };
const FORM_LABEL: Record<string, string> = { spoken: "Devanagari mix", spoken_roman: "All Roman" };

type View = "written" | "spoken" | "roman";

const otherForm = (f: HinglishStyle): HinglishStyle => (f === "spoken" ? "spoken_roman" : "spoken");

/** One voicing per (voice, form), in the order first made: the newest attempt, except that a
 *  failed retry doesn't hide an earlier working track (the failure is still in the feed). */
function latestVoicings(all: Voicing[]): Voicing[] {
  const byKey = new Map<string, Voicing>();
  for (const v of all) {
    const key = `${v.voice}|${v.form}`;
    const prev = byKey.get(key);
    if (prev && prev.status === "done" && v.status === "failed") continue;
    byKey.set(key, v);
  }
  return [...byKey.values()];
}

function timingBadge(s: VoiceSegment): { text: string; cls: string } {
  if (s.outcome === "fade") return { text: "⚑ cut short — shorten this line", cls: "bg-red-50 text-red-700" };
  if (s.outcome === "tempo_flag") return { text: `⚑ ${s.tempo.toFixed(2)}× — check`, cls: "bg-amber-50 text-amber-800" };
  const parts: string[] = [];
  if (s.shortens) parts.push(`shortened ${s.shortens}×`);
  if (s.extended) parts.push("extended");
  if (s.outcome === "tempo") parts.push(`sped up ${s.tempo.toFixed(2)}×`);
  return { text: parts.length ? parts.join(" · ") : "fits", cls: "bg-emerald-50 text-emerald-700" };
}

export default function ScriptView({
  jobId,
  script,
  stale,
  busy,
  chosenVoicingId,
  readOnly = false,
  onRefresh,
}: {
  jobId: string;
  script: Script;
  stale: boolean;
  busy: boolean;
  chosenVoicingId: number | null;
  readOnly?: boolean;
  onRefresh: () => void;
}) {
  const [view, setView] = useState<View>("written");
  const [lineBox, setLineBox] = useState<number | null>(null);
  const hinglish = script.language === "hinglish";
  const voicings = useMemo(() => latestVoicings(script.voicings), [script.voicings]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const selected = voicings.find((v) => v.id === selectedId) ?? voicings.find((v) => v.status === "done") ?? voicings[0] ?? null;
  const voiced = selected?.status === "done" ? selected : null;

  // One shared player for the per-line ▶ buttons.
  const lineAudio = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<number | null>(null);
  useEffect(() => () => lineAudio.current?.pause(), []);
  function playLine(seg: VoiceSegment) {
    lineAudio.current?.pause();
    if (playing === seg.index) {
      setPlaying(null);
      return;
    }
    const a = new Audio(audioUrl(seg.clip_url));
    a.onended = () => setPlaying(null);
    lineAudio.current = a;
    a.play();
    setPlaying(seg.index);
  }

  function selectVoicing(v: Voicing) {
    setSelectedId(v.id);
    setPlaying(null);
    lineAudio.current?.pause();
    if (hinglish && view !== "written") setView(v.form === "spoken_roman" ? "roman" : "spoken");
  }

  // Lines shown: the voicing's final wording when one is selected (it may have been shortened to fit).
  const segments = voiced
    ? voiced.segments
    : script.segments.map((s, i) => ({ ...s, index: i + 1 }) as VoiceSegment);
  const reelScript = script.format === "reel-v1";

  const flagged = new Map<number, string[]>();
  for (const u of script.unverified_numbers) flagged.set(u.segment, [...(flagged.get(u.segment) ?? []), u.number]);
  const noteCount = script.accuracy_notes.length + script.unverified_numbers.length + script.warnings.length;

  const tab = (v: View, label: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={view === v}
      onClick={() => setView(v)}
      className={`rounded-md px-3 py-1 text-xs font-medium ${view === v ? "bg-white text-stone-900 shadow-sm" : "text-stone-500 hover:text-stone-800"}`}
    >
      {label}
    </button>
  );

  return (
    <section className={`rounded-2xl border border-stone-200 bg-white p-5 ${stale ? "opacity-70" : ""}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-stone-700">
          Script · version {script.version}
          <span className="font-normal text-stone-500">
            {" "}
            · {script.icp_name} · {LANGUAGE_LABEL[script.language] ?? script.language}
          </span>
        </h2>
        <span className="text-xs tabular-nums text-stone-500">
          {script.word_count} / {script.budget.word_budget} words
          {script.hindi_share != null && (
            <span className={script.hindi_share < 0.5 ? "text-red-600" : ""} title="Share of the voiced words that are Hindi">
              {" "}· {Math.round(script.hindi_share * 100)}% Hindi
            </span>
          )}
          {" "}· ${script.cost_usd.toFixed(4)}
        </span>
      </div>
      {stale && (
        <p className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Written with the previous inputs. Generate again to use the new ones.
        </p>
      )}

      <dl className="mt-4 space-y-2 text-sm">
        <div>
          <dt className="text-xs font-semibold uppercase tracking-wide text-stone-500">
            {reelScript ? "Reel · hook formula" : "Opening"}
          </dt>
          <dd>
            <span className="font-medium">{script.hook_category}</span>
            {script.hook_reason && <span className="text-stone-600">: {script.hook_reason}</span>}
          </dd>
        </div>
        {script.central_proposition && (
          <div>
            <dt className="text-xs font-semibold uppercase tracking-wide text-stone-500">Central proposition</dt>
            <dd className="text-stone-700">{script.central_proposition}</dd>
          </div>
        )}
      </dl>

      <VoicePanel
        jobId={jobId}
        version={script.version}
        hinglish={hinglish}
        voicings={voicings}
        selected={selected}
        busy={busy}
        chosenVoicingId={chosenVoicingId}
        readOnly={readOnly}
        onSelect={selectVoicing}
        onStarted={onRefresh}
        onOpenLine={setLineBox}
      />

      <div role="tablist" aria-label="Script view" className="mt-5 inline-flex gap-1 rounded-lg bg-stone-100 p-1">
        {tab("written", "Written")}
        {hinglish ? (
          <>
            {tab("spoken", "As spoken · Devanagari mix")}
            {tab("roman", "As spoken · All Roman")}
          </>
        ) : (
          tab("spoken", "As spoken")
        )}
      </div>

      <ol className="mt-4 space-y-3">
        {segments.map((s) => {
          const line = view === "written" ? s.text : view === "roman" ? s.spoken_roman ?? s.spoken : s.spoken;
          const numbers = voiced && s.unverified !== undefined ? (s.unverified.length ? s.unverified : undefined) : flagged.get(s.index);
          const badge = voiced && !reelScript ? timingBadge(s) : null;
          return (
            <li key={s.index} className={`rounded-xl border p-3 ${s.flag === "red" ? "border-red-300" : "border-stone-200"}`}>
              <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs">
                {voiced && !reelScript && (
                  <button
                    type="button"
                    onClick={() => playLine(s)}
                    aria-label={playing === s.index ? `Stop line ${s.index}` : `Play line ${s.index}`}
                    className="flex h-6 w-6 items-center justify-center rounded-full bg-indigo-600 text-white hover:bg-indigo-700"
                  >
                    {playing === s.index ? (
                      <span className="block h-2 w-2 bg-white" />
                    ) : (
                      <svg viewBox="0 0 10 10" className="ml-0.5 h-2.5 w-2.5" fill="currentColor"><path d="M1 0l9 5-9 5z" /></svg>
                    )}
                  </button>
                )}
                <span className="tabular-nums font-medium text-stone-700" title={reelScript ? "Approximate: one continuous take" : undefined}>
                  {reelScript && "≈ "}{s.start.toFixed(1)}–{s.end.toFixed(1)} s
                </span>
                <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-medium text-indigo-700">
                  {COMPONENT_LABEL[s.component] ?? s.component}
                </span>
                {badge && <span className={`rounded-full px-2 py-0.5 font-medium ${badge.cls}`}>{badge.text}</span>}
                {voiced && !reelScript && (
                  <span className="tabular-nums text-stone-400" title="Voice length / time available">
                    {s.final_s.toFixed(1)} / {s.slot_s.toFixed(1)} s
                  </span>
                )}
                {numbers && (
                  <span className="rounded-full bg-amber-50 px-2 py-0.5 font-medium text-amber-800">
                    ⚠ check {numbers.join(", ")}
                  </span>
                )}
              </div>
              <p className="mb-1 truncate text-xs text-stone-400" title={s.scene}>
                {s.scene}
              </p>
              <p lang={script.language === "english" || view === "roman" ? "en" : "hi"} className="text-[15px] leading-relaxed">
                {line}
              </p>
              {voiced && s.regenerated && (
                <p className="mt-1 text-xs text-stone-400">
                  Regenerated{s.instruction ? `: “${s.instruction}”` : ""}
                  {s.rewrite_note && <span className="text-amber-700"> — {s.rewrite_note}</span>}
                </p>
              )}
              {voiced && s.rewritten && !s.regenerated && <p className="mt-1 text-xs text-stone-400">Rewritten to fit its time slot.</p>}
              {voiced && !readOnly && !reelScript && (
                <LineRegenerate
                  jobId={jobId}
                  voicingId={voiced.id}
                  index={s.index}
                  open={lineBox === s.index}
                  busy={busy}
                  onToggle={(o) => setLineBox(o ? s.index : null)}
                  onStarted={onRefresh}
                />
              )}
            </li>
          );
        })}
      </ol>

      <details className="mt-4 rounded-xl bg-stone-50 p-3 text-sm" open={script.unverified_numbers.length > 0}>
        <summary className="cursor-pointer select-none font-medium text-stone-700">
          Accuracy notes ({noteCount})
          {script.unverified_numbers.length > 0 && (
            <span className="ml-2 font-normal text-amber-700">
              ⚠ {script.unverified_numbers.length} number{script.unverified_numbers.length !== 1 ? "s" : ""} not found in the project facts
            </span>
          )}
        </summary>
        <div className="mt-3 space-y-3">
          {script.unverified_numbers.length > 0 && (
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-amber-700">Numbers to check</h3>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-stone-700">
                {script.unverified_numbers.map((u, i) => (
                  <li key={i}>
                    “{u.number}” in segment {u.segment} isn't in the project facts.
                  </li>
                ))}
              </ul>
            </div>
          )}
          {script.accuracy_notes.length > 0 && (
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">From the script writer</h3>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-stone-700">
                {script.accuracy_notes.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </div>
          )}
          {script.warnings.length > 0 && (
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">Timing (script estimate)</h3>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-stone-700">
                {script.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}
          {noteCount === 0 && <p className="text-stone-500">No notes.</p>}
        </div>
      </details>
    </section>
  );
}

function VoicePanel({
  jobId,
  version,
  hinglish,
  voicings,
  selected,
  busy,
  chosenVoicingId,
  readOnly,
  onSelect,
  onStarted,
  onOpenLine,
}: {
  jobId: string;
  version: number;
  hinglish: boolean;
  voicings: Voicing[];
  selected: Voicing | null;
  busy: boolean;
  chosenVoicingId: number | null;
  readOnly: boolean;
  onSelect: (v: Voicing) => void;
  onStarted: () => void;
  onOpenLine: (index: number) => void;
}) {
  const [voices, setVoices] = useState<VoiceOption[] | null>(null);
  const [choice, setChoice] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    getVoices()
      .then((r) => {
        setVoices(r.voices);
        const used = new Set(voicings.map((v) => v.voice));
        setChoice(r.voices.find((v) => !used.has(v.id))?.id ?? r.default);
      })
      .catch(() => setVoices([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function start(voice: string = choice, form?: HinglishStyle) {
    setStarting(true);
    setMessage(null);
    try {
      await voiceAgain(jobId, voice, version, form);
      onStarted();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  const label = (v: Voicing) => (hinglish ? `${v.voice} · ${FORM_LABEL[v.form]}` : v.voice);
  const amber = selected?.segments.filter((s) => s.flag === "amber").length ?? 0;

  return (
    <div className="mt-5 rounded-xl border border-stone-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">Voice</h3>
        {voicings.length > 0 && (
          <div role="tablist" aria-label="Voicings" className="flex flex-wrap gap-1">
            {voicings.map((v) => (
              <button
                key={v.id}
                type="button"
                role="tab"
                aria-selected={selected?.id === v.id}
                onClick={() => onSelect(v)}
                className={`rounded-md border px-2.5 py-1 text-xs ${
                  selected?.id === v.id ? "border-indigo-600 bg-indigo-50 font-medium text-indigo-700" : "border-stone-200 text-stone-600 hover:border-stone-400"
                }`}
              >
                {label(v)}
                {v.status === "running" && " …"}
                {v.status === "failed" && " ✕"}
                {v.has_red_flags && " ⚑"}
                {v.id === chosenVoicingId && " ✓"}
              </button>
            ))}
          </div>
        )}
      </div>

      {!selected && <p className="mt-2 text-sm text-stone-500">{busy ? "Voicing…" : "Not voiced yet."}</p>}
      {selected?.status === "running" && <p className="mt-2 text-sm text-stone-500">Voicing… follow the steps above.</p>}
      {selected?.status === "failed" && <p className="mt-2 text-sm text-red-600">{selected.error}</p>}
      {selected?.status === "done" && selected.track_url && (
        <div className="mt-2">
          {selected.music && <p className="mb-1 text-xs font-medium text-stone-600">Voice + music (this goes into the video)</p>}
          <audio key={selected.id} controls preload="metadata" src={audioUrl(selected.track_url)} className="w-full" />
          {selected.music && <MusicPlayers music={selected.music} />}
          <p className="mt-1 text-xs tabular-nums text-stone-500">
            {selected.duration_s?.toFixed(2)} s · matches the video · ${(selected.cost_usd ?? 0).toFixed(4)}
            {amber > 0 && <span className="text-amber-700"> · ⚑ {amber} line{amber !== 1 ? "s" : ""} at up to 1.15×</span>}
          </p>
          {selected.note && <p className="mt-1 text-xs text-stone-500">{selected.note}</p>}
          {selected.has_red_flags && (
            <p className="mt-2 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700">
              ⚑ A line was still too long after every fix and was faded out at the end of its time. Check the red line
              below.
            </p>
          )}
        </div>
      )}
      {!readOnly && <ReviewButtons
        jobId={jobId}
        version={version}
        voicing={selected?.status === "done" ? selected : null}
        chosen={!!selected && selected.id === chosenVoicingId}
        busy={busy}
        onStarted={onStarted}
        onOpenLine={onOpenLine}
      />}

      {!readOnly && <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-stone-100 pt-3">
        <label htmlFor="try-voice" className="text-xs text-stone-600">
          Try another voice
        </label>
        <select
          id="try-voice"
          value={choice}
          onChange={(e) => setChoice(e.target.value)}
          disabled={!voices?.length}
          className="rounded-lg border border-stone-300 bg-white px-2 py-1 text-xs"
        >
          {voices?.map((v) => (
            <option key={v.id} value={v.id}>
              {voiceLabel(v)}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => start()}
          disabled={busy || starting || !choice}
          className="rounded-lg bg-stone-800 px-3 py-1 text-xs font-medium text-white hover:bg-stone-900 disabled:opacity-50"
        >
          {busy || starting ? "Working…" : "Voice it"}
        </button>
        {hinglish && selected && (
          <button
            type="button"
            onClick={() => start(selected.voice, otherForm(selected.form))}
            disabled={busy || starting}
            className="rounded-lg border border-stone-300 px-3 py-1 text-xs text-stone-700 hover:bg-stone-50 disabled:opacity-50"
            title="For comparison; not voiced by default"
          >
            Voice the other style ({FORM_LABEL[otherForm(selected.form)]}, {selected.voice})
          </button>
        )}
        {message && <span className="text-xs text-red-600">{message}</span>}
      </div>}
    </div>
  );
}

function MusicPlayers({ music }: { music: NonNullable<Voicing["music"]> }) {
  return (
    <div className="mt-2 space-y-2 rounded-lg bg-stone-50 p-2">
      <p className="text-xs text-stone-600">
        Music: <span className="font-medium">track {music.track_id}</span> · {music.mood.replace(/_/g, " ")}
        {music.bpm ? ` · ${music.bpm} BPM` : ""}{music.energy ? ` · energy ${music.energy}` : ""}
        {music.looped ? " · looped" : ""}
        {music.brief?.reason && <span className="text-stone-500"> — {music.brief.reason}</span>}
      </p>
      {music.placeholder && (
        <p className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-800">
          ⚠ Placeholder music (test tones) until the real music library is approved.
        </p>
      )}
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-stone-500">
          Voice only
          <audio controls preload="none" src={musicUrl(music.voice_url)} className="mt-0.5 w-full" />
        </label>
        <label className="text-xs text-stone-500">
          Music only
          <audio controls preload="none" src={musicUrl(music.music_url)} className="mt-0.5 w-full" />
        </label>
      </div>
    </div>
  );
}
