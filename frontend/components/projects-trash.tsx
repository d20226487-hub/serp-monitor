"use client";
import { useState } from "react";
import { TrashedProject } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { daysLeft } from "@/lib/project-trash";
import { Button, Pill, serverTime } from "@/components/ui";
import { Icon } from "@/components/icons";

/** The projects in the trash, under the list (user, 2026-11-30: "the project is
 *  hidden, its schedules pause, and you can restore it for 30 days"). Not drawn
 *  while it is empty. */
export function ProjectsTrash({ projects, onRestore, onForever }: {
  projects: TrashedProject[];
  onRestore: (p: TrashedProject) => Promise<void>;
  onForever: (p: TrashedProject) => void;
}) {
  const { t } = useT();
  const x = t.projects.trash;
  const [busy, setBusy] = useState<number | null>(null);
  if (projects.length === 0) return null;

  const day = (iso: string) =>
    serverTime(iso)?.toLocaleDateString(undefined, { day: "2-digit", month: "2-digit", year: "numeric" }) ?? "—";

  return (
    <section className="space-y-2 pt-2">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-700 dark:text-slate-300">
        <Icon name="trash" className="h-4 w-4 text-slate-500" />
        {x.section}
        <span className="font-normal tabular-nums text-slate-500 dark:text-slate-400">{projects.length}</span>
      </h2>
      <p className="max-w-3xl text-xs leading-relaxed text-slate-500 dark:text-slate-400">{x.sectionHint}</p>
      {projects.map(p => {
        const left = daysLeft(p.expires_at);
        return (
          <div
            key={p.id}
            className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-dashed border-slate-300 px-4 py-3 dark:border-slate-700"
          >
            <span className="min-w-0 break-words font-semibold tracking-tight text-slate-600 dark:text-slate-400">{p.name}</span>
            <span className="text-xs text-slate-500 dark:text-slate-400">
              {x.deletedOn(day(p.deleted_at), day(p.expires_at))}
            </span>
            <Pill tone={left <= 3 ? "bad" : left <= 7 ? "warn" : "neutral"} icon="clock">{x.daysLeft(left)}</Pill>
            <div className="ml-auto flex items-center gap-1.5">
              <Button
                size="sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy(p.id);
                  try { await onRestore(p); } finally { setBusy(null); }
                }}
              >
                <Icon name="refresh" className="h-3 w-3" />
                {x.restore}
              </Button>
              <Button size="sm" variant="danger" disabled={busy !== null} onClick={() => onForever(p)}>
                {x.deleteForever}
              </Button>
            </div>
          </div>
        );
      })}
    </section>
  );
}
