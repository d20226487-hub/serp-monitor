"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { downloadCsv } from "@/lib/analysis-csv";
import {
  asText, ERROR_SOURCES, ERROR_STATUSES, ErrorDetail, ErrorFilter, ErrorGroup, ErrorSource,
  matches, matchesButSource, periods, plainCell, where,
} from "@/lib/error-list";
import { useT } from "@/lib/i18n";
import { serverMessage } from "@/lib/project-trash";
import { isBool, oneOf, useSessionState } from "@/lib/session-state";
import { toCsv } from "@/lib/tracking-export";
import { Button, ErrorNote, FilterChip, FilterGroup, inputClass, Pill, serverTime, Switch } from "@/components/ui";
import { Icon, type IconName } from "@/components/icons";

/**
 * Everything that went wrong, in one list (user, 2026-11-30: "build an error
 * log page compared to Dropsherlock, so I can see the errors without needing
 * to view server logs").
 *
 * A row is a KIND of error with how many times it happened: a connection
 * refused once refuses a thousand sends. "Dealt with" takes a row away until
 * it happens again. Filtering is here, over one fetch; the list is small,
 * being of kinds.
 */
const SOURCE_ICON: Record<ErrorSource, IconName> = { run: "search", send: "shield", amp: "refresh", server: "code" };
const PAGE = 50;
const REFRESH_MS = 60_000;
const isDays = (v: unknown): v is number => typeof v === "number" && v >= 1 && v <= 90;

export default function ErrorsPage() {
  const { t, lang } = useT();
  const x = t.errors;
  const [picked, setDays] = useSessionState<number>("serp-monitor:errors:period", 7, isDays);
  const [status, setStatus] = useSessionState<ErrorFilter["status"]>("serp-monitor:errors:status", "open", oneOf(ERROR_STATUSES));
  const [source, setSource] = useSessionState<ErrorFilter["source"]>(
    "serp-monitor:errors:source", "all", oneOf(["all", ...ERROR_SOURCES] as const));
  const [warnings, setWarnings] = useSessionState<boolean>("serp-monitor:errors:warnings", false, isBool);
  const [query, setQuery] = useState("");
  const [groups, setGroups] = useState<ErrorGroup[] | null>(null);
  const [retention, setRetention] = useState(30);
  const [options, setOptions] = useState<number[]>([]);
  const days = Math.min(picked, retention);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [limit, setLimit] = useState(PAGE);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const got = await api.listErrors(days);
      setGroups(got.groups);
      setRetention(got.retention_days);
      setOptions(got.retention_options);
      setErr(null);
    } catch (e) {
      setErr(serverMessage(e));
    } finally {
      setLoading(false);
    }
  }, [days]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const timer = setInterval(() => { if (document.visibilityState === "visible") load(); }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const filter: ErrorFilter = useMemo(() => ({ status, warnings, source, query }), [status, warnings, source, query]);
  useEffect(() => { setLimit(PAGE); }, [filter, days]);
  const shown = useMemo(() => (groups ?? []).filter(g => matches(g, filter)), [groups, filter]);
  const counts = useMemo(() => {
    const out: Record<string, number> = { all: 0 };
    for (const g of groups ?? []) {
      if (!matchesButSource(g, filter)) continue;
      out.all += 1;
      out[g.source] = (out[g.source] ?? 0) + 1;
    }
    return out;
  }, [groups, filter]);
  const hiddenWarnings = useMemo(
    () => (warnings ? 0 : (groups ?? []).filter(g => g.level === "warning" && matches(g, { ...filter, warnings: true })).length),
    [groups, filter, warnings],
  );
  const open = shown.filter(g => !g.dismissed_at);

  async function mark(keys: string[], done: boolean) {
    setBusy(true);
    try {
      await (done ? api.dismissErrors : api.restoreErrors)(keys);
      await load();
      // The header's count.
      window.dispatchEvent(new Event("serp-monitor:errors"));
    } catch (e) {
      setErr(serverMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function keep(next: number) {
    if (next < retention && !window.confirm(x.keepConfirm(next))) return;
    setBusy(true);
    try {
      setRetention((await api.setErrorRetention(next)).retention_days);
      await load();
    } catch (e) {
      setErr(serverMessage(e));
    } finally {
      setBusy(false);
    }
  }

  function exportCsv() {
    const rows = shown.map(g => [
      when(g.last_at), when(g.first_at), String(g.count), x.sources[g.source], x.levels[g.level],
      headline(g, x), where(g, { run: x.run }).join(" · "), g.message, g.dismissed_at ? when(g.dismissed_at) : "",
    ].map(plainCell));
    downloadCsv(`errors_${new Date().toISOString().slice(0, 10)}.csv`, toCsv([x.csv, ...rows], lang).replace(/^﻿/, ""));
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold tracking-tight">{x.title}</h1>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={load} disabled={loading}>
            <Icon name="refresh" className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
            {x.refresh}
          </Button>
          <Button size="sm" onClick={exportCsv} disabled={shown.length === 0}>
            <Icon name="download" className="h-3 w-3" />
            CSV
          </Button>
          <Button
            size="sm"
            disabled={busy || open.length === 0}
            onClick={() => { if (window.confirm(x.allDoneConfirm(open.length))) mark(open.map(g => g.key), true); }}
          >
            <Icon name="check" className="h-3 w-3" />
            {x.allDone(open.length)}
          </Button>
        </div>
      </div>

      <p className="max-w-3xl text-sm leading-relaxed text-slate-700 dark:text-slate-300">{x.lead}</p>

      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2.5">
          <FilterGroup label={x.period}>
            {periods(retention).map(d => (
              <FilterChip key={d} selected={days === d} onClick={() => setDays(d)}>{x.days(d)}</FilterChip>
            ))}
          </FilterGroup>
          <FilterGroup label={x.status}>
            {ERROR_STATUSES.map(s => (
              <FilterChip key={s} selected={status === s} onClick={() => setStatus(s)}>{x.statuses[s]}</FilterChip>
            ))}
          </FilterGroup>
        </div>
        <FilterGroup label={x.source}>
          {(["all", ...ERROR_SOURCES] as const).map(s => (
            <FilterChip key={s} selected={source === s} onClick={() => setSource(s)} count={counts[s] ?? 0}>
              {s === "all" ? x.allSources : x.sources[s]}
            </FilterChip>
          ))}
        </FilterGroup>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <input
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder={x.search}
            aria-label={x.search}
            className={`${inputClass} max-w-md`}
          />
          <label className="inline-flex items-center gap-2 text-sm">
            <Switch checked={warnings} onChange={setWarnings} label={x.showWarnings} />
            {x.showWarnings}
            {hiddenWarnings > 0 && <span className="text-xs tabular-nums text-slate-500 dark:text-slate-400">{hiddenWarnings}</span>}
          </label>
          <label className="ml-auto inline-flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400" title={x.keepHint}>
            {x.keep}
            <select
              value={retention}
              disabled={busy || options.length === 0}
              onChange={e => keep(Number(e.target.value))}
              className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              {(options.length ? options : [retention]).map(d => <option key={d} value={d}>{x.days(d)}</option>)}
            </select>
          </label>
        </div>
      </div>

      {err && <ErrorNote>{err}</ErrorNote>}

      {groups === null ? (
        !err && <div className="text-sm text-slate-600 dark:text-slate-400">{t.common.loading}</div>
      ) : shown.length === 0 ? (
        <div className="flex items-center gap-2 rounded-xl border border-slate-200 px-4 py-6 text-sm text-slate-700 dark:border-slate-800 dark:text-slate-300">
          <Icon name="check" className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
          {groups.length === 0 ? x.none : x.noneMatch}
        </div>
      ) : (
        <div className="space-y-2">
          {shown.slice(0, limit).map(g => (
            <ErrorRow key={g.key} g={g} busy={busy} onMark={done => mark([g.key], done)} />
          ))}
          {shown.length > limit && (
            <div className="text-center">
              <Button onClick={() => setLimit(n => n + PAGE)}>{x.more(shown.length - limit)}</Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const when = (iso: string) => serverTime(iso)?.toLocaleString() ?? "—";

type Words = ReturnType<typeof useT>["t"]["errors"];

/** The line an error is read by. A refused send's own text is some server's
 *  HTML; which answer it was is what says something. */
function headline(g: ErrorGroup, x: Words): string {
  if (g.source === "send") return g.status_code ? x.sendRefused(g.status_code) : x.sendUnanswered;
  if (g.source === "amp") return x.ampFailed(g.rotator ?? "");
  // A run's summary is a line and then its causes: the first one with it.
  return g.message.split("\n").map(l => l.trim()).filter(Boolean).slice(0, 2).join(" ") || "—";
}

function ErrorRow({ g, busy, onMark }: { g: ErrorGroup; busy: boolean; onMark: (done: boolean) => void }) {
  const { t } = useT();
  const x = t.errors;
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<ErrorDetail | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const head = headline(g, x);
  const places = where(g, { run: x.run });

  // The server's are fetched when looked at — again when it has happened since.
  useEffect(() => {
    if (!open || g.source !== "server") return;
    let stale = false;
    api.serverError(g.key.slice("server:".length))
      .then(d => { if (!stale) { setDetail(d); setFailed(null); } })
      .catch(e => { if (!stale) setFailed(serverMessage(e)); });
    return () => { stale = true; };
  }, [open, g.key, g.source, g.last_at]);

  async function copy() {
    try {
      // Copied without being opened first: with its traceback all the same.
      const full = g.source === "server" ? detail ?? await api.serverError(g.key.slice("server:".length)).catch(() => null) : null;
      await navigator.clipboard.writeText(asText(g, head, places, when, full));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard on a plain-http address: open the row and select the text.
      setOpen(true);
    }
  }

  const link = g.run_id !== undefined ? { href: `/runs/${g.run_id}`, label: x.openRun }
    : g.source === "send" && g.project_id ? { href: `/projects/${g.project_id}#blocks`, label: x.openBlocks }
      : g.source === "amp" && g.project_id ? { href: `/projects/${g.project_id}`, label: x.openProject } : null;

  return (
    <div className={`rounded-xl border bg-white px-4 py-3 shadow-sm dark:bg-slate-900 ${
      g.dismissed_at ? "border-slate-200 opacity-60 dark:border-slate-800"
        : g.level === "error" ? "border-l-4 border-slate-200 border-l-red-500 dark:border-slate-800 dark:border-l-red-500"
          : "border-l-4 border-slate-200 border-l-amber-400 dark:border-slate-800 dark:border-l-amber-500"
    }`}>
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1 basis-80 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={g.level === "error" ? "bad" : "warn"} icon={SOURCE_ICON[g.source]}>{x.sources[g.source]}</Pill>
            {g.count > 1 && <Pill tone="neutral" title={x.countHint(g.count)}>×{g.count.toLocaleString()}</Pill>}
            <span className="text-xs text-slate-500 dark:text-slate-400">
              {when(g.last_at)}
              {g.count > 1 && <> · {x.since(when(g.first_at))}</>}
            </span>
          </div>
          <button
            type="button"
            onClick={() => setOpen(o => !o)}
            aria-expanded={open}
            className={`w-full break-words text-left text-sm font-medium text-slate-900 hover:underline dark:text-slate-100 ${open ? "block" : "line-clamp-2"}`}
          >
            {head}
          </button>
          {places.length > 0 && <div className="break-words text-xs text-slate-500 dark:text-slate-400">{places.join(" · ")}</div>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {link && (
            <Link href={link.href} className="rounded-lg border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              {link.label}
            </Link>
          )}
          <Button size="sm" onClick={copy}>
            <Icon name={copied ? "check" : "copy"} className="h-3 w-3" />
            {copied ? t.tools.proxyChecker.exchange.copied : t.common.copy}
          </Button>
          <Button size="sm" disabled={busy} onClick={() => onMark(!g.dismissed_at)}>
            {g.dismissed_at ? x.restore : x.done}
          </Button>
        </div>
      </div>

      {open && (
        <div className="mt-3 space-y-3 border-t border-slate-200 pt-3 dark:border-slate-800">
          {failed && <ErrorNote>{failed}</ErrorNote>}
          <Block title={x.message} text={(detail?.message ?? g.message) || "—"} />
          {g.source === "server" && detail === null && !failed && (
            <div className="text-xs text-slate-500">{t.common.loading}</div>
          )}
          {detail?.traceback && <Block title={x.traceback} text={detail.traceback.trimEnd()} tail />}
          {detail && detail.recent.length > 1 && (
            <div className="space-y-1">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">{x.recent(detail.recent.length)}</div>
              <ul className="max-h-56 space-y-1 overflow-y-auto text-xs">
                {detail.recent.map((r, i) => (
                  <li key={i} className="break-words">
                    <span className="tabular-nums text-slate-500 dark:text-slate-400">{when(r.at)}</span>
                    {" — "}{r.message}
                    {r.context?.request && <span className="text-slate-500 dark:text-slate-400"> · {r.context.request}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** A piece of text as it is. `tail`: open at its end, which in a traceback is
 *  where the error is. */
function Block({ title, text, tail }: { title: string; text: string; tail?: boolean }) {
  return (
    <div className="space-y-1">
      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">{title}</div>
      <pre
        ref={el => { if (el && tail) el.scrollTop = el.scrollHeight; }}
        className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-100 p-3 font-mono text-xs leading-relaxed text-slate-800 dark:bg-slate-950 dark:text-slate-200"
      >
        {text}
      </pre>
    </div>
  );
}
