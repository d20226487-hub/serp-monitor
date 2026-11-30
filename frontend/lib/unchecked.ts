// Why a row of the Blocks tab has no statuses in the chosen period.

import { BlockRow } from "@/lib/api";

export type Unchecked =
  | { why: "geoOff" }
  | { why: "neverSent" }
  /** Reported on, only not in the period. */
  | { why: "otherTime"; at: string }
  | { why: "refused"; at: string; code: number | null }
  | { why: "notRead"; at: string };

const time = (iso: string) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime();

/** An answer as old as the last send, or newer, is the answer to it — outside
 *  the period, or it would be in the row. Only a send NEWER than any answer
 *  can have been refused, or answered without a word about the domain. */
export function whyUnchecked(r: Pick<BlockRow, "sending" | "last_send" | "last_check">): Unchecked {
  if (!r.sending) return { why: "geoOff" };
  const { last_send: sent, last_check: checked } = r;
  if (checked && (!sent || time(checked) >= time(sent.at))) return { why: "otherTime", at: checked };
  if (!sent) return { why: "neverSent" };
  return sent.ok ? { why: "notRead", at: sent.at } : { why: "refused", at: sent.at, code: sent.status_code };
}
