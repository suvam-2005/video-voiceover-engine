import { useEffect, useState } from "react";
import { ApiError, createProject, knowledgeFileUrl, listProjects, type ProjectSummary } from "../api";
import FactsEditor from "./FactsEditor";
import PronunciationEditor from "./PronunciationEditor";

export function ProjectFileStatus({ project }: { project: Pick<ProjectSummary, "id" | "source"> }) {
  if (project.source === null)
    return <span className="text-stone-500">No project file yet: you'll answer a few questions after the upload.</span>;
  return (
    <span className="text-stone-600">
      {project.source === "uploaded" ? "Project file uploaded" : "Project file saved from the question form"} ·{" "}
      <a href={knowledgeFileUrl(project.id)} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">
        View video_generation.md
      </a>
    </span>
  );
}

export default function ProjectPicker({
  selectedId,
  onSelect,
}: {
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}) {
  const [projects, setProjects] = useState<ProjectSummary[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => setNote(null), [selectedId]);

  const load = () =>
    listProjects()
      .then((list) => {
        setProjects(list);
        if (list.length === 0) setCreating(true);
        if (selectedId && !list.some((p) => p.id === selectedId)) onSelect(null);
      })
      .catch((e) => setMessage((e as Error).message));

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function create() {
    setBusy(true);
    setErrors({});
    setMessage(null);
    try {
      const p = await createProject(name, file);
      setProjects((prev) => [p, ...(prev ?? [])]);
      onSelect(p.id);
      setCreating(false);
      setName("");
      setFile(null);
    } catch (e) {
      const err = e as ApiError;
      setErrors(err.fields ?? {});
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  const selected = projects?.find((p) => p.id === selectedId) ?? null;

  return (
    <section className="rounded-2xl border border-stone-200 bg-white p-5">
      <h2 className="mb-3 text-sm font-semibold text-stone-700">1. Project</h2>

      {!creating ? (
        <div className="space-y-3">
          <div className="flex gap-2">
            <select
              aria-label="Project"
              value={selectedId ?? ""}
              onChange={(e) => onSelect(e.target.value || null)}
              className="min-w-0 flex-1 rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">Choose a project…</option>
              {projects?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} {p.has_file ? "· has project file" : "· no project file yet"}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="shrink-0 rounded-lg border border-stone-300 px-3 py-2 text-sm hover:bg-stone-50"
            >
              New project
            </button>
          </div>
          {selected && (
            <div className="space-y-1">
              <p className="text-sm">
                <ProjectFileStatus project={selected} />
                {selected.source === "form" && (
                  <>
                    {" · "}
                    <button type="button" onClick={() => setEditing(true)} className="text-indigo-600 hover:underline">
                      Edit project facts
                    </button>
                  </>
                )}
              </p>
              <PronunciationEditor
                projectId={selected.id}
                value={selected.pronunciation}
                onSaved={(pronunciation) =>
                  setProjects((prev) => prev?.map((p) => (p.id === selected.id ? { ...p, pronunciation } : p)) ?? prev)
                }
              />
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          <div>
            <label htmlFor="project-name" className="text-sm font-medium text-stone-700">
              Project name<span className="text-red-500"> *</span>
            </label>
            <input
              id="project-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={`mt-1 w-full rounded-lg border px-3 py-2 text-sm ${errors.name ? "border-red-400" : "border-stone-300"}`}
            />
            {errors.name && <p className="mt-1 text-xs text-red-600">{errors.name}</p>}
          </div>
          <div>
            <label htmlFor="project-file" className="text-sm font-medium text-stone-700">
              video_generation.md <span className="font-normal text-stone-500">(optional)</span>
            </label>
            <input
              id="project-file"
              type="file"
              accept=".md,.markdown,.txt,text/markdown,text/plain"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="mt-1 block w-full text-sm text-stone-600 file:mr-3 file:rounded-lg file:border-0 file:bg-stone-100 file:px-3 file:py-2 file:text-sm hover:file:bg-stone-200"
            />
            <p className="mt-1 text-xs text-stone-500">
              {errors.file ?? "No file? You'll answer a few quick questions after the video upload instead."}
            </p>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={create}
              disabled={busy}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {busy ? "Creating…" : "Create project"}
            </button>
            {projects && projects.length > 0 && (
              <button
                type="button"
                onClick={() => setCreating(false)}
                className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100"
              >
                Cancel
              </button>
            )}
          </div>
        </div>
      )}
      {message && <p className="mt-3 text-sm text-red-600">{message}</p>}
      {note && <p className="mt-3 text-sm text-emerald-700">{note}</p>}

      {editing && selected && (
        <FactsEditor
          projectId={selected.id}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            setNote("Project facts saved. video_generation.md updated.");
            load();
          }}
        />
      )}
    </section>
  );
}
