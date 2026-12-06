import { useCallback, useEffect, useState } from "react";
import { getJob, getVersion, type Job, type JobEvent, type Script } from "./api";
import InputsPanel from "./components/InputsPanel";
import ProgressFeed from "./components/ProgressFeed";
import ProjectPicker from "./components/ProjectPicker";
import PronunciationEditor from "./components/PronunciationEditor";
import ScriptView from "./components/ScriptView";
import VersionsPanel from "./components/VersionsPanel";
import MergePanel from "./components/MergePanel";
import { ApiJobPanel, ApiJobsList } from "./components/ApiPanels";
import SettingsDialog from "./components/SettingsDialog";
import MusicLibrary from "./components/MusicLibrary";
import ApiTester from "./components/ApiTester";
import UploadBox from "./components/UploadBox";

const LAST_PROJECT_KEY = "vv:lastProject";

function jobIdFromUrl(): string | null {
  return new URLSearchParams(window.location.search).get("job");
}

// Script steps only: a voice failure is retried with "Voice it", not by rewriting the script.
const GENERATE_STAGES = new Set(["file_check", "frames", "scenes", "facts", "opening", "writing"]);
const INPUT_STATES = new Set(["awaiting_inputs", "generating", "review", "ready_to_merge", "merging", "done", "preview_ready"]);

const STATE_LABEL: Record<string, string> = {
  uploaded: "Uploaded",
  awaiting_inputs: "Ready for inputs",
  generating: "Generating",
  review: "Ready for review",
  ready_to_merge: "Ready to merge",
  merging: "Adding the voice",
  done: "Done",
  queued: "Queued",
  preview_ready: "Preview — waiting for approval",
  cancelled: "Cancelled",
  failed: "Failed",
};

export default function App() {
  const [jobId, setJobId] = useState<string | null>(jobIdFromUrl);
  const [job, setJob] = useState<Job | null>(null);
  const [jobError, setJobError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [musicOpen, setMusicOpen] = useState(false);
  const [testerOpen, setTesterOpen] = useState(false);
  // Version history: which version is on screen (null = the latest). Older ones are fetched on demand.
  const [viewing, setViewing] = useState<number | null>(null);
  const [olderScript, setOlderScript] = useState<Script | null>(null);
  const [projectId, setProjectId] = useState<string | null>(() => localStorage.getItem(LAST_PROJECT_KEY));

  useEffect(() => {
    const onPop = () => setJobId(jobIdFromUrl());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const selectProject = (id: string | null) => {
    setProjectId(id);
    if (id) localStorage.setItem(LAST_PROJECT_KEY, id);
    else localStorage.removeItem(LAST_PROJECT_KEY);
  };

  const refreshJob = useCallback(() => {
    if (!jobId) return;
    getJob(jobId)
      .then((j) => {
        setJob(j);
        setJobError(null);
      })
      .catch((e) => setJobError((e as Error).message));
  }, [jobId]);

  useEffect(() => {
    setJob(null);
    refreshJob();
  }, [refreshJob]);

  // Older version on screen: refetch it whenever the job refreshes (new voicings, line regenerates).
  useEffect(() => {
    if (!jobId || viewing === null || viewing === job?.script?.version) {
      setOlderScript(null);
      return;
    }
    getVersion(jobId, viewing).then(setOlderScript).catch(() => setViewing(null));
  }, [jobId, viewing, job]);
  // A new version (Regenerate) jumps the view to it.
  const latestVersion = job?.script?.version;
  useEffect(() => setViewing(null), [latestVersion, jobId]);
  const shownScript = viewing !== null && olderScript?.version === viewing ? olderScript : job?.script ?? null;
  // One action per job at a time: everything waits while a script, voice or merge is running.
  const busy = job?.state === "generating" || job?.state === "merging";
  // Backup for a missed event: while a run is in progress, re-read the job every 5 s.
  useEffect(() => {
    if (!busy) return;
    const t = window.setInterval(refreshJob, 5000);
    return () => window.clearInterval(t);
  }, [busy, refreshJob]);
  const viewVersion = (v: number) => setViewing(v === job?.script?.version ? null : v);

  const openJob = (id: string) => {
    window.history.pushState({}, "", `?job=${id}`);
    setJobId(id);
  };

  // "Try again" after a failed script run: set by a failed generate step, cleared when one starts.
  const [lastRunFailed, setLastRunFailed] = useState(false);
  const onEvent = useCallback(
    (ev: JobEvent) => {
      if (GENERATE_STAGES.has(ev.stage)) setLastRunFailed(ev.status === "failed");
      if (ev.status !== "started") refreshJob();
    },
    [refreshJob],
  );
  useEffect(() => setLastRunFailed(false), [jobId]);

  return (
    <main className="mx-auto max-w-2xl px-5 py-12">
      <header className="mb-8 flex items-baseline justify-between gap-4">
        <h1 className="text-xl font-semibold">Video Voiceover</h1>
        <div className="flex items-center gap-4">
          {jobId && (
            <a href="/" className="text-sm text-indigo-600 hover:underline">
              Upload another video
            </a>
          )}
          <button type="button" onClick={() => setMusicOpen(true)} className="text-sm text-indigo-600 hover:underline">
            Music library
          </button>
          <button type="button" onClick={() => setTesterOpen(true)} className="text-sm text-indigo-600 hover:underline">
            API tester
          </button>
          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            aria-label="Settings"
            title="Settings"
            className="rounded-lg p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-800"
          >
            <svg viewBox="0 0 20 20" className="h-5 w-5" fill="currentColor" aria-hidden="true">
              <path fillRule="evenodd" d="M8.34 1.8a1 1 0 0 1 .98-.8h1.36a1 1 0 0 1 .98.8l.22 1.13c.5.18.96.45 1.38.78l1.09-.37a1 1 0 0 1 1.18.45l.68 1.18a1 1 0 0 1-.2 1.25l-.87.76a5.6 5.6 0 0 1 0 1.6l.87.76a1 1 0 0 1 .2 1.25l-.68 1.18a1 1 0 0 1-1.18.45l-1.09-.37c-.42.33-.88.6-1.38.78l-.22 1.13a1 1 0 0 1-.98.8H9.32a1 1 0 0 1-.98-.8l-.22-1.13a5.5 5.5 0 0 1-1.38-.78l-1.09.37a1 1 0 0 1-1.18-.45l-.68-1.18a1 1 0 0 1 .2-1.25l.87-.76a5.6 5.6 0 0 1 0-1.6l-.87-.76a1 1 0 0 1-.2-1.25l.68-1.18a1 1 0 0 1 1.18-.45l1.09.37c.42-.33.88-.6 1.38-.78l.22-1.13ZM10 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z" clipRule="evenodd" />
            </svg>
          </button>
        </div>
      </header>

      {!jobId ? (
        <div className="space-y-4">
          <ProjectPicker selectedId={projectId} onSelect={selectProject} />
          <section>
            <h2 className="mb-3 text-sm font-semibold text-stone-700">2. Video</h2>
            <UploadBox projectId={projectId} onUploaded={openJob} />
          </section>
          <ApiJobsList />
        </div>
      ) : jobError ? (
        <p className="text-sm text-red-600">{jobError}</p>
      ) : (
        <div className="space-y-4">
          {job && (
            <div className="flex items-center justify-between gap-4 rounded-2xl border border-stone-200 bg-white px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium text-stone-800">{job.project?.name ?? "No project"}</p>
                <p className="truncate text-xs text-stone-500">{job.original_filename ?? "Video"}</p>
                {job.project && (
                  <div className="mt-1">
                    <PronunciationEditor projectId={job.project.id} value={job.project.pronunciation} onSaved={refreshJob} />
                  </div>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-3">
                {job.cost_usd > 0 && (
                  <span className="text-xs tabular-nums text-stone-500" title="OpenRouter cost for this video so far">
                    AI cost ${job.cost_usd.toFixed(4)}
                  </span>
                )}
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                    job.state === "failed" ? "bg-red-50 text-red-700" : "bg-stone-100 text-stone-700"
                  }`}
                >
                  {STATE_LABEL[job.state] ?? job.state}
                </span>
              </div>
            </div>
          )}
          <ProgressFeed jobId={jobId} onEvent={onEvent} />
          {job?.source === "api" && <ApiJobPanel job={job} />}
          {job && job.source !== "api" && INPUT_STATES.has(job.state) &&
            (job.project ? (
              <InputsPanel key={job.id} job={job} lastRunFailed={lastRunFailed} onSaved={setJob} onRefresh={refreshJob} />
            ) : (
              <p className="rounded-2xl border border-amber-200 bg-amber-50 px-5 py-3 text-sm text-amber-800">
                This video was uploaded before projects existed. <a href="/" className="underline">Upload it again</a> under a
                project to continue.
              </p>
            ))}
          {job && job.chosen && ["ready_to_merge", "merging", "done"].includes(job.state) && (
            <MergePanel job={job} busy={busy} onStarted={refreshJob} readOnly={job.source === "api"} />
          )}
          {job && job.versions_list.length > 1 && (
            <VersionsPanel versions={job.versions_list} viewing={shownScript?.version ?? 0} onView={viewVersion} />
          )}
          {job && shownScript && (
            <ScriptView
              key={shownScript.version}
              jobId={job.id}
              script={shownScript}
              stale={shownScript.version === job.script?.version && (shownScript.icp !== job.icp || shownScript.language !== job.language)}
              busy={busy}
              chosenVoicingId={job.chosen?.voicing_id ?? null}
              readOnly={job.source === "api"}
              onRefresh={refreshJob}
            />
          )}
        </div>
      )}
      {settingsOpen && <SettingsDialog onClose={() => setSettingsOpen(false)} />}
      {musicOpen && <MusicLibrary onClose={() => setMusicOpen(false)} />}
      {testerOpen && <ApiTester onClose={() => setTesterOpen(false)} />}
    </main>
  );
}
