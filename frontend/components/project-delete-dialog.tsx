"use client";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useT } from "@/lib/i18n";
import { ProjectContents, sameName, serverMessage } from "@/lib/project-trash";
import { Button, ErrorNote, inputClass } from "@/components/ui";
import { Icon, type IconName } from "@/components/icons";

/**
 * The confirmation before a project goes to the trash, and before one in the
 * trash goes for good (user, 2026-11-30: "Type the project's name to confirm,
 * with a list of what will be lost"). Counts come from the server, so the list
 * is this project's own, and a thing it does not have is not listed.
 *
 * A native <dialog>: the page behind is inert, Escape closes it, and focus
 * returns to the button that opened it.
 */
export function ProjectDeleteDialog({ name, days, contents, forever, onConfirm, onClose }: {
  name: string;
  /** How long the trash keeps it. */
  days: number;
  contents: ProjectContents;
  /** It is in the trash already: this deletes it now. */
  forever: boolean;
  /** Given what was typed; a rejection is shown and the dialog stays. */
  onConfirm: (typed: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useT();
  const x = t.projects.trash;
  const ref = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ok = sameName(typed, name);

  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal();
    // After it is open, which is when it would move the focus itself. Without
    // scrolling: the list is there to be read first.
    input.current?.focus({ preventScroll: true });
  }, []);

  async function submit() {
    if (!ok || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await onConfirm(typed);
    } catch (e) {
      setErr(serverMessage(e));
      setBusy(false);
    }
  }

  const c = contents;
  const paused = [
    ...c.scheduled_jobs.map(j => x.pausedJob(j)),
    ...(c.sends_on_schedule ? [x.pausedSends] : []),
    ...(c.check_groups > 0 ? [x.pausedGroups(c.check_groups)] : []),
    ...(c.amp_endpoints > 0 ? [x.pausedAmp(c.amp_endpoints)] : []),
  ];
  const lost = [
    ...(c.domains > 0 ? [x.lostDomains(c.domains)] : []),
    ...(c.geos > 0 ? [x.lostGeos(c.geos)] : []),
    ...(c.clusters > 0 ? [x.lostClusters(c.clusters)] : []),
    ...(c.notes ? [x.lostNotes] : []),
    x.lostSettings,
    ...(c.amp_endpoints > 0 ? [x.lostAmp(c.amp_endpoints)] : []),
    ...(c.amp_history > 0 ? [x.lostAmpHistory(c.amp_history)] : []),
    ...(c.amp_stats > 0 ? [x.lostAmpStats(c.amp_stats)] : []),
    ...(c.check_groups > 0 ? [x.lostGroups(c.check_groups)] : []),
    ...(c.answers > 0 ? [x.lostAnswers(c.answers)] : []),
    ...(c.sends > 0 ? [x.lostSends(c.sends)] : []),
  ];
  const kept = c.jobs > 0 ? [x.keptJobs(c.jobs), x.keptRuns(c.runs, c.results)] : [];

  return (
    <dialog
      ref={ref}
      aria-labelledby="project-delete-title"
      onClose={onClose}
      onCancel={e => { if (busy) e.preventDefault(); }}
      className="m-auto w-[min(36rem,calc(100vw-2rem))] rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-xl backdrop:bg-slate-950/60 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
    >
      <form
        onSubmit={e => { e.preventDefault(); submit(); }}
        className="flex max-h-[85vh] flex-col"
      >
        <h2 id="project-delete-title" className="shrink-0 break-words px-5 pb-3 pt-5 text-lg font-semibold tracking-tight">
          {forever ? x.titleForever(name) : x.title(name)}
        </h2>

        {/* Only the list scrolls: the field and the buttons stay in view on a
            short screen. */}
        <div className="min-h-0 space-y-4 overflow-y-auto px-5 pb-4">
          {forever ? (
            <>
              <List icon="trash" tone="bad" title={x.lostNow} items={lost} />
              {kept.length > 0 && <List icon="check" tone="good" title={x.keptTitle} items={kept} />}
            </>
          ) : (
            <>
              <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.lead(days, c.jobs)}</p>
              {paused.length > 0 && <List icon="clock" tone="warn" title={x.pausedTitle} items={paused} />}
              <List icon="trash" tone="bad" title={x.lostLater(days)} items={lost} />
              {kept.length > 0 && <List icon="check" tone="good" title={x.keptTitle} items={kept} />}
            </>
          )}
        </div>

        <div className="shrink-0 space-y-4 border-t border-slate-200 px-5 py-4 dark:border-slate-800">
          <label className="block space-y-1.5">
            <span className="text-sm">
              {x.typeName}{" "}
              <span className="select-all break-words rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs font-semibold dark:bg-slate-800">{name}</span>
            </span>
            <input
              ref={input}
              value={typed}
              onChange={e => setTyped(e.target.value)}
              className={inputClass}
              autoComplete="off"
              spellCheck={false}
            />
          </label>

          {err && <ErrorNote>{err}</ErrorNote>}

          <div className="flex justify-end gap-2">
            <Button onClick={onClose} disabled={busy}>{t.common.cancel}</Button>
            <Button type="submit" variant="danger" disabled={!ok || busy} className="disabled:cursor-not-allowed disabled:opacity-40">
              <Icon name="trash" className="h-3.5 w-3.5" />
              {forever ? x.deleteForever : x.toTrash}
            </Button>
          </div>
        </div>
      </form>
    </dialog>
  );
}

const TONE = {
  bad: "text-red-600 dark:text-red-400",
  warn: "text-amber-600 dark:text-amber-400",
  good: "text-emerald-600 dark:text-emerald-400",
};

function List({ icon, tone, title, items }: {
  icon: IconName; tone: keyof typeof TONE; title: string; items: ReactNode[];
}) {
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-1.5 text-sm font-semibold">
        <Icon name={icon} className={`h-4 w-4 ${TONE[tone]}`} />
        {title}
      </div>
      <ul className="list-disc space-y-0.5 pl-9 text-sm text-slate-700 dark:text-slate-300">
        {items.map((item, i) => <li key={i} className="break-words">{item}</li>)}
      </ul>
    </div>
  );
}
