"use client";
import { useParams } from "next/navigation";
import { CheckGroupPage } from "@/components/check-groups";

/** One group of the scheduled checks. See components/check-groups.tsx. */
export default function Page() {
  const params = useParams<{ id: string; group: string }>();
  return <CheckGroupPage projectId={Number(params.id)} groupId={Number(params.group)} />;
}
