"use client";

import { useEffect, useState } from "react";
import { Sprout, Plus, Leaf, MapPinned, Map } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/empty-state";
import { DemoBadge } from "@/components/demo-badge";
import {
  listCrops, createCrop, listPlantings, createPlanting, listLots, createLot,
} from "@/lib/api";
import type { Crop, Lot, Planting } from "@/lib/types";
import { useAuth } from "@/lib/auth";

const input =
  "w-full rounded-xl border border-line bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-agave-ring";
const label = "mb-1 block text-xs font-medium text-ink-soft";

export default function FieldsPage() {
  const { isDemo, loading: authLoading, can } = useAuth();
  const canManage = can("can_manage_catalogs");

  const [crops, setCrops] = useState<Crop[] | null>(null);
  const [plantings, setPlantings] = useState<Planting[]>([]);
  const [lots, setLots] = useState<Lot[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null);
  const [showCrop, setShowCrop] = useState(false);
  const [showLot, setShowLot] = useState(false);
  const [showPlanting, setShowPlanting] = useState(false);

  async function load() {
    setError(null);
    if (isDemo) {
      // Demo accounts are read-only and never touch the live dataset.
      setCrops([]);
      setPlantings([]);
      setLots([]);
      return;
    }
    try {
      const [c, p, l] = await Promise.all([listCrops(), listPlantings(), listLots()]);
      setCrops(Array.isArray(c) ? c : []);
      setPlantings(Array.isArray(p) ? p : []);
      setLots(Array.isArray(l) ? l : []);
    } catch {
      setCrops([]);
      setError("Couldn't load crop setup — the API is unreachable.");
    }
  }
  useEffect(() => {
    if (!authLoading) load();
  }, [authLoading, isDemo]);

  const lotLabel = (id?: number | null) =>
    id == null ? "—" : lots.find((l) => l.id === id)?.lot_code ?? `Lot ${id}`;

  // A planting needs both a crop and a lot. Name whichever is missing.
  const plantingBlocker =
    crops === null ? "Loading crop setup…"
      : crops.length === 0 && lots.length === 0
        ? "Add at least one crop and one lot before creating a planting."
        : crops.length === 0 ? "Add a crop first — a planting ties a crop to a lot."
          : lots.length === 0 ? "Add a lot first — a planting ties a crop to a lot."
            : null;

  return (
    <>
      <PageHeader
        title="Fields & Crops"
        subtitle="Define the crops you grow and the plantings running on each lot"
        actions={
          canManage && !isDemo ? (
            <>
              <Button variant="ghost" onClick={() => { setShowCrop((v) => !v); setShowLot(false); setShowPlanting(false); }}>
                <Leaf className="mr-1.5 h-4 w-4" /> New crop
              </Button>
              <Button variant="ghost" onClick={() => { setShowLot((v) => !v); setShowCrop(false); setShowPlanting(false); }}>
                <Map className="mr-1.5 h-4 w-4" /> New lot
              </Button>
              <Button onClick={() => { setShowPlanting((v) => !v); setShowCrop(false); setShowLot(false); }}
                disabled={plantingBlocker !== null}
                title={plantingBlocker ?? "Tie a crop to a lot for one crop cycle"}>
                <Plus className="mr-1.5 h-4 w-4" /> New planting
              </Button>
            </>
          ) : undefined
        }
      />
      {isDemo && <DemoBadge />}

      {/* A disabled button with no explanation reads as a dead control. */}
      {canManage && !isDemo && plantingBlocker && (
        <p className="mb-4 rounded-xl bg-[#FBEFD9] p-3 text-sm text-warn">{plantingBlocker}</p>
      )}

      {msg && (
        <div className={`mb-4 rounded-xl p-3 text-sm ${msg.ok ? "bg-[#E8F3E8] text-ok" : "bg-[#FBE9E9] text-danger"}`}>
          {msg.text}
        </div>
      )}
      {error && <div className="mb-4 rounded-xl bg-[#FBE9E9] p-3 text-sm text-danger">{error}</div>}

      {showCrop && (
        <NewCropForm
          onCancel={() => setShowCrop(false)}
          onCreated={(name) => { setShowCrop(false); setMsg({ text: `Crop "${name}" created.`, ok: true }); load(); }}
          onError={(t) => setMsg({ text: t, ok: false })}
        />
      )}
      {showLot && (
        <NewLotForm
          onCancel={() => setShowLot(false)}
          onCreated={(code) => { setShowLot(false); setMsg({ text: `Lot ${code} created.`, ok: true }); load(); }}
          onError={(t) => setMsg({ text: t, ok: false })}
        />
      )}
      {showPlanting && (
        <NewPlantingForm
          crops={crops ?? []}
          lots={lots}
          onCancel={() => setShowPlanting(false)}
          onCreated={(code) => { setShowPlanting(false); setMsg({ text: `Planting ${code} created.`, ok: true }); load(); }}
          onError={(t) => setMsg({ text: t, ok: false })}
        />
      )}

      {/* Crops */}
      <h2 className="mb-2 mt-2 text-sm font-semibold text-ink">Crops</h2>
      {crops === null ? (
        <p className="mb-6 text-sm text-ink-muted">Loading…</p>
      ) : crops.length === 0 ? (
        <Card className="mb-6"><CardContent className="py-6">
          <p className="text-sm text-ink-muted">
            {isDemo ? "Crop data is not available in the demo." : "No crops defined yet. Add Agave, Maize, or any crop you grow."}
          </p>
        </CardContent></Card>
      ) : (
        <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {crops.map((c) => (
            <Card key={c.id}><CardContent className="py-4">
              <div className="flex items-center gap-2">
                <Leaf className="h-4 w-4 text-agave" />
                <span className="font-medium text-ink">{c.common_name}</span>
                <Badge>{c.code}</Badge>
              </div>
              {c.scientific_name && <p className="mt-1 text-xs italic text-ink-muted">{c.scientific_name}</p>}
              <p className="mt-1 text-xs text-ink-soft">Tracking: {c.default_tracking_level}</p>
            </CardContent></Card>
          ))}
        </div>
      )}

      {/* Lots — the physical units a planting attaches to. */}
      <h2 className="mb-2 text-sm font-semibold text-ink">Lots</h2>
      {crops === null ? (
        <p className="mb-6 text-sm text-ink-muted">Loading…</p>
      ) : lots.length === 0 ? (
        <Card className="mb-6"><CardContent className="py-6">
          <p className="text-sm text-ink-muted">
            {isDemo ? "Lot data is not available in the demo."
              : "No lots yet. A lot is the physical unit work orders and plantings attach to."}
          </p>
        </CardContent></Card>
      ) : (
        <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {lots.map((l) => (
            <Card key={l.id}><CardContent className="py-4">
              <div className="flex items-center gap-2">
                <MapPinned className="h-4 w-4 text-agave" />
                <span className="font-medium text-ink">{l.lot_code}</span>
                {l.crop_type && <Badge>{l.crop_type}</Badge>}
              </div>
              <p className="mt-1 text-xs text-ink-soft">
                {plantings.filter((p) => p.lot_id === l.id).length} planting(s)
              </p>
            </CardContent></Card>
          ))}
        </div>
      )}

      {/* Plantings */}
      <h2 className="mb-2 text-sm font-semibold text-ink">Plantings</h2>
      {crops === null ? (
        <p className="text-sm text-ink-muted">Loading…</p>
      ) : plantings.length === 0 ? (
        <EmptyState icon={Sprout} title="No plantings yet"
          description="A planting ties a crop (and variety) to a lot for one crop cycle. A lot can host several plantings over time or at once." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-soft">
                <th className="py-2 pr-4">Code</th>
                <th className="py-2 pr-4">Crop</th>
                <th className="py-2 pr-4">Variety</th>
                <th className="py-2 pr-4">Lot</th>
                <th className="py-2 pr-4">Status</th>
                <th className="py-2 pr-4">Tracking</th>
              </tr>
            </thead>
            <tbody>
              {plantings.map((p) => (
                <tr key={p.id} className="border-b border-line/60">
                  <td className="py-2 pr-4 font-mono text-xs">{p.planting_code}</td>
                  <td className="py-2 pr-4">{p.crop_common_name ?? p.crop_code ?? p.crop_id}</td>
                  <td className="py-2 pr-4">{p.variety_name ?? "—"}</td>
                  <td className="py-2 pr-4"><span className="inline-flex items-center gap-1"><MapPinned className="h-3.5 w-3.5" />{lotLabel(p.lot_id)}</span></td>
                  <td className="py-2 pr-4"><Badge>{p.status}</Badge></td>
                  <td className="py-2 pr-4 text-ink-soft">{p.tracking_level}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function NewCropForm({ onCancel, onCreated, onError }: {
  onCancel: () => void; onCreated: (name: string) => void; onError: (t: string) => void;
}) {
  const [code, setCode] = useState("");
  const [commonName, setCommonName] = useState("");
  const [scientificName, setScientificName] = useState("");
  const [tracking, setTracking] = useState("lot");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    try {
      await createCrop({
        code: code.trim().toLowerCase(),
        common_name: commonName.trim(),
        scientific_name: scientificName.trim() || undefined,
        default_tracking_level: tracking,
      });
      onCreated(commonName.trim());
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  return (
    <Card className="mb-5"><CardContent className="py-5">
      <p className="mb-4 text-sm font-medium text-ink">New crop</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <div><label className={label}>Code (slug)</label>
          <input className={input} value={code} onChange={(e) => setCode(e.target.value)} placeholder="e.g. maize" /></div>
        <div><label className={label}>Common name</label>
          <input className={input} value={commonName} onChange={(e) => setCommonName(e.target.value)} placeholder="e.g. Maize" /></div>
        <div><label className={label}>Scientific name (optional)</label>
          <input className={input} value={scientificName} onChange={(e) => setScientificName(e.target.value)} placeholder="e.g. Zea mays" /></div>
        <div><label className={label}>Default tracking level</label>
          <select className={input} value={tracking} onChange={(e) => setTracking(e.target.value)}>
            {["field", "lot", "zone", "row", "plant", "batch"].map((t) => <option key={t} value={t}>{t}</option>)}
          </select></div>
      </div>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>Discard</Button>
        <Button disabled={!code.trim() || !commonName.trim() || busy} onClick={submit}>{busy ? "Saving…" : "Create crop"}</Button>
      </div>
    </CardContent></Card>
  );
}

// Lots had no creation surface anywhere in the admin UI, which is what made
// "New planting" (and the work-order lot picker) permanently unusable.
function NewLotForm({ onCancel, onCreated, onError }: {
  onCancel: () => void; onCreated: (code: string) => void; onError: (t: string) => void;
}) {
  const [lotCode, setLotCode] = useState("");
  const [cropType, setCropType] = useState("agave_azul");
  const [ageMonths, setAgeMonths] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    try {
      const r = await createLot({
        lot_code: lotCode.trim(),
        crop_type: cropType.trim() || "agave_azul",
        estimated_age_months: ageMonths ? Number(ageMonths) : null,
        notes: notes.trim() || undefined,
      });
      onCreated(r.lot_code);
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  return (
    <Card className="mb-5"><CardContent className="py-5">
      <p className="mb-4 text-sm font-medium text-ink">New lot</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <div><label className={label}>Lot code</label>
          <input className={input} value={lotCode} onChange={(e) => setLotCode(e.target.value)} placeholder="e.g. LOT-01" /></div>
        <div><label className={label}>Crop type (legacy label)</label>
          <input className={input} value={cropType} onChange={(e) => setCropType(e.target.value)} placeholder="agave_azul" /></div>
        <div><label className={label}>Estimated age (months, optional)</label>
          <input className={input} type="number" min="0" value={ageMonths} onChange={(e) => setAgeMonths(e.target.value)} /></div>
        <div><label className={label}>Notes (optional)</label>
          <input className={input} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
      </div>
      <div className="mt-4 flex items-center justify-end gap-2">
        {!lotCode.trim() && <p className="mr-auto text-xs text-warn">Still needed: a lot code.</p>}
        <Button variant="ghost" onClick={onCancel}>Discard</Button>
        <Button disabled={!lotCode.trim() || busy} onClick={submit}>{busy ? "Saving…" : "Create lot"}</Button>
      </div>
    </CardContent></Card>
  );
}

function NewPlantingForm({ crops, lots, onCancel, onCreated, onError }: {
  crops: Crop[]; lots: Lot[];
  onCancel: () => void; onCreated: (code: string) => void; onError: (t: string) => void;
}) {
  const [cropId, setCropId] = useState(crops[0]?.id ? String(crops[0].id) : "");
  const [lotId, setLotId] = useState(lots[0]?.id ? String(lots[0].id) : "");
  const [plantedAt, setPlantedAt] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);

  const selectedLot = lots.find((l) => String(l.id) === lotId);

  async function submit() {
    setBusy(true);
    try {
      const r = await createPlanting({
        crop_id: Number(cropId),
        lot_id: lotId ? Number(lotId) : null,
        farm_id: selectedLot?.farm_id ?? null,
        planted_at: plantedAt ? `${plantedAt}T00:00:00` : null,
        notes: notes.trim() || undefined,
      });
      onCreated(r.planting_code);
    } catch (e: any) { onError(e.message); } finally { setBusy(false); }
  }

  return (
    <Card className="mb-5"><CardContent className="py-5">
      <p className="mb-4 text-sm font-medium text-ink">New planting</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <div><label className={label}>Crop</label>
          <select className={input} value={cropId} onChange={(e) => setCropId(e.target.value)}>
            <option value="">Select…</option>
            {crops.map((c) => <option key={c.id} value={c.id}>{c.common_name}</option>)}
          </select></div>
        <div><label className={label}>Lot</label>
          <select className={input} value={lotId} onChange={(e) => setLotId(e.target.value)}>
            <option value="">Select…</option>
            {lots.map((l) => <option key={l.id} value={l.id}>{l.lot_code}</option>)}
          </select></div>
        <div><label className={label}>Planted date (optional)</label>
          <input className={input} type="date" value={plantedAt} onChange={(e) => setPlantedAt(e.target.value)} /></div>
        <div><label className={label}>Notes (optional)</label>
          <input className={input} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
      </div>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>Discard</Button>
        <Button disabled={!cropId || busy} onClick={submit}>{busy ? "Saving…" : "Create planting"}</Button>
      </div>
    </CardContent></Card>
  );
}
