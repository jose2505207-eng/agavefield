"use client";

import { useEffect, useState } from "react";
import { ClipboardList, Plus, Send, MapPin, CalendarClock, User, Pencil, XCircle, Link2, Copy, Check } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "@/components/status-badge";
import { EmptyState } from "@/components/empty-state";
import { DemoBadge } from "@/components/demo-badge";
import {
  getWorkOrders, listActivities, listAssignees, listProducts, createWorkOrder, sendWorkOrder,
  updateWorkOrder, cancelWorkOrder, generateWorkOrderLink, listPlantings, listLots,
} from "@/lib/api";
import type { Lot, Planting } from "@/lib/types";
import { useAuth } from "@/lib/auth";
import { DEMO_WORK_ORDERS } from "@/lib/demo";

const OPEN = ["draft", "scheduled", "sent", "in_progress"];
// Header fields can still be edited while the order hasn't been started/closed.
const EDITABLE = ["draft", "scheduled", "sent"];
// Cancelling is allowed while the order is still open (mirrors the backend guard).
const CANCELLABLE = ["draft", "scheduled", "sent", "in_progress"];

export default function WorkOrdersPage() {
  const { isDemo, loading: authLoading } = useAuth();
  const [rows, setRows] = useState<any[] | null>(null);
  const [activities, setActivities] = useState<any[]>([]);
  const [products, setProducts] = useState<any[]>([]);
  const [assignees, setAssignees] = useState<any[]>([]);
  const [plantings, setPlantings] = useState<Planting[]>([]);
  const [lots, setLots] = useState<Lot[]>([]);
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<any | null>(null);
  const [cancelling, setCancelling] = useState<any | null>(null);
  const [linkFor, setLinkFor] = useState<{ id: number; link: string } | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null);

  async function load() {
    if (isDemo) {
      setRows(DEMO_WORK_ORDERS);
      setActivities([]);
      setProducts([]);
      setAssignees([]);
      setPlantings([]);
      setLots([]);
      return;
    }
    try {
      const [wo, acts, prods, asg, plts, lts] = await Promise.all([
        getWorkOrders(false), listActivities(), listProducts(), listAssignees(),
        listPlantings(), listLots(),
      ]);
      setActivities(Array.isArray(acts) ? acts : []);
      setProducts(Array.isArray(prods) ? prods : []);
      setAssignees(Array.isArray(asg) ? asg : []);
      setPlantings(Array.isArray(plts) ? plts : []);
      setLots(Array.isArray(lts) ? lts : []);
      setRows(wo.data);
    } catch {
      setRows([]);
      setMsg({ text: "Couldn't load work orders — the API is unreachable.", ok: false });
    }
  }
  useEffect(() => { if (!authLoading) load(); }, [authLoading, isDemo]);

  async function onSend(id: number) {
    setBusyId(id);
    try {
      const r = await sendWorkOrder(id);
      const recips: { email: string; delivered: boolean }[] = r.recipients || [];
      const delivered = recips.filter((x) => x.delivered).map((x) => x.email);
      const failed = recips.filter((x) => !x.delivered).map((x) => x.email);
      if (r.all_delivered) {
        setMsg({ text: `Emailed the completion link to ${delivered.join(", ")}`, ok: true });
        setLinkFor(null);
      } else {
        // Delivery failed for some/all recipients (commonly an unverified sender
        // domain). Surface the truth and show the link so it can be shared manually.
        if (r.link) setLinkFor({ id, link: r.link });
        const okPart = delivered.length ? ` Delivered to ${delivered.join(", ")}.` : "";
        setMsg({
          text: `Email couldn't be delivered to ${failed.join(", ")}.${okPart} Copy the link below to share manually — for direct email, verify a sender domain in Resend.`,
          ok: false,
        });
      }
      load();
    } catch (e: any) { setMsg({ text: e.message, ok: false }); } finally { setBusyId(null); }
  }

  // Cancelling is one-way and kills the worker's live link, so it goes through
  // an explicit in-app confirmation step (a native confirm() can be suppressed
  // by the browser after the first dialog, which made this look instant).
  async function onCancelConfirmed(wo: any) {
    setCancelling(null);
    setBusyId(wo.id);
    try {
      await cancelWorkOrder(wo.id);
      setMsg({ text: `${wo.work_order_code} cancelled`, ok: true });
      if (linkFor?.id === wo.id) setLinkFor(null);
      load();
    } catch (e: any) { setMsg({ text: e.message, ok: false }); } finally { setBusyId(null); }
  }

  async function onGetLink(id: number, status: string) {
    setBusyId(id);
    try {
      const r = await generateWorkOrderLink(id);
      setLinkFor({ id, link: r.link });
      // Minting a link is the same status transition as Send — say so, rather
      // than letting the order quietly flip to "Sent" with no explanation.
      setMsg({
        text: status === "draft"
          ? "Shareable link ready — copy it below. The order is now marked Sent."
          : "Fresh link ready — copy it below. Any previous link has stopped working.",
        ok: true,
      });
      load();
    } catch (e: any) { setMsg({ text: e.message, ok: false }); } finally { setBusyId(null); }
  }

  return (
    <>
      <PageHeader
        title="Work Orders"
        subtitle="Plan, assign, and send checklist work orders to the field"
        actions={
          <div className="flex items-center gap-2">
            {isDemo && <DemoBadge />}
            <Button onClick={() => setShowForm((s) => !s)}><Plus className="h-4 w-4" /> New work order</Button>
          </div>
        }
      />

      {msg && (
        <div className={`mb-4 rounded-xl border p-3 text-sm ${msg.ok ? "border-agave/30 bg-agave-light text-agave-deep" : "border-danger/30 bg-[#F7E0E0] text-danger"}`}>
          {msg.text}
        </div>
      )}

      {cancelling && (
        <ConfirmCancelDialog
          wo={cancelling}
          onDismiss={() => setCancelling(null)}
          onConfirm={() => onCancelConfirmed(cancelling)}
        />
      )}

      {showForm && (
        <NewWorkOrderForm
          activities={activities}
          products={products}
          assignees={assignees}
          plantings={plantings}
          lots={lots}
          onCancel={() => setShowForm(false)}
          onCreated={(code) => { setShowForm(false); setMsg({ text: `Created ${code}`, ok: true }); load(); }}
          onError={(t) => setMsg({ text: t, ok: false })}
        />
      )}

      {editing && (
        <EditWorkOrderForm
          wo={editing}
          assignees={assignees}
          lots={lots}
          onCancel={() => setEditing(null)}
          onSaved={() => { setEditing(null); setMsg({ text: "Work order updated", ok: true }); load(); }}
          onError={(t) => setMsg({ text: t, ok: false })}
        />
      )}

      {rows === null ? (
        <div className="space-y-3">{[0, 1, 2].map((i) => <div key={i} className="h-20 animate-pulse rounded-xl border border-line bg-white" />)}</div>
      ) : rows.length === 0 ? (
        <EmptyState icon={ClipboardList} title="No work orders yet" description="Create your first work order to assign field activities." />
      ) : (
        <div className="space-y-3">
          {rows.map((w) => (
            <Card key={w.id ?? w.work_order_code}>
              <CardContent className="py-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs text-ink-muted">{w.work_order_code}</span>
                      <StatusBadge status={w.status} />
                    </div>
                    <p className="mt-1 truncate text-sm font-medium text-ink">{w.title}</p>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
                      {w.lot_id && (
                        <span className="inline-flex items-center gap-1">
                          <MapPin className="h-3.5 w-3.5" />
                          {lots.find((l) => l.id === w.lot_id)?.lot_code ?? `Lot ${w.lot_id}`}
                        </span>
                      )}
                      {w.due_date && <span className="inline-flex items-center gap-1"><CalendarClock className="h-3.5 w-3.5" />{String(w.due_date).slice(0, 10)}</span>}
                      {(w.assignees?.length ? w.assignees : (w.assigned_to_email ? [{ email: w.assigned_to_email }] : [])).map((a: any, i: number) => (
                        <span key={i} className="inline-flex items-center gap-1"><User className="h-3.5 w-3.5" />{a.full_name || a.email}</span>
                      ))}
                    </div>
                  </div>
                  {w.id != null && OPEN.includes(w.status) && (
                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
                      {EDITABLE.includes(w.status) && (
                        <Button variant="ghost" size="sm" disabled={isDemo || busyId === w.id} onClick={() => setEditing(w)}>
                          <Pencil className="h-4 w-4" /> Edit
                        </Button>
                      )}
                      <Button
                        variant="ghost" size="sm" disabled={isDemo || busyId === w.id}
                        title="Mint a shareable completion link (WhatsApp, QR, printed). Marks the order Sent — same transition as Send, without the email."
                        onClick={() => onGetLink(w.id, w.status)}
                      >
                        <Link2 className="h-4 w-4" /> {busyId === w.id ? "…" : "Get link"}
                      </Button>
                      {w.status !== "in_progress" && (
                        <Button
                          variant="secondary" size="sm" disabled={isDemo || busyId === w.id}
                          title="Email the completion link to every assignee. Marks the order Sent."
                          onClick={() => onSend(w.id)}
                        >
                          <Send className="h-4 w-4" /> Send by email
                        </Button>
                      )}
                      {CANCELLABLE.includes(w.status) && (
                        <Button variant="ghost" size="sm" className="text-danger" disabled={isDemo || busyId === w.id} onClick={() => setCancelling(w)}>
                          <XCircle className="h-4 w-4" /> Cancel
                        </Button>
                      )}
                    </div>
                  )}
                </div>
                {linkFor && linkFor.id === w.id && <ShareableLink link={linkFor.link} />}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

function ConfirmCancelDialog({ wo, onDismiss, onConfirm }: {
  wo: any; onDismiss: () => void; onConfirm: () => void;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-ink/40" onClick={onDismiss} />
      <div className="relative z-10 w-full max-w-md rounded-2xl border border-line bg-white p-5 shadow-lift">
        <h3 className="text-sm font-semibold text-ink">Cancel {wo.work_order_code}?</h3>
        <p className="mt-2 text-sm text-ink-soft">{wo.title}</p>
        <ul className="mt-3 space-y-1 text-xs text-ink-muted">
          <li>• Cancelling can&apos;t be undone — the order stays in the record as cancelled.</li>
          <li>• Any completion link already shared with the field stops working immediately.</li>
        </ul>
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="ghost" onClick={onDismiss}>Keep it open</Button>
          <Button variant="secondary" className="text-danger" onClick={onConfirm}>
            <XCircle className="h-4 w-4" /> Cancel work order
          </Button>
        </div>
      </div>
    </div>
  );
}

// Lot is a foreign key, not free text: this used to be a number input, so a
// real lot code like "LOT-01" was silently mangled to "-01" and then dropped
// server-side as a nonexistent id. Pick from the org's lots instead.
function LotSelect({ lots, value, onChange, disabled, className }: {
  lots: Lot[]; value: string; onChange: (v: string) => void;
  disabled?: boolean; className: string;
}) {
  if (lots.length === 0) {
    return (
      <p className="rounded-xl bg-[#FBEFD9] p-3 text-xs text-warn">
        No lots yet — create one in Fields &amp; Crops, then pick it here.
      </p>
    );
  }
  return (
    <select className={className} value={value} disabled={disabled}
      onChange={(e) => onChange(e.target.value)}>
      <option value="">No lot</option>
      {lots.map((l) => (
        <option key={l.id} value={l.id}>
          {l.lot_code}{l.crop_type ? ` — ${l.crop_type}` : ""}
        </option>
      ))}
    </select>
  );
}

function AssigneeMultiSelect({ assignees, selected, onChange }: {
  assignees: any[]; selected: number[]; onChange: (ids: number[]) => void;
}) {
  function toggle(id: number) {
    onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  }
  if (assignees.length === 0) {
    return (
      <p className="rounded-xl bg-[#FBEFD9] p-3 text-xs text-warn">
        No assignees yet — add field workers in Catalogs → Assignees, then pick them here.
      </p>
    );
  }
  return (
    <div className="max-h-40 space-y-1 overflow-auto rounded-xl border border-line bg-white p-2">
      {assignees.map((a) => (
        <label key={a.id} className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-sand">
          <input type="checkbox" checked={selected.includes(a.id)} onChange={() => toggle(a.id)} />
          <span className="text-ink">{a.full_name}</span>
          <span className="text-xs text-ink-muted">— {a.email}</span>
        </label>
      ))}
    </div>
  );
}

function ShareableLink({ link }: { link: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked — the field is selectable as a fallback */ }
  }
  return (
    <div className="mt-3 flex items-center gap-2 rounded-xl border border-agave/30 bg-agave-light p-2">
      <input
        readOnly
        value={link}
        onFocus={(e) => e.currentTarget.select()}
        className="min-w-0 flex-1 bg-transparent px-1 text-xs text-agave-deep focus:outline-none"
      />
      <Button variant="secondary" size="sm" onClick={copy}>
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} {copied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}

function EditWorkOrderForm({ wo, assignees, lots, onCancel, onSaved, onError }: {
  wo: any; assignees: any[]; lots: Lot[];
  onCancel: () => void; onSaved: () => void; onError: (t: string) => void;
}) {
  const [title, setTitle] = useState(wo.title || "");
  const [lot, setLot] = useState(wo.lot_id != null ? String(wo.lot_id) : "");
  const [due, setDue] = useState(wo.due_date ? String(wo.due_date).slice(0, 10) : "");
  const [assigneeIds, setAssigneeIds] = useState<number[]>(
    (wo.assignees || []).map((a: any) => a.assignee_id).filter((x: any) => x != null),
  );
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    try {
      await updateWorkOrder(wo.id, {
        title,
        lot_id: lot ? Number(lot) : null,
        due_date: due ? `${due}T00:00:00` : null,
        assignee_ids: assigneeIds,
      });
      onSaved();
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  const input = "w-full rounded-xl border border-line bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-agave-ring";
  const label = "mb-1 block text-xs font-medium text-ink-soft";

  return (
    <Card className="mb-5">
      <CardContent className="py-5">
        <p className="mb-4 text-sm font-medium text-ink">Edit {wo.work_order_code}</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2"><label className={label}>Title</label>
            <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} /></div>
          <div><label className={label}>Lot</label>
            <LotSelect className={input} lots={lots} value={lot} onChange={setLot} /></div>
          <div><label className={label}>Due date</label>
            <input className={input} value={due} onChange={(e) => setDue(e.target.value)} type="date" /></div>
          <div className="sm:col-span-2"><label className={label}>Assign to {assigneeIds.length > 0 && `(${assigneeIds.length})`}</label>
            <AssigneeMultiSelect assignees={assignees} selected={assigneeIds} onChange={setAssigneeIds} /></div>
        </div>
        <p className="mt-3 text-xs text-ink-muted">
          Checklist items and their locked carbon factors aren&apos;t editable — duplicate the order to change those.
        </p>
        <div className="mt-4 flex justify-end gap-2">
          {/* "Discard", not "Cancel" — cancelling is a destructive lifecycle
              action on the order itself and lives in the row actions. */}
          <Button variant="ghost" onClick={onCancel}>Discard</Button>
          <Button disabled={!title || busy} onClick={submit}>{busy ? "Saving…" : "Save changes"}</Button>
        </div>
      </CardContent>
    </Card>
  );
}

function NewWorkOrderForm({ activities, products, assignees, plantings, lots, onCancel, onCreated, onError }: {
  activities: any[]; products: any[]; assignees: any[]; plantings: Planting[]; lots: Lot[];
  onCancel: () => void; onCreated: (code: string) => void; onError: (t: string) => void;
}) {
  const [title, setTitle] = useState("");
  const [plantingId, setPlantingId] = useState("");
  const [lot, setLot] = useState("");
  const [due, setDue] = useState("");
  const [activityId, setActivityId] = useState(activities[0]?.id ? String(activities[0].id) : "");
  const [productId, setProductId] = useState("");
  const [assigneeIds, setAssigneeIds] = useState<number[]>([]);
  const [surface, setSurface] = useState("");
  const [surfaceUnit, setSurfaceUnit] = useState("ha");
  const [totalProduct, setTotalProduct] = useState("");
  const [totalProductUnit, setTotalProductUnit] = useState("kg");
  const [photos, setPhotos] = useState("1");
  const [busy, setBusy] = useState(false);

  const selectedProduct = products.find((p) => String(p.id) === productId);
  const selectedPlanting = plantings.find((p) => String(p.id) === plantingId);
  // When a planting is chosen it owns the location — derive & lock the lot field.
  const lockedLot = selectedPlanting?.lot_id != null;
  // Spell out what's still missing instead of leaving a dead disabled button.
  const missing: string[] = [];
  if (!title.trim()) missing.push("a title");
  if (!activityId) missing.push(activities.length === 0 ? "an activity in the catalog" : "an activity");
  const canSubmit = missing.length === 0 && !busy;

  async function submit() {
    setBusy(true);
    try {
      const payload = {
        title,
        planting_id: plantingId ? Number(plantingId) : null,
        // Omit lot when a planting supplies it; the server derives it.
        lot_id: lockedLot ? undefined : (lot ? Number(lot) : null),
        due_date: due ? `${due}T00:00:00` : null,
        assignee_ids: assigneeIds,
        items: [{
          activity_id: Number(activityId),
          product_id: productId ? Number(productId) : null,
          planned_surface_area_value: surface ? Number(surface) : null,
          planned_surface_area_unit: surfaceUnit,
          planned_total_product_value: productId && totalProduct ? Number(totalProduct) : null,
          planned_total_product_unit: productId ? totalProductUnit : null,
          required_photo_count: Number(photos) || 0,
        }],
      };
      const r = await createWorkOrder(payload);
      onCreated(r.work_order_code);
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  const input = "w-full rounded-xl border border-line bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-agave-ring";
  const label = "mb-1 block text-xs font-medium text-ink-soft";

  return (
    <Card className="mb-5">
      <CardContent className="py-5">
        {activities.length === 0 && (
          <p className="mb-4 rounded-xl bg-[#FBEFD9] p-3 text-sm text-warn">
            No activities in the catalog yet — add activities (with carbon factors) in Catalogs before creating work orders.
          </p>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2"><label className={label}>Title</label>
            <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Compost application — rows 12–18" /></div>
          <div className="sm:col-span-2"><label className={label}>Planting (optional)</label>
            <select className={input} value={plantingId} onChange={(e) => setPlantingId(e.target.value)}>
              <option value="">No planting (legacy work order)</option>
              {plantings.filter((p) => ["planned", "active"].includes(p.status)).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.planting_code} — {p.crop_common_name ?? p.crop_code}
                  {p.variety_name ? ` / ${p.variety_name}` : ""}
                  {p.lot_id != null ? ` (lot ${p.lot_id})` : ""}
                </option>
              ))}
            </select>
            {selectedPlanting && (
              <p className="mt-1 text-xs text-ink-muted">
                Crop: {selectedPlanting.crop_common_name ?? selectedPlanting.crop_code}
                {selectedPlanting.variety_name ? ` · Variety: ${selectedPlanting.variety_name}` : ""}
                {lockedLot ? " · Lot is set by the planting" : ""}
              </p>
            )}
          </div>
          <div><label className={label}>Lot</label>
            <LotSelect className={input} lots={lots} disabled={lockedLot}
              value={lockedLot ? String(selectedPlanting?.lot_id) : lot} onChange={setLot} /></div>
          <div><label className={label}>Due date</label><input className={input} value={due} onChange={(e) => setDue(e.target.value)} type="date" /></div>
          <div><label className={label}>Activity</label>
            <select className={input} value={activityId} onChange={(e) => setActivityId(e.target.value)}>
              <option value="">Select…</option>
              {activities.map((a) => <option key={a.id} value={a.id}>{a.activity_name}</option>)}
            </select></div>
          <div><label className={label}>Product {products.length === 0 ? "(none in catalog)" : "(optional)"}</label>
            <select className={input} value={productId} onChange={(e) => setProductId(e.target.value)} disabled={products.length === 0}>
              <option value="">(no product)</option>
              {products.map((p) => <option key={p.id} value={p.id}>{p.product_name}</option>)}
            </select></div>
          <div className="sm:col-span-2"><label className={label}>Assign to {assigneeIds.length > 0 && `(${assigneeIds.length})`}</label>
            <AssigneeMultiSelect assignees={assignees} selected={assigneeIds} onChange={setAssigneeIds} /></div>
          <div><label className={label}>Planned surface</label>
            <div className="flex gap-2">
              <input className={input} value={surface} onChange={(e) => setSurface(e.target.value)} type="number" step="any" />
              <select className="rounded-xl border border-line bg-white px-2 text-sm" value={surfaceUnit} onChange={(e) => setSurfaceUnit(e.target.value)}>
                <option value="ha">ha</option><option value="m2">m²</option>
              </select>
            </div></div>
          {productId && (
            <div><label className={label}>Planned total product</label>
              <div className="flex gap-2">
                <input className={input} value={totalProduct} onChange={(e) => setTotalProduct(e.target.value)} type="number" step="any"
                  placeholder={selectedProduct?.default_dose_value ? `dose ${selectedProduct.default_dose_value} ${selectedProduct.default_dose_unit || ""}` : ""} />
                <select className="rounded-xl border border-line bg-white px-2 text-sm" value={totalProductUnit} onChange={(e) => setTotalProductUnit(e.target.value)}>
                  <option value="kg">kg</option><option value="l">L</option>
                </select>
              </div></div>
          )}
          <div><label className={label}>Required photos</label><input className={input} value={photos} onChange={(e) => setPhotos(e.target.value)} type="number" min="0" /></div>
        </div>
        {selectedProduct && (
          <p className="mt-3 rounded-xl bg-agave-light p-3 text-xs text-agave-deep">
            Carbon factor {selectedProduct.carbon_factor_value != null ? `${selectedProduct.carbon_factor_value} ${selectedProduct.carbon_factor_unit || ""}` : "not set"} —
            {" "}locked as a snapshot on this work order at creation.
          </p>
        )}
        <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
          {missing.length > 0 && (
            <p className="mr-auto text-xs text-warn">Still needed: {missing.join(" and ")}.</p>
          )}
          <Button variant="ghost" onClick={onCancel}>Discard</Button>
          <Button disabled={!canSubmit} onClick={submit}>{busy ? "Creating…" : "Create work order"}</Button>
        </div>
      </CardContent>
    </Card>
  );
}
