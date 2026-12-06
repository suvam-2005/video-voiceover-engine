import type { VersionSummary } from "../api";

const LANGUAGE_LABEL: Record<string, string> = { english: "English", hindi: "Hindi", hinglish: "Hinglish" };
const FORM_SHORT: Record<string, string> = { spoken: "Devanagari mix", spoken_roman: "All Roman" };

function howMade(v: VersionSummary): string {
  if (v.mode === "note") return `“${v.instruction}”`;
  if (v.mode === "different") return "a clearly different version";
  return "generated";
}

/** Version history: every version, newest first. Click to view and play it again. */
export default function VersionsPanel({
  versions,
  viewing,
  onView,
}: {
  versions: VersionSummary[];
  viewing: number;
  onView: (version: number) => void;
}) {
  if (versions.length < 2) return null;
  return (
    <details className="rounded-2xl border border-stone-200 bg-white p-4" open>
      <summary className="cursor-pointer select-none text-sm font-semibold text-stone-700">
        Versions ({versions.length})
      </summary>
      <ul className="mt-3 divide-y divide-stone-100">
        {versions.map((v) => {
          const active = v.version === viewing;
          const voices = v.voices
            .filter((x) => x.status === "done")
            .map((x) => (v.language === "hinglish" ? `${x.voice} (${FORM_SHORT[x.form]})` : x.voice));
          return (
            <li key={v.version}>
              <button
                type="button"
                onClick={() => onView(v.version)}
                aria-current={active ? "true" : undefined}
                className={`w-full rounded-lg px-2 py-2 text-left transition ${active ? "bg-indigo-50" : "hover:bg-stone-50"}`}
              >
                <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
                  <span className={`font-semibold ${active ? "text-indigo-700" : "text-stone-800"}`}>v{v.version}</span>
                  <span className="text-stone-700">{v.hook_category}</span>
                  {v.chosen && (
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">✓ chosen</span>
                  )}
                  {v.has_red_flags && <span className="text-xs text-red-600">⚑ line cut short</span>}
                  <span className="ml-auto text-xs tabular-nums text-stone-500">${v.cost_usd.toFixed(4)}</span>
                </div>
                <p className="mt-0.5 text-xs text-stone-500">
                  {LANGUAGE_LABEL[v.language] ?? v.language} · {v.icp_name}
                  {voices.length > 0 && ` · ${voices.join(", ")}`}
                  {v.line_regenerates > 0 && ` · ${v.line_regenerates} line${v.line_regenerates !== 1 ? "s" : ""} regenerated`}
                </p>
                <p className="mt-0.5 truncate text-xs text-stone-400">
                  {howMade(v)}
                  {v.regenerated_from ? ` · from v${v.regenerated_from}` : ""}
                </p>
              </button>
            </li>
          );
        })}
      </ul>
    </details>
  );
}
