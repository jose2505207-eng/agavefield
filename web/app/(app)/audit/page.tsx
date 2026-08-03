"use client";

import { useEffect, useState } from "react";
import { ScrollText, User, Clock } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/empty-state";
import { AccessDeniedState } from "@/components/access-denied-state";
import { DemoBadge } from "@/components/demo-badge";
import { listAudit, type AuditEntry } from "@/lib/api";
import { useAuth } from "@/lib/auth";

// The audit trail answers "who changed what, when, and why" — it is the
// accountability record, distinct from the Evidence Timeline (which is the
// agronomic life history of a lot). They used to share one route and one view.
const ACTION_VARIANT: Record<string, any> = {
  create: "muted",
  update: "info",
  submit: "warn",
  approve: "ok",
  reject: "danger",
  request_correction: "warn",
  cancel: "danger",
  send_email: "info",
  generate_link: "info",
  status_transition: "info",
  login: "muted",
  member_created: "info",
  role_changed: "warn",
  permissions_changed: "warn",
  user_created: "info",
  invite_created: "info",
  invite_accepted: "ok",
};

function fmt(v?: string | null) {
  if (!v) return "—";
  const d = new Date(v.endsWith("Z") ? v : `${v}Z`);
  if (isNaN(+d)) return String(v).slice(0, 19).replace("T", " ");
  return d.toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function summarize(e: AuditEntry): string | null {
  const parts: string[] = [];
  const from = e.old_values?.status;
  const to = e.new_values?.status;
  if (from != null || to != null) parts.push(`${from ?? "—"} → ${to ?? "—"}`);
  if (e.new_values?.code) parts.push(String(e.new_values.code));
  if (e.new_values?.title) parts.push(String(e.new_values.title));
  if (e.new_values?.role) parts.push(`role: ${e.new_values.role}`);
  if (e.new_values?.recipient) parts.push(String(e.new_values.recipient));
  return parts.length ? parts.join(" · ") : null;
}

export default function AuditPage() {
  const { isDemo, loading: authLoading } = useAuth();
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [denied, setDenied] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (authLoading) return;
    (async () => {
      setErr(null);
      setDenied(false);
      try {
        setRows(await listAudit());
      } catch (e: any) {
        if (String(e?.message || "").includes("403")) {
          setDenied(true);
        } else {
          // Never render "no history" when the read actually failed.
          setErr("Couldn't load the audit trail — the API is unreachable. This is not an empty record.");
        }
        setRows([]);
      }
    })();
  }, [authLoading]);

  return (
    <>
      <PageHeader
        title="Audit Trail"
        subtitle="Append-only record of every create, update, submit, review, send and permission change — who did it, when, and why"
        actions={isDemo ? <DemoBadge /> : undefined}
      />

      {denied ? (
        <AccessDeniedState description="Viewing the organization-wide audit trail needs export or organization-settings permission." />
      ) : err ? (
        <div className="rounded-xl border border-danger/30 bg-[#F7E0E0] p-4 text-sm text-danger">{err}</div>
      ) : rows === null ? (
        <div className="space-y-2">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="h-14 animate-pulse rounded-xl border border-line bg-white" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={ScrollText}
          title="No audit entries yet"
          description="Every recorded action — creating and sending work orders, field submissions, reviewer decisions, permission changes — lands here permanently."
        />
      ) : (
        <Card>
          <CardContent className="overflow-x-auto pt-5">
            <table className="w-full min-w-[720px] text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-muted">
                  <th className="py-2 pr-3 font-medium">When</th>
                  <th className="py-2 pr-3 font-medium">Action</th>
                  <th className="py-2 pr-3 font-medium">Entity</th>
                  <th className="py-2 pr-3 font-medium">Details</th>
                  <th className="py-2 font-medium">Actor</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((e) => (
                  <tr key={e.id} className="border-b border-line/60 last:border-0 align-top">
                    <td className="whitespace-nowrap py-2.5 pr-3 text-ink-soft">
                      <span className="inline-flex items-center gap-1.5">
                        <Clock className="h-3.5 w-3.5 text-ink-muted" />{fmt(e.timestamp)}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3">
                      <Badge variant={ACTION_VARIANT[e.action] ?? "muted"}>
                        {e.action.replace(/_/g, " ")}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-ink-soft">
                      {e.entity_type.replace(/_/g, " ")}
                      {e.entity_id != null ? ` #${e.entity_id}` : ""}
                    </td>
                    <td className="py-2.5 pr-3 text-ink">
                      {summarize(e) ?? <span className="text-ink-muted">—</span>}
                      {e.reason && <p className="text-xs italic text-ink-muted">“{e.reason}”</p>}
                    </td>
                    <td className="py-2.5 text-ink-soft">
                      <span className="inline-flex items-center gap-1.5">
                        <User className="h-3.5 w-3.5 text-ink-muted" />
                        {e.changed_by || e.changed_by_email || "system"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-4 text-xs text-ink-muted">
              Showing the {rows.length} most recent entries. Audit records are never edited or deleted.
            </p>
          </CardContent>
        </Card>
      )}
    </>
  );
}
