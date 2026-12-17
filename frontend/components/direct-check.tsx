"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api, DirectCheck } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { Button, Callout, Card, SectionTitle, serverTime } from "@/components/ui";
import { Icon } from "@/components/icons";
import { FIRST_ROWS, useFirstRows } from "@/components/first-rows";
import { SendingNote, UaSelect, useWhileSending } from "@/components/proxy-checker";

/**
 * Checking chosen domains for blocks now, whether or not any SERP shows them
 * (user, 2026-10-26: "check the domains for blocks even when the SERP was not
 * checked"; "I meant check now"). Which domains and which of the project's
 * GEOs — all by default. The answers land in the Blocks table above like any
 * other. What was checked is picked again the next time.
 *
 * It had a timer until 2026-12-13, when the scheduled checks on the Overview
 * (check-groups.tsx) replaced it.
 *
 * A project can have hundreds of domains: the first 50 are shown, the rest
 * behind a button (user, 2026-12-13). The ones picked the last time then come
 * first and the number picked is said, so that nothing is sent out of sight.
 */

const CHIP = "inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs transition";
const CHIP_ON = "border-slate-900 bg-slate-900 font-medium text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900";
// Not picked: plain, not struck through (user, 2026-10-26: "they should not
// be strikethroughed either").
const CHIP_OFF = "border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-400 dark:hover:bg-slate-800";
const HINT = "text-xs text-slate-600 dark:text-slate-400";

export function DirectCheckCard({ projectId, reloadKey = 0, onChanged }: {
  projectId: number;
  /** Bumped when the project's GEOs were saved: the GEOs are chosen among them. */
  reloadKey?: number;
  /** Something was sent here that the tables on this tab read. */
  onChanged?: () => void;
}) {
  const { t } = useT();
  const x = t.tools.direct;
  const p = t.tools.project;
  const [data, setData] = useState<DirectCheck | null>(null);
  const [all, setAll] = useState(true);
  // The domains switched on, while "all" is not. Unticking "all" starts from
  // none (user, 2026-10-26: "When this box is not on, none of the domains
  // should be selected").
  const [chosen, setChosen] = useState<string[]>([]);
  // The same for the GEOs.
  const [allGeos, setAllGeos] = useState(true);
  const [chosenGeos, setChosenGeos] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // Whose user agent: the one chosen the last time, else Google's.
  const [engine, setEngine] = useState("google");

  function take(next: DirectCheck) {
    setData(next);
    setEngine(next.engine ?? "google");
    setAll(next.domains === null);
    setChosen(next.domains ?? []);
    setAllGeos(next.geos === null);
    setChosenGeos(next.geos ?? []);
  }
  useEffect(() => {
    api.getDirectCheck(projectId).then(take).catch(e => setErr(e?.message ?? String(e)));
  }, [projectId, reloadKey]);
  useWhileSending(
    data?.sending,
    () => api.getDirectCheck(projectId).then(setData),
    () => { setMsg(t.tools.proxyChecker.sendingDone); onChanged?.(); },
  );

  // In the order of what is SAVED, not of every click: a chip must not move
  // from under the pointer.
  const domains = useMemo(() => {
    const list = data?.project_domains ?? [];
    const saved = new Set(data?.domains ?? []);
    if (list.length <= FIRST_ROWS || saved.size === 0) return list;
    return [...list.filter(d => saved.has(d)), ...list.filter(d => !saved.has(d))];
  }, [data?.project_domains, data?.domains]);
  const { shown, more } = useFirstRows(domains);

  if (!data) return err ? <Callout tone="bad" icon="alert">{err}</Callout> : null;

  const checking = all ? data.project_domains : data.project_domains.filter(d => chosen.includes(d));
  const checkingGeos = allGeos ? data.project_geos : data.project_geos.filter(g => chosenGeos.includes(g));
  const last = serverTime(data.last_at);
  const toggle = (d: string) => {
    setChosen(chosen.includes(d) ? chosen.filter(c => c !== d) : [...chosen, d]);
    setMsg(null);
  };
  const toggleGeo = (g: string) => {
    setChosenGeos(chosenGeos.includes(g) ? chosenGeos.filter(c => c !== g) : [...chosenGeos, g]);
    setMsg(null);
  };

  async function checkNow() {
    setBusy(true); setMsg(null); setErr(null); setStopped(false);
    try {
      const res = await api.runDirectCheck(projectId, all ? null : checking, allGeos ? null : checkingGeos, engine);
      setData(res);
      setStopped(res.stopped);
      onChanged?.();
      setMsg(res.sent.length === 0
        ? p.nothingToSend
        : `${p.sentResult(res.sent.filter(d => d.ok).length, res.sent.length)} ${x.resultMore}`);
    } catch (e: any) {
      setErr(e?.message ?? "Check failed");
    } finally { setBusy(false); }
  }

  return (
    <Card title={<SectionTitle icon="play">{x.title}</SectionTitle>}>
      <div className="space-y-4">
        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.help}</p>

        <div className="space-y-2">
          <div className="text-sm font-medium">
            {x.domains}
            {data.project_domains.length > 0 && (
              <span className={`ml-2 font-normal tabular-nums ${HINT}`}>
                {x.picked(checking.length, data.project_domains.length)}
              </span>
            )}
          </div>
          {data.project_domains.length === 0 ? (
            <p className={HINT}>{x.noDomains}</p>
          ) : (
            <>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={all}
                  onChange={e => {
                    setAll(e.target.checked);
                    // Choosing by hand starts from none switched on.
                    if (!e.target.checked) setChosen([]);
                    setMsg(null);
                  }}
                />
                {x.allDomains}
              </label>
              <div className="flex flex-wrap items-center gap-1.5">
                {shown.map(d => {
                  const on = all || chosen.includes(d);
                  const amp = data.amp[d] ?? [];
                  return (
                    <button
                      key={d}
                      type="button"
                      disabled={all}
                      onClick={() => toggle(d)}
                      aria-pressed={on}
                      title={amp.length > 0 ? x.ampTitle(amp.join(", ")) : undefined}
                      className={`${CHIP} ${on ? CHIP_ON : CHIP_OFF} ${all ? "cursor-default opacity-80" : ""}`}
                    >
                      <span className="font-mono">{d}</span>
                      {amp.length > 0 && <span className="text-[10px] font-semibold opacity-70">+AMP</span>}
                    </button>
                  );
                })}
              </div>
              {more}
              <p className={HINT}>
                {checking.length === 0 ? x.noneChosen : all ? x.allHint : x.domainsHint}
              </p>
            </>
          )}
        </div>

        <div className="space-y-2">
          <div className="text-sm font-medium">GEO</div>
          {data.project_geos.length === 0 ? (
            <p className={HINT}>{x.geosNone}</p>
          ) : (
            <>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={allGeos}
                  onChange={e => {
                    setAllGeos(e.target.checked);
                    // Choosing by hand starts from none switched on, as with the domains.
                    if (!e.target.checked) setChosenGeos([]);
                    setMsg(null);
                  }}
                />
                {x.allGeos}
              </label>
              <div className="flex flex-wrap items-center gap-1.5">
                {data.project_geos.map(g => {
                  const on = allGeos || chosenGeos.includes(g);
                  return (
                    <button
                      key={g}
                      type="button"
                      disabled={allGeos}
                      onClick={() => toggleGeo(g)}
                      aria-pressed={on}
                      className={`${CHIP} font-mono ${on ? CHIP_ON : CHIP_OFF} ${allGeos ? "cursor-default opacity-80" : ""}`}
                    >
                      {g}
                    </button>
                  );
                })}
              </div>
              <p className={HINT}>
                {checkingGeos.length === 0 ? x.noGeoChosen : allGeos ? x.allGeosHint : x.geosHint}
                {" "}{data.geos_set ? x.geosFromProject : x.geosFromJobs}
              </p>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <UaSelect value={engine} onChange={v => { setEngine(v); setMsg(null); }} disabled={busy} />
          <Button
            variant="primary"
            size="sm"
            disabled={busy || !data.connected || checking.length === 0 || checkingGeos.length === 0
              || data.sending.length > 0}
            onClick={checkNow}
            title={data.sending.length > 0 ? t.tools.proxyChecker.sendingBusy : x.checkNowHint}
          >
            <Icon name="play" className="h-3.5 w-3.5" />
            {busy ? x.checking : x.checkNow}
          </Button>
          {msg && <span className="text-sm text-slate-700 dark:text-slate-300">{msg}</span>}
        </div>
        {stopped && <Callout tone="warn" icon="alert">{x.stopped}</Callout>}
        <p className={HINT}>
          {last && <>{x.lastAt(last.toLocaleString())} </>}
          {x.onTimer}
        </p>
        {!data.connected && (
          <p className={HINT}>
            {p.notConnected}{" "}
            <Link href="/settings#tools" className="underline underline-offset-2">{p.connectLink}</Link>
          </p>
        )}
        <SendingNote sending={data.sending} />
        {err && <Callout tone="bad" icon="alert">{err}</Callout>}
      </div>
    </Card>
  );
}
