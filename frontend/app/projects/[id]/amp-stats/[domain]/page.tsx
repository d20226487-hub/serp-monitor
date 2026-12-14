"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { AmpStatEvent, AmpStatHistory, AmpStatTrack, operatorsOf } from "@/lib/amp-stats";
import { ampDay } from "@/lib/amp-period";
import { serverMessage } from "@/lib/project-trash";
import { Callout, Card, Empty, ErrorNote, Pill, Tone, serverTime } from "@/components/ui";
import { Icon } from "@/components/icons";
import { TrackActions, TrackState, shortWhen } from "@/components/amp-stats";

/**
 * One AMP domain's checks for the statistics (user, 2026-12-13: "Make a
 * separate page for a history of stat checks per domain"): a card per GEO it
 * is followed in, every check in it with each operator's status, and the
 * decisions — what a paused one is decided by is on the same page.
 */

const TH = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";
const TD = "px-3 py-2 align-top";
const HINT = "text-xs text-slate-600 dark:text-slate-400";

const OUTCOME_TONE: Record<string, Tone> = {
  ok: "good", failed: "bad", false_alarm: "good", blocked: "bad", paused: "warn", survived: "good",
};

export default function AmpStatHistoryPage() {
  const { t } = useT();
  const x = t.tools.ampStats;
  const params = useParams<{ id: string; domain: string }>();
  const id = Number(params.id);
  const domain = decodeURIComponent(params.domain);
  const [data, setData] = useState<AmpStatHistory | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(
    () => api.getAmpStatHistory(id, domain).then(d => { setData(d); setErr(null); }).catch(e => setErr(serverMessage(e))),
    [id, domain],
  );
  useEffect(() => { load(); }, [load]);

  const first = data?.tracks[0];
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        {/* A plain link: the project page reads its tab off the address. */}
        <a href={`/projects/${id}#stats`} className="inline-flex items-center gap-1 text-sm underline underline-offset-2">
          ← {data ? `${data.project.name}: ${t.projects.tabs.stats}` : t.projects.tabs.stats}
        </a>
        <h1 className="break-all text-xl font-semibold tracking-tight">{x.historyTitle(domain)}</h1>
        {first && (
          <p className={HINT}>
            {x.historySub(first.main_domain, shortWhen(first.amp_since))}
            {first.amp_period && first.amp_period.to !== null && <>; {x.replacedOn(ampDay(first.amp_period.to))}</>}
          </p>
        )}
      </div>
      {err && <ErrorNote>{err}</ErrorNote>}
      {!data && !err && <div className="text-sm text-slate-600 dark:text-slate-400">{t.common.loading}</div>}
      {data && !data.enabled && <Callout tone="info">{x.offTitle}</Callout>}
      {data?.tracks.map(a => (
        <GeoCard key={a.id} a={a} projectId={id} limit={data.periods_limit} onDone={load} />
      ))}
    </div>
  );
}

function GeoCard({ a, projectId, limit, onDone }: {
  a: AmpStatTrack & { events: AmpStatEvent[] }; projectId: number; limit: number; onDone: () => void;
}) {
  const { t } = useT();
  const x = t.tools.ampStats;
  const operators = useMemo(() => operatorsOf(a.events), [a.events]);
  return (
    <Card
      title={<span className="flex flex-wrap items-center gap-2"><span className="font-mono">{a.geo}</span><TrackState a={a} limit={limit} /></span>}
      actions={<TrackActions a={a} projectId={projectId} onDone={onDone} />}
    >
      <div className="space-y-3">
        {a.status === "paused" && <Callout tone="warn" icon="alert" title={x.state.paused}>{x.pausedText}</Callout>}
        {a.events.length === 0 ? <Empty>{x.noEvents}</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className={TH}>{x.eventAt}</th><th className={TH}>{x.eventKind}</th>
                  {operators.map(o => <th key={o} className={`${TH} normal-case`}>{o}</th>)}
                  <th className={TH}>{x.eventOutcome}</th>
                </tr>
              </thead>
              <tbody>
                {a.events.map(e => {
                  const check = e.total !== null;
                  return (
                    <tr
                      key={e.id}
                      className={`border-t border-slate-100 dark:border-slate-800 ${check ? "" : "bg-slate-50 dark:bg-slate-800/40"}`}
                    >
                      <td className={`${TD} whitespace-nowrap tabular-nums`}>{serverTime(e.at)?.toLocaleString()}</td>
                      <td className={TD}>{x.event[e.kind]}</td>
                      {check ? operators.map(o => {
                        const s = e.statuses[o];
                        const fail = s?.toUpperCase() === "FAIL";
                        return (
                          <td key={o} className={`${TD} text-xs`}>
                            {s === undefined ? "—" : (
                              <span className={`inline-flex items-center gap-1 font-medium ${
                                fail ? "text-red-700 dark:text-red-400"
                                  : s.toUpperCase() === "PASS" ? "text-emerald-700 dark:text-emerald-400" : ""}`}
                              >
                                <Icon name={fail ? "cross" : "check"} className="h-3 w-3" />{s}
                              </span>
                            )}
                          </td>
                        );
                      }) : operators.length > 0 && (
                        <td colSpan={operators.length} className={`${TD} break-words text-xs text-slate-600 dark:text-slate-400`}>{e.error}</td>
                      )}
                      <td className={TD}>
                        {check ? (
                          <div className="space-y-1">
                            <Pill tone={OUTCOME_TONE[e.outcome ?? ""] ?? "neutral"}>{x.outcome[e.outcome as keyof typeof x.outcome] ?? e.outcome}</Pill>
                            <div className={HINT}>{x.failedOf(e.failed ?? 0, e.total ?? 0)}</div>
                          </div>
                        ) : operators.length === 0 ? <span className="text-xs">{e.error}</span> : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}
