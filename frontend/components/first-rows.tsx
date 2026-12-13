"use client";
import { ReactNode, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useT } from "@/lib/i18n";
import { Button } from "@/components/ui";

/** How many rows a long table opens with (user, 2026-12-13: "Show the first 50
 *  and hide the rest behind the button"). */
export const FIRST_ROWS = 50;

/**
 * A table's first rows, and the button that shows the rest — or puts them away
 * again. `more` goes right under the table; it is null for a table short
 * enough to have nothing to hide.
 *
 * Putting the rest away takes hundreds of rows out from above the button that
 * was pressed, so the page is scrolled with it: the button stays on screen.
 */
export function useFirstRows<T>(rows: T[], first = FIRST_ROWS): { shown: T[]; more: ReactNode } {
  const { t } = useT();
  const [all, setAll] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  if (rows.length <= first) return { shown: rows, more: null };

  function toggle() {
    flushSync(() => setAll(v => !v));
    if (all) box.current?.scrollIntoView({ block: "center" });
  }
  return {
    shown: all ? rows : rows.slice(0, first),
    more: (
      <div ref={box} className="flex flex-wrap items-center gap-2 pt-1.5">
        <Button size="sm" onClick={toggle}>
          {all ? t.common.showFirst(first) : t.common.showRest(rows.length - first)}
        </Button>
        <span className="text-xs tabular-nums text-slate-500 dark:text-slate-400">
          {t.common.rowsShown(all ? rows.length : first, rows.length)}
        </span>
      </div>
    ),
  };
}
