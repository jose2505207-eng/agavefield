import { DEMO_DASHBOARD, DEMO_WORK_ORDERS } from "./demo";
import type {
  Crop, CropVariety, DashboardData, DashboardResult, Lot, OutcomeObservation,
  OutcomeSpec, Planting, WeatherStatus, WorkOrderStatus, WorkOrderSummary,
  WorkOrdersResult,
} from "./types";

// All calls go through the same-origin Next.js proxy (/proxy/...), which forwards
// the user's session token as a Bearer header. Demo fallback keeps read views
// meaningful.
async function apiGet(path: string): Promise<any> {
  const res = await fetch(`/proxy${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${path} → ${res.status}`);
  return res.json();
}

async function apiSend(method: string, path: string, body?: unknown): Promise<any> {
  const res = await fetch(`/proxy${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json?.detail || `${path} → ${res.status}`);
  return json;
}

// ---- Auth ----
export type AuthUser = { username: string; full_name?: string; role: string; is_demo: boolean };

export async function getMe(): Promise<AuthUser> {
  const res = await fetch("/proxy/api/auth/me", { cache: "no-store" });
  if (!res.ok) throw new Error("unauthenticated");
  return res.json();
}

// ---- Organization RBAC ----
import type { Invitation, Member, OrgContext, OrgRole, DataScope } from "./rbac";

export async function getContext(): Promise<OrgContext> {
  return apiGet("/api/org/context");
}

export const listMembers = (): Promise<Member[]> => apiGet("/api/org/members");
export const updateMember = (id: number, body: unknown) =>
  apiSend("PATCH", `/api/org/members/${id}`, body);
// Membership-only deactivation (leaves the AppUser account active). The members
// UI now uses deactivateOrgUser below, which also revokes sessions.
export const deactivateMember = (id: number) =>
  apiSend("POST", `/api/org/members/${id}/deactivate`);

// ---- Org user management (admin; requires can_manage_members) ----
// POST /api/org/users creates the AppUser + membership in one step (no invite
// link) — for admins provisioning field staff directly.
export const createOrgUser = (body: {
  username: string;
  password: string;
  full_name?: string;
  email?: string;
  role: OrgRole;
  data_scope?: DataScope;
}): Promise<{ user_id: number; member_id: number; username: string; role: OrgRole }> =>
  apiSend("POST", "/api/org/users", body);

// Deactivates the user account + their membership and revokes ALL their sessions.
export const deactivateOrgUser = (
  userId: number,
): Promise<{ ok: boolean; revoked_sessions: number }> =>
  apiSend("POST", `/api/org/users/${userId}/deactivate`);

// Revokes all of the user's sessions without deactivating the account.
export const forceLogoutOrgUser = (
  userId: number,
): Promise<{ ok: boolean; revoked_sessions: number }> =>
  apiSend("POST", `/api/org/users/${userId}/force-logout`);

export const listInvitations = (): Promise<Invitation[]> => apiGet("/api/org/invitations");
export const createInvitation = (body: {
  invited_role: OrgRole;
  invited_email?: string;
  data_scope?: DataScope;
  expires_in_days?: number;
  max_uses?: number;
  permissions?: Record<string, boolean>;
}): Promise<Invitation> => apiSend("POST", "/api/org/invitations", body);
export const revokeInvitation = (id: number) =>
  apiSend("POST", `/api/org/invitations/${id}/revoke`);

export async function validateInvitation(token: string): Promise<any> {
  const res = await fetch(`/proxy/api/org/invitations/validate/${token}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`validate failed (${res.status})`);
  return res.json();
}
export const acceptInvitation = (body: {
  token: string;
  username: string;
  password?: string;
  full_name?: string;
  // Optional email-bound acceptance fields. Sent only when the validate response
  // indicates the invite is bound to an email / requires a code. Backends that
  // don't yet model these ignore the extra keys (Pydantic ignores extras).
  email?: string;
  verification_code?: string;
}) => apiSend("POST", "/api/org/invitations/accept", body);

// ---- Auth: password reset + new-tenant self-signup ----
// These call the backend /api/auth/* endpoints through the proxy. The endpoints
// may not exist on every deployment yet; callers degrade gracefully on error.

// Request a reset link/code. The UI ALWAYS shows a neutral success message
// regardless of the outcome to avoid username enumeration, so this resolves even
// when the backend responds with an error (the caller ignores the result).
export async function requestPasswordReset(username: string): Promise<void> {
  try {
    await apiSend("POST", "/api/auth/password-reset/request", { username });
  } catch {
    /* swallow — neutral response is intentional (no enumeration) */
  }
}

export const confirmPasswordReset = (token: string, new_password: string) =>
  apiSend("POST", "/api/auth/password-reset/confirm", { token, new_password });

export const registerOrganization = (body: {
  organization_name: string;
  username: string;
  password: string;
  full_name?: string;
  email?: string;
}): Promise<any> => apiSend("POST", "/api/auth/register", body);

export async function loginRequest(username: string, password: string): Promise<AuthUser> {
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json?.detail || "Login failed");
  return json.user as AuthUser;
}

export async function logoutRequest(): Promise<void> {
  await fetch("/api/logout", { method: "POST" });
}

// ---- Catalog CSV import (multipart; goes through the proxy) ----
export async function importCatalogCsv(
  kind: "products" | "activities",
  file: File,
): Promise<{ imported: number; skipped: number; errors: string[] }> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`/proxy/api/catalog/import?kind=${kind}`, { method: "POST", body: fd });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json?.detail || `import failed (${res.status})`);
  return json;
}

const OPEN_STATUSES = new Set<WorkOrderStatus>(["draft", "scheduled", "sent", "in_progress"]);

function weatherStatus(rainProb: number | null, rainMm: number | null): WeatherStatus {
  if (rainProb == null && rainMm == null) return "unknown";
  if ((rainMm ?? 0) >= 15) return "storm";
  if ((rainProb ?? 0) >= 50 || (rainMm ?? 0) >= 5) return "rain_likely";
  return "dry";
}

const UNKNOWN_WEATHER: DashboardData["weather"] = {
  tempC: null, rainProbability: null, rainNext24h: null, status: "unknown", updated: "unavailable",
};

// ---- Dashboard ----
// Demo data is shown ONLY for the demo account (isDemo=true). Real accounts get
// live data and genuine empty states (zeros / "no data") — never fake records.
// On a real backend error the promise rejects so the page shows an error state.
export async function getDashboardData(isDemo: boolean): Promise<DashboardResult> {
  if (isDemo) return { data: DEMO_DASHBOARD, isDemo: true };

  const [status, workOrders, carbon, queue, lots] = await Promise.all([
    apiGet("/api/system/status"),
    apiGet("/api/work-orders"),
    apiGet("/api/carbon/summary"),
    apiGet("/api/review-queue"),
    // Lot codes are what people use in the field ("LOT-01"); a work order only
    // carries the FK, so resolve it here rather than printing the raw id.
    apiGet("/lots").catch(() => [] as Lot[]),
  ]);
  const lotCode = new Map<number, string>(
    (Array.isArray(lots) ? (lots as Lot[]) : []).map((l) => [l.id, l.lot_code]),
  );

  let weather = UNKNOWN_WEATHER;
  try {
    const ctx = await apiGet("/api/weather/context?lat=20.8806&lon=-103.8366");
    const cur = ctx?.current || {};
    const f0 = (ctx?.forecast || [])[0] || {};
    weather = {
      tempC: cur.temperature_c ?? null, rainProbability: f0.precip_prob ?? null,
      rainNext24h: f0.precip_mm ?? null,
      status: weatherStatus(f0.precip_prob ?? null, f0.precip_mm ?? null), updated: "live",
    };
  } catch { /* weather is best-effort; leave as unknown */ }

  const wos = Array.isArray(workOrders) ? (workOrders as any[]) : [];
  const data: DashboardData = {
    todayOps: {
      scheduled: wos.filter((w) => ["scheduled", "sent"].includes(w.status)).length,
      inProgress: wos.filter((w) => w.status === "in_progress").length,
      submitted: status?.counts?.pending_review ?? 0,
    },
    completedToday: wos.filter((w) => ["approved", "completed"].includes(w.status)).length,
    reviewCount: Array.isArray(queue) ? queue.length : 0,
    pendingWorkOrders: wos.filter((w) => OPEN_STATUSES.has(w.status)).slice(0, 6).map((w) => ({
      code: w.work_order_code, title: w.title, status: w.status,
      lot: w.lot_id ? lotCode.get(w.lot_id) ?? `Lot ${w.lot_id}` : undefined,
      due: w.due_date?.slice(0, 10), assignee: w.assigned_to_email,
    })),
    carbon: {
      plannedKg: carbon?.total_planned_kgco2e ?? 0, actualKg: carbon?.total_actual_kgco2e ?? 0,
      perHa: carbon?.kgco2e_per_hectare ?? null, topActivity: carbon?.top_activities?.[0]?.activity_name,
      missingData: carbon?.records_missing_carbon_data ?? 0,
    },
    weather, recentEvidence: [], lots: [], timeline: [],
  };
  return { data, isDemo: false };
}

// ---- Work Orders ----
// Demo rows only for the demo account; real accounts get live rows (possibly
// empty). Errors reject so the caller can show an error state.
export async function getWorkOrders(isDemo: boolean): Promise<WorkOrdersResult> {
  if (isDemo) return { data: DEMO_WORK_ORDERS as WorkOrderSummary[], isDemo: true };
  const rows = await apiGet("/api/work-orders");
  return { data: (Array.isArray(rows) ? rows : []) as WorkOrderSummary[], isDemo: false };
}

export const listWorkOrders = () => apiGet("/api/work-orders");

// ---- Multi-crop layer (crops, varieties, plantings) ----
export const listCrops = (): Promise<Crop[]> => apiGet("/api/crops?include_inactive=false");
export const createCrop = (body: {
  code: string; common_name: string; scientific_name?: string;
  description?: string; default_tracking_level?: string;
}): Promise<Crop> => apiSend("POST", "/api/crops", body);
export const listVarieties = (cropId: number): Promise<CropVariety[]> =>
  apiGet(`/api/crops/${cropId}/varieties?include_inactive=false`);
export const createVariety = (cropId: number, body: { code: string; name: string; description?: string }) =>
  apiSend("POST", `/api/crops/${cropId}/varieties`, body);
export const listPlantings = (): Promise<Planting[]> => apiGet("/api/plantings");
export const createPlanting = (body: {
  crop_id: number; variety_id?: number | null; lot_id?: number | null;
  farm_id?: number | null; season_id?: number | null; planted_at?: string | null;
  status?: string; notes?: string;
}): Promise<Planting> => apiSend("POST", "/api/plantings", body);
export const listLots = (): Promise<Lot[]> => apiGet("/lots");
export const createLot = (body: {
  lot_code: string; farm_id?: number | null; crop_type?: string;
  estimated_age_months?: number | null; notes?: string;
}): Promise<Lot> => apiSend("POST", "/lots", body);

// ---- Audit trail (org-wide feed; requires export or org-settings rights) ----
export type AuditEntry = {
  id: number;
  entity_type: string;
  entity_id: number | null;
  action: string;
  changed_by: string | null;
  changed_by_email: string | null;
  timestamp: string | null;
  old_values: Record<string, unknown> | null;
  new_values: Record<string, unknown> | null;
  reason: string | null;
};
export const listAudit = (limit = 200): Promise<AuditEntry[]> =>
  apiGet(`/api/audit?limit=${limit}`);

// ---- Field Outcomes & Learning ----
export const listOutcomes = (params = ""): Promise<OutcomeObservation[]> =>
  apiGet(`/api/outcomes${params}`);
export const recordOutcome = (
  id: number,
  body: { measured_value: number; measured_unit?: string; recorded_by?: string; notes?: string },
): Promise<OutcomeObservation> => apiSend("POST", `/api/outcomes/${id}/record`, body);
export const getOutcomeSpec = (workOrderId: number): Promise<OutcomeSpec> =>
  apiGet(`/api/work-orders/${workOrderId}/outcome-spec`);
export const createOutcomeSpec = (workOrderId: number, body: Partial<OutcomeSpec>) =>
  apiSend("POST", `/api/work-orders/${workOrderId}/outcome-spec`, body);

export const listProducts = () => apiGet("/api/products?include_inactive=false");
export const listActivities = () => apiGet("/api/activities?include_inactive=false");
export const listAssignees = () => apiGet("/api/assignees?include_inactive=false");
export const createProduct = (body: unknown) => apiSend("POST", "/api/products", body);
export const createActivity = (body: unknown) => apiSend("POST", "/api/activities", body);
export const createAssignee = (body: {
  full_name: string;
  email: string;
  phone?: string;
  role?: string;
  preferred_language?: string;
  notes?: string;
}) => apiSend("POST", "/api/assignees", body);
export const createWorkOrder = (body: unknown) => apiSend("POST", "/api/work-orders", body);
export const sendWorkOrder = (id: number) => apiSend("POST", `/api/work-orders/${id}/send`);
export const updateWorkOrder = (id: number, body: unknown) =>
  apiSend("PATCH", `/api/work-orders/${id}`, body);
export const cancelWorkOrder = (id: number) =>
  apiSend("POST", `/api/work-orders/${id}/cancel`);
// Mint (or rotate) a shareable completion link for manual delivery (WhatsApp/QR).
// Works in production, unlike sendWorkOrder which only emails and never returns
// the link. Returns { work_order_id, link, expires_at }.
export const generateWorkOrderLink = (id: number): Promise<{ link: string; expires_at?: string }> =>
  apiSend("POST", `/api/work-orders/${id}/link`);

// ---- Review ----
export const listReviewQueue = () => apiGet("/api/review-queue");
export const reviewAction = (
  id: number,
  action: "approve" | "reject" | "request-correction",
  body: unknown,
) => apiSend("POST", `/api/review/${id}/${action}`, body);

// ---- Executions / timeline / evidence (Phase 3) ----
export const listExecutions = (status?: string) =>
  apiGet(`/api/executions${status ? `?compliance_status=${status}` : ""}`);
export const listTimeline = () => apiGet("/api/timeline");
export const listPhotos = () => apiGet("/api/photos");

// ---- Public worker completion (token-based; calls the backend DIRECTLY, not
// the proxy — multipart photo uploads can't pass through the text proxy, and
// these endpoints are public so no auth is needed). ----
// The public worker page must reach the FastAPI backend directly (multipart photo
// uploads can't pass through the text proxy). This MUST be set to the real backend
// URL in production via NEXT_PUBLIC_API_BASE_URL; the localhost default is dev-only.
const DIRECT_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

export async function getCompletionData(token: string): Promise<any> {
  const res = await fetch(`${DIRECT_BASE}/api/work-orders/complete/${token}/data`, { cache: "no-store" });
  if (!res.ok) throw new Error(res.status === 404 ? "Invalid or expired link" : `error ${res.status}`);
  return res.json();
}

export async function uploadCompletionPhoto(
  token: string, file: File, workOrderItemId: number,
  gps?: { lat: number; lon: number; acc?: number },
): Promise<any> {
  const fd = new FormData();
  fd.append("token", token);
  fd.append("file", file);
  fd.append("work_order_item_id", String(workOrderItemId));
  if (gps) {
    fd.append("gps_latitude", String(gps.lat));
    fd.append("gps_longitude", String(gps.lon));
    if (gps.acc != null) fd.append("gps_accuracy", String(gps.acc));
    fd.append("captured_at", new Date().toISOString());
  }
  const res = await fetch(`${DIRECT_BASE}/api/photos/upload`, { method: "POST", body: fd });
  if (!res.ok) throw new Error(`photo upload failed (${res.status})`);
  return res.json();
}

export async function submitCompletion(token: string, payload: unknown): Promise<any> {
  const res = await fetch(`${DIRECT_BASE}/api/work-orders/complete/${token}/submit`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json?.detail || `submit failed (${res.status})`);
  return json;
}
