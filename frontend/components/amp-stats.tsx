"use client";
import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import {
  AmpStatAction, AmpStatLine, AmpStats, AmpStatsOn, AmpStatsSetting, AmpStatTrack, daySpan, hoursUntilCheck, inBestUnit,
} from "@/lib/amp-stats";
import { ampDay } from "@/lib/amp-period";
import { serverMessage } from "@/lib/project-trash";
import {
  Button, Callout, Card, Empty, FilterChip, FilterGroup, Pill, SectionTitle, StatTile, Switch, inputClass, serverTime,
} from "@/components/ui";
import { Icon } from "@/components/icons";
import { Tip } from "@/components/tip";
import { useFirstRows } from "@/components/first-rows";
import { UaSelect, localToUtcTime, utcToLocalTime } from "@/components/proxy-checker";

/**
 * AMP statistics (user, 2026-12-13): how soon AMP domains are blocked, how
 * long the replaced ones stay in the SERPs, and the ones being checked now.
 *
 * - Settings → Tools Connection: one switch for all projects, with the time,
 *   the interval (12 h, 24 h, a week, or one's own) and after how many checks
 *   an AMP domain that is never blocked is let go — and which projects it is
 *   for (user, 2026-12-14), each with its GEOs: the same choice as on the tab.
 * - The project's Stats tab: in which GEOs, and the three sections. Nothing
 *   of them while it is switched off.
 * - A page for one AMP domain's history (app/projects/[id]/amp-stats).
 *
 * What counts as blocked is the server's: backend/app/amp_stats.py.
 */

const TH = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";
const TD = "px-3 py-2 align-top";
const HINT = "text-xs text-slate-600 dark:text-slate-400";
const TABLE = "w-full text-sm";
const ROW = "border-t border-slate-100 dark:border-slate-800";
const CHIP = "inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs transition font-mono";
const CHIP_ON = "border-slate-900 bg-slate-900 font-medium text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900";
const CHIP_OFF = "border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-400 dark:hover:bg-slate-800";

/** Said after a decision, for the header's count. */
export const STATS_EVENT = "serp-monitor:amp-stats";

export function shortWhen(iso: string | null | undefined): string {
  return serverTime(iso)?.toLocaleString(undefined, {
    day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  }) ?? "—";
}

function useDuration() {
  const { t } = useT();
  return (hours: number | null | undefined) => {
    if (hours === null || hours === undefined) return "—";
    const { n, unit } = inBestUnit(hours);
    return unit === "hours" ? t.tools.ampStats.hoursShort(n) : t.tools.ampStats.daysShort(n);
  };
}

/* ------------------------------------------------------------------ */
/* Settings → Tools Connection                                          */
/* ------------------------------------------------------------------ */

const USUAL = [12, 24, 168];

export function AmpStatsSettings({ onError }: { onError: (msg: string | null) => void }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [data, setData] = useState<AmpStatsSetting | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [time, setTime] = useState("");
  const [hours, setHours] = useState("24");
  const [own, setOwn] = useState(false);
  const [periods, setPeriods] = useState("10");
  const [engine, setEngine] = useState("google");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  // Project → its GEOs, for the ones touched and not saved yet.
  const [picked, setPicked] = useState<Record<number, string[]>>({});

  function take(next: AmpStatsSetting) {
    setData(next);
    setPicked({});
    setEnabled(next.enabled);
    setTime(utcToLocalTime(next.time));
    setHours(String(next.hours));
    setOwn(!USUAL.includes(next.hours));
    setPeriods(String(next.periods));
    setEngine(next.engine ?? "google");
  }
  useEffect(() => {
    api.getAmpStatsSetting().then(take).catch(e => onError(e?.message ?? "Failed to load the AMP statistics settings"));
  }, []);
  if (!data) return null;

  const whole = (text: string, [lo, hi]: [number, number]) => {
    const n = Number(text);
    return Number.isInteger(n) && n >= lo && n <= hi ? n : null;
  };
  const h = whole(hours, data.hours_range);
  const p = whole(periods, data.periods_range);
  const timeOk = /^\d\d:\d\d$/.test(time);
  const same = (a: string[], b: string[]) => [...a].sort().join() === [...b].sort().join();
  const geosOf = (pr: AmpStatsSetting["projects"][number]) => picked[pr.id] ?? pr.geos;
  const changed = Object.fromEntries(data.projects.filter(pr => !same(geosOf(pr), pr.geos)).map(pr => [pr.id, geosOf(pr)]));
  const dirty = Object.keys(changed).length > 0 || enabled !== data.enabled || time !== utcToLocalTime(data.time) || h !== data.hours || p !== data.periods || engine !== data.engine;
  const wait = h === null || !timeOk ? null : hoursUntilCheck(localToUtcTime(time), data.rotator_times, h);
  const next = serverTime(data.next_run);

  async function save() {
    if (h === null || p === null) return;
    setBusy(true); setMsg(null); onError(null);
    try {
      take(await api.saveAmpStatsSetting({ enabled, time: localToUtcTime(time), hours: h, periods: p, engine, projects: changed }));
      setMsg(t.common.saved);
      window.dispatchEvent(new Event(STATS_EVENT));
    } catch (e: any) {
      onError(serverMessage(e));
    } finally { setBusy(false); }
  }
  const edit = <T,>(set: (v: T) => void) => (v: T) => { set(v); setMsg(null); };

  return (
    <Card
      title={<SectionTitle icon="activity">{x.title}</SectionTitle>}
      actions={data.enabled
        ? <Pill tone="good" icon="check">{x.on}</Pill>
        : <Pill tone="neutral" icon="dash">{x.off}</Pill>}
    >
      <div className="space-y-4">
        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.settingsHelp}</p>
        <label className="flex items-center gap-3 text-sm font-medium">
          <Switch checked={enabled} onChange={edit(setEnabled)} label={x.toggle} />
          {x.toggle}
        </label>

        <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
          <label className="space-y-1">
            <span className="block text-sm font-medium">{x.time}</span>
            <input type="time" value={time} onChange={e => edit(setTime)(e.target.value)} className={`${inputClass} !w-32`} />
          </label>
          <div className="space-y-1">
            <span className="block text-sm font-medium">{x.interval}</span>
            <div className="flex flex-wrap items-center gap-1.5">
              {USUAL.map(n => (
                <FilterChip
                  key={n}
                  selected={!own && h === n}
                  onClick={() => { setOwn(false); edit(setHours)(String(n)); }}
                >
                  {x.every(n)}
                </FilterChip>
              ))}
              <FilterChip selected={own} onClick={() => { setOwn(true); setMsg(null); }}>{x.ownInterval}</FilterChip>
              {own && (
                <label className="flex items-center gap-1.5 text-sm">
                  <input
                    type="number"
                    min={data.hours_range[0]}
                    max={data.hours_range[1]}
                    value={hours}
                    aria-label={x.ownHours}
                    onChange={e => edit(setHours)(e.target.value)}
                    className={`${inputClass} !w-24`}
                  />
                  {x.hoursWord}
                </label>
              )}
            </div>
          </div>
          <label className="space-y-1">
            <span className="block text-sm font-medium">{x.limit}</span>
            <input
              type="number"
              min={data.periods_range[0]}
              max={data.periods_range[1]}
              value={periods}
              onChange={e => edit(setPeriods)(e.target.value)}
              className={`${inputClass} !w-24`}
            />
          </label>
          <div className="self-end pb-1">
            <UaSelect value={engine} onChange={edit(setEngine)} />
          </div>
        </div>
        {h === null && <Callout tone="warn" icon="alert">{x.badHours(...data.hours_range)}</Callout>}
        {p === null && <Callout tone="warn" icon="alert">{x.badPeriods(...data.periods_range)}</Callout>}
        {h !== null && p !== null && <p className={HINT}>{x.limitHint(p, inBestUnit(p * h))}</p>}
        {wait !== null && (
          <p className={wait > 6 ? "text-xs font-medium text-amber-700 dark:text-amber-400" : HINT}>
            {x.afterRotator(data.rotator_times.map(utcToLocalTime).join(", "), Math.round(wait * 10) / 10)}
            {wait > 6 && <> {x.afterRotatorLate}</>}
          </p>
        )}

        <div className="space-y-1.5">
          <div className="text-sm font-medium">{x.whichProjects}</div>
          <p className={HINT}>{x.whichHint}</p>
          <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
            {data.projects.map(pr => {
              const geos = geosOf(pr);
              const on = geos.length > 0;
              const pick = (next: string[]) => { setPicked({ ...picked, [pr.id]: next }); setMsg(null); };
              const why = !pr.has_rotator ? x.pickNoRotator : pr.project_geos.length === 0 ? x.pickNoGeos : null;
              return (
                <li key={pr.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2">
                  {why && !on ? <span className="w-11 shrink-0 text-center text-slate-400">—</span> : (
                    // Switched back on, it has the GEOs it had.
                    <Switch
                      checked={on}
                      onChange={next => pick(next ? (pr.geos.length ? pr.geos : pr.project_geos) : [])}
                      label={x.pickProject(pr.name)}
                    />
                  )}
                  <a href={`/projects/${pr.id}#stats`} className="min-w-0 flex-1 basis-40 break-words text-sm underline underline-offset-2">{pr.name}</a>
                  {why && <span className={HINT}>{why}</span>}
                  {on && (
                    <span className="flex flex-wrap gap-1.5">
                      {pr.project_geos.map(geo => {
                        const has = geos.includes(geo);
                        return (
                          <button
                            key={geo}
                            type="button"
                            aria-pressed={has}
                            onClick={() => pick(has ? geos.filter(c => c !== geo) : [...geos, geo])}
                            className={`${CHIP} ${has ? CHIP_ON : CHIP_OFF}`}
                          >
                            {geo}
                          </button>
                        );
                      })}
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
          {enabled && data.projects.every(pr => geosOf(pr).length === 0) && (
            <Callout tone="warn" icon="alert">{x.pickNone}</Callout>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary" size="sm" disabled={busy || !dirty || !timeOk || h === null || p === null} onClick={save}>
            {t.common.save}
          </Button>
          {msg && <span className="text-sm text-slate-700 dark:text-slate-300">{msg}</span>}
          {data.enabled && !dirty && next && <span className={HINT}>{x.nextRun(next.toLocaleString())}</span>}
        </div>
        {data.enabled && !data.connected && <Callout tone="warn" icon="alert">{x.notConnected}</Callout>}

      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ */
/* The project's Stats tab                                              */
/* ------------------------------------------------------------------ */

type View = "active" | "blocked" | "survived" | "dismissed";

export function ProjectAmpStats({ projectId, active, reloadKey = 0 }: {
  projectId: number;
  /** Whether the tab is open: read then, not on every visit to the project. */
  active: boolean;
  /** Bumped when the project's GEOs or uploads changed. */
  reloadKey?: number;
}) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [data, setData] = useState<AmpStats | null>(null);
  const [geo, setGeo] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.getAmpStats(projectId, geo));
      setErr(null);
    } catch (e) { setErr(serverMessage(e)); }
  }, [projectId, geo]);
  useEffect(() => { if (active) load(); }, [active, load, reloadKey]);
  // While a check is being made its answers come in one by one.
  const busy = data?.enabled === true && data.running;
  useEffect(() => {
    if (!active || !busy) return;
    const timer = setInterval(() => { if (!document.hidden) load(); }, 10_000);
    return () => clearInterval(timer);
  }, [active, busy, load]);

  if (!data) {
    return err
      ? <Callout tone="bad" icon="alert">{err}</Callout>
      : <div className="text-sm text-slate-600 dark:text-slate-400">{t.common.loading}</div>;
  }
  if (!data.enabled) {
    return (
      <Callout tone="info" icon="info" title={x.offTitle}>
        <p>{x.offText}</p>
        <Link href="/settings#tools" className="underline underline-offset-2">{x.openSettings}</Link>
      </Callout>
    );
  }
  return (
    <>
      {err && <Callout tone="bad" icon="alert">{err}</Callout>}
      <Where data={data} projectId={projectId} onSaved={next => { setGeo(null); setData(next); window.dispatchEvent(new Event(STATS_EVENT)); }} />
      {data.data_geos.length > 1 && (
        <FilterGroup label="GEO">
          <FilterChip selected={geo === null} onClick={() => setGeo(null)}>{x.allGeos}</FilterChip>
          {data.data_geos.map(g => (
            <FilterChip key={g} selected={geo === g} onClick={() => setGeo(g)}>{g}</FilterChip>
          ))}
        </FilterGroup>
      )}
      <SpeedCard data={data} />
      <KeptCard data={data} />
      <TracksCard data={data} projectId={projectId} onChanged={load} />
    </>
  );
}

/** When the checks run, what needs a look, and in which GEOs. */
function Where({ data, projectId, onSaved }: {
  data: AmpStatsOn; projectId: number; onSaved: (next: AmpStats) => void;
}) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [chosen, setChosen] = useState<string[]>(data.geos);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const saved = data.geos.join();
  useEffect(() => { setChosen(saved ? saved.split(",") : []); }, [saved]);
  const dirty = [...chosen].sort().join() !== [...data.geos].sort().join();
  const next = serverTime(data.next_run);
  const retry = serverTime(data.next_retry);
  const missed = data.tracks.filter(a => a.status === "checking" && a.missed_at && data.geos.includes(a.geo));

  async function save() {
    setBusy(true); setErr(null);
    try { onSaved(await api.saveAmpStatsGeos(projectId, chosen)); }
    catch (e) { setErr(serverMessage(e)); }
    finally { setBusy(false); }
  }

  return (
    <Card
      title={<SectionTitle icon="activity">{x.title}</SectionTitle>}
      actions={<Pill tone="good" icon="clock">{x.every(data.hours)}</Pill>}
    >
      <div className="space-y-4">
        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.help(data.periods_limit)}</p>
        {data.counts.paused > 0 && (
          <Callout tone="warn" icon="alert" title={x.pausedTitle(data.counts.paused)}>{x.pausedText}</Callout>
        )}
        {missed.length > 0 && (
          <Callout tone="bad" icon="alert" title={x.missedTitle(missed.length)}>
            <p>{x.missedText(shortWhen(missed[0].missed_at))}</p>
            {missed[0].last_error && <p className="break-words font-mono text-xs">{missed[0].last_error}</p>}
          </Callout>
        )}
        {!data.has_rotator && <Callout tone="warn" icon="alert">{x.noRotator}</Callout>}
        {!data.connected && <Callout tone="warn" icon="alert">{x.notConnected}</Callout>}

        <div className="space-y-2">
          <div className="text-sm font-medium">{x.geosTitle}</div>
          {data.project_geos.length === 0 ? (
            <p className={HINT}>{t.tools.direct.geosNone}</p>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {data.project_geos.map(g => {
                const on = chosen.includes(g);
                return (
                  <button
                    key={g}
                    type="button"
                    aria-pressed={on}
                    onClick={() => setChosen(on ? chosen.filter(c => c !== g) : [...chosen, g])}
                    className={`${CHIP} ${on ? CHIP_ON : CHIP_OFF}`}
                  >
                    {g}
                  </button>
                );
              })}
              <Button variant="primary" size="sm" className="ml-2" disabled={busy || !dirty} onClick={save}>{t.common.save}</Button>
            </div>
          )}
          <p className={data.geos.length === 0 && data.project_geos.length > 0
            ? "text-xs font-medium text-amber-700 dark:text-amber-400" : HINT}>
            {data.geos.length === 0 ? x.noGeos : x.geosHint}
          </p>
          {err && <Callout tone="bad" icon="alert">{err}</Callout>}
        </div>

        <p className={HINT}>
          {data.running && data.due > 0 ? <>{x.runningNow(data.due)}{data.queued !== null && <> {t.tools.proxyChecker.queued(data.queued)}</>}</>
            : data.due > 0 && retry ? x.retryAt(data.due, retry.toLocaleString())
              : next && x.nextRun(next.toLocaleString())}
        </p>
      </div>
    </Card>
  );
}

/** 1. How soon they are blocked: over all, and by main domain. */
function SpeedCard({ data }: { data: AmpStatsOn }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const span = useDuration();
  const s = data.speed;
  const { shown, more } = useFirstRows(s.by_domain);
  const range = (r: AmpStatLine) => (r.blocked > 1 ? x.range(span(r.min_hours), span(r.max_hours)) : undefined);
  return (
    <Card title={<SectionTitle icon="shield">{x.speedTitle}</SectionTitle>}>
      <div className="space-y-4">
        <p className={HINT}>{x.speedHelp}</p>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label={x.avgTime} value={span(s.avg_hours)} icon="clock" hint={range(s)} />
          <StatTile label={x.blockedCount} value={s.blocked} icon="shield" hint={x.blockedCountHint} />
          <StatTile label={x.atFirst} value={s.at_first} icon="alert" tone={s.at_first > 0 ? "warn" : "neutral"} hint={x.atFirstHint} />
          <StatTile label={x.survived(data.periods_limit)} value={s.survived} icon="check" />
        </div>
        {s.by_domain.length === 0 ? <Empty>{x.speedEmpty}</Empty> : (
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>{x.mainDomain}</th><th className={TH}>{x.avgTime}</th>
                  <th className={TH}>{x.blockedCount}</th><th className={TH}>{x.atFirst}</th>
                  <th className={TH}>{x.survivedShort}</th><th className={TH}>{x.checkingNow}</th>
                </tr>
              </thead>
              <tbody>
                {shown.map(r => (
                  <tr key={r.domain} className={ROW}>
                    <td className={`${TD} break-all font-mono text-xs`}>{r.domain}</td>
                    <td className={`${TD} tabular-nums`}>
                      <span className="font-medium">{span(r.avg_hours)}</span>
                      {range(r) && <div className={HINT}>{range(r)}</div>}
                    </td>
                    {[r.blocked, r.at_first, r.survived, r.checking].map((n, i) => (
                      <td key={i} className={`${TD} tabular-nums ${n === 0 ? "text-slate-400 dark:text-slate-600" : ""}`}>{n}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {more}
          </div>
        )}
      </div>
    </Card>
  );
}

/** 2. How long replaced AMP domains stay in the uploaded Google SERPs. */
function KeptCard({ data }: { data: AmpStatsOn }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const k = data.kept;
  const { shown, more } = useFirstRows(k.rows);
  const span = (least: number, most: number | null) => {
    const s = daySpan(least, most);
    return s.length === 1 ? x.daysShort(s[0]) : x.daysRange(s[0], s[1]);
  };
  const day = (d: string) => ampDay(`${d}T12:00:00`);
  return (
    <Card title={<SectionTitle icon="search">{x.keptTitle}</SectionTitle>}>
      <div className="space-y-4">
        <p className={HINT}>
          {x.keptHelp}{" "}
          {k.newest_upload && x.newestUpload(new Date(`${k.newest_upload}T00:00:00`).toLocaleDateString())}
        </p>
        {k.newest_upload === null ? <Empty>{x.noUploads}</Empty> : (
          <>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <StatTile
                label={x.avgKept} icon="clock"
                value={k.avg_days === null ? "—" : span(k.avg_days, k.avg_days_max)}
                hint={k.left > 0 ? (
                  <>
                    {x.keptOver(k.left, span(k.max_days ?? 0, k.max_days_max))}
                    <br />{k.exact === k.left ? x.keptAllExact : x.keptExact(k.exact, k.left)}
                  </>
                ) : undefined}
              />
              <StatTile label={x.stillThere} value={k.still} icon="search" tone={k.still > 0 ? "warn" : "neutral"} hint={x.stillThereHint} />
              <StatTile
                label={x.goneAtOnce} value={k.gone} icon="check"
                hint={k.gone_unsure > 0 ? x.goneUnsure(k.gone_unsure, k.gone_max ?? 0) : x.goneAtOnceHint}
              />
              <StatTile
                label={x.unseen} value={k.unseen} icon="alert" tone={k.unseen > 0 ? "warn" : "neutral"} hint={x.unseenHint}
              />
            </div>
            {k.rows.length === 0 ? <Empty>{x.keptEmpty}</Empty> : (
              <div className="overflow-x-auto">
                <table className={TABLE}>
                  <thead>
                    <tr>
                      <th className={TH}>{x.ampDomain}</th><th className={TH}>{x.mainDomain}</th><th className={TH}>GEO</th>
                      <th className={TH}>{x.replaced}</th><th className={TH}>{x.lastInSerp}</th><th className={TH}>{x.keptFor}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map(r => (
                      <tr key={`${r.geo} ${r.amp_domain}`} className={ROW}>
                        <td className={`${TD} break-all font-mono text-xs`}>{r.amp_domain}</td>
                        <td className={`${TD} break-all font-mono text-xs`}>{r.domain}</td>
                        <td className={`${TD} font-mono text-xs`}>{r.geo}</td>
                        <td className={`${TD} tabular-nums`}>{day(r.replaced)}</td>
                        <td className={`${TD} tabular-nums`}>
                          {day(r.last_seen)}
                          {r.next_upload && r.days_max !== r.days && <div className={HINT}>{x.nextUpload(day(r.next_upload))}</div>}
                        </td>
                        <td className={`${TD} tabular-nums`}>
                          {r.still
                            ? <Pill tone="warn" icon="clock">{x.stillFor(r.days)}</Pill>
                            : span(r.days, r.days_max)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {more}
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}

/** Where an AMP domain is: the pill of its status, or of the check it waits for. */
export function TrackState({ a, limit }: { a: AmpStatTrack; limit: number }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const span = useDuration();
  if (a.status === "paused") return <Pill tone="warn" icon="alert">{x.state.paused}</Pill>;
  if (a.status === "dismissed") return <Pill tone="neutral" icon="dash">{x.state.dismissed}</Pill>;
  if (a.status === "survived") return <Pill tone="good" icon="check">{x.survived(a.periods)}</Pill>;
  if (a.status === "blocked") {
    return (
      <div className="space-y-1">
        <Pill tone="bad" icon="cross">{a.at_first ? x.state.atFirst : x.state.blockedIn(span(a.hours))}</Pill>
        <div className={HINT}>
          {shortWhen(a.blocked_at)}{a.blocked_by === "user" && <> · {x.state.byUser}</>}
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-1">
      {a.stage === "regular"
        ? <Pill tone="info" icon="clock">{x.state.checking(a.periods, limit)}</Pill>
        : <Pill tone="warn" icon="clock">{a.stage === "recheck" ? x.state.recheck : x.state.confirm}</Pill>}
      {a.missed_at && <div className="text-xs font-medium text-red-700 dark:text-red-400">{x.state.missed(shortWhen(a.missed_at))}</div>}
    </div>
  );
}

/** The decisions that fit where it is. */
export function TrackActions({ a, projectId, onDone }: { a: AmpStatTrack; projectId: number; onDone: () => void }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const actions: AmpStatAction[] = a.status === "paused" ? ["continue", "block", "dismiss"]
    : a.status === "dismissed" ? ["restore"] : ["dismiss"];

  async function act(action: AmpStatAction) {
    setBusy(true); setErr(null);
    try {
      await api.decideAmpStat(projectId, a.id, action);
      window.dispatchEvent(new Event(STATS_EVENT));
      onDone();
    } catch (e) { setErr(serverMessage(e)); }
    finally { setBusy(false); }
  }
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap gap-1.5">
        {actions.map(action => (
          <Button
            key={action} size="sm" disabled={busy} title={x.actionHint[action]} onClick={() => act(action)}
            variant={action === "continue" ? "primary" : action === "block" ? "danger" : "ghost"}
          >
            {x.action[action]}
          </Button>
        ))}
      </div>
      {err && <div className="text-xs text-red-700 dark:text-red-400">{err}</div>}
    </div>
  );
}

/** 3. The AMP domains being checked — and, by the chips, the finished ones. */
function TracksCard({ data, projectId, onChanged }: { data: AmpStatsOn; projectId: number; onChanged: () => void }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [view, setView] = useState<View>("active");
  const c = data.counts;
  const views: [View, number][] = [
    ["active", c.paused + c.checking], ["blocked", c.blocked], ["survived", c.survived], ["dismissed", c.dismissed],
  ];
  // The ones waiting for a decision first, then those on their way to a block.
  const rows = useMemo(() => {
    if (view !== "active") return data.tracks.filter(a => a.status === view);
    const rank = (a: AmpStatTrack) => (a.status === "paused" ? 0 : a.stage !== "regular" ? 1 : 2);
    return data.tracks.filter(a => a.status === "paused" || a.status === "checking").sort((a, b) => rank(a) - rank(b));
  }, [data.tracks, view]);
  return (
    <Card title={<SectionTitle icon="list">{x.tracksTitle}</SectionTitle>}>
      <div className="space-y-3">
        <p className={HINT}>{x.tracksHelp}</p>
        <div className="flex flex-wrap gap-1.5">
          {views.map(([v, n]) => (
            <FilterChip key={v} selected={view === v} count={n} onClick={() => setView(v)}>{x.views[v]}</FilterChip>
          ))}
        </div>
        {rows.length === 0
          ? <Empty>{view === "active" ? x.activeEmpty : x.viewEmpty}</Empty>
          : <TracksTable key={view} rows={rows} data={data} projectId={projectId} onChanged={onChanged} />}
      </div>
    </Card>
  );
}

function Head({ children, tip }: { children: ReactNode; tip?: string }) {
  return <th className={TH}>{tip ? <span className="inline-flex items-center gap-1">{children}<Tip text={tip} /></span> : children}</th>;
}

function TracksTable({ rows, data, projectId, onChanged }: {
  rows: AmpStatTrack[]; data: AmpStatsOn; projectId: number; onChanged: () => void;
}) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const { shown, more } = useFirstRows(rows);
  return (
    <div className="overflow-x-auto">
      <table className={TABLE}>
        <thead>
          <tr>
            <Head>{x.ampDomain}</Head><Head>{x.mainDomain}</Head><Head>GEO</Head>
            <Head tip={x.ampSinceTip}>{x.ampSince}</Head><Head tip={x.checkedSinceTip}>{x.checkedSince}</Head>
            <Head>{x.lastCheck}</Head><Head>{x.stateTitle}</Head><th className={TH} />
          </tr>
        </thead>
        <tbody>
          {shown.map(a => (
            <tr key={a.id} className={ROW}>
              <td className={`${TD} min-w-[10rem]`}>
                <Link
                  href={`/projects/${projectId}/amp-stats/${encodeURIComponent(a.amp_domain)}`}
                  className="break-all font-mono text-xs underline underline-offset-2"
                  title={x.openHistory}
                >
                  {a.amp_domain}
                </Link>
              </td>
              <td className={`${TD} min-w-[9rem] break-all font-mono text-xs`}>{a.main_domain}</td>
              <td className={`${TD} font-mono text-xs`}>{a.geo}</td>
              <td className={`${TD} whitespace-nowrap tabular-nums`}>
                {shortWhen(a.amp_since)}
                {a.amp_period && a.amp_period.to !== null && <div className={`${HINT} whitespace-normal`}>{x.replacedOn(ampDay(a.amp_period.to))}</div>}
              </td>
              <td className={`${TD} whitespace-nowrap tabular-nums`}>{shortWhen(a.first_checked_at)}</td>
              <td className={`${TD} whitespace-nowrap tabular-nums`}>
                {shortWhen(a.last_checked_at)}
                {a.last_total !== null && <div className={`${HINT} whitespace-normal`}>{x.failedOf(a.last_failed ?? 0, a.last_total)}</div>}
              </td>
              <td className={TD}><TrackState a={a} limit={data.periods_limit} /></td>
              <td className={TD}><TrackActions a={a} projectId={projectId} onDone={onChanged} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {more}
    </div>
  );
}

/** The header's count: AMP domains that wait for a decision, or whose last
 *  check never got an answer. Opens the Stats tab of the first project with
 *  any. A plain link: to another tab of the page that is open, the address
 *  must be seen to change. */
export function AmpStatsBadge({ pathname }: { pathname: string }) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const [projects, setProjects] = useState<{ id: number; name: string; paused: number; missed: number }[]>([]);
  useEffect(() => {
    let stale = false;
    const look = () => {
      if (document.visibilityState !== "visible") return;
      api.ampStatsAlerts().then(a => { if (!stale) setProjects(a.projects); }).catch(() => {});
    };
    look();
    const timer = setInterval(look, 60_000);
    window.addEventListener(STATS_EVENT, look);
    return () => { stale = true; clearInterval(timer); window.removeEventListener(STATS_EVENT, look); };
  }, [pathname]);
  if (projects.length === 0) return null;
  const n = projects.reduce((sum, p) => sum + p.paused + p.missed, 0);
  return (
    <a
      href={`/projects/${projects[0].id}#stats`}
      title={projects.map(p => x.badgeHint(p.name, p.paused, p.missed)).join("\n")}
      className="flex items-center gap-1.5 rounded-lg bg-amber-100 px-2.5 py-1 text-sm font-medium text-amber-900 hover:bg-amber-200 dark:bg-amber-950 dark:text-amber-200 dark:hover:bg-amber-900"
    >
      <Icon name="alert" className="h-3.5 w-3.5" />
      {x.badge}
      <span className="rounded-full bg-amber-600 px-1.5 text-[11px] font-semibold leading-4 tabular-nums text-white">
        {n > 99 ? "99+" : n}
      </span>
    </a>
  );
}
