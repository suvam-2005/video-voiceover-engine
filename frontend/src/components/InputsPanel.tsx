import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  generate,
  getFormOptions,
  getIcps,
  getVoices,
  knowledgeFileUrl,
  saveInputs,
  type FormOptions,
  type MusicChoice,
  type VoiceoverStyle,
  type Icp,
  type Job,
  type VoiceOption,
} from "../api";
import PronunciationEditor from "./PronunciationEditor";
import FactsEditor from "./FactsEditor";
import QuestionForm, { emptyForm, factsFromForm, type FormValues } from "./QuestionForm";

type Props = {
  job: Job;
  lastRunFailed: boolean;
  onSaved: (job: Job) => void;
  onRefresh: () => void;
};

/** ICP → language → project facts (only if needed) → call to action → Generate. */
export default function InputsPanel({ job, lastRunFailed, onSaved, onRefresh }: Props) {
  const project = job.project!;
  const [icps, setIcps] = useState<Icp[] | null>(null);
  const [opts, setOpts] = useState<FormOptions | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const prefillCta = job.answers ?? project.last_cta;
  const [icp, setIcp] = useState<string | null>(job.icp);
  const [language, setLanguage] = useState<string | null>(job.language);
  const [cta, setCta] = useState<string | null>(prefillCta?.cta ?? null);
  const [contact, setContact] = useState(prefillCta?.contact ?? "");
  const [form, setForm] = useState<FormValues>(emptyForm);
  // Change 2: reel (default) or synced. Mood question: how it feels. Music: on (automatic) / off.
  const [style, setStyle] = useState<VoiceoverStyle>(job.icp ? job.style ?? "reel" : "reel");
  const [music, setMusic] = useState<MusicChoice>(job.music_request ?? (style === "reel" ? "auto" : "none"));
  const [mood, setMood] = useState<string>(job.mood ?? "auto");
  const musicOn = music !== "none";
  // Same as the API's voice / instruction fields.
  const [voice, setVoice] = useState<string>(job.voice_override ?? "");
  const [instruction, setInstruction] = useState(job.instruction ?? "");
  const [voices, setVoices] = useState<{ voices: VoiceOption[]; default: string } | null>(null);

  const [editing, setEditing] = useState(job.icp === null);
  const [editingFacts, setEditingFacts] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [starting, setStarting] = useState(false);
  const generating = job.state === "generating" || job.state === "merging"; // busy: one action at a time

  useEffect(() => {
    Promise.all([getIcps(), getFormOptions()])
      .then(([i, o]) => {
        setIcps(i);
        setOpts(o);
      })
      .catch((e) => setLoadError((e as Error).message));
    getVoices().then(setVoices).catch(() => setVoices(null));
  }, []);

  const selectedIcp = icps?.find((i) => i.id === icp) ?? null;

  /** Which project-fact questions this video needs. */
  const factFields = useMemo(() => {
    if (!opts) return [];
    const extras = selectedIcp?.extra_fields ?? [];
    if (!project.has_file) {
      // No project file yet: the full form, with this ICP's extras.
      return opts.fields.filter((f) => f.group !== "extra" || extras.includes(f.key));
    }
    if (project.source === "form") {
      // Form-made file: only this ICP's extra fields that were never asked.
      const facts = project.facts ?? {};
      return opts.fields.filter((f) => f.group === "extra" && extras.includes(f.key) && !(f.key in facts));
    }
    // Uploaded file: only the required facts the file check couldn't find.
    return opts.fields.filter((f) => project.missing_facts.includes(f.key));
  }, [opts, selectedIcp, project]);

  async function startGenerate() {
    setStarting(true);
    setMessage(null);
    try {
      await generate(job.id);
      onRefresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  async function save() {
    setSaving(true);
    setMessage(null);
    setErrors({});
    try {
      const updated = await saveInputs(job.id, {
        icp,
        language,
        cta,
        contact,
        facts: factFields.length ? factsFromForm(form, factFields) : undefined,
        style,
        music,
        mood,
        voice: voice || null,
        instruction: instruction.trim() || null,
      });
      setEditing(false);
      onSaved(updated);
    } catch (e) {
      const err = e as ApiError;
      setErrors(err.fields ?? {});
      setMessage(err.message);
    } finally {
      setSaving(false);
    }
  }

  if (loadError) return <p className="text-sm text-red-600">{loadError}</p>;
  if (!icps || !opts) return <p className="text-sm text-stone-500">Loading…</p>;

  const label = (list: { id: string; label: string }[], id: string | null) => list.find((x) => x.id === id)?.label ?? "—";

  const facts =
    editingFacts && (
      <FactsEditor
        projectId={project.id}
        onClose={() => setEditingFacts(false)}
        onSaved={() => {
          setEditingFacts(false);
          onRefresh();
        }}
      />
    );

  const fileLine = project.has_file && (
    <p className="text-sm text-stone-600">
      <a href={knowledgeFileUrl(project.id)} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">
        View video_generation.md
      </a>
      {project.source === "form" && (
        <>
          {" · "}
          <button type="button" onClick={() => setEditingFacts(true)} className="text-indigo-600 hover:underline">
            Edit project facts
          </button>
        </>
      )}
      {project.source === "uploaded" && <span className="text-stone-500"> · uploaded file, kept as is</span>}
    </p>
  );

  const checking = project.source === "uploaded" && !project.file_checked;
  const needsFacts = project.missing_facts.length > 0;

  if (!editing)
    return (
      <section className="rounded-2xl border border-stone-200 bg-white p-5">
        <div className="mb-3 flex items-baseline justify-between">
          <h2 className="text-sm font-semibold text-stone-700">Inputs saved</h2>
          <button
            type="button"
            onClick={() => setEditing(true)}
            disabled={generating}
            className="text-sm text-indigo-600 hover:underline disabled:text-stone-400 disabled:no-underline"
          >
            Change inputs
          </button>
        </div>
        {job.notes?.length > 0 && (
          <ul className="mb-3 space-y-1 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
            {job.notes.map((n, i) => <li key={i}>⚠ {n}</li>)}
          </ul>
        )}
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-stone-500">Buyer</dt>
          <dd>{selectedIcp?.name ?? job.icp}</dd>
          <dt className="text-stone-500">Language</dt>
          <dd>{label(opts.languages, job.language)}</dd>
          <dt className="text-stone-500">Style</dt>
          <dd>{job.style === "synced" ? "Synced to scenes (line by line)" : "Reel (story-first, one take)"}</dd>
          <dt className="text-stone-500">Mood</dt>
          <dd>{label(opts.moods, job.mood ?? "auto")}</dd>
          <dt className="text-stone-500">Music</dt>
          <dd>{musicLabel(job.music_request ?? (job.style === "synced" ? "none" : "auto"))}</dd>
          <dt className="text-stone-500">Call to action</dt>
          <dd>{label(opts.ctas, job.answers?.cta ?? null)}</dd>
          <dt className="text-stone-500">Contact</dt>
          <dd className="break-words">{job.answers?.contact}</dd>
          <dt className="text-stone-500">Voice</dt>
          <dd>{job.voice_override ?? `Default (${voices?.default ?? "Settings"})`}</dd>
          <dt className="text-stone-500">Pronunciation</dt>
          <dd className="break-words">{project.pronunciation ?? "—"}</dd>
          <dt className="text-stone-500">Extra direction</dt>
          <dd className="break-words">{job.instruction ?? "—"}</dd>
        </dl>
        <div className="mt-3">{fileLine}</div>
        {needsFacts && (
          <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
            The project file is missing some key facts. Click <span className="font-medium">Change inputs</span> to add them.
          </p>
        )}
        {message && <p className="mt-3 text-sm text-red-600">{message}</p>}
        <div className="mt-4 flex items-center justify-end gap-3">
          {generating && <span className="text-sm text-stone-500">Writing and voicing… follow the steps above.</span>}
          <button
            type="button"
            onClick={startGenerate}
            disabled={generating || starting || needsFacts || checking}
            className="rounded-lg bg-indigo-600 px-5 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {generating || starting
              ? "Working…"
              : lastRunFailed
                ? "Try again"
                : job.script
                  ? "Generate again"
                  : "Generate script"}
          </button>
        </div>
        {facts}
      </section>
    );

  const btn = (active: boolean) =>
    `rounded-lg border px-4 py-2 text-sm transition ${
      active ? "border-indigo-600 bg-indigo-50 font-medium text-indigo-700" : "border-stone-300 bg-white hover:border-stone-400"
    }`;

  return (
    <section className="space-y-6 rounded-2xl border border-stone-200 bg-white p-5">
      <div>
        <h2 className="mb-1 text-sm font-semibold text-stone-700">Who is this video for?</h2>
        {errors.icp && <p className="mb-2 text-xs text-red-600">{errors.icp}</p>}
        <div className="mt-2 grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Buyer type">
          {icps.map((i) => (
            <button
              key={i.id}
              type="button"
              role="radio"
              aria-checked={icp === i.id}
              onClick={() => setIcp(i.id)}
              className={`rounded-xl border p-3 text-left transition ${
                icp === i.id ? "border-indigo-600 bg-indigo-50 ring-1 ring-indigo-600" : "border-stone-200 hover:border-stone-400"
              }`}
            >
              <span className="block text-sm font-medium">{i.name}</span>
              <span className="mt-0.5 block text-xs text-stone-500">{i.focus}</span>
            </button>
          ))}
        </div>
      </div>

      <div>
        <h2 className="mb-2 text-sm font-semibold text-stone-700">Language</h2>
        {errors.language && <p className="mb-2 text-xs text-red-600">{errors.language}</p>}
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Language">
          {opts.languages.map((l) => (
            <button key={l.id} type="button" role="radio" aria-checked={language === l.id} onClick={() => setLanguage(l.id)} className={btn(language === l.id)}>
              {l.label}
            </button>
          ))}
        </div>
      </div>

      <div>
        <h2 className="mb-1 text-sm font-semibold text-stone-700">Mood</h2>
        <p className="mb-2 text-xs text-stone-500">How the voiceover feels: music, voice tone and script tone.
          The buyer type still decides which facts lead.</p>
        {errors.mood && <p className="mb-2 text-xs text-red-600">{errors.mood}</p>}
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Mood">
          {opts.moods.map((m) => (
            <button key={m.id} type="button" role="radio" aria-checked={mood === m.id} title={m.description}
              onClick={() => setMood(m.id)} className={btn(mood === m.id)}>
              {m.label}
            </button>
          ))}
        </div>
      </div>

      <div>
        <h2 className="mb-2 text-sm font-semibold text-stone-700">Voiceover style</h2>
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Voiceover style">
          {([["reel", "Reel — story-first, one take, with music"], ["synced", "Synced — line by line to the scenes"]] as const).map(
            ([id, text]) => (
              <button key={id} type="button" role="radio" aria-checked={style === id}
                onClick={() => { setStyle(id); setMusic(id === "reel" ? "auto" : "none"); }} className={btn(style === id)}>
                {text}
              </button>
            ),
          )}
        </div>
        <h3 className="mb-2 mt-4 text-sm font-medium text-stone-700">Background music</h3>
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Background music">
          <button type="button" role="radio" aria-checked={musicOn}
            onClick={() => setMusic(typeof music === "object" ? music : "auto")} className={btn(musicOn)}>
            On — chosen to suit the mood and video
          </button>
          <button type="button" role="radio" aria-checked={!musicOn} onClick={() => setMusic("none")}
            className={btn(!musicOn)}>
            Off
          </button>
        </div>
        {errors.music && <p className="mt-1 text-xs text-red-600">{errors.music}</p>}
      </div>

      {checking && (
        <p className="rounded-lg bg-stone-50 px-3 py-2 text-sm text-stone-600">
          Checking the project file for the 5 key facts… any that are missing will be asked for here.
        </p>
      )}
      {factFields.length > 0 ? (
        <div>
          {project.source === "uploaded" && (
            <p className="mb-4 text-sm text-stone-600">
              The uploaded project file doesn't have these facts. Add them once; the file itself stays as is.
            </p>
          )}
          {!project.has_file && (
            <p className="mb-4 text-sm text-stone-600">
              This project has no video_generation.md yet. Answer these once and they're saved for every future video of{" "}
              <span className="font-medium">{project.name}</span>.
            </p>
          )}
          <QuestionForm fields={factFields} form={form} errors={errors} onChange={setForm} />
        </div>
      ) : (
        fileLine && <div>{fileLine}</div>
      )}

      <div>
        <h2 className="mb-2 text-sm font-semibold text-stone-700">Call to action</h2>
        {errors.cta && <p className="mb-2 text-xs text-red-600">{errors.cta}</p>}
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Call to action">
          {opts.ctas.map((c) => (
            <button key={c.id} type="button" role="radio" aria-checked={cta === c.id} onClick={() => setCta(c.id)} className={btn(cta === c.id)}>
              {c.label}
            </button>
          ))}
        </div>
        <label htmlFor="contact" className="mt-4 block text-sm font-medium text-stone-700">
          Contact to show or say<span className="text-red-500"> *</span>
        </label>
        <input
          id="contact"
          value={contact}
          onChange={(e) => setContact(e.target.value)}
          placeholder="WhatsApp number, phone, or website"
          className={`mt-1 w-full rounded-lg border px-3 py-2 text-sm ${errors.contact ? "border-red-400" : "border-stone-300"}`}
        />
        {errors.contact ? (
          <p className="mt-1 text-xs text-red-600">{errors.contact}</p>
        ) : (
          <p className="mt-1 text-xs text-stone-500">
            A 10-digit mobile number (with or without +91), a website, or an email. WhatsApp enquiry and Site visit
            need a mobile number.
          </p>
        )}
      </div>

      <div>
        <h2 className="mb-2 text-sm font-semibold text-stone-700">Voice and direction <span className="font-normal text-stone-500">(optional)</span></h2>
        <label htmlFor="voice" className="block text-sm font-medium text-stone-700">Voice</label>
        <select id="voice" value={voice} onChange={(e) => setVoice(e.target.value)}
          className="mt-1 w-full max-w-sm rounded-lg border border-stone-300 px-3 py-2 text-sm">
          <option value="">Default ({voices?.default ?? "from Settings"})</option>
          {voices?.voices.map((v) => (
            <option key={v.id} value={v.id}>{v.id}{v.note ? ` — ${v.note}` : ""}</option>
          ))}
        </select>
        {errors.voice && <p className="mt-1 text-xs text-red-600">{errors.voice}</p>}
        <div className="mt-4 text-sm">
          <span className="font-medium text-stone-700">Pronunciation</span>
          <span className="ml-1 text-xs text-stone-500">(saved on the project; e.g. Candolim = "kan-DOH-lim")</span>
          <div className="mt-1">
            <PronunciationEditor projectId={project.id} value={project.pronunciation} onSaved={() => onRefresh()} />
          </div>
        </div>
        <label htmlFor="instruction" className="mt-4 block text-sm font-medium text-stone-700">Extra direction for the script</label>
        <textarea id="instruction" value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={2}
          maxLength={1000} placeholder="e.g. Mention the private pools early."
          className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-2 text-sm" />
        {errors.instruction && <p className="mt-1 text-xs text-red-600">{errors.instruction}</p>}
        <p className="mt-1 text-xs text-stone-500">Can't add facts that aren't in the project. Keeping the video's
          original sound is chosen at the merge step.</p>
      </div>

      {message && <p className="text-sm text-red-600">{message}</p>}
      <div className="flex justify-end gap-3">
        {job.icp && (
          <button type="button" onClick={() => setEditing(false)} className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100">
            Cancel
          </button>
        )}
        <button
          type="button"
          onClick={save}
          disabled={saving}
          className="rounded-lg bg-indigo-600 px-5 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
        >
          {saving ? "Saving…" : "Save inputs"}
        </button>
      </div>
      {facts}
    </section>
  );
}

function musicLabel(m: MusicChoice): string {
  if (m === "auto") return "On";
  if (m === "none") return "Off";
  return `On (library music mood ${m.mood}, set by the API)`;
}
