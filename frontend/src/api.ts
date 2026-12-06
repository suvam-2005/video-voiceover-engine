export type EventStatus = "started" | "done" | "failed";

export type JobEvent = {
  id: number;
  stage: string;
  status: EventStatus;
  message: string;
  detail: string | null;
  percent: number | null;
  time: string;
};

export type Facts = Record<string, string | null>;
export type ProjectSource = "form" | "uploaded" | null;
export type Cta = { cta: string | null; contact: string | null };

export type ProjectSummary = {
  id: string;
  name: string;
  source: ProjectSource;
  has_file: boolean;
  pronunciation: string | null;
  created_at: string;
};

export type Project = ProjectSummary & { facts: Facts | null; last_cta: Cta | null };

export type Segment = {
  component: string;
  start: number;
  end: number;
  scene: string;
  text: string;
  spoken: string;
  spoken_roman: string | null;
};

export type VoiceSegment = Segment & {
  index: number;
  slot_s: number;
  first_take_s: number;
  final_s: number;
  tempo: number;
  shortens: number;
  extended: boolean;
  rewritten: boolean;
  flag: "amber" | "red" | null;
  outcome: "keep" | "tempo" | "tempo_flag" | "fade";
  notes: string[];
  clip_url: string;
  regenerated?: boolean;
  instruction?: string | null;
  unverified?: string[];
  rewrite_note?: string | null;
};

export type Voicing = {
  id: number;
  voice: string;
  form: "spoken" | "spoken_roman";
  status: "running" | "done" | "failed";
  error: string | null;
  duration_s: number | null;
  cost_usd: number | null;
  has_red_flags: boolean;
  based_on_id: number | null;
  note: string | null;
  track_url: string | null;
  style?: "reel" | "synced";
  music?: {
    track_id: string; mood: string; bpm: number | null; energy: number | null; note: string;
    placeholder: boolean; looped: boolean; voice_url: string; music_url: string;
    brief: { mood: string; energy: number; bpm_min: number; bpm_max: number; reason: string; source: string };
  } | null;
  segments: VoiceSegment[];
  created_at: string;
};

export type VoiceOption = { id: string; note: string | null };

export type VersionSummary = {
  version: number;
  created_at: string;
  hook_category: string;
  language: string;
  icp_name: string;
  instruction: string | null;
  mode: "note" | "different" | null;
  regenerated_from: number | null;
  voices: { voice: string; form: "spoken" | "spoken_roman"; status: string; has_red_flags: boolean }[];
  has_red_flags: boolean;
  line_regenerates: number;
  cost_usd: number;
  chosen: boolean;
};

export type Output = {
  id: number;
  version: number;
  voice: string;
  form: "spoken" | "spoken_roman";
  keep_original_audio: boolean;
  status: "running" | "done" | "failed";
  video_mode: "copy" | "reencode" | null;
  note: string | null;
  error: string | null;
  file_base: string;
  duration_s: number | null;
  size_bytes: number | null;
  created_at: string;
  video_url: string | null;
  download_video_url: string | null;
  download_voice_url: string | null;
  download_script_url: string | null;
};

export type ApiInfo = {
  client: string;
  client_reference: string | null;
  request: Record<string, unknown> | null;
  callback_url: string | null;
  error_code: string | null;
  warnings: string[];
  queue_position: number | null;
  finished_at: string | null;
  webhooks: { event: string; version: number | null; attempt: number; status_code: number | null; ok: boolean;
              error: string | null; time: string; next_attempt_at: string | null }[];
};

export type ApiJobRow = {
  id: string; client: string; client_reference: string | null; state: string; error_code: string | null;
  language: string; icp: string; created_at: string; cost_usd: number;
};

export type Chosen = { voicing_id: number; version: number; voice: string; form: string; red_flags_acknowledged: boolean };

export type Script = {
  voicings: Voicing[];
  instruction: string | null;
  hindi_share?: number | null;
  regenerate_mode?: "note" | "different";
  regenerated_from?: number;
  version: number;
  created_at: string;
  hook_category: string;
  hook_reason: string;
  central_proposition: string;
  format?: "reel-v1";
  hook_formula?: string;
  lines?: { part: string; text: string; spoken: string; spoken_roman: string | null; start: number; end: number }[];
  music?: { track_id: string; mood: string; bpm: number | null; energy: number | null; note: string;
            placeholder: boolean; brief: { mood: string; energy: number; reason: string; source: string } } | null;
  shortened?: number;
  segments: Segment[];
  accuracy_notes: string[];
  word_count: number;
  budget: { word_budget: number; speaking_seconds: number; words_per_second: number; hook_seconds: number };
  warnings: string[];
  unverified_numbers: { segment: number; number: string }[];
  language: string;
  icp: string;
  icp_name: string;
  model: string;
  cost_usd: number;
};

export type Job = {
  id: string;
  state: string;
  script: Script | null;
  versions: number;
  versions_list: VersionSummary[];
  chosen: Chosen | null;
  outputs: Output[];
  files_removed_at: string | null;
  source: "console" | "api";
  style: VoiceoverStyle;
  music_request: MusicChoice | null;
  mood: string;
  voice_override: string | null;
  instruction: string | null;
  notes: string[];
  api: ApiInfo | null;
  cost_usd: number;
  error: string | null;
  original_filename: string | null;
  size_bytes: number | null;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  has_audio: boolean | null;
  icp: string | null;
  language: string | null;
  answers: { cta: string; contact: string } | null;
  project: {
    id: string;
    name: string;
    source: ProjectSource;
    has_file: boolean;
    pronunciation: string | null;
    facts: Facts | null;
    last_cta: Cta | null;
    file_checked: boolean;
    missing_facts: string[];
    supplement_facts: Facts | null;
  } | null;
};

export type Icp = { id: string; number: number; name: string; focus: string; extra_fields: string[] };

export type Field = {
  key: string;
  group: "required" | "optional" | "extra";
  label: string;
  placeholder?: string;
  multiline?: boolean;
};

export type FormOptions = {
  fields: Field[];
  languages: { id: string; label: string }[];
  ctas: { id: string; label: string }[];
  moods: MoodOption[];
};

/** Mood question: how the voiceover feels (labels come from prompts/moods.json). */
export type MoodOption = { id: string; label: string; description: string };

/** Error from the API. `fields` maps field key → message, when the server sent them. */
export class ApiError extends Error {
  fields: Record<string, string>;
  /** The raw error detail when the server sent an object (e.g. {code: "red_flags", lines: [...]}). */
  detail: any;
  constructor(message: string, fields: Record<string, string> = {}, detail: any = null) {
    super(message);
    this.fields = fields;
    this.detail = detail;
  }
}

export const API = "/api";

export const knowledgeFileUrl = (projectId: string) => `${API}/projects/${projectId}/video_generation.md`;

function toApiError(status: number, body: any): ApiError {
  const d = body?.detail;
  if (typeof d === "string") return new ApiError(d);
  if (d && typeof d === "object" && typeof d.message === "string") return new ApiError(d.message, d.fields ?? {}, d);
  return new ApiError(status === 404 ? "Not found." : `Something went wrong (error ${status}).`);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, init);
  } catch {
    throw new ApiError("Couldn't reach the server. Is it running?");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) throw toApiError(res.status, body);
  return body as T;
}

const json = (method: string, data: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

export const getJob = (id: string) => request<Job>(`/jobs/${id}`);
export const getIcps = () => request<Icp[]>("/icps");
export const getFormOptions = () => request<FormOptions>("/form-options");
export const listProjects = () => request<ProjectSummary[]>("/projects");
export const getProject = (id: string) => request<Project>(`/projects/${id}`);

export function createProject(name: string, file: File | null) {
  const form = new FormData();
  form.append("name", name);
  if (file) form.append("file", file);
  return request<ProjectSummary>("/projects", { method: "POST", body: form });
}

export const saveFacts = (projectId: string, facts: Facts) =>
  request<Project>(`/projects/${projectId}/facts`, json("PUT", { facts }));

export const savePronunciation = (projectId: string, pronunciation: string) =>
  request<ProjectSummary>(`/projects/${projectId}/pronunciation`, json("PUT", { pronunciation }));

export const saveInputs = (
  jobId: string,
  body: {
    icp: string | null; language: string | null; cta: string | null; contact: string; facts?: Facts;
    style: VoiceoverStyle; music: MusicChoice | null; mood: string;
    voice: string | null; instruction: string | null;
  },
) => request<Job>(`/jobs/${jobId}/inputs`, json("POST", body));

export const getVoices = () => request<{ voices: VoiceOption[]; default: string }>("/voices");
export type HinglishStyle = "spoken" | "spoken_roman";
export type AppSettings = { default_voice: string; hinglish_style: HinglishStyle };
export const getSettings = () => request<AppSettings>("/settings");
export const saveSettings = (changes: Partial<AppSettings>) => request<AppSettings>("/settings", json("PUT", changes));
/** Voice an existing script version. `form` (Hinglish only) picks the style; omitted = the default style. */
export const voiceAgain = (jobId: string, voice: string, version?: number, form?: HinglishStyle) =>
  request<{ version: number; voice: string }>(`/jobs/${jobId}/voice`, json("POST", { voice, version, form }));
/** Audio URLs from the API are server paths; the browser reaches them through the /api proxy. */
export const audioUrl = (path: string) => `${API}${path}`;

export const regenerate = (jobId: string, instruction: string | null, fromVersion: number) =>
  request<{ version: number }>(`/jobs/${jobId}/regenerate`, json("POST", { instruction, from_version: fromVersion }));
export const getVersion = (jobId: string, version: number) => request<Script>(`/jobs/${jobId}/versions/${version}`);
export const regenerateLine = (jobId: string, voicingId: number, index: number, instruction: string | null) =>
  request<{ voicing_id: number }>(`/jobs/${jobId}/voicings/${voicingId}/segments/${index}/regenerate`, json("POST", { instruction }));
export const proceed = (jobId: string, voicingId: number, acknowledgeRedFlags = false) =>
  request<Job>(`/jobs/${jobId}/proceed`, json("POST", { voicing_id: voicingId, acknowledge_red_flags: acknowledgeRedFlags }));

export const mergeVoice = (jobId: string, keepOriginalAudio: boolean) =>
  request<{ output_id: number; file_base: string }>(`/jobs/${jobId}/merge`, json("POST", { keep_original_audio: keepOriginalAudio }));

export const listApiJobs = () => request<ApiJobRow[]>("/jobs?source=api&limit=20");

export const generate = (jobId: string) => request<{ version: number }>(`/jobs/${jobId}/generate`, { method: "POST" });

/** Upload with progress (fetch can't report upload progress, XHR can). */
export function uploadVideo(
  file: File,
  projectId: string,
  onProgress: (fraction: number) => void,
): Promise<{ job_id: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/jobs`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body: any = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* not JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300 && body?.job_id) resolve(body);
      else reject(toApiError(xhr.status, body));
    };
    xhr.onerror = () => reject(new ApiError("Couldn't reach the server. Is it running?"));
    const form = new FormData();
    form.append("project_id", projectId);
    form.append("file", file);
    xhr.send(form);
  });
}

// --- Change 2: style and background music -------------------------------------------------
export type VoiceoverStyle = "reel" | "synced";
export type MusicChoice = "auto" | "none" | { mood: string };
export type MusicTrack = {
  id: string; mood: string; mood_label: string; icps: string[] | null; bpm: number | null; energy: number | null;
  instruments: string[] | null; feel: string | null; length_s: number | null; source: string | null;
  placeholder: boolean | null; disabled: boolean; url: string;
};
export type MusicLibrary = { placeholder: boolean; moods: Record<string, string>; tracks: MusicTrack[] };
export const getMusicLibrary = () => request<MusicLibrary>("/music/library");
export const setTrackDisabled = (id: string, disabled: boolean) =>
  request<{ id: string; disabled: boolean }>(`/music/tracks/${id}/disabled`, json("POST", { disabled }));
export const musicUrl = (path: string) => `${API}${path}`;
