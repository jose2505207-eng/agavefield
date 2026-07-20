"use client";

import { useEffect, useState } from "react";
import { Target, Clock, CheckCircle2, XCircle, HelpCircle } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/empty-state";
import { DemoBadge } from "@/components/demo-badge";
import { listOutcomes, recordOutcome } from "@/lib/api";
import type { OutcomeObservation } from "@/lib/types";
import { useAuth } from "@/lib/auth";

const input =
  "w-full rounded-xl border border-line bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-agave-ring";

function ResultBadge({ o }: { o: OutcomeObservation }) {
  if (o.status === "scheduled") {
    return <Badge>{o.is_overdue ? "Overdue" : "Scheduled"}</Badge>;
  }
  const map: Record<string, { icon: any; text: string }> = {
    met: { icon: CheckCircle2, text: "Met" },
    not_met: { icon: XCircle, text: "Not met" },
    inconclusive: { icon: HelpCircle, text: "Recorded" },
  };
  const r = map[o.result ?? "inconclusive"] ?? map.inconclusive;
  const Icon = r.icon;
  return (
    <span className="inline-flex items-center gap-1 text-xs">
      <Icon className="h-3.5 w-3.5" /> {r.text}
    </span>
  );
}

export default function OutcomesPage() {
  const { isDemo, loading: authLoading, can } = useAuth();
  const canRecord = can("can_review_work_orders");

  const [rows, setRows] = useState<OutcomeObservation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null);
  const [recordingId, setRecordingId] = useState<number | null>(null);

  async function load() {
    setError(null);
    if (isDemo) {
      setRows([]);
      return;
    }
    try {
      setRows(await listOutcomes());
    } catch {
      setRows([]);
      setError("Couldn't load outcomes — the API is unreachable.");
    }
  }
  useEffect(() => {
    if (!authLoading) load();
  }, [authLoading, isDemo]);

  const scheduled = (rows ?? []).filter((o) => o.status === "scheduled");
  const recorded = (rows ?? []).filter((o) => o.status === "recorded");

  return (
    <>
      <PageHeader
        title="Outcomes & Learning"
        subtitle="Proof of what happened because the work was done — baseline vs. measured result"
      />
      {isDemo && <DemoBadge />}
      {msg && (
        <div className={`mb-4 rounded-xl p-3 text-sm ${msg.ok ? "bg-[#E8F3E8] text-ok" : "bg-[#FBE9E9] text-danger"}`}>
          {msg.text}
        </div>
      )}
      {error && <div className="mb-4 rounded-xl bg-[#FBE9E9] p-3 text-sm text-danger">{error}</div>}

      {rows === null ? (
        <p className="text-sm text-ink-muted">Loading…</p>
      ) : rows.length === 0 ? (
        <EmptyState icon={Target} title="No outcomes yet"
          description="Define an expected outcome on a work order (baseline, target, follow-up date). When the work is approved, its follow-up measurement is scheduled here automatically." />
      ) : (
        <>
          <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold text-ink">
            <Clock className="h-4 w-4" /> Follow-ups due ({scheduled.length})
          </h2>
          {scheduled.length === 0 ? (
            <p className="mb-6 text-sm text-ink-muted">Nothing pending measurement.</p>
          ) : (
            <div className="mb-8 space-y-3">
              {scheduled.map((o) => (
                <Card key={o.id}><CardContent className="py-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-ink">{o.metric}</span>
                        {o.unit && <span className="text-xs text-ink-muted">({o.unit})</span>}
                        <ResultBadge o={o} />
                      </div>
                      <p className="mt-1 text-xs text-ink-soft">
                        WO #{o.work_order_id}
                        {o.baseline_value != null && ` · baseline ${o.baseline_value}`}
                        {(o.acceptable_min != null || o.acceptable_max != null) &&
                          ` · target ${o.acceptable_min ?? "–"}…${o.acceptable_max ?? "–"}`}
                        {o.due_date && ` · due ${o.due_date.slice(0, 10)}`}
                        {o.responsible_person && ` · ${o.responsible_person}`}
                      </p>
                    </div>
                    {canRecord && !isDemo && (
                      <Button variant="ghost" onClick={() => setRecordingId(recordingId === o.id ? null : o.id)}>
                        Record result
                      </Button>
                    )}
                  </div>
                  {recordingId === o.id && (
                    <RecordForm
                      obs={o}
                      onCancel={() => setRecordingId(null)}
                      onSaved={(res) => { setRecordingId(null); setMsg({ text: `Recorded ${o.metric}: ${res}`, ok: true }); load(); }}
                      onError={(t) => setMsg({ text: t, ok: false })}
                    />
                  )}
                </CardContent></Card>
              ))}
            </div>
          )}

          <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold text-ink">
            <CheckCircle2 className="h-4 w-4" /> Recorded ({recorded.length})
          </h2>
          {recorded.length === 0 ? (
            <p className="text-sm text-ink-muted">No measurements recorded yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] text-sm">
                <thead>
                  <tr className="border-b border-line text-left text-xs text-ink-soft">
                    <th className="py-2 pr-4">Metric</th>
                    <th className="py-2 pr-4">WO</th>
                    <th className="py-2 pr-4">Baseline</th>
                    <th className="py-2 pr-4">Measured</th>
                    <th className="py-2 pr-4">Δ</th>
                    <th className="py-2 pr-4">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {recorded.map((o) => (
                    <tr key={o.id} className="border-b border-line/60">
                      <td className="py-2 pr-4">{o.metric}{o.unit ? ` (${o.unit})` : ""}</td>
                      <td className="py-2 pr-4">#{o.work_order_id}</td>
                      <td className="py-2 pr-4">{o.baseline_value ?? "—"}</td>
                      <td className="py-2 pr-4 font-medium">{o.measured_value ?? "—"}</td>
                      <td className="py-2 pr-4">{o.delta_vs_baseline != null ? (o.delta_vs_baseline > 0 ? `+${o.delta_vs_baseline}` : o.delta_vs_baseline) : "—"}</td>
                      <td className="py-2 pr-4"><ResultBadge o={o} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}

function RecordForm({ obs, onCancel, onSaved, onError }: {
  obs: OutcomeObservation;
  onCancel: () => void; onSaved: (result: string) => void; onError: (t: string) => void;
}) {
  const [value, setValue] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    try {
      const r = await recordOutcome(obs.id, {
        measured_value: Number(value),
        notes: notes.trim() || undefined,
      });
      onSaved(r.result ?? "recorded");
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="mt-4 grid gap-3 border-t border-line pt-4 sm:grid-cols-[1fr_2fr_auto] sm:items-end">
      <div>
        <label className="mb-1 block text-xs font-medium text-ink-soft">Measured value{obs.unit ? ` (${obs.unit})` : ""}</label>
        <input className={input} type="number" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-ink-soft">Notes (optional)</label>
        <input className={input} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </div>
      <div className="flex gap-2">
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
        <Button disabled={value === "" || busy} onClick={submit}>{busy ? "Saving…" : "Save"}</Button>
      </div>
    </div>
  );
}
