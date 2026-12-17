"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  api, AmpCheckSchedule, AmpConfigSummary, AmpEndpoint, AmpRotatorState, Project, ProjectAmpChecks, ProjectAmpDomains,
  ProjectAmpHistory,
} from "@/lib/api";
import { useT } from "@/lib/i18n";
import { Button, Callout, Card, Empty, Pill, SectionTitle, inputClass } from "@/components/ui";
import { Icon } from "@/components/icons";
import { ampCells, ampCheckCounts, endpointState, isToday, notSwitched } from "@/lib/amp-today";
import { UaSelect, UaTag, localToUtcTime, utcToLocalTime } from "@/components/proxy-checker";
import { RangePicker } from "@/components/range-picker";
import { useFirstRows } from "@/components/first-rows";
import { ampNotTodays, ampPeriodText } from "@/lib/amp-period";
import { RangePreset, customRange, rangeFor, toInputValue, toQuery } from "@/lib/date-range";
import { useHoldPlace } from "@/lib/session-state";

/**
 * AMP Rotator (user, 2026-10-13): "get today's AMP domain of each domain per
 * project".
 *
 * - Settings → Tools Connection holds the connection:
 *   - ONE login and password for every rotator ("All the AMP rotators have
 *     the same passwords … the same login and password I mean"), saved once
 *     at the top of the card;
 *   - the ENDPOINTS, added with a form that starts by choosing the project
 *     ("Each project will have their AMP rotator endpoint"), each with its
 *     own daily request time ("Make the time when the AMP rotator request is
 *     made configurable"). A project may have more than one — a rotator
 *     serves only its own sites.
 * - Each project's page shows what its endpoints answered: its domains and
 *   the AMP domain of each today — or, for another period, every AMP domain
 *   they had in it (user, 2026-12-13: "add the date widget, so the user can
 *   see the last AMPs").
 *
 * What is asked and how the answer is kept is the backend's business — see
 * backend/app/amp_rotator.py.
 */

/** Server times here are UTC without saying so; read as local they are hours off. */
function serverTime(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
}
const shortTime = (iso: string | null | undefined) =>
  serverTime(iso)?.toLocaleString(undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) ?? "";

const TH = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";
const TD = "px-3 py-2 align-top";
const LABEL = "block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";
const HINT = "text-xs text-slate-500 dark:text-slate-400";
const BOX = "space-y-3 rounded-lg border border-slate-200 p-3 dark:border-slate-800";

/** How an endpoint's latest fetch went, in one pill and a line. */
function FetchResult({ e }: { e: AmpEndpoint }) {
  const { t } = useT();
  const x = t.tools.ampRotator;
  if (!e.fetched_at) return <span className={HINT}>{x.neverFetched}</span>;
  return (
    <div className="space-y-1">
      {e.ok
        ? <Pill tone={e.amp_count > 0 ? "good" : "warn"} icon={e.amp_count > 0 ? "check" : "alert"}>{x.fetchedOk(e.amp_count, e.sent ?? 0)}</Pill>
        : <Pill tone="bad" icon="cross">{x.fetchFailed(e.status_code)}</Pill>}
      <div className={HINT}>{shortTime(e.fetched_at)}</div>
      {!e.ok && e.error && (
        <div className="max-w-xs break-words text-xs text-slate-600 dark:text-slate-400">{e.error}</div>
      )}
    </div>
  );
}

/** What an AMP config upload did, site by site (user, 2026-10-16). */
function ConfigReport({ c }: { c: AmpConfigSummary }) {
  const { t } = useT();
  const x = t.tools.ampRotator.config;
  return (
    <ul className="list-disc space-y-0.5 pl-5 text-sm">
      {c.report.map(r => (
        <li key={r.site}>
          <span className="font-mono text-xs">{r.site}</span>{" — "}
          {r.status === "ok"
            ? <>{x.siteOk(r.past?.length ?? 0, r.current ?? "")}{(r.past?.length ?? 0) > 0 && (
                <span className="block break-all font-mono text-xs text-slate-500 dark:text-slate-400">{r.past!.join(", ")}</span>
              )}</>
            : r.status === "not_in_project" ? x.siteNotInProject
            : r.status === "never_checked" ? x.siteNeverChecked
            : x.siteCurrentNotListed(r.current ?? "")}
        </li>
      ))}
      {c.problems.map(p => <li key={p} className="text-amber-700 dark:text-amber-400">{p}</li>)}
    </ul>
  );
}

/* ------------------------------------------------------------------ */
/* Settings → Tools Connection                                          */
/* ------------------------------------------------------------------ */

/** `time` is in the reader's own clock; the server keeps UTC. */
type Draft = { id: number | null; project_id: number | ""; url: string; time: string };

export function AmpRotatorSettings({ onError }: { onError: (msg: string | null) => void }) {
  const { t } = useT();
  const x = t.tools.ampRotator;
  const [data, setData] = useState<AmpRotatorState | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  // The one login and password, as typed. The password box is empty unless
  // a new one is being entered: the saved one never comes back.
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  // A new endpoint starts on the default time, shown in the reader's clock.
  const blank = (d: AmpRotatorState | null): Draft => ({
    id: null, project_id: "", url: "", time: utcToLocalTime(d?.default_time) || "07:00",
  });
  const [draft, setDraft] = useState<Draft>(blank(null));
  const [busy, setBusy] = useState(false);
  const [fetching, setFetching] = useState<number | null>(null);
  const [msg, setMsg] = useState<{ where: "access" | "endpoint"; text: string } | null>(null);
  // The last AMP config uploaded here, with what it did.
  const [imported, setImported] = useState<{ endpoint: number; project: string; summary: AmpConfigSummary } | null>(null);

  async function uploadConfig(e: AmpEndpoint, file: File | undefined) {
    if (!file) return;
    setFetching(null);
    const next = await run(async () => {
      const r = await api.uploadAmpConfig(e.id, file);
      setImported({ endpoint: e.id, project: e.project_name ?? `#${e.project_id}`, summary: r.imported });
      return r;
    });
    if (!next) setImported(null);
  }

  useEffect(() => {
    api.getAmpRotator()
      .then(next => { setData(next); setUsername(next.username); setDraft(blank(next)); })
      .catch(e => onError(e?.message ?? "Failed to load the AMP Rotator settings"));
    api.listProjects().then(setProjects).catch(() => {});
  }, []);

  /** One request at a time; the error, if any, goes to the page's error line. */
  async function run(action: () => Promise<AmpRotatorState>, done?: { where: "access" | "endpoint"; text: string }) {
    setBusy(true); setMsg(null); onError(null);
    try {
      const next = await action();
      setData(next);
      if (done) setMsg(done);
      return next;
    } catch (e: any) {
      onError(e?.message ?? "Request failed");
      return null;
    } finally { setBusy(false); }
  }

  async function saveAccess() {
    // The password is sent only when one was typed: an empty box means "keep
    // the one that is saved", never "erase it".
    const next = await run(
      () => api.saveAmpCredentials({ username: username.trim(), ...(password ? { password } : {}) }),
      { where: "access", text: t.common.saved },
    );
    if (next) { setUsername(next.username); setPassword(""); }
  }

  async function clearAccess() {
    if (!confirm(x.accessClearConfirm)) return;
    const next = await run(() => api.clearAmpCredentials(), { where: "access", text: t.common.cleared });
    if (next) { setUsername(""); setPassword(""); }
  }

  async function submit() {
    if (draft.project_id === "") return;
    const body = { project_id: draft.project_id, url: draft.url.trim(), time: localToUtcTime(draft.time) };
    const next = draft.id === null
      ? await run(() => api.addAmpEndpoint(body), { where: "endpoint", text: x.added })
      : await run(() => api.editAmpEndpoint(draft.id!, body), { where: "endpoint", text: t.common.saved });
    if (next) setDraft(blank(next));
  }

  async function fetchNow(id: number) {
    setFetching(id);
    await run(() => api.fetchAmpEndpoint(id));
    setFetching(null);
  }

  if (!data) return null;
  const editing = draft.id !== null;
  const accessDirty = username.trim() !== data.username || password !== "";
  const accessReady = username.trim() !== "" && (data.has_password || password !== "");
  const ready = draft.project_id !== "" && draft.url.trim() !== "" && /^\d\d:\d\d$/.test(draft.time);
  const saved = (where: "access" | "endpoint") => msg?.where === where && (
    <span className="inline-flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-300">
      <Icon name="check" className="h-3.5 w-3.5" />{msg.text}
    </span>
  );

  return (
    <Card
      title={<SectionTitle icon="refresh" count={data.endpoints.length || undefined}>{x.title}</SectionTitle>}
      actions={
        data.ready && data.endpoints.length > 0
          ? <Pill tone="good" icon="check">{x.connected(data.endpoints.length)}</Pill>
          : <Pill tone="neutral" icon="dash">{x.notConnected}</Pill>
      }
    >
      <div className="space-y-5">
        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.help}</p>

        {/* One login and password for every rotator. */}
        <div className={BOX}>
          <div className="text-sm font-medium">{x.access}</div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className={LABEL}>{x.login}</label>
              <input
                value={username}
                autoComplete="off"
                onChange={e => { setUsername(e.target.value); setMsg(null); }}
                className={inputClass}
              />
            </div>
            <div className="space-y-1">
              <label className={LABEL}>{x.password}</label>
              <input
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={e => { setPassword(e.target.value); setMsg(null); }}
                placeholder={data.has_password ? x.passwordKeep : ""}
                className={inputClass}
              />
              <div className={HINT}>{data.has_password ? x.passwordSaved : x.passwordMissing}</div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary" disabled={busy || !accessDirty || !accessReady} onClick={saveAccess}>{t.common.save}</Button>
            <Button variant="danger" disabled={busy || !(data.username || data.has_password)} onClick={clearAccess}>{t.common.clear}</Button>
            {saved("access")}
          </div>
          <p className={HINT}>{x.accessHint}</p>
        </div>

        {!data.ready && data.endpoints.length > 0 && (
          <Callout tone="warn" icon="alert">{x.accessNeeded}</Callout>
        )}

        {data.endpoints.length > 0 && (
          <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 dark:bg-slate-900/50">
                <tr>
                  <th className={TH}>{x.col.project}</th>
                  <th className={TH}>{x.col.endpoint}</th>
                  <th className={TH}>{x.col.time}</th>
                  <th className={TH}>{x.col.last}</th>
                  <th className={TH} />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {data.endpoints.map(e => (
                  <tr key={e.id} className={draft.id === e.id ? "bg-sky-50/60 dark:bg-sky-950/20" : ""}>
                    <td className={`${TD} font-medium`}>
                      <Link href={`/projects/${e.project_id}`} className="hover:underline">{e.project_name ?? `#${e.project_id}`}</Link>
                    </td>
                    <td className={`${TD} break-all font-mono text-xs`}>{e.url}</td>
                    <td className={`${TD} whitespace-nowrap`}>
                      <div className="font-semibold tabular-nums">{utcToLocalTime(e.time) || "—"}</div>
                      {serverTime(e.next_run) && <div className={`mt-0.5 ${HINT}`}>{x.nextRun(shortTime(e.next_run))}</div>}
                    </td>
                    <td className={TD}>
                      <FetchResult e={e} />
                      {e.config && (
                        <div className={`mt-1 ${HINT}`} title={e.config.file_name ?? undefined}>
                          {x.config.last(shortTime(e.config.uploaded_at), e.config.added)}
                        </div>
                      )}
                    </td>
                    <td className={`${TD} whitespace-nowrap text-right`}>
                      <div className="flex flex-wrap justify-end gap-1.5">
                        <Button
                          size="sm"
                          disabled={busy || !data.ready}
                          title={data.ready ? undefined : x.accessNeeded}
                          onClick={() => fetchNow(e.id)}
                        >
                          <Icon name="refresh" className={`h-3.5 w-3.5 ${fetching === e.id ? "animate-spin" : ""}`} />
                          {fetching === e.id ? x.fetching : x.fetchNow}
                        </Button>
                        {/* The rotator's AMP config: the past AMP domains SERP
                            Monitor missed (user, 2026-10-16). */}
                        <label
                          title={x.config.hint}
                          className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800 ${busy ? "pointer-events-none opacity-50" : ""}`}
                        >
                          <Icon name="upload" className="h-3.5 w-3.5" />
                          {x.config.button}
                          <input
                            type="file"
                            accept=".json,application/json"
                            className="sr-only"
                            onChange={ev => { uploadConfig(e, ev.target.files?.[0]); ev.target.value = ""; }}
                          />
                        </label>
                        <Button
                          size="sm"
                          disabled={busy}
                          onClick={() => {
                            setMsg(null);
                            setDraft({ id: e.id, project_id: e.project_id, url: e.url, time: utcToLocalTime(e.time) || "07:00" });
                          }}
                        >
                          {t.common.edit}
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          disabled={busy}
                          onClick={() => {
                            if (!confirm(x.deleteConfirm(e.project_name ?? `#${e.project_id}`))) return;
                            if (draft.id === e.id) setDraft(blank(data));
                            run(() => api.deleteAmpEndpoint(e.id));
                          }}
                        >
                          {t.common.delete}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {imported && (
          <Callout tone={imported.summary.added > 0 ? "good" : "info"} icon={imported.summary.added > 0 ? "check" : "info"}
            title={x.config.resultTitle(imported.project, imported.summary.added, imported.summary.sites)}>
            {imported.summary.known > 0 && <p>{x.config.known(imported.summary.known)}</p>}
            <ConfigReport c={imported.summary} />
            <Button size="sm" onClick={() => setImported(null)}>{t.serpCsv.dismiss}</Button>
          </Callout>
        )}
        {data.endpoints.length > 0 && <p className={HINT}>{x.config.help}</p>}

        {/* The form the user asked for: choose the project, then say where its
            rotator is and when to ask it. The same form edits a row. */}
        <div className={BOX}>
          <div className="text-sm font-medium">{editing ? x.formEdit : x.formAdd}</div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label className={LABEL}>{x.col.project}</label>
              <select
                value={draft.project_id}
                onChange={e => setDraft({ ...draft, project_id: e.target.value ? Number(e.target.value) : "" })}
                className={inputClass}
              >
                <option value="">{x.chooseProject}</option>
                {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            <div className="space-y-1">
              <label className={LABEL}>{x.col.endpoint}</label>
              <input
                value={draft.url}
                onChange={e => setDraft({ ...draft, url: e.target.value })}
                placeholder="https://<rotator-host>/api/"
                className={`${inputClass} font-mono`}
              />
            </div>
            <div className="space-y-1">
              <label className={LABEL}>{x.time}</label>
              <input
                type="time"
                value={draft.time}
                onChange={e => setDraft({ ...draft, time: e.target.value })}
                className={inputClass}
              />
              <p className={HINT}>{x.timeHint}</p>
            </div>
          </div>
          {projects.length === 0 && <p className={HINT}>{x.noProjects}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary" disabled={busy || !ready} onClick={submit}>
              {editing ? t.common.save : t.common.add}
            </Button>
            {editing && <Button disabled={busy} onClick={() => setDraft(blank(data))}>{t.common.cancel}</Button>}
            {saved("endpoint")}
          </div>
          <p className={HINT}>{x.formHint}</p>
        </div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ */
/* A project's page                                                     */
/* ------------------------------------------------------------------ */

/** Every AMP domain the project's sites had in a period, the latest first. */
function AmpHistoryTable({ rows }: { rows: ProjectAmpHistory["rows"] }) {
  const { t } = useT();
  const x = t.tools.ampRotator;
  const { shown, more } = useFirstRows(rows);
  if (rows.length === 0) return <Empty>{x.periodEmpty}</Empty>;
  return (
    <div>
      <div className="max-h-96 overflow-auto rounded-lg border border-slate-200 dark:border-slate-800">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-slate-50 dark:bg-slate-900">
            <tr>
              <th className={TH}>{x.col.domain}</th>
              <th className={TH}>{x.periodCol.amp}</th>
              <th className={TH}>{x.periodCol.when}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {shown.map(r => (
              <tr key={`${r.domain}|${r.amp_domain}`}>
                <td className={`${TD} break-all font-mono text-xs`}>{r.domain}</td>
                <td className={`${TD} break-all font-mono text-xs font-semibold`}>{r.amp_domain}</td>
                <td className={`${TD} whitespace-nowrap text-xs tabular-nums ${
                  ampNotTodays(r.period)
                    ? "font-semibold text-amber-700 dark:text-amber-400"
                    : "text-slate-600 dark:text-slate-400"
                }`}>{ampPeriodText(r.period, t.positions.ampSince, t.positions.ampBefore)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more}
    </div>
  );
}

/**
 * The scheduled check of today's AMP domains (user, 2026-12-16: "Can we
 * schedule Today's AMPs checks separately? Add a small subsection to set up a
 * scheduled check … but the check with SERPs should overwrite this scheduled
 * check if it happens later"). Every AMP domain of the day, in the GEOs sends
 * go to; the card shows each one's newest answer, whichever send it came with.
 */
function AmpCheckScheduleBox({ projectId, endpoints }: { projectId: number; endpoints: AmpEndpoint[] }) {
  const { t } = useT();
  const x = t.tools.ampRotator;
  const [s, setS] = useState<AmpCheckSchedule | null>(null);
  const [on, setOn] = useState(false);
  const [time, setTime] = useState("");
  const [engine, setEngine] = useState("google");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  function take(next: AmpCheckSchedule) {
    setS(next);
    setOn(next.enabled);
    setTime(utcToLocalTime(next.time) || "12:00");
    setEngine(next.engine ?? "google");
  }
  useEffect(() => {
    api.getAmpCheckSchedule(projectId).then(take).catch(() => setS(null));
  }, [projectId]);
  if (!s) return null;

  const dirty = on !== s.enabled || (on && (localToUtcTime(time) !== s.time || engine !== s.engine));
  // The rotators' latest time, on the user's clock: a check before it would
  // check the AMP domains of the day before.
  const rotator = endpoints.map(e => utcToLocalTime(e.time)).filter(Boolean).sort().pop();
  const early = on && rotator && time < rotator;

  async function save() {
    setBusy(true); setMsg(null);
    try {
      take(await api.setAmpCheckSchedule(projectId, { enabled: on, time: localToUtcTime(time), engine }));
      setMsg({ ok: true, text: x.schedSaved });
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message ?? String(e) });
    } finally { setBusy(false); }
  }

  return (
    <div className={`${BOX} !space-y-2`}>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label className="inline-flex items-center gap-2 font-medium text-slate-800 dark:text-slate-200">
          <input type="checkbox" checked={on} onChange={e => { setOn(e.target.checked); setMsg(null); }} />
          {x.schedTitle}
        </label>
        {on && (
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
            {x.schedEvery}
            <input
              type="time"
              value={time}
              onChange={e => { setTime(e.target.value || "12:00"); setMsg(null); }}
              className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
            />
          </label>
        )}
        {on && <UaSelect value={engine} onChange={v => { setEngine(v); setMsg(null); }} />}
        <Button variant="primary" size="sm" disabled={busy || !dirty} onClick={save}>{t.common.save}</Button>
        {msg && <span className={msg.ok ? HINT : "text-xs text-red-700 dark:text-red-400"}>{msg.text}</span>}
      </div>
      <p className={HINT}>
        {x.schedHint(s.domains, s.geos.join(", "))}
        {s.enabled && s.next_run && <> {x.schedNext(shortTime(s.next_run))}</>}
      </p>
      {on && !s.connected && <p className="text-xs text-amber-700 dark:text-amber-400">{x.schedNotConnected}</p>}
      {on && s.geos.length === 0 && <p className="text-xs text-amber-700 dark:text-amber-400">{x.schedNoGeos}</p>}
      {early && <p className="text-xs text-amber-700 dark:text-amber-400">{x.schedBeforeRotator(rotator)}</p>}
    </div>
  );
}

export function ProjectAmpCard({ projectId }: { projectId: number }) {
  const { t } = useT();
  const x = t.tools.ampRotator;
  const [data, setData] = useState<ProjectAmpDomains | null>(null);
  // "Today" is the rotators' latest answer, with what is wrong with it; any
  // other period is the history. Not kept, unlike the page's other periods:
  // the card always opens on today's (user, 2026-12-13: "It always should
  // display today's AMPs after reloads").
  const [preset, setPreset] = useState<RangePreset>("today");
  const [from, setFrom] = useState(() => toInputValue(new Date()));
  const [to, setTo] = useState(() => toInputValue(new Date()));
  const [history, setHistory] = useState<ProjectAmpHistory | null>(null);
  // How today's AMP domains did at the Proxy Checker today.
  const [checks, setChecks] = useState<ProjectAmpChecks | null>(null);
  const holdPlace = useHoldPlace();
  const today = preset === "today";
  // null while a custom range is half-typed, which is the signal not to query.
  const range = useMemo(
    () => (preset === "custom" ? customRange(from, to) : rangeFor(preset)),
    [preset, from, to],
  );
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.getProjectAmpDomains(projectId).then(setData).catch(e => setErr(e?.message ?? String(e)));
  }, [projectId]);

  // Read again after "Fetch now" as well (`data`): it may have added a day.
  useEffect(() => {
    if (today || !range || !data) return;
    let stale = false;
    api.getProjectAmpHistory(projectId, toQuery(range))
      .then(next => { if (!stale) { setHistory(next); setErr(null); } })
      .catch(e => { if (!stale) setErr(e?.message ?? String(e)); });
    return () => { stale = true; };
  }, [projectId, today, range, data]);

  // Read again after "Fetch now" as well (`data`): the AMP domains may be new.
  useEffect(() => {
    if (!data || data.rows.length === 0) return;
    let stale = false;
    api.getProjectAmpChecks(projectId, toQuery(rangeFor("today")))
      .then(next => { if (!stale) setChecks(next); })
      .catch(() => { if (!stale) setChecks(null); });
    return () => { stale = true; };
  }, [projectId, data]);

  // The page must not move under the chips when the table gets shorter.
  function pickPeriod(next: RangePreset) {
    holdPlace();
    setHistory(null);
    setPreset(next);
  }

  async function refresh() {
    setBusy(true); setErr(null);
    try {
      setData(await api.refreshProjectAmpDomains(projectId));
    } catch (e: any) {
      setErr(e?.message ?? "Refresh failed");
    } finally { setBusy(false); }
  }

  // A project with no rotator has nothing to show here, and most projects
  // have none: no empty card on their pages.
  if (!data || data.endpoints.length === 0) return err ? <Callout tone="bad" icon="alert">{err}</Callout> : null;

  // Three different reasons an AMP domain on this card can be other than
  // today's, each with its own box: the request failed (red), no request has
  // been made today (neutral), or the rotator answered today and simply did
  // not switch some sites (amber). Only the last one is about the rotator.
  const failed = data.endpoints.filter(e => endpointState(e) === "failed");
  const notAsked = data.endpoints.filter(e => endpointState(e) === "not_today");
  const sameAsBefore = notSwitched(data);
  const never = data.endpoints.every(e => !e.fetched_at);
  // When the shown answer actually ARRIVED — the latest confirmation of a
  // row — not the latest attempt: after a failed request "received at 09:21"
  // beside "the 09:21 request failed" said two opposite things.
  const latest = data.rows.map(r => r.fetched_at).filter(Boolean).sort().pop();
  const several = data.endpoints.length > 1;
  const counts = checks ? ampCheckCounts(checks, data.rows.map(r => r.amp_domain)) : null;
  const clock = (iso: string) => serverTime(iso)?.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) ?? "";

  return (
    <Card
      title={
        <SectionTitle icon="refresh" count={today ? data.rows.length : history?.rows.length}>
          {today ? x.projectTitle : x.periodTitle}
        </SectionTitle>
      }
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <RangePicker preset={preset} onPreset={pickPeriod} from={from} onFrom={setFrom} to={to} onTo={setTo} />
          {latest && <span className={HINT}>{x.fetchedAt(shortTime(latest))}</span>}
          <Button size="sm" disabled={busy} onClick={refresh}>
            <Icon name="refresh" className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            {busy ? x.fetching : x.fetchNow}
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">
          {today ? x.projectHelp : x.periodHelp}{" "}
          <Link href="/settings#tools" className="underline">{x.settingsLink}</Link>
        </p>
        {err && <Callout tone="bad" icon="alert">{err}</Callout>}
        {!today && !range && <Callout tone="warn" icon="alert">{t.positions.badRange}</Callout>}
        {today && failed.map(e => (
          <Callout key={e.id} tone="bad" icon="alert">
            {x.projectFailed(e.url, shortTime(e.fetched_at))} {e.error}
          </Callout>
        ))}
        {today && notAsked.map(e => (
          <Callout key={e.id} tone="neutral" icon="clock">
            {x.projectNotToday(e.url, shortTime(e.fetched_at), e.next_run ? shortTime(e.next_run) : null)}
          </Callout>
        ))}
        {today && sameAsBefore.length > 0 && (
          <Callout tone="warn" icon="alert">
            {x.projectNotSwitched(
              sameAsBefore.length,
              sameAsBefore.slice(0, 5).map(r => r.domain).join(", ") + (sameAsBefore.length > 5 ? "…" : ""),
            )}
          </Callout>
        )}
        {today && counts && data.rows.length > 0 && (
          <p className={counts.notPass > 0 ? "text-sm font-medium text-red-700 dark:text-red-400" : HINT}>
            {counts.checked === 0 ? x.checksNone : counts.notPass > 0 ? x.checksNotPass(counts.notPass, counts.checked)
              : x.checksAllPass(counts.checked)}{" "}
            <span className="font-normal text-slate-500 dark:text-slate-400">{x.checksHint}</span>
          </p>
        )}
        {today && <AmpCheckScheduleBox projectId={projectId} endpoints={data.endpoints} />}
        {!today ? (
          range && history && <AmpHistoryTable rows={history.rows} />
        ) : data.rows.length === 0 ? (
          <Empty>{never ? x.projectNever : x.projectEmpty}</Empty>
        ) : (
          <div className="max-h-96 overflow-auto rounded-lg border border-slate-200 dark:border-slate-800">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-slate-50 dark:bg-slate-900">
                <tr>
                  <th className={TH}>{x.col.domain}</th>
                  <th className={TH}>{x.col.amp}</th>
                  <th className={TH}>{x.col.since}</th>
                  {several && <th className={TH}>{x.col.rotator}</th>}
                  {checks && <th className={TH}>{x.col.checked}</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {data.rows.map(r => (
                  <tr key={`${r.endpoint_id}|${r.domain}`}>
                    <td className={`${TD} break-all font-mono text-xs`}>{r.domain}</td>
                    <td className={`${TD} break-all font-mono text-xs font-semibold`}>{r.amp_domain}</td>
                    {/* Amber when not today's, whatever the reason — the box
                        above says which reason it is. */}
                    <td className={`${TD} whitespace-nowrap text-xs tabular-nums ${
                      isToday(r.since)
                        ? "text-slate-600 dark:text-slate-400"
                        : "font-semibold text-amber-700 dark:text-amber-400"
                    }`}>{shortTime(r.since)}</td>
                    {several && <td className={`${TD} break-all font-mono text-xs text-slate-600 dark:text-slate-400`}>{r.rotator}</td>}
                    {checks && (
                      <td className={`${TD} text-xs`}>
                        <div className="space-y-1">
                          {ampCells(checks, r.amp_domain).flatMap(({ geo, checks: answers }) => (
                            answers.length === 0 ? [
                              <div key={geo} className="flex flex-wrap items-center gap-1.5">
                                <span className="w-6 font-mono text-slate-600 dark:text-slate-400">{geo}</span>
                                <span className={HINT}>{x.checkUnchecked}</span>
                              </div>,
                            ] : answers.map(({ ua, check }) => (
                              // One line per user agent it was opened with.
                              <div key={`${geo}|${ua}`} className="flex flex-wrap items-center gap-1.5">
                                <span className="w-6 font-mono text-slate-600 dark:text-slate-400">{geo}</span>
                                <UaTag ua={ua} />
                                {check.kind === "unchecked" ? <span className={HINT}>{x.checkUnchecked}</span> : (
                                  <>
                                    <Pill tone={check.kind === "not_pass" ? "bad" : "good"}>
                                      {check.kind === "not_pass" ? x.checkNotPass(check.failing.length, check.proxies) : x.checkPass}
                                    </Pill>
                                    <span className={HINT}>
                                      {check.failing.length > 0 && <>{check.failing.join(", ")} · </>}{clock(check.checked_at)}
                                      {check.via && <> · {t.tools.proxyChecker.trigger[check.via] ?? check.via}</>}
                                    </span>
                                  </>
                                )}
                              </div>
                            ))
                          ))}
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}
