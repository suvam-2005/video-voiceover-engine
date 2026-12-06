import { useEffect, useState } from "react";
import { getSettings, getVoices, saveSettings, type HinglishStyle, type VoiceOption } from "../api";

export function voiceLabel(v: VoiceOption) {
  return v.note ? `${v.id} — ${v.note} (suggested)` : v.id;
}

/** Settings: the default voice and the default Hinglish style for every new voicing. */
export default function SettingsDialog({ onClose }: { onClose: () => void }) {
  const [voices, setVoices] = useState<VoiceOption[] | null>(null);
  const [voice, setVoice] = useState("");
  const [style, setStyle] = useState<HinglishStyle>("spoken");
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    Promise.all([getVoices(), getSettings()])
      .then(([r, s]) => {
        setVoices(r.voices);
        setVoice(s.default_voice);
        setStyle(s.hinglish_style);
      })
      .catch((e) => setMessage((e as Error).message));
  }, []);

  async function save() {
    setSaving(true);
    setMessage(null);
    try {
      await saveSettings({ default_voice: voice, hinglish_style: style });
      onClose();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-10 flex items-start justify-center bg-stone-900/40 p-4 sm:p-10">
      <div role="dialog" aria-modal="true" aria-labelledby="settings-title" className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl">
        <h2 id="settings-title" className="text-lg font-semibold">Settings</h2>
        <label htmlFor="default-voice" className="mt-5 block text-sm font-medium text-stone-700">
          Default voice
        </label>
        <select
          id="default-voice"
          value={voice}
          onChange={(e) => setVoice(e.target.value)}
          disabled={!voices}
          className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm"
        >
          {voices?.map((v) => (
            <option key={v.id} value={v.id}>
              {voiceLabel(v)}
            </option>
          ))}
        </select>
        <p className="mt-1 text-xs text-stone-500">
          Used when a script is generated. To compare voices on one script, use “Try another voice” under the script.
        </p>
        <label htmlFor="hinglish-style" className="mt-5 block text-sm font-medium text-stone-700">
          Hinglish voice style
        </label>
        <select
          id="hinglish-style"
          value={style}
          onChange={(e) => setStyle(e.target.value as HinglishStyle)}
          className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm"
        >
          <option value="spoken">Devanagari mix (Hindi words in Devanagari)</option>
          <option value="spoken_roman">All Roman</option>
        </select>
        <p className="mt-1 text-xs text-stone-500">
          Only this style is voiced for Hinglish. “Voice the other style” under the script voices the other one to compare.
        </p>
        {message && <p className="mt-3 text-sm text-red-600">{message}</p>}
        <div className="mt-6 flex justify-end gap-3">
          <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100">
            Cancel
          </button>
          <button
            type="button"
            onClick={save}
            disabled={saving || !voices}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}
