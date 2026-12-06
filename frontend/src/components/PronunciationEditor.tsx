import { useEffect, useState } from "react";
import { ApiError, savePronunciation } from "../api";

/** "Pronounced: … · Edit" — a project setting; never touches the project file. */
export default function PronunciationEditor({
  projectId,
  value,
  onSaved,
}: {
  projectId: string;
  value: string | null;
  onSaved: (value: string | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setDraft(value ?? "");
    setEditing(false);
    setError(null);
  }, [projectId, value]);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const p = await savePronunciation(projectId, draft);
      setEditing(false);
      onSaved(p.pronunciation);
    } catch (e) {
      const err = e as ApiError;
      setError(err.fields?.pronunciation ?? err.message);
    } finally {
      setSaving(false);
    }
  }

  if (!editing)
    return (
      <span className="text-sm text-stone-600">
        {value ? (
          <>
            Pronounced: <span className="font-medium text-stone-800">{value}</span>
          </>
        ) : (
          <span className="text-stone-500">Pronunciation: not set</span>
        )}{" "}
        ·{" "}
        <button type="button" onClick={() => setEditing(true)} className="text-indigo-600 hover:underline">
          {value ? "Edit" : "Add"}
        </button>
      </span>
    );

  return (
    <div className="mt-1">
      <label htmlFor={`pron-${projectId}`} className="text-sm font-medium text-stone-700">
        How to pronounce the project name
      </label>
      <div className="mt-1 flex gap-2">
        <input
          id={`pron-${projectId}`}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") save();
            if (e.key === "Escape") setEditing(false);
          }}
          placeholder="e.g. Green MEH-dows (leave empty to remove)"
          autoFocus
          className={`min-w-0 flex-1 rounded-lg border px-3 py-1.5 text-sm ${error ? "border-red-400" : "border-stone-300"}`}
        />
        <button
          type="button"
          onClick={save}
          disabled={saving}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
        >
          {saving ? "Saving…" : "Save"}
        </button>
        <button type="button" onClick={() => setEditing(false)} className="rounded-lg px-3 py-1.5 text-sm text-stone-600 hover:bg-stone-100">
          Cancel
        </button>
      </div>
      <p className="mt-1 text-xs text-stone-500">
        {error ?? "Used by the voice for the project name. Saved on the project; the project file isn't changed."}
      </p>
    </div>
  );
}
