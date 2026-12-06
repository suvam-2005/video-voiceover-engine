import { useEffect, useState } from "react";
import { getMusicLibrary, musicUrl, setTrackDisabled, type MusicLibrary as Library } from "../api";

/** Change 2: the background music library — listen to tracks and switch off any you don't want used. */
export default function MusicLibrary({ onClose }: { onClose: () => void }) {
  const [lib, setLib] = useState<Library | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  useEffect(() => {
    getMusicLibrary().then(setLib).catch((e) => setError((e as Error).message));
  }, []);

  async function toggle(id: string, disabled: boolean) {
    setSaving(id);
    try {
      const r = await setTrackDisabled(id, disabled);
      setLib((l) => l && { ...l, tracks: l.tracks.map((t) => (t.id === id ? { ...t, disabled: r.disabled } : t)) });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(null);
    }
  }

  const moods = lib ? Object.keys(lib.moods) : [];
  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-black/30 p-4" role="dialog"
         aria-modal="true" aria-label="Music library">
      <div className="w-full max-w-3xl rounded-2xl bg-white p-5 shadow-xl">
        <div className="mb-3 flex items-baseline justify-between">
          <h2 className="text-base font-semibold text-stone-800">Music library</h2>
          <button type="button" onClick={onClose} className="text-sm text-stone-500 hover:text-stone-800">Close</button>
        </div>
        {error && <p className="mb-2 text-sm text-red-600">{error}</p>}
        {!lib && !error && <p className="text-sm text-stone-500">Loading…</p>}
        {lib?.placeholder && (
          <p className="mb-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
            ⚠ These are placeholder tracks (test tones) until the real music library is approved.
          </p>
        )}
        {lib && lib.tracks.length === 0 && <p className="text-sm text-stone-500">No tracks yet.</p>}
        {lib && moods.map((m) => {
          const tracks = lib.tracks.filter((t) => t.mood === m);
          if (!tracks.length) return null;
          return (
            <section key={m} className="mb-4">
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-stone-500">{lib.moods[m]}</h3>
              <ul className="space-y-1.5">
                {tracks.map((t) => (
                  <li key={t.id} className={`flex flex-wrap items-center gap-3 rounded-lg border px-3 py-2 ${
                    t.disabled ? "border-stone-200 bg-stone-50 opacity-60" : "border-stone-200"}`}>
                    <span className="w-14 font-mono text-xs font-medium text-stone-700">{t.id}</span>
                    <span className="w-40 text-xs tabular-nums text-stone-500">
                      {t.bpm} BPM · energy {t.energy} · {Math.round(t.length_s ?? 0)} s
                    </span>
                    <audio controls preload="none" src={musicUrl(t.url)} className="h-8 min-w-[200px] flex-1" />
                    <label className="flex items-center gap-1.5 text-xs text-stone-600">
                      <input type="checkbox" checked={t.disabled} disabled={saving === t.id}
                             onChange={(e) => toggle(t.id, e.target.checked)} />
                      Disable this track
                    </label>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
        <p className="mt-2 text-xs text-stone-500">
          Disabled tracks are never chosen for new videos. Tracks are AI-generated (Google Lyria) and carry an
          inaudible SynthID watermark.
        </p>
      </div>
    </div>
  );
}
