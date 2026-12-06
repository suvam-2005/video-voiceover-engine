import { useEffect, useState } from "react";
import { ApiError, getFormOptions, getProject, saveFacts, type Field, type Project } from "../api";
import QuestionForm, { factsFromForm, formFromFacts, type FormValues } from "./QuestionForm";

/** "Edit project facts": the same form, pre-filled. Only for projects whose file came from the form. */
export default function FactsEditor({
  projectId,
  onClose,
  onSaved,
}: {
  projectId: string;
  onClose: () => void;
  onSaved: (p: Project) => void;
}) {
  const [fields, setFields] = useState<Field[] | null>(null);
  const [form, setForm] = useState<FormValues | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    Promise.all([getFormOptions(), getProject(projectId)])
      .then(([opts, project]) => {
        const facts = project.facts ?? {};
        // Required + optional, plus only the ICP extras already asked for this project.
        const shown = opts.fields.filter((f) => f.group !== "extra" || f.key in facts);
        setFields(shown);
        setForm(formFromFacts(facts, shown));
      })
      .catch((e) => setMessage((e as Error).message));
  }, [projectId]);

  async function save() {
    if (!fields || !form) return;
    setSaving(true);
    setMessage(null);
    try {
      const project = await saveFacts(projectId, factsFromForm(form, fields));
      onSaved(project);
    } catch (e) {
      const err = e as ApiError;
      setErrors(err.fields ?? {});
      setMessage(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-10 flex items-start justify-center overflow-y-auto bg-stone-900/40 p-4 sm:p-10">
      <div role="dialog" aria-modal="true" aria-labelledby="facts-title" className="w-full max-w-xl rounded-2xl bg-white p-6 shadow-xl">
        <div className="mb-5 flex items-baseline justify-between">
          <h2 id="facts-title" className="text-lg font-semibold">Edit project facts</h2>
          <button type="button" onClick={onClose} className="text-sm text-stone-500 hover:text-stone-800">
            Close
          </button>
        </div>
        {!fields || !form ? (
          <p className="text-sm text-stone-500">{message ?? "Loading…"}</p>
        ) : (
          <>
            <QuestionForm fields={fields} form={form} errors={errors} onChange={setForm} />
            {message && <p className="mt-4 text-sm text-red-600">{message}</p>}
            <div className="mt-6 flex justify-end gap-3">
              <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100">
                Cancel
              </button>
              <button
                type="button"
                onClick={save}
                disabled={saving}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
              >
                {saving ? "Saving…" : "Save and update video_generation.md"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
