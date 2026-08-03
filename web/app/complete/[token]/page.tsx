"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Leaf, MapPin, Loader2, Camera, CheckCircle2, AlertTriangle, Sprout,
  WifiOff, Wifi, ShieldCheck, X, CloudUpload, Clock,
} from "lucide-react";
import { getCompletionData, uploadCompletionPhoto, submitCompletion } from "@/lib/api";
import {
  enqueueSubmission, listQueued, removeQueued, isSupported,
  type QueuedPhoto,
} from "@/lib/offline-queue";

// Standalone mobile-first worker page. Rendered bare (no admin shell). Designed
// for the field: primes camera + location permissions up front, holds photos
// locally (no upload until submit), and queues the whole submission offline so a
// worker with no reception never loses their work — it auto-sends on reconnect.

type Gps = { lat: number; lon: number; acc: number; at: string } | null;
type LocalPhoto = { url: string; file: File };
type ItemState = { surface: string; surfaceUnit: string; product: string; productUnit: string; note: string; photos: LocalPhoto[] };
type Perm = "unknown" | "granted" | "denied";

function isNetworkError(e: any): boolean {
  if (typeof navigator !== "undefined" && !navigator.onLine) return true;
  if (e instanceof TypeError) return true;
  return /failed to fetch|networkerror|load failed|network request failed/i.test(e?.message || "");
}

export default function CompletePage({ params }: { params: { token: string } }) {
  const token = params.token;
  const [wo, setWo] = useState<any>(null);
  const [items, setItems] = useState<any[]>([]);
  const [state, setState] = useState<Record<number, ItemState>>({});
  const [who, setWho] = useState("");
  const [gps, setGps] = useState<Gps>(null);
  const [gpsMsg, setGpsMsg] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState<{ text: string; queued: boolean } | null>(null);

  const [online, setOnline] = useState(true);
  const [showPerm, setShowPerm] = useState(false);
  const [queuedCount, setQueuedCount] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const syncingRef = useRef(false);

  // ---- Load work order ----
  useEffect(() => {
    (async () => {
      try {
        const data = await getCompletionData(token);
        setWo(data.work_order);
        setItems(data.items || []);
        const init: Record<number, ItemState> = {};
        (data.items || []).forEach((it: any) => {
          init[it.id] = { surface: "", surfaceUnit: it.planned_surface_unit || "ha", product: "", productUnit: "kg", note: "", photos: [] };
        });
        setState(init);
        setShowPerm(true); // prime permissions once the order is on screen
      } catch (e: any) {
        setError(e.message || "Could not load this work order");
      } finally {
        setLoading(false);
      }
    })();
  }, [token]);

  // ---- Online/offline tracking ----
  useEffect(() => {
    const set = () => setOnline(navigator.onLine);
    set();
    window.addEventListener("online", set);
    window.addEventListener("offline", set);
    return () => {
      window.removeEventListener("online", set);
      window.removeEventListener("offline", set);
    };
  }, []);

  // ---- Offline queue sync ----
  const refreshQueued = useCallback(async () => {
    if (!isSupported()) return;
    try { setQueuedCount((await listQueued()).length); } catch { /* ignore */ }
  }, []);

  const syncQueue = useCallback(async () => {
    if (syncingRef.current || !isSupported() || !navigator.onLine) return;
    syncingRef.current = true;
    setSyncing(true);
    try {
      const queued = await listQueued();
      for (const q of queued) {
        try {
          const idsByItem: Record<number, number[]> = {};
          for (const ph of q.photos) {
            const file = new File([ph.blob], ph.name || "photo.jpg", { type: ph.type || "image/jpeg" });
            const j = await uploadCompletionPhoto(q.token, file, ph.workOrderItemId, ph.gps || undefined);
            (idsByItem[ph.workOrderItemId] ||= []).push(j.id);
          }
          const payload = {
            ...q.payload,
            items: (q.payload.items || []).map((it: any) => ({
              ...it, evidence_photo_ids: idsByItem[it.work_order_item_id] || [],
            })),
          };
          await submitCompletion(q.token, payload);
          await removeQueued(q.id);
        } catch (e) {
          if (isNetworkError(e)) break; // still offline — stop, retry on next reconnect
          // Non-network error (e.g. expired link): leave queued and stop so we
          // don't spin. The worker can be re-issued a link if needed.
          break;
        }
      }
    } finally {
      await refreshQueued();
      syncingRef.current = false;
      setSyncing(false);
    }
  }, [refreshQueued]);

  useEffect(() => {
    refreshQueued();
    syncQueue();
    const onOnline = () => syncQueue();
    window.addEventListener("online", onOnline);
    return () => window.removeEventListener("online", onOnline);
  }, [refreshQueued, syncQueue]);

  function patch(id: number, p: Partial<ItemState>) {
    setState((s) => ({ ...s, [id]: { ...s[id], ...p } }));
  }

  function captureLocation(): Promise<Perm> {
    return new Promise((resolve) => {
      if (!navigator.geolocation) { setGpsMsg("Geolocation not supported on this device."); resolve("denied"); return; }
      setGpsMsg("Getting location…");
      navigator.geolocation.getCurrentPosition(
        (p) => {
          setGps({ lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy, at: new Date().toISOString() });
          setGpsMsg("");
          resolve("granted");
        },
        (e) => { setGpsMsg(`Could not get location: ${e.message}`); resolve("denied"); },
        { enableHighAccuracy: true, timeout: 15000 },
      );
    });
  }

  // Photos are held locally (object URL for preview) and uploaded only at submit.
  function addPhoto(id: number, file: File | undefined) {
    if (!file) return;
    patch(id, { photos: [...state[id].photos, { url: URL.createObjectURL(file), file }] });
  }
  function removePhoto(id: number, idx: number) {
    const photos = state[id].photos.slice();
    const [removed] = photos.splice(idx, 1);
    if (removed) URL.revokeObjectURL(removed.url);
    patch(id, { photos });
  }

  function buildPayloadItems(withIds: Record<number, number[]> | null) {
    return items.map((it) => {
      const s = state[it.id];
      return {
        work_order_item_id: it.id,
        actual_surface_area_value: s.surface ? Number(s.surface) : null,
        actual_surface_area_unit: s.surfaceUnit || null,
        actual_total_product_value: s.product ? Number(s.product) : null,
        actual_total_product_unit: s.productUnit || null,
        manual_note: s.note || null,
        evidence_photo_ids: withIds ? (withIds[it.id] || []) : [],
      };
    });
  }

  function commonPayload() {
    return {
      responsible_person: who || null,
      submitted_by_name: who || null,
      gps_latitude: gps?.lat ?? null, gps_longitude: gps?.lon ?? null,
      gps_accuracy: gps?.acc ?? null, gps_captured_at: gps?.at ?? null,
      execution_completed_at: new Date().toISOString(),
    };
  }

  async function queueOffline(): Promise<void> {
    const photos: QueuedPhoto[] = [];
    items.forEach((it) => state[it.id].photos.forEach((ph) => photos.push({
      workOrderItemId: it.id, blob: ph.file, name: ph.file.name || "photo.jpg",
      type: ph.file.type || "image/jpeg",
      gps: gps ? { lat: gps.lat, lon: gps.lon, acc: gps.acc } : null,
    })));
    await enqueueSubmission({
      id: `${token}-${Date.now()}`,
      token,
      woTitle: wo?.title || "Work order",
      payload: { ...commonPayload(), items: buildPayloadItems(null) },
      photos,
      createdAt: Date.now(),
    });
    await refreshQueued();
  }

  async function submit() {
    setSubmitting(true);
    try {
      if (!navigator.onLine || !online) {
        // Known offline: don't even try the network — queue straight away.
        if (!isSupported()) throw new Error("Your browser can't save work offline. Move to an area with signal and try again.");
        await queueOffline();
        setDone({ text: "No signal — your work is saved on this phone and will send automatically when you're back online. You can close this page.", queued: true });
        return;
      }
      // Online path: upload photos, then submit. Fall back to the queue on any
      // network failure partway through.
      const idsByItem: Record<number, number[]> = {};
      for (const it of items) {
        for (const ph of state[it.id].photos) {
          const j = await uploadCompletionPhoto(token, ph.file, it.id, gps ? { lat: gps.lat, lon: gps.lon, acc: gps.acc } : undefined);
          (idsByItem[it.id] ||= []).push(j.id);
        }
      }
      const payload = { ...commonPayload(), items: buildPayloadItems(idsByItem) };
      const j = await submitCompletion(token, payload);
      const warns = [...new Set((j.executions || []).flatMap((e: any) => e.warnings || []))];
      setDone({ text: warns.length ? `Submitted with notes: ${warns.join(", ")}. A reviewer will follow up.` : "Your work was submitted for review. Thank you.", queued: false });
    } catch (e: any) {
      if (isNetworkError(e) && isSupported()) {
        try {
          await queueOffline();
          setDone({ text: "Connection dropped — your work is saved on this phone and will send automatically when you're back online. You can close this page.", queued: true });
          return;
        } catch { /* fall through to error */ }
      }
      alert(`Submit failed: ${e.message}`);
    } finally {
      setSubmitting(false);
    }
  }

  // ---- States ----
  if (loading) {
    return (
      <Screen>
        <div className="flex flex-col items-center gap-3 py-24 text-agave-deep">
          <Loader2 className="h-8 w-8 animate-spin" />
          <p className="text-sm text-ink-muted">Loading your work order…</p>
        </div>
      </Screen>
    );
  }

  if (error) {
    return (
      <Screen>
        <div className="flex flex-col items-center gap-3 px-6 py-24 text-center">
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-[#F7E0E0] text-danger"><AlertTriangle className="h-7 w-7" /></span>
          <h1 className="text-lg font-semibold text-ink">Link not valid</h1>
          <p className="max-w-xs text-sm text-ink-muted">{error}. Please contact your agronomist.</p>
        </div>
      </Screen>
    );
  }

  if (done) {
    return (
      <Screen>
        <div className="flex flex-col items-center gap-3 px-6 py-24 text-center">
          <span className={`flex h-14 w-14 items-center justify-center rounded-2xl ${done.queued ? "bg-[#FBEFD9] text-warn" : "bg-agave-light text-agave-deep"}`}>
            {done.queued ? <Clock className="h-7 w-7" /> : <CheckCircle2 className="h-7 w-7" />}
          </span>
          <h1 className="text-lg font-semibold text-ink">{done.queued ? "Saved — will send later" : "Submitted"}</h1>
          <p className="max-w-xs text-sm text-ink-muted">{done.text}</p>
        </div>
      </Screen>
    );
  }

  const inputCls = "w-full rounded-xl border border-line bg-white px-3 py-2.5 text-base focus:outline-none focus:ring-2 focus:ring-agave-ring";
  const labelCls = "mb-1 mt-3 block text-xs font-semibold text-ink-soft";

  return (
    <Screen>
      {showPerm && (
        <PermissionModal
          onLocation={captureLocation}
          onClose={() => setShowPerm(false)}
        />
      )}

      <header className="bg-agave px-4 py-5 text-white">
        <h1 className="flex items-center gap-2 text-base font-semibold"><Leaf className="h-5 w-5" /> {wo?.title || "Work Order"}</h1>
        <p className="mt-1 text-xs text-white/85">
          {wo?.code} · Field/Lot/Zone: {[wo?.field_id, wo?.lot_id, wo?.zone_id].filter(Boolean).join(" / ") || "—"}
          {wo?.due_date ? ` · Due ${String(wo.due_date).slice(0, 10)}` : ""}
        </p>
      </header>

      {/* Connectivity + queue banner */}
      {(!online || queuedCount > 0) && (
        <div className={`flex items-center gap-2 px-4 py-2 text-xs font-medium ${online ? "bg-agave-light text-agave-deep" : "bg-[#FBEFD9] text-warn"}`}>
          {online ? <Wifi className="h-4 w-4" /> : <WifiOff className="h-4 w-4" />}
          {!online && <span>No connection — you can still fill this in and submit; it will send when you&apos;re back online.</span>}
          {online && queuedCount > 0 && (
            <span className="inline-flex items-center gap-1">
              {syncing ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Sending {queuedCount} saved submission{queuedCount > 1 ? "s" : ""}…</>
                : <><CloudUpload className="h-3.5 w-3.5" /> {queuedCount} saved submission{queuedCount > 1 ? "s" : ""} waiting to send</>}
            </span>
          )}
        </div>
      )}

      <main className="mx-auto max-w-2xl px-4 pb-28 pt-4">
        {/* Location */}
        <div className="rounded-xl border border-line bg-white p-3">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-2 text-sm text-ink">
              <MapPin className={`h-4 w-4 ${gps ? "text-agave" : "text-ink-muted"}`} />
              {gps ? `Location captured (±${Math.round(gps.acc)}m)` : "Location not captured"}
            </span>
            <button type="button" onClick={() => captureLocation()}
              className="rounded-xl border border-agave bg-white px-3 py-1.5 text-sm font-medium text-agave-deep">
              {gps ? "Update" : "Use location"}
            </button>
          </div>
          {gps && <p className="mt-1 text-xs text-ink-muted">{gps.lat.toFixed(5)}, {gps.lon.toFixed(5)}</p>}
          {gpsMsg && <p className="mt-1 text-xs text-warn">{gpsMsg}</p>}
        </div>

        {/* Checklist items */}
        {items.map((it) => {
          const s = state[it.id];
          return (
            <div key={it.id} className="mt-3 rounded-xl border border-line bg-white p-4">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-ink"><Sprout className="h-4 w-4 text-agave" /> {it.activity_name}</h2>
              {it.product_name && <p className="mt-0.5 text-xs text-ink-muted">Product: {it.product_name}</p>}
              {it.instructions && <p className="mt-1 text-xs text-ink-muted">{it.instructions}</p>}
              {it.planned_surface && <p className="mt-1 text-xs text-ink-muted">Planned: {it.planned_surface} {it.planned_surface_unit || ""}</p>}

              <div className="flex gap-2">
                <div className="flex-1">
                  <label className={labelCls}>Actual surface</label>
                  <input className={inputCls} type="number" inputMode="decimal" value={s.surface} onChange={(e) => patch(it.id, { surface: e.target.value })} />
                </div>
                <div className="w-24">
                  <label className={labelCls}>Unit</label>
                  <input className={inputCls} value={s.surfaceUnit} onChange={(e) => patch(it.id, { surfaceUnit: e.target.value })} />
                </div>
              </div>
              <div className="flex gap-2">
                <div className="flex-1">
                  <label className={labelCls}>Total product</label>
                  <input className={inputCls} type="number" inputMode="decimal" value={s.product} onChange={(e) => patch(it.id, { product: e.target.value })} />
                </div>
                <div className="w-24">
                  <label className={labelCls}>Unit</label>
                  <input className={inputCls} value={s.productUnit} onChange={(e) => patch(it.id, { productUnit: e.target.value })} />
                </div>
              </div>

              {/* Deliberate design: the field worker can ALWAYS submit — a bad
                  signal, a dead camera or a locked gate must never trap the
                  record on the phone. Missing items are flagged (missing_note /
                  missing_photos / missing_gps) and routed to a reviewer. The
                  labels say "asked for", not "required", so the copy matches. */}
              <label className={labelCls}>
                Note {it.requires_manual_note ? "· asked for" : "· optional"}
                {it.requires_manual_note && !s.note.trim() && (
                  <span className="ml-1 font-normal text-warn">— missing, will be flagged for review</span>
                )}
              </label>
              <textarea className={inputCls} rows={2} value={s.note} onChange={(e) => patch(it.id, { note: e.target.value })} />

              <label className={labelCls}>
                Photos {it.required_photo_count ? `· ${s.photos.length}/${it.required_photo_count} asked for` : "· optional"}
                {Boolean(it.required_photo_count) && s.photos.length < it.required_photo_count && (
                  <span className="ml-1 font-normal text-warn">— will be flagged for review</span>
                )}
              </label>
              <label className="flex cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed border-line bg-sand px-3 py-3 text-sm text-ink-soft">
                <Camera className="h-4 w-4" /> Take / choose photo
                <input type="file" accept="image/*" capture="environment" className="hidden"
                  onChange={(e) => { addPhoto(it.id, e.target.files?.[0]); e.currentTarget.value = ""; }} />
              </label>
              {s.photos.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-2">
                  {s.photos.map((p, i) => (
                    <div key={i} className="relative">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={p.url} alt="evidence" className="h-16 w-16 rounded-lg object-cover" />
                      <button type="button" onClick={() => removePhoto(it.id, i)}
                        className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-ink text-white">
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <p className="mt-1 text-[11px] text-ink-muted">Photos stay on your phone until you submit — safe to take with no signal.</p>
            </div>
          );
        })}

        <label className={labelCls}>Your name</label>
        <input className={inputCls} placeholder="Who completed this work?" value={who} onChange={(e) => setWho(e.target.value)} />

        <p className="mt-4 text-center text-xs text-ink-muted">
          Photos are evidence. A reviewer will approve your submission. You can send it even if
          something is missing — anything left out is flagged so the reviewer can follow up.
        </p>
      </main>

      {/* Sticky submit */}
      <div className="fixed inset-x-0 bottom-0 border-t border-line bg-white/95 p-3 backdrop-blur">
        <button type="button" disabled={submitting} onClick={submit}
          className="mx-auto flex w-full max-w-2xl items-center justify-center gap-2 rounded-xl bg-agave px-4 py-3.5 text-base font-semibold text-white disabled:opacity-50">
          {submitting ? <><Loader2 className="h-5 w-5 animate-spin" /> {online ? "Submitting…" : "Saving…"}</>
            : online ? "Submit for review" : "Save & send when online"}
        </button>
      </div>
    </Screen>
  );
}

function PermissionModal({ onLocation, onClose }: {
  onLocation: () => Promise<Perm>; onClose: () => void;
}) {
  const [cam, setCam] = useState<Perm>("unknown");
  const [loc, setLoc] = useState<Perm>("unknown");
  const [busy, setBusy] = useState(false);

  async function requestAll() {
    setBusy(true);
    // Camera: warm the permission so the "Take photo" button works smoothly.
    try {
      const md = navigator.mediaDevices;
      if (md?.getUserMedia) {
        const stream = await md.getUserMedia({ video: { facingMode: "environment" } });
        stream.getTracks().forEach((t) => t.stop());
        setCam("granted");
      } else {
        setCam("denied");
      }
    } catch {
      setCam("denied");
    }
    // Location: real browser prompt + capture the first fix.
    setLoc(await onLocation());
    setBusy(false);
  }

  const Row = ({ label, state }: { label: string; state: Perm }) => (
    <div className="flex items-center justify-between rounded-xl border border-line bg-white px-3 py-2.5 text-sm">
      <span className="text-ink">{label}</span>
      <span className={state === "granted" ? "text-agave-deep" : state === "denied" ? "text-danger" : "text-ink-muted"}>
        {state === "granted" ? "Allowed" : state === "denied" ? "Blocked" : "—"}
      </span>
    </div>
  );

  const anyDenied = cam === "denied" || loc === "denied";
  const asked = cam !== "unknown" || loc !== "unknown";

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-3 sm:items-center">
      <div className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-xl">
        <div className="mb-3 flex items-center gap-2">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-agave-light text-agave-deep"><ShieldCheck className="h-5 w-5" /></span>
          <h2 className="text-base font-semibold text-ink">Enable camera & location</h2>
        </div>
        <p className="mb-4 text-sm text-ink-muted">
          This work order needs <span className="font-medium text-ink">photos</span> and your{" "}
          <span className="font-medium text-ink">location</span> as evidence. Please allow access when your
          phone asks — you can still work with no signal.
        </p>
        <div className="space-y-2">
          <Row label="Camera (photos)" state={cam} />
          <Row label="Location (GPS)" state={loc} />
        </div>
        {anyDenied && (
          <p className="mt-3 rounded-xl bg-[#FBEFD9] p-2.5 text-xs text-warn">
            If something is blocked, tap the address-bar icon (or Settings → this site) and allow Camera / Location, then try again.
          </p>
        )}
        <div className="mt-4 flex gap-2">
          <button type="button" onClick={onClose}
            className="flex-1 rounded-xl border border-line bg-white px-3 py-2.5 text-sm font-medium text-ink-soft">
            {asked ? "Continue" : "Skip"}
          </button>
          <button type="button" onClick={asked ? onClose : requestAll} disabled={busy}
            className="flex-1 rounded-xl bg-agave px-3 py-2.5 text-sm font-semibold text-white disabled:opacity-50">
            {busy ? "Requesting…" : asked ? "Done" : "Allow access"}
          </button>
        </div>
      </div>
    </div>
  );
}

function Screen({ children }: { children: React.ReactNode }) {
  return <div className="min-h-screen bg-canvas text-ink">{children}</div>;
}
