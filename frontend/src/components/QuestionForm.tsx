import type { Facts, Field } from "../api";

export type FormValues = { values: Record<string, string>; skipped: Set<string> };

export function emptyForm(): FormValues {
  return { values: {}, skipped: new Set() };
}

/** Saved facts → form state. Skipped answers (null) show as skipped on optional fields. */
export function formFromFacts(facts: Facts | null, fields: Field[]): FormValues {
  const values: Record<string, string> = {};
  const skipped = new Set<string>();
  for (const f of fields) {
    const v = facts?.[f.key];
    if (typeof v === "string") values[f.key] = v;
    else if (facts && f.key in facts && f.group !== "required") skipped.add(f.key);
  }
  return { values, skipped };
}

/** Form state → facts for the API. Skipped or blank → null. */
export function factsFromForm(form: FormValues, fields: Field[]): Facts {
  const out: Facts = {};
  for (const f of fields) {
    const v = form.values[f.key]?.trim();
    out[f.key] = form.skipped.has(f.key) || !v ? null : v;
  }
  return out;
}

const GROUP_TITLE: Record<Field["group"], string> = {
  required: "Project facts",
  optional: "Optional",
  extra: "For this buyer type (optional)",
};

const inputClass =
  "mt-1 w-full rounded-lg border bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100";

export default function QuestionForm({
  fields,
  form,
  errors,
  onChange,
}: {
  fields: Field[];
  form: FormValues;
  errors: Record<string, string>;
  onChange: (form: FormValues) => void;
}) {
  const setValue = (key: string, value: string) =>
    onChange({ values: { ...form.values, [key]: value }, skipped: form.skipped });

  const setSkipped = (key: string, skip: boolean) => {
    const skipped = new Set(form.skipped);
    if (skip) skipped.add(key);
    else skipped.delete(key);
    onChange({ values: form.values, skipped });
  };

  const groups = (["required", "optional", "extra"] as const)
    .map((g) => ({ group: g, items: fields.filter((f) => f.group === g) }))
    .filter((g) => g.items.length > 0);

  return (
    <div className="space-y-6">
      {groups.map(({ group, items }) => (
        <fieldset key={group}>
          <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
            {GROUP_TITLE[group]}
          </legend>
          <div className="space-y-4">
            {items.map((f) => {
              const id = `field-${f.key}`;
              const error = errors[f.key];
              const isSkipped = form.skipped.has(f.key);
              const optional = f.group !== "required";

              if (isSkipped)
                return (
                  <div key={f.key} className="flex items-center justify-between rounded-lg bg-stone-50 px-3 py-2">
                    <span className="text-sm text-stone-400 line-through">{f.label}</span>
                    <button
                      type="button"
                      onClick={() => setSkipped(f.key, false)}
                      className="text-xs font-medium text-indigo-600 hover:underline"
                    >
                      Undo skip
                    </button>
                  </div>
                );

              const props = {
                id,
                value: form.values[f.key] ?? "",
                placeholder: f.placeholder,
                "aria-invalid": !!error,
                onChange: (e: { target: { value: string } }) => setValue(f.key, e.target.value),
                className: `${inputClass} ${error ? "border-red-400" : "border-stone-300"}`,
              };

              return (
                <div key={f.key}>
                  <div className="flex items-baseline justify-between gap-3">
                    <label htmlFor={id} className="text-sm font-medium text-stone-700">
                      {f.label}
                      {!optional && <span className="text-red-500"> *</span>}
                    </label>
                    {optional && (
                      <button
                        type="button"
                        onClick={() => setSkipped(f.key, true)}
                        className="shrink-0 text-xs text-stone-500 hover:text-stone-800"
                      >
                        Skip
                      </button>
                    )}
                  </div>
                  {f.multiline ? <textarea rows={2} {...props} /> : <input type="text" {...props} />}
                  {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
                </div>
              );
            })}
          </div>
        </fieldset>
      ))}
    </div>
  );
}
