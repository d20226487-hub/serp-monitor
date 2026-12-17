"use client";
import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { serverMessage } from "@/lib/project-trash";
import {
  AmpDrafts, AmpProblem, CheckGroup, CheckGroupDomain, CheckGroupIn, CheckGroupResult, CheckGroupRow, CheckGroupRun, CheckGroups, USUAL_HOURS, Verdict,
  byMonth, changedAmps, checkedCount, defaultRun, domainStatuses, isBusy, keepDrafts, markPasted, nextCheck, pastedDomains, problemFacts, readDrafts, requestsPerCheck, toLocalInput,
} from "@/lib/check-groups";
import { byGeo } from "@/lib/engine-groups";
import { Button, Callout, Card, FilterChip, Pill, SectionTitle, inputClass, serverTime } from "@/components/ui";
import { Icon } from "@/components/icons";
import { useFirstRows } from "@/components/first-rows";
import { CopyButton, UaSelect, UaTag } from "@/components/proxy-checker";
import { CountBadge, Failing, KindHeading } from "@/components/project-blocks";

/**
 * Scheduled checks (user, 2026-12-13): groups of domains checked for blocks on
 * a timer, on the Overview right under Daily Checks, where their results table
 * was until each group had a page ("we can hide … table in Обзор because we
 * already show it on a dedicated group page", user, 2026-12-14).
 *
 * On the Overview a group is a small card with the least about it — and how
 * many are blocked, the money ones apart, as nothing else there says it. Its
 * page has the rest: what did not pass, like Daily Checks but for grouping by
 * search engine; every domain with how it did; the sites that did not open;
 * editing.
 *
 * No period to pick, as Daily Checks has: a group may be checked once a week,
 * so its page shows the latest check, with the earlier ones in a list.
 *
 * Money domains — the ones with traffic, where a blocked AMP must be replaced —
 * are marked inside the group and red here, and nowhere else: a tinted row with
 * a red edge, as solid red was "too bright" (user, 2026-12-13). Both cards are
 * violet, so that the table is not taken for Daily Checks above it.
 */

const HINT = "text-xs text-slate-600 dark:text-slate-400";
const TH = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";
const TD = "px-3 py-2 align-top";
// In the dark theme a red fill goes brown ("Do not like how the red looks in
// the Dark Mode", user, 2026-12-13): there the red is the edge and the words.
const MONEY_ROW = "bg-red-100 text-red-900 dark:bg-slate-800/70 dark:text-slate-100";
const MONEY_WORDS = "dark:text-red-400";
const MONEY = "bg-red-100 text-red-900 dark:bg-transparent dark:text-red-400 dark:ring-1 dark:ring-inset dark:ring-red-500/60";
const THEAD = "bg-violet-50 dark:bg-violet-950/30";
const GEO_TAG = "rounded bg-violet-100 px-1.5 py-0.5 font-mono text-xs font-semibold text-violet-800 dark:bg-violet-900/60 dark:text-violet-100";
// Each group is a panel of its own with its name on a bar (user, 2026-12-13:
// "so the user can easily understand where the one ends and the other starts").
const PANEL = "overflow-hidden rounded-xl border border-slate-300 bg-white shadow-sm dark:border-slate-600 dark:bg-slate-900";
const BAR = "flex flex-wrap items-center gap-2 border-b border-slate-300 bg-slate-100 px-4 py-3 dark:border-slate-600 dark:bg-slate-800";
const LINK = "underline underline-offset-2";

const shortWhen = (at: string | Date | null | undefined) =>
  (at instanceof Date ? at : serverTime(at))?.toLocaleString(undefined, {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  }) ?? "—";

/** Read once for both cards; again every few seconds while a check is made or
 *  the sites are read, and once a minute otherwise, for the timer. */
export function useCheckGroups(projectId: number) {
  const [data, setData] = useState<CheckGroups | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const reload = useCallback(
    () => api.getCheckGroups(projectId).then(next => { setData(next); setErr(null); }).catch(e => setErr(serverMessage(e))),
    [projectId],
  );
  useEffect(() => { setData(null); reload(); }, [reload]);
  const busy = isBusy(data);
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) reload(); }, busy ? 4000 : 60_000);
    return () => clearInterval(timer);
  }, [reload, busy]);
  return { data, setData, err, reload };
}
type Groups = ReturnType<typeof useCheckGroups>;

const groupHref = (projectId: number, group: number) => `/projects/${projectId}/check-groups/${group}`;

/** The browser looks for #id before what it names is loaded: look again once
 *  it is. */
function useHash(id: string, ready: boolean) {
  useEffect(() => {
    if (ready && window.location.hash === `#${id}`) document.getElementById(id)?.scrollIntoView();
  }, [id, ready]);
}

/** A check's outcome in a few words. */
function useOutcome() {
  const { t } = useT();
  const x = t.tools.groups;
  return (r: CheckGroupRun): { text: string; tone: "neutral" | "good" | "bad" | "warn" } =>
    r.finished_at === null ? { text: x.runNow, tone: "neutral" }
      // Not "all pass" while some got no answer (user, 2026-12-14).
      : r.blocked ? { text: r.unanswered ? `${x.runBlocked(r.blocked)}, ${x.runSilent(r.unanswered)}` : x.runBlocked(r.blocked), tone: "bad" }
      : r.unanswered ? { text: x.runIncomplete(r.unanswered), tone: "warn" }
        : r.stopped || r.blocked === null ? { text: x.runStopped, tone: "warn" } : { text: x.runPass, tone: "good" };
}

/** In words, why the AMP domain is not known. */
function useReason() {
  const { t } = useT();
  const x = t.tools.groups.problem;
  return (p: AmpProblem): string => {
    const status = [p.status, p.reason].filter(Boolean).join(" ");
    switch (p.kind) {
      case "http": return x.http(status);
      case "challenge": return x.challenge(status);
      case "not_html": return x.not_html(p.detail ?? "");
      case "other": return x.other(p.detail ?? "");
      default: return x[p.kind];
    }
  };
}

/* ------------------------------------------------------------------ */
/* What the checks found                                                */
/* ------------------------------------------------------------------ */

function RowsTable({ rows, amp }: { rows: CheckGroupRow[]; amp: boolean }) {
  const { t } = useT();
  const x = t.tools.groups;
  const c = t.tools.blocks.col;
  const { shown, more } = useFirstRows(rows);
  return (
    <>
      <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
        <table className="w-full min-w-[560px] table-fixed text-sm">
          <colgroup><col className="w-[42%]" /><col className="w-[42%]" /><col className="w-[16%]" /></colgroup>
          <thead className={THEAD}>
            <tr>
              <th className={TH}>{amp ? c.ampDomain : c.domain}</th>
              <th className={TH}>{c.failing}</th>
              <th className={TH}>{c.checked}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {shown.map(r => (
              <tr key={r.domain} className={r.money ? MONEY_ROW : ""}>
                <td className={`${TD} ${r.money ? "shadow-[inset_4px_0_0_0_#ef4444]" : ""}`}>
                  <div className={`break-all font-mono text-xs ${r.money ? `font-bold ${MONEY_WORDS}` : ""}`}>{r.domain}</div>
                  {r.main_domain && (
                    <div className={`mt-0.5 break-all text-xs ${r.money ? "dark:text-slate-400" : "text-slate-500 dark:text-slate-400"}`}>
                      {t.tools.blocks.ampOf(r.main_domain)}
                    </div>
                  )}
                  {r.money && <div className={`mt-0.5 text-xs font-semibold ${MONEY_WORDS}`}>{amp ? x.moneyReplace : x.money}</div>}
                </td>
                <td className={TD}><Failing r={r} /></td>
                <td className={`${TD} whitespace-nowrap tabular-nums`}>{shortWhen(r.checked_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more}
    </>
  );
}

function ByGeo({ rows, amp }: { rows: CheckGroupRow[]; amp: boolean }) {
  return (
    <div className="space-y-3">
      {byGeo(rows).map(([geo, list]) => (
        <div key={geo} className="space-y-1.5">
          <div className="flex items-center gap-2">
            <span className="rounded-md bg-violet-100 px-2 py-0.5 font-mono text-sm font-bold text-violet-800 dark:bg-violet-900/60 dark:text-violet-100">
              {geo}
            </span>
            <span className="text-sm tabular-nums text-slate-500 dark:text-slate-400">{list.length}</span>
          </div>
          <RowsTable rows={list} amp={amp} />
        </div>
      ))}
    </div>
  );
}

/** Which check is shown. Up to a hundred are kept, and a bare list of dates
 *  says nothing (user: "Will this be usable when there are 100 check in
 *  there?"), so each is named with what it found, they are grouped by month,
 *  and the arrows step to the one before and after. */
function RunPicker({ runs, run, latest, onPick }: {
  runs: CheckGroupRun[];
  run: CheckGroupRun;
  latest: CheckGroupRun | null;
  /** null = the latest, also when a newer one comes. */
  onPick: (id: number | null) => void;
}) {
  const { t, lang } = useT();
  const x = t.tools.groups;
  const at = runs.findIndex(r => r.id === run.id);
  const pick = (r: CheckGroupRun | undefined) => { if (r) onPick(r.id === latest?.id ? null : r.id); };
  const outcome = useOutcome();
  const arrow = (label: string, to: CheckGroupRun | undefined, flip: boolean) => (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={!to}
      onClick={() => pick(to)}
      className="grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-slate-300 transition hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
    >
      <Icon name="chevronRight" className={`h-3.5 w-3.5 ${flip ? "rotate-180" : ""}`} />
    </button>
  );
  return (
    <div className="flex min-w-0 max-w-full items-center gap-1.5">
      {arrow(x.runEarlier, runs[at + 1], true)}
      <select
        aria-label={x.checkOf}
        value={run.id}
        onChange={e => pick(runs.find(r => r.id === Number(e.target.value)))}
        className="h-7 min-w-0 rounded-lg border border-slate-300 bg-white px-2 dark:border-slate-700 dark:bg-slate-950"
      >
        {byMonth(runs, lang).map(([month, list]) => (
          <optgroup key={month} label={month}>
            {list.map(r => (
              <option key={r.id} value={r.id}>
                {r.id === latest?.id ? x.latest(shortWhen(r.started_at)) : shortWhen(r.started_at)} — {outcome(r).text}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      {arrow(x.runLater, runs[at - 1], false)}
    </div>
  );
}

function GroupResult({ projectId, g, upTo, off, onCheck, onRest, onShown, onLoaded }: {
  projectId: number;
  g: CheckGroup;
  /** The most requests a whole check takes. */
  upTo: number;
  /** Nothing can be sent now; a text says why. */
  off: boolean | string;
  /** Check everything now, or only what the latest check got no answer about. */
  onCheck: () => void;
  onRest: () => void;
  /** The check shown, for the table of all the domains. */
  onShown: (result: CheckGroupResult) => void;
  /** What is below has its place now. */
  onLoaded: () => void;
}) {
  const { t } = useT();
  const x = t.tools.groups;
  const reason = useReason();
  // null = the latest; a new check then shows by itself.
  const [picked, setPicked] = useState<number | null>(null);
  const [data, setData] = useState<CheckGroupResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const latest = defaultRun(g.runs);
  const run = g.runs.find(r => r.id === picked) ?? latest;
  const running = g.runs.find(r => r.finished_at === null);
  // Read again as the one being made goes on.
  const version = run ? `${run.id}|${run.done}|${run.finished_at}|${run.stopped}|${run.unanswered}` : "";
  const rest = latest?.finished_at ? latest.unanswered ?? 0 : 0;
  const working = !!running || g.starting || g.resending;
  const atLatest = run?.id === latest?.id;

  useEffect(() => { if (!run || data || err) onLoaded(); }, [!run, data, err]);
  useEffect(() => {
    if (!run) return;
    let stale = false;
    api.getCheckGroupRun(projectId, run.id)
      .then(next => { if (!stale) { setData(next); onShown(next); setErr(null); } })
      .catch(e => { if (!stale) setErr(serverMessage(e)); });
    return () => { stale = true; };
  }, [projectId, version]);

  const shown = data && run && data.id === run.id ? data : null;
  const total = shown ? shown.rows.length + shown.amp_rows.length : 0;
  const answered = shown ? shown.checked + shown.amp_checked : 0;
  return (
    <section className={PANEL}>
      <div className={BAR}>
        <h3 className="text-base font-semibold tracking-tight">{x.results}</h3>
        {answered > 0 && <CountBadge n={total} />}
        <div className="ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2 text-xs">
          {run && (g.runs.length > 1 ? (
            <RunPicker runs={g.runs} run={run} latest={latest} onPick={setPicked} />
          ) : <span className="tabular-nums">{x.checkOf} {shortWhen(run.started_at)}</span>)}
          <Button
            size="sm"
            variant={rest ? "primary" : "ghost"}
            title={typeof off === "string" ? off : rest ? x.checkRestHint : x.checkNowHint}
            disabled={!!off || working}
            onClick={() => {
              // Both are about the latest check, so that is the one to look at.
              if (rest) { setPicked(null); onRest(); }
              else if (window.confirm(x.checkNowConfirm(checkedCount(g.domains, g.money_only), upTo))) { setPicked(null); onCheck(); }
            }}
          >
            {rest ? x.checkRest(rest) : x.checkNow}
          </Button>
        </div>
      </div>
      <div className="space-y-3 p-4">
        {working && (
          <p className={`flex items-center gap-1.5 ${HINT}`}>
            <Icon name="refresh" className="h-3 w-3 animate-spin" />
            {running ? (running.requests === 0 ? x.runningAmps : x.running(running.done, running.requests))
              : g.resending && latest ? x.resending(latest.done, latest.requests) : x.starting}
            {g.queued !== null && <> {t.tools.proxyChecker.queued(g.queued)}</>}
          </p>
        )}
        {err && <Callout tone="bad" icon="alert">{err}</Callout>}
        {!run && <p className={HINT}>{g.next_run ? x.notYet(shortWhen(g.next_run)) : x.notYetPaused}</p>}
        {shown && (
          <>
            {shown.finished_at && (shown.stopped || shown.failed > 0 || !!shown.unanswered) && !(atLatest && g.resending) && (
              <Callout tone="warn" icon="alert">
                {!!shown.unanswered && <p className="font-semibold">{x.noAnswer(shown.unanswered)}</p>}
                {(shown.stopped || shown.failed > 0) && (
                  <p>{shown.stopped ? x.stopped[shown.stopped](shown.done, shown.requests) : x.someFailed(shown.failed, shown.requests)}</p>
                )}
                {shown.error && <p className="break-words font-mono text-xs">{shown.error}</p>}
                {!!shown.unanswered && atLatest && (
                  <p className="tabular-nums">
                    {run?.retry_at ? `${x.retryAt(shortWhen(run.retry_at))} ` : run?.retried ? `${x.retriedOnce} ` : ""}
                    {x.restTakes(shown.rest_requests)}
                  </p>
                )}
              </Callout>
            )}
            {shown.money_only && shown.group_size !== null && (
              <p className={HINT}>{x.moneyOnlyRun(shown.domains.length, shown.group_size)}</p>
            )}
            <p className={HINT}>
              {answered > 0 && <>{x.checked(shown.checked, shown.asked, shown.amp_checked, shown.amp_asked)}{" "}</>}
              {answered > 0 && total === 0 && shown.finished_at && !shown.unanswered && (
                <strong className="text-emerald-700 dark:text-emerald-400">{x.allPass}{" "}</strong>
              )}
              {g.next_run && run?.id === latest?.id && x.next(shortWhen(g.next_run))}
            </p>
            {total > 0 && (
              <div className="space-y-6 border-l-2 border-violet-200 pl-4 dark:border-violet-900">
                {shown.rows.length > 0 && (
                  <div className="space-y-2.5">
                    <KindHeading n={shown.rows.length}>{t.tools.blocks.failingMain}</KindHeading>
                    <ByGeo rows={shown.rows} amp={false} />
                  </div>
                )}
                {shown.amp_rows.length > 0 && (
                  <div className="space-y-2.5">
                    <KindHeading n={shown.amp_rows.length}><Pill tone="info">AMP</Pill>{t.tools.blocks.failingAmp}</KindHeading>
                    <ByGeo rows={shown.amp_rows} amp />
                  </div>
                )}
              </div>
            )}
            {shown.amp_unknown.length > 0 && (
              <details className={HINT}>
                <summary className="cursor-pointer font-medium text-amber-800 dark:text-amber-300">
                  {x.ampUnknown(shown.amp_unknown.length)}
                </summary>
                <ul className="mt-1.5 space-y-1">
                  {shown.amp_unknown.slice(0, 50).map(u => (
                    <li key={u.domain}><span className="break-all font-mono">{u.domain}</span> — {reason(u.problem)}</li>
                  ))}
                </ul>
                <a href="#amp" className={`mt-1.5 inline-block ${LINK}`}>{x.ampUnknownLink}</a>
              </details>
            )}
          </>
        )}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* The groups                                                           */
/* ------------------------------------------------------------------ */

/** From this many domains on, the picker has a search and takes a pasted list. */
const MANY = 11;

/** Which of the group's domains bring traffic. Made for a hundred and more
 *  (user, 2026-12-13: "Is it scalable when 50 or 100 domains are entered?"):
 *  even columns in a box that scrolls, a search, and marking by a list. */
function MoneyPicker({ domains, money, onChange }: {
  domains: string[];
  money: Set<string>;
  onChange: (next: Set<string>) => void;
}) {
  const { t } = useT();
  const x = t.tools.groups;
  const [query, setQuery] = useState("");
  const [only, setOnly] = useState(false);
  const [list, setList] = useState<string | null>(null);
  const [pasted, setPasted] = useState<{ found: number; unknown: string[] } | null>(null);
  const many = domains.length >= MANY;
  const q = many ? query.trim().toLowerCase() : "";
  const onlyMoney = many && only;
  const marked = domains.filter(d => money.has(d)).length;
  const fitting = domains.filter(d => d.includes(q) && (!onlyMoney || money.has(d)));
  const { shown, more } = useFirstRows(fitting, 200);

  // With a search on, the two links are about what it found.
  const mark = (on: boolean) => {
    const next = new Set(money);
    for (const d of fitting) { if (on) next.add(d); else next.delete(d); }
    onChange(next);
  };
  const flip = (d: string) => {
    const next = new Set(money);
    if (!next.delete(d)) next.add(d);
    onChange(next);
  };
  const usePasted = () => {
    const r = markPasted(domains, list ?? "");
    onChange(new Set([...money, ...r.found]));
    setPasted({ found: r.found.length, unknown: r.unknown });
    setList(null);
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-medium">{x.markMoney}</span>
        <span className={`tabular-nums ${HINT}`}>{x.moneyCount(marked, domains.length)}</span>
        {fitting.length > 0 && (
          <>
            <button type="button" className={`text-xs ${LINK}`} onClick={() => mark(true)}>
              {q ? x.markFound(fitting.length) : x.markAll}
            </button>
            <button type="button" className={`text-xs ${LINK}`} onClick={() => mark(false)}>
              {q ? x.unmarkFound(fitting.length) : x.markNone}
            </button>
          </>
        )}
      </div>
      <p className={HINT}>{x.moneyHint}</p>
      {many && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={x.moneySearch}
            aria-label={x.moneySearch}
            spellCheck={false}
            className={`${inputClass} !w-60 !py-1 !text-xs`}
          />
          <FilterChip selected={only} onClick={() => setOnly(v => !v)} count={marked}>{x.onlyMoney}</FilterChip>
          {list === null && (
            <Button size="sm" onClick={() => { setList(""); setPasted(null); }}>{x.markByList}</Button>
          )}
        </div>
      )}
      {many && list !== null && (
        <div className="max-w-xl space-y-2 rounded-lg border border-slate-300 p-3 dark:border-slate-700">
          <label className="block space-y-1">
            <span className={`block ${HINT}`}>{x.listHint}</span>
            <textarea
              autoFocus
              value={list}
              onChange={e => setList(e.target.value)}
              rows={5}
              spellCheck={false}
              placeholder={"example.com\nexample.org"}
              className={`${inputClass} font-mono`}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="primary" disabled={!list.trim()} onClick={usePasted}>{x.markListed}</Button>
            <Button size="sm" onClick={() => setList(null)}>{t.common.cancel}</Button>
          </div>
        </div>
      )}
      {many && pasted && (
        <p role="status" className="text-xs">
          <span className="font-medium">{x.listMarked(pasted.found)}</span>{" "}
          {pasted.unknown.length > 0 && (
            <span className="text-amber-800 dark:text-amber-300">
              {x.listUnknown(pasted.unknown.length)}{" "}
              <span className="break-all font-mono">{pasted.unknown.slice(0, 10).join(", ")}{pasted.unknown.length > 10 && "…"}</span>
            </span>
          )}
        </p>
      )}
      {fitting.length === 0 ? <p className={HINT}>{q ? x.moneyNotFound : x.noneMarked}</p> : (
        <div className={many ? "max-h-80 overflow-y-auto rounded-lg border border-slate-200 p-2 dark:border-slate-800" : ""}>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,17rem),1fr))] gap-1.5">
            {shown.map(d => {
              const on = money.has(d);
              return (
                <button
                  key={d}
                  type="button"
                  aria-pressed={on}
                  onClick={() => flip(d)}
                  className={`flex min-w-0 items-center gap-2 rounded-lg border px-2 py-1.5 text-left font-mono text-xs transition focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 ${on
                    ? `border-red-400 font-bold dark:border-transparent ${MONEY}`
                    : "border-slate-300 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"}`}
                >
                  <span
                    aria-hidden
                    className={`grid h-3.5 w-3.5 shrink-0 place-items-center rounded-sm border ${on
                      ? "border-red-500 bg-red-500 text-white dark:text-slate-950"
                      : "border-slate-400 dark:border-slate-600"}`}
                  >
                    {on && <Icon name="check" className="h-3 w-3" />}
                  </span>
                  <span className="min-w-0 break-all">{d}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
      {more}
    </div>
  );
}

function GroupForm({ data, group, onSave, onClose }: {
  data: CheckGroups;
  /** null = a new one. */
  group: CheckGroup | null;
  onSave: (body: CheckGroupIn) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useT();
  const x = t.tools.groups;
  const [name, setName] = useState(group?.name ?? "");
  const [text, setText] = useState(group?.domains.map(d => d.domain).join("\n") ?? "");
  const [money, setMoney] = useState<Set<string>>(() => new Set(group?.domains.filter(d => d.money).map(d => d.domain)));
  const [moneyOnly, setMoneyOnly] = useState(group?.money_only ?? false);
  // Whose user agent: Google's unless chosen (user, 2026-12-17).
  const [engine, setEngine] = useState(group?.engine ?? "google");
  const [geos, setGeos] = useState<string[]>(group?.geos ?? (data.project_geos.length === 1 ? data.project_geos : []));
  const [hours, setHours] = useState(String(group?.hours ?? 24));
  const [own, setOwn] = useState(group ? !USUAL_HOURS.includes(group.hours) : false);
  const [since, setSince] = useState(() => {
    if (group) return toLocalInput(serverTime(group.since) ?? new Date());
    const hour = new Date();
    hour.setHours(hour.getHours() + 1, 0, 0, 0);
    return toLocalInput(hour);
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const { domains, rejected } = useMemo(() => pastedDomains(text), [text]);
  const marked = domains.filter(d => money.has(d)).length;
  const sent = moneyOnly && marked > 0 ? marked : domains.length;
  // One of the group's GEOs may have left the project since.
  const offered = [...data.project_geos, ...(group?.geos ?? []).filter(g => !data.project_geos.includes(g))];
  const h = Number(hours);
  const hoursOk = Number.isInteger(h) && h >= data.hours_range[0] && h <= data.hours_range[1];
  const first = new Date(since);
  const missing = !name.trim() ? x.needName
    : domains.length === 0 ? x.needDomains
      : domains.length > data.max_domains ? x.tooMany(data.max_domains)
        : geos.length === 0 ? x.needGeo
          : !hoursOk ? x.needHours(data.hours_range[0], data.hours_range[1])
            : Number.isNaN(first.getTime()) ? x.needSince : null;

  async function save() {
    setBusy(true); setErr(null);
    try {
      await onSave({
        name, geos, hours: h, since: first.toISOString(), domains: domains.map(d => ({ domain: d, money: money.has(d) })),
        money_only: moneyOnly && marked > 0, engine,
      });
      onClose();
    } catch (e) {
      setErr(serverMessage(e));
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5 rounded-xl border border-slate-300 p-4 dark:border-slate-700">
      <div className="font-semibold">{group ? x.editTitle(group.name) : x.newTitle}</div>
      <label className="block space-y-1">
        <span className="block text-sm font-medium">{x.name}</span>
        <input
          value={name}
          maxLength={120}
          onChange={e => setName(e.target.value)}
          placeholder={x.namePlaceholder}
          className={`${inputClass} max-w-md`}
        />
      </label>

      <div className="space-y-1.5">
        <label className="block space-y-1">
          <span className="block text-sm font-medium">{x.domains}</span>
          <textarea
            value={text}
            onChange={e => setText(e.target.value)}
            rows={6}
            spellCheck={false}
            placeholder={"example.com\nexample.org"}
            className={`${inputClass} font-mono`}
          />
        </label>
        <p className={HINT}>{x.domainsHint}</p>
        {rejected.length > 0 && (
          <p className="text-xs text-amber-800 dark:text-amber-300">
            {x.rejected(rejected.length)} <span className="break-all font-mono">{rejected.slice(0, 10).join(", ")}</span>
          </p>
        )}
      </div>

      {domains.length > 0 && (
        <MoneyPicker domains={domains} money={money} onChange={setMoney} />
      )}
      {/* User, 2026-12-15: "choosing at least one domain as money, the checkbox
          appears which allows the user to send only money domains". */}
      {marked > 0 && (
        <div className="space-y-1">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input type="checkbox" checked={moneyOnly} onChange={e => setMoneyOnly(e.target.checked)} />
            {x.moneyOnly}
          </label>
          <p className={HINT}>{moneyOnly ? x.moneyOnlyOn(marked, domains.length) : x.moneyOnlyHint}</p>
        </div>
      )}

      <div className="space-y-1">
        <UaSelect value={engine} onChange={setEngine} />
      </div>

      <div className="space-y-1">
        <span className="block text-sm font-medium">GEO</span>
        {offered.length === 0 ? (
          <p className={HINT}>{x.noGeos} <a href="#project-geos" className={LINK}>{x.noGeosLink}</a></p>
        ) : (
          <div className="flex flex-wrap gap-1.5">
            {offered.map(g => (
              <FilterChip
                key={g}
                selected={geos.includes(g)}
                onClick={() => setGeos(geos.includes(g) ? geos.filter(o => o !== g) : [...geos, g])}
              >
                {g}
              </FilterChip>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-start gap-x-8 gap-y-3">
        <div className="space-y-1">
          <span className="block text-sm font-medium">{x.howOften}</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {USUAL_HOURS.map(n => (
              <FilterChip key={n} selected={!own && h === n} onClick={() => { setOwn(false); setHours(String(n)); }}>
                {x.every(n)}
              </FilterChip>
            ))}
            <FilterChip selected={own} onClick={() => setOwn(true)}>{x.ownInterval}</FilterChip>
            {own && (
              <label className="flex items-center gap-1.5 text-sm">
                <input
                  type="number"
                  min={data.hours_range[0]}
                  max={data.hours_range[1]}
                  value={hours}
                  aria-label={x.ownHours}
                  onChange={e => setHours(e.target.value)}
                  className={`${inputClass} !w-24`}
                />
                {x.hoursWord}
              </label>
            )}
          </div>
        </div>
        <label className="space-y-1">
          <span className="block text-sm font-medium">{x.firstCheck}</span>
          <input
            type="datetime-local"
            value={since}
            onChange={e => setSince(e.target.value)}
            className={`${inputClass} !w-56 dark:[color-scheme:dark]`}
          />
        </label>
      </div>

      {!missing && (
        <p className="text-sm text-slate-700 dark:text-slate-300">
          {x.summary(x.every(h), shortWhen(nextCheck(first, h, new Date())))}{" "}
          <strong>{x.upTo(requestsPerCheck(sent, geos.length, data.per_request))}</strong>{" "}
          <span className={HINT}>{x.upToHint(data.per_request)}</span>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" size="sm" disabled={busy || !!missing} onClick={save}>{t.common.save}</Button>
        <Button size="sm" disabled={busy} onClick={onClose}>{t.common.cancel}</Button>
        {missing && <span className={HINT}>{missing}</span>}
      </div>
      {err && <Callout tone="bad" icon="alert">{err}</Callout>}
    </div>
  );
}

type OnAmps = (amps: Record<string, string | null>) => Promise<void>;

/** The sites that did not open, each with the reason and what to send to its
 *  developer (user: "so the user can go to the dev and tell about the case"). */
function Problems({ g, agent, onAmps }: { g: CheckGroup; agent: string; onAmps: OnAmps }) {
  const { t } = useT();
  const x = t.tools.groups;
  const reason = useReason();
  const list = g.domains.filter(d => d.amp?.problem);
  const { shown, more } = useFirstRows(list);
  // One Save for all the fields. Until then what is typed is kept in the browser.
  const [drafts, setDrafts] = useState<AmpDrafts>(() => readDrafts(g.id));
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const { amps, wrong } = changedAmps(list, drafts);
  const unsaved = Object.keys(amps).length;
  const put = (next: AmpDrafts) => { setDrafts(next); keepDrafts(g.id, next); };
  async function save() {
    if (wrong.length) { setErr(x.wrongAmps(wrong.join(", "))); return; }
    setSaving(true); setErr(null);
    try { await onAmps(amps); put({}); } catch (e) { setErr(serverMessage(e)); } finally { setSaving(false); }
  }
  if (list.length === 0) return null;
  const formId = `amps-${g.id}`;
  const report = (p: AmpProblem, at: string | undefined) => {
    const facts = problemFacts(p);
    return [
      x.reportLead,
      p.url && `URL: ${p.url}`,
      `${x.reportAnswer}: ${facts.answer}`,
      facts.served,
      p.status !== undefined && p.detail,
      at && `${x.reportWhen}: ${at.replace("T", " ")} UTC`,
      `User-Agent: ${agent}`,
    ].filter(Boolean).join("\n");
  };
  return (
    <div id="amp" className="scroll-mt-20 space-y-2 rounded-lg border-l-4 border-amber-400 bg-amber-50 px-3 py-2.5 dark:bg-amber-950/30">
      <p className="text-sm font-medium text-amber-900 dark:text-amber-200">{x.problemsTitle(list.length)}</p>
      <p className={HINT}>{x.problemsHelp}</p>
      <ul className="divide-y divide-amber-200 dark:divide-amber-900/60">
        {shown.map(d => {
          const p = d.amp!.problem!;
          return (
            <li key={d.domain} className="flex flex-wrap items-start gap-x-4 gap-y-1.5 py-2">
              <div className="min-w-0 flex-1 basis-64">
                <div className="break-all font-mono text-xs font-semibold">{d.domain}</div>
                <div className="text-sm">{reason(p)}</div>
                {d.amp!.at && <div className={`tabular-nums ${HINT}`}>{x.triedAt(shortWhen(d.amp!.at))}</div>}
                <CopyButton text={report(p, d.amp!.at)} label={x.copyForDev} />
              </div>
              <div className="w-full space-y-1 sm:w-72">
                <input
                  form={formId}
                  value={drafts[d.domain] ?? d.manual ?? ""}
                  onChange={e => { setErr(null); put({ ...drafts, [d.domain]: e.target.value }); }}
                  disabled={saving}
                  placeholder={x.manualPlaceholder}
                  aria-label={x.manualLabel(d.domain)}
                  aria-invalid={(err !== null && wrong.includes(d.domain)) || undefined}
                  spellCheck={false}
                  className={`${inputClass} !py-1 font-mono !text-xs aria-[invalid]:!border-red-500`}
                />
                <p className={HINT}>
                  {d.domain in amps ? x.manualUnsaved
                    : g.waiting.domains.includes(d.domain) ? x.manualWaiting
                    : d.amp!.source === "manual" ? x.manualUsed : x.manualNot}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
      {more}
      <form
        id={formId}
        onSubmit={e => { e.preventDefault(); save(); }}
        className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1.5 border-t border-amber-200 pt-2.5 dark:border-amber-900/60"
      >
        {err ? <span role="alert" className="text-xs text-red-700 dark:text-red-400">{err}</span>
          : unsaved > 0 && <span className={`tabular-nums ${HINT}`}>{x.unsavedAmps(unsaved)}</span>}
        <Button type="submit" size="sm" variant={unsaved ? "primary" : "ghost"} disabled={saving || !unsaved}>{t.common.save}</Button>
      </form>
    </div>
  );
}

/** How one domain did in the check, by GEO: what is wrong first. */
function VerdictText({ v, running }: { v: Verdict; running: boolean }) {
  const { t } = useT();
  const x = t.tools.groups;
  // Passed in every GEO needs no list of them.
  const everywhere = v.failed.length === 0 && v.silent.length === 0;
  const line = (icon: "check" | "cross" | "dash", tone: string, word: string, geos: string[]) => (
    <div className={`flex items-start gap-1.5 text-xs ${tone}`}>
      <Icon name={icon} className="mt-0.5 h-3 w-3 shrink-0" />
      <span><span className="font-semibold">{word}</span>{geos.length > 0 && <>: <span className="font-mono">{geos.join(", ")}</span></>}</span>
    </div>
  );
  return (
    <div className="space-y-0.5">
      {v.failed.length > 0 && line("cross", "text-red-700 dark:text-red-400", x.verdict.failed, v.failed)}
      {v.silent.length > 0 && line("dash", "text-amber-800 dark:text-amber-300", running ? x.verdict.waiting : x.verdict.silent, v.silent)}
      {v.passed.length > 0 && line("check", "text-emerald-700 dark:text-emerald-400", x.verdict.passed, everywhere ? [] : v.passed)}
    </div>
  );
}

const WORST = ["failed", "silent", "passed"] as const;

/** Every domain of the group with its AMP domain and how both did in the check
 *  shown above: the results name only what did not pass, and a domain that did,
 *  or got no answer, could not be looked up (user, 2026-12-14). */
function Domains({ g, result, onForget }: {
  g: CheckGroup;
  result: CheckGroupResult | null;
  /** Take the AMP domain entered by hand away. */
  onForget: (domain: string) => void;
}) {
  const { t } = useT();
  const x = t.tools.groups;
  const [query, setQuery] = useState("");
  const [only, setOnly] = useState<(typeof WORST)[number] | null>(null);
  const statuses = useMemo(() => (result ? domainStatuses(result) : null), [result]);
  const many = g.domains.length >= MANY;
  const q = many ? query.trim().toLowerCase() : "";
  const found = g.domains.filter(d => d.domain.includes(q) || d.amp?.hosts.some(h => h.includes(q)));
  const worst = (d: CheckGroupDomain) => statuses?.get(d.domain)?.worst;
  const rows = many && only && statuses ? found.filter(d => worst(d) === only) : found;
  const { shown, more } = useFirstRows(rows);
  const running = result?.finished_at === null;
  return (
    <div className="space-y-3">
      {many && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={x.moneySearch}
            aria-label={x.moneySearch}
            spellCheck={false}
            className={`${inputClass} !w-60 !py-1 !text-xs`}
          />
          {statuses && WORST.map(w => (
            <FilterChip key={w} selected={only === w} onClick={() => setOnly(only === w ? null : w)} count={found.filter(d => worst(d) === w).length}>
              {w === "silent" && running ? x.verdict.waiting : x.verdict[w]}
            </FilterChip>
          ))}
        </div>
      )}
      {result && <p className={HINT}>{x.statusesOf(shortWhen(result.started_at))}</p>}
      {rows.length === 0 ? <p className={HINT}>{x.noneFound}</p> : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
          <table className={`w-full text-sm ${statuses ? "min-w-[880px]" : "min-w-[560px]"}`}>
            <thead className={THEAD}>
              <tr>
                <th className={TH}>{t.tools.blocks.col.domain}</th>
                {statuses && <th className={TH}>{x.statusCol}</th>}
                <th className={TH}>{t.tools.blocks.col.ampDomain}</th>
                {statuses && <th className={TH}>{x.ampStatusCol}</th>}
                <th className={TH}>{x.sourceCol}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {shown.map(d => {
                const s = statuses?.get(d.domain);
                return (
                  <tr key={d.domain}>
                    <td className={TD}>
                      <span className={`break-all font-mono text-xs ${d.money ? `rounded px-1.5 py-0.5 font-bold ${MONEY}` : ""}`}>{d.domain}</span>
                    </td>
                    {statuses && (
                      <td className={TD}>
                        {s ? <VerdictText v={s.main} running={running} /> : <span className={HINT}>{x.verdict.notAsked}</span>}
                      </td>
                    )}
                    <td className={`${TD} break-all font-mono text-xs`}>
                      {d.amp?.hosts.join(", ") || "—"}
                      {/* Entered while the site did not open; it does now, names
                          none, and is not in the list below to be changed. */}
                      {d.amp?.source === "manual" && !d.amp.problem && (
                        <button type="button" className={`ml-2 font-sans ${HINT} ${LINK}`} onClick={() => onForget(d.domain)}>{x.forgetAmp}</button>
                      )}
                    </td>
                    {statuses && (
                      <td className={`${TD} space-y-1.5`}>
                        {s?.amps.map(a => (
                          <div key={a.host}>
                            {/* Another one than today's: it has been replaced since. */}
                            {!d.amp?.hosts.includes(a.host) && <div className={`break-all font-mono ${HINT}`}>{a.host}</div>}
                            <VerdictText v={a.verdict} running={running} />
                          </div>
                        ))}
                        {!s?.amps.length && <span className={HINT}>{s ? x.verdict.noAmp : "—"}</span>}
                      </td>
                    )}
                    <td className={`${TD} ${HINT}`}>
                      {g.money_only && !d.money ? x.notChecked
                        : d.amp?.source === "failed" ? <a href="#amp" className={LINK}>{x.source.failed}</a>
                          : d.amp ? x.source[d.amp.source] : x.notLooked}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {more}
    </div>
  );
}

const fact = (children: ReactNode) => <span className="whitespace-nowrap">{children}</span>;

/** A group on the Overview: what it is, its last check and whether something
 *  needs a look. All of it opens the group's page. */
function GroupTile({ projectId, g }: { projectId: number; g: CheckGroup }) {
  const { t } = useT();
  const x = t.tools.groups;
  const outcome = useOutcome();
  const last = defaultRun(g.runs);
  const money = g.domains.filter(d => d.money).length;
  const unread = g.domains.filter(d => d.amp?.source === "failed").length;
  return (
    <Link
      href={groupHref(projectId, g.id)}
      className={`${PANEL} flex flex-col transition hover:border-violet-500 hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 dark:hover:border-violet-400`}
    >
      <span className={`${BAR} justify-between`}>
        <span className="min-w-0 break-words font-semibold tracking-tight">{g.name}</span>
        <Icon name="chevronRight" className="h-4 w-4 shrink-0 text-slate-500 dark:text-slate-400" />
      </span>
      <span className="flex flex-1 flex-col gap-2.5 p-4">
        <span className="flex flex-wrap items-center gap-1.5">
          {g.paused ? <Pill tone="neutral" icon="dash">{x.paused}</Pill> : <Pill tone="neutral" icon="clock">{x.every(g.hours)}</Pill>}
          {g.geos.map(geo => <span key={geo} className={GEO_TAG}>{geo}</span>)}
          <UaTag ua={g.engine} />
        </span>
        <span className={`flex flex-wrap gap-x-3 tabular-nums ${HINT}`}>
          {fact(x.domainCount(g.domains.length))}
          {money > 0 && fact(x.moneyOf(money))}
          {g.money_only && fact(x.onlyMoneySent)}
        </span>
        <span className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          {last ? <><Pill tone={outcome(last).tone}>{outcome(last).text}</Pill>{shortWhen(last.started_at)}</>
            : <span className={HINT}>{x.neverChecked}</span>}
        </span>
        {last?.retry_at && <span className="text-xs font-medium tabular-nums text-amber-800 dark:text-amber-300">{x.retryAt(shortWhen(last.retry_at))}</span>}
        {!!last?.blocked_money && (
          <span className="flex items-center gap-1.5 text-xs font-semibold text-red-700 dark:text-red-400">
            <Icon name="alert" className="h-3.5 w-3.5 shrink-0" />{x.runMoney(last.blocked_money)}
          </span>
        )}
        {g.next_run && <span className={`tabular-nums ${HINT}`}>{x.next(shortWhen(g.next_run))}</span>}
        {unread > 0 && (
          <span className="text-xs font-medium text-amber-800 dark:text-amber-300">{x.ampNotRead(unread)}</span>
        )}
      </span>
    </Link>
  );
}

/** A group's own page. */
export function CheckGroupPage({ projectId, groupId }: { projectId: number; groupId: number }) {
  const { t } = useT();
  const x = t.tools.groups;
  const p = t.tools.project;
  const router = useRouter();
  const groups = useCheckGroups(projectId);
  const [project, setProject] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const data = groups.data;
  const g = data?.groups.find(o => o.id === groupId);
  const back = `/projects/${projectId}#check-groups`;
  useEffect(() => { api.getProject(projectId).then(o => setProject(o.name)).catch(() => {}); }, [projectId]);
  const [loaded, setLoaded] = useState(false);
  const [result, setResult] = useState<CheckGroupResult | null>(null);
  useHash("amp", loaded);

  async function act(what: () => Promise<unknown>) {
    setBusy(true); setErr(null);
    try { await what(); } catch (e) { setErr(serverMessage(e)); } finally { setBusy(false); }
  }
  const onAmps: OnAmps = async amps => groups.setData(await api.setCheckGroupAmps(projectId, groupId, amps));
  const catchUp = (what: "entered" | "look" | "rest") =>
    act(async () => groups.setData(await api.catchUpCheckGroup(projectId, groupId, what)));
  const waiting = g?.waiting.domains.length ?? 0;
  const wasChecked = !!g?.runs.some(r => r.finished_at !== null);
  const money = g?.domains.filter(d => d.money).length ?? 0;

  return (
    <div className="space-y-8">
      <div className="space-y-2">
        {/* A plain link: the project page reads its tab off the address. */}
        <a href={back} className="inline-flex items-center gap-1 text-sm underline underline-offset-2">
          ← {project ? `${project}: ${x.title}` : x.title}
        </a>
        {g && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="break-words text-xl font-semibold tracking-tight">{g.name}</h1>
              {g.paused ? <Pill tone="neutral" icon="dash">{x.paused}</Pill> : <Pill tone="good" icon="clock">{x.every(g.hours)}</Pill>}
              {g.geos.map(geo => <span key={geo} className={GEO_TAG}>{geo}</span>)}
              <UaTag ua={g.engine} />
              <div className="ml-auto flex flex-wrap gap-1.5">
                <Button size="sm" disabled={busy || editing} onClick={() => setEditing(true)}>{x.edit}</Button>
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() => act(async () => groups.setData(await api.pauseCheckGroup(projectId, g.id, !g.paused)))}
                >
                  {g.paused ? x.resume : x.pause}
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  disabled={busy}
                  onClick={() => {
                    if (window.confirm(x.deleteConfirm(g.name))) {
                      act(async () => { await api.deleteCheckGroup(projectId, g.id); keepDrafts(g.id, {}); router.push(back); });
                    }
                  }}
                >
                  {t.common.delete}
                </Button>
              </div>
            </div>
            <div className={`flex flex-wrap gap-x-4 gap-y-1 tabular-nums ${HINT}`}>
              {fact(x.domainCount(g.domains.length))}
              {money > 0 && fact(<span className="font-semibold text-red-600 dark:text-red-400">{x.moneyOf(money)}</span>)}
              {g.money_only && fact(x.onlyMoneySent)}
              {fact(x.upTo(requestsPerCheck(checkedCount(g.domains, g.money_only), g.geos.length, data!.per_request)))}
              {g.next_run && fact(x.next(shortWhen(g.next_run)))}
            </div>
          </>
        )}
      </div>
      {(err || groups.err) && <Callout tone="bad" icon="alert">{err ?? groups.err}</Callout>}
      {!data && !groups.err && <div className="text-sm text-slate-600 dark:text-slate-400">{t.common.loading}</div>}
      {data && !g && <Callout tone="info" icon="alert">{x.notFound}</Callout>}
      {data?.made_up && <Callout tone="info" icon="alert">{x.madeUp}</Callout>}
      {data && !data.connected && (
        <p className={HINT}>
          {p.notConnected} <Link href="/settings#tools" className={LINK}>{p.connectLink}</Link>
        </p>
      )}
      {data && g && (
        <>
          {editing && (
            <GroupForm
              data={data}
              group={g}
              // Read again at once: new domains' AMP domains are then being looked up.
              onSave={async body => { groups.setData(await api.saveCheckGroup(projectId, g.id, body)); groups.reload(); }}
              onClose={() => setEditing(false)}
            />
          )}
          <GroupResult
            projectId={projectId}
            g={g}
            upTo={requestsPerCheck(checkedCount(g.domains, g.money_only), g.geos.length, data.per_request)}
            off={data.made_up ? x.manualDemo : !data.connected ? p.notConnected : busy || g.catching_up}
            onCheck={() => act(async () => groups.setData(await api.checkGroupNow(projectId, g.id)))}
            onRest={() => catchUp("rest")}
            onShown={setResult}
            onLoaded={() => setLoaded(true)}
          />
          <section className={PANEL}>
            <div className={BAR}>
              <h3 className="text-base font-semibold tracking-tight">{x.domainsTitle}</h3>
              <CountBadge n={g.domains.length} />
              <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                {g.looking || g.catching_up ? (
                  <span className={`flex items-center gap-1.5 ${HINT}`}>
                    <Icon name="refresh" className="h-3 w-3 animate-spin" />{g.looking ? x.looking : x.retrying}
                  </span>
                ) : (
                  <>
                    {g.amps_at && <span className={HINT}>{x.lookedAt(shortWhen(g.amps_at))}</span>}
                    <Button size="sm" title={data.made_up ? x.madeUp : x.retryHelp} disabled={busy || data.made_up || g.resending} onClick={() => catchUp("look")}>
                      {x.retry}
                    </Button>
                  </>
                )}
              </div>
            </div>
            {/* The table first, the sites that did not open well below it (user, 2026-12-14). */}
            <div className="space-y-10 p-4">
              <Domains g={g} result={result} onForget={domain => act(() => onAmps({ [domain]: null }))} />
              <Problems key={g.id} g={g} agent={data.user_agent} onAmps={onAmps} />
              {/* All that were entered, in as few requests as they take (user,
                  2026-12-14: "not to flood it with dozens of requests"). */}
              {(waiting > 0 || g.domains.some(d => d.amp?.problem)) && (
                <div className="!mt-4 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                  <Button
                    size="sm"
                    variant={waiting ? "primary" : "ghost"}
                    disabled={busy || !waiting || g.catching_up || g.resending || !data.connected || data.made_up}
                    onClick={() => catchUp("entered")}
                  >
                    {x.checkManual(waiting)}
                  </Button>
                  <span className={`tabular-nums ${HINT}`}>
                    {data.made_up ? x.manualDemo : !wasChecked ? x.manualFirst : waiting ? x.manualRequests(g.waiting.requests) : x.manualNothing}
                  </span>
                </div>
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
}

/** Right under Daily Checks: the groups, and adding one. */
export function CheckGroupsCard({ projectId, groups }: { projectId: number; groups: Groups }) {
  const { t } = useT();
  const x = t.tools.groups;
  const p = t.tools.project;
  const [adding, setAdding] = useState(false);
  const data = groups.data;
  useHash("check-groups", !!data);
  return (
    <section id="check-groups" className="scroll-mt-4">
      <Card
        accent="violet"
        title={<SectionTitle icon="clock" accent="violet" count={data?.groups.length || undefined}>{x.title}</SectionTitle>}
        actions={data && !adding && (
          <Button size="sm" variant="primary" onClick={() => setAdding(true)}>{x.add}</Button>
        )}
      >
        <div className="space-y-4">
          <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.help}</p>
          {groups.err && <Callout tone="bad" icon="alert">{groups.err}</Callout>}
          {data?.made_up && <Callout tone="info" icon="alert">{x.madeUp}</Callout>}
          {data && !data.connected && (
            <p className={HINT}>
              {p.notConnected} <Link href="/settings#tools" className={LINK}>{p.connectLink}</Link>
            </p>
          )}
          {data && adding && (
            <GroupForm
              data={data}
              group={null}
              onSave={async body => { groups.setData(await api.createCheckGroup(projectId, body)); groups.reload(); }}
              onClose={() => setAdding(false)}
            />
          )}
          {data && data.groups.length > 0 && (
            <div className="grid gap-5 pt-1 md:grid-cols-2 xl:grid-cols-3">
              {data.groups.map(g => <GroupTile key={g.id} projectId={projectId} g={g} />)}
            </div>
          )}
        </div>
      </Card>
    </section>
  );
}
