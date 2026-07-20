// Frontend types mirroring the Agave Field API shapes used by the dashboard.

export type WorkOrderStatus =
  | "draft" | "scheduled" | "sent" | "in_progress" | "submitted"
  | "approved" | "rejected" | "needs_correction" | "completed" | "cancelled";

export type Risk = "low" | "medium" | "high";
export type WeatherStatus = "dry" | "rain_likely" | "storm" | "unknown";

export interface WorkOrderLite {
  code: string;
  title: string;
  status: WorkOrderStatus;
  lot?: string;
  due?: string;
  assignee?: string;
}

export interface LotStatus {
  code: string;
  field: string;
  openWorkOrders: number;
  lastActivity?: string;
  risk: Risk;
}

export interface WeatherCard {
  tempC: number | null;
  rainProbability: number | null;
  rainNext24h: number | null;
  status: WeatherStatus;
  updated?: string;
}

export interface CarbonSummary {
  plannedKg: number;
  actualKg: number;
  perHa: number | null;
  topActivity?: string;
  missingData: number;
}

export interface EvidencePhoto {
  id: number;
  url: string;
  lot?: string;
  capturedAt?: string;
  gps: boolean;
}

export interface TimelineItem {
  type: string;
  title: string;
  at: string;
  carbonKg?: number;
}

export interface DashboardData {
  todayOps: { scheduled: number; inProgress: number; submitted: number };
  completedToday: number;
  reviewCount: number;
  pendingWorkOrders: WorkOrderLite[];
  carbon: CarbonSummary;
  weather: WeatherCard;
  recentEvidence: EvidencePhoto[];
  lots: LotStatus[];
  timeline: TimelineItem[];
}

export interface DashboardResult {
  data: DashboardData;
  isDemo: boolean;
}

// Mirrors the backend WorkOrderRead (see app/models/ops_schemas.py). Only the
// fields the listing page needs are typed; the rest are ignored by the thin client.
export interface WorkOrderSummary {
  id: number;
  work_order_code: string;
  title: string;
  status: WorkOrderStatus;
  due_date?: string | null;
  field_id?: number | null;
  lot_id?: number | null;
  assigned_to_email?: string | null;
  created_at?: string | null;
}

export interface WorkOrdersResult {
  data: WorkOrderSummary[];
  isDemo: boolean;
}

// --- Multi-crop layer (mirrors app/models/crop_schemas.py) ---
export interface Crop {
  id: number;
  code: string;
  common_name: string;
  scientific_name?: string | null;
  description?: string | null;
  default_tracking_level: string;
  active: boolean;
}

export interface CropVariety {
  id: number;
  crop_id: number;
  code: string;
  name: string;
  active: boolean;
}

export interface Lot {
  id: number;
  farm_id?: number | null;
  lot_code: string;
  crop_type?: string | null;
}

export interface Planting {
  id: number;
  planting_code: string;
  crop_id: number;
  variety_id?: number | null;
  farm_id?: number | null;
  lot_id?: number | null;
  season_id?: number | null;
  status: string;
  tracking_level: string;
  planted_at?: string | null;
  crop_code?: string | null;
  crop_common_name?: string | null;
  variety_code?: string | null;
  variety_name?: string | null;
}

// --- Field Outcomes & Learning (mirrors app/models/outcome_schemas.py) ---
export interface OutcomeSpec {
  id: number;
  work_order_id: number;
  metric: string;
  unit?: string | null;
  measurement_method?: string | null;
  baseline_value?: number | null;
  expected_value?: number | null;
  acceptable_min?: number | null;
  acceptable_max?: number | null;
  follow_up_date?: string | null;
  responsible_person?: string | null;
  notes?: string | null;
}

export interface OutcomeObservation {
  id: number;
  outcome_spec_id: number;
  work_order_id: number;
  status: string;
  is_overdue: boolean;
  due_date?: string | null;
  metric: string;
  unit?: string | null;
  baseline_value?: number | null;
  expected_value?: number | null;
  acceptable_min?: number | null;
  acceptable_max?: number | null;
  responsible_person?: string | null;
  measured_value?: number | null;
  measured_unit?: string | null;
  measured_at?: string | null;
  recorded_by?: string | null;
  delta_vs_baseline?: number | null;
  result?: string | null;
  notes?: string | null;
}
