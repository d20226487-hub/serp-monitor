"use client";
import { useMemo, useState } from "react";
import { Project } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { serverMessage } from "@/lib/project-trash";
import { Button, inputClass } from "@/components/ui";
import { domainsAsWritten, parseDomains } from "@/lib/domain-paste";

/**
 * Create or edit a project: a name, and the domains being watched for it.
 *
 * The domains are pasted as a block rather than added one at a time, because
 * they arrive as a block — a column out of a spreadsheet, a list of URLs, a
 * comma-separated line from an email. What the paste reduces to is shown live
 * underneath: forty pasted lines that quietly became thirty-seven is the
 * mistake worth catching while the textarea is still open, not after saving.
 */
export function ProjectForm({
  initial, onSave, onCancel, busy,
}: {
  initial?: Project | null;
  onSave: (body: { name: string; domains: string[]; notes: string | null }) => Promise<void>;
  onCancel: () => void;
  busy?: boolean;
}) {
  const { t } = useT();
  const [name, setName] = useState(initial?.name ?? "");
  // Stored normalised, so reopening shows exactly what is saved rather than
  // whatever was originally pasted — with "www." back on the domains written
  // that way, or saving the form unchanged would drop it.
  const [domainsText, setDomainsText] = useState(
    domainsAsWritten(initial?.domains ?? [], initial?.www_domains).join("\n"),
  );
  const [notes, setNotes] = useState(initial?.notes ?? "");
  const [error, setError] = useState<string | null>(null);

  const parsed = useMemo(() => parseDomains(domainsText), [domainsText]);
  const withWww = parsed.domains.filter(d => d.startsWith("www."));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError(t.projects.nameRequired);
      return;
    }
    try {
      await onSave({
        name: name.trim(),
        domains: parsed.domains,
        notes: notes.trim() || null,
      });
    } catch (err: any) {
      // A duplicate name comes back as a 409 and is the one failure a person
      // can fix from here, so it belongs on the form rather than in a toast.
      setError(serverMessage(err));
    }
  }

  return (
    <form onSubmit={submit} className="min-w-0 space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="space-y-1.5">
        <label className="text-sm font-medium">{t.projects.name}</label>
        <input
          autoFocus
          value={name}
          onChange={e => setName(e.target.value)}
          placeholder={t.projects.namePlaceholder}
          className={inputClass}
        />
      </div>

      <div className="space-y-1.5">
        <label className="text-sm font-medium">
          {t.projects.domains}{" "}
          <span className="text-xs text-slate-600 dark:text-slate-400">
            {t.projects.domainsHint}
          </span>
        </label>
        <textarea
          value={domainsText}
          onChange={e => setDomainsText(e.target.value)}
          rows={8}
          placeholder={t.projects.domainsPlaceholder}
          className={`${inputClass} font-mono`}
        />
        <div className="text-xs space-y-0.5">
          <div className="text-slate-600 dark:text-slate-400">
            {t.projects.domainsCount(parsed.domains.length)}
            {parsed.duplicates > 0 && ` · ${t.projects.domainsDuplicates(parsed.duplicates)}`}
          </div>
          {/* Said before saving: a www. spelling is what the AMP rotator
              will be asked about, and the rotator matches names exactly. */}
          {withWww.length > 0 && (
            <div className="text-slate-600 dark:text-slate-400">
              {t.projects.domainsWww(
                withWww.length,
                withWww.slice(0, 5).join(", ") + (withWww.length > 5 ? "…" : ""),
              )}
            </div>
          )}
          {parsed.rejected.length > 0 && (
            <div className="text-amber-700 dark:text-amber-300">
              {t.projects.domainsRejected(
                parsed.rejected.length,
                parsed.rejected.slice(0, 5).join(", ")
                  + (parsed.rejected.length > 5 ? "…" : ""),
              )}
            </div>
          )}
        </div>
      </div>

      <div className="space-y-1.5">
        <label className="text-sm font-medium">
          {t.projects.notes}{" "}
          <span className="text-xs text-slate-600 dark:text-slate-400">
            {t.common.optional}
          </span>
        </label>
        <input
          value={notes}
          onChange={e => setNotes(e.target.value)}
          className={inputClass}
        />
      </div>

      {error && <div className="text-sm text-red-600 dark:text-red-400">{error}</div>}

      <div className="flex items-center gap-2">
        <Button variant="primary"
          type="submit"
          disabled={busy}>
          {initial ? t.common.save : t.projects.create}
        </Button>
        <Button variant="ghost"
          type="button"
          onClick={onCancel}>
          {t.common.cancel}
        </Button>
      </div>
    </form>
  );
}
