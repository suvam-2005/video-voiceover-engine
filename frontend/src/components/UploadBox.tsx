import { useRef, useState } from "react";
import { uploadVideo } from "../api";

export default function UploadBox({
  projectId,
  onUploaded,
}: {
  projectId: string | null;
  onUploaded: (jobId: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function start(file: File) {
    if (!projectId) {
      setError("Choose or create a project first.");
      return;
    }
    setError(null);
    setFileName(file.name);
    setProgress(0);
    try {
      const { job_id } = await uploadVideo(file, projectId, setProgress);
      onUploaded(job_id);
    } catch (e) {
      setError((e as Error).message);
      setProgress(null);
    }
  }

  const uploading = progress !== null;

  return (
    <div className={projectId ? "" : "pointer-events-none opacity-50"} aria-disabled={!projectId}>
      <div
        role="button"
        tabIndex={0}
        onClick={() => !uploading && input.current?.click()}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && !uploading && input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          const f = e.dataTransfer.files[0];
          if (f && !uploading) start(f);
        }}
        className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-14 text-center transition
          ${uploading ? "cursor-default" : "cursor-pointer"}
          ${dragging ? "border-indigo-500 bg-indigo-50" : "border-stone-300 bg-white hover:border-stone-400"}`}
      >
        {uploading ? (
          <div className="w-full max-w-sm">
            <p className="mb-3 truncate text-sm text-stone-600">Uploading {fileName}</p>
            <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
              <div
                className="h-full bg-indigo-600 transition-[width] duration-200"
                style={{ width: `${Math.round((progress ?? 0) * 100)}%` }}
              />
            </div>
            <p className="mt-2 text-xs text-stone-500 tabular-nums">{Math.round((progress ?? 0) * 100)}%</p>
          </div>
        ) : (
          <>
            <p className="text-base font-medium">Drop your video here</p>
            <p className="mt-1 text-sm text-stone-500">or click to choose a file · up to 5 minutes</p>
          </>
        )}
        <input
          ref={input}
          type="file"
          accept="video/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) start(f);
            e.target.value = "";
          }}
        />
      </div>
      {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
    </div>
  );
}
