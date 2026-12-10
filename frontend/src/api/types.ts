// Types mirroring the backend's Pydantic response/request schemas (backend/app/schemas).

export type Category = "MEDICINE" | "MEDICAL_EQUIPMENT";
export type MovementType = "RECEIPT" | "CONSUMPTION" | "TRANSFER_IN" | "TRANSFER_OUT" | "ADJUSTMENT" | "RETURN";
export type DeliveryStatus = "PENDING" | "IN_TRANSIT" | "RECEIVED" | "DELAYED" | "CANCELLED";
export type POStatus = "DRAFT" | "ORDERED" | "PARTIALLY_RECEIVED" | "RECEIVED" | "CANCELLED";
export type AlertStatus = "OPEN" | "ACKNOWLEDGED" | "RESOLVED";
export type Severity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type RecStatus = "PENDING" | "ACCEPTED" | "MODIFIED" | "REJECTED" | "COMPLETED" | "SUPERSEDED";
export type RecType = "PURCHASE" | "TRANSFER";

export interface MedicineDetails {
  active_ingredient: string;
  strength: string;
  pharmaceutical_form: string;
  atc_code: string | null;
}
export interface EquipmentDetails {
  manufacturer: string;
  model: string;
  serial_number: string | null;
  capacity: string | null;
  equipment_status: "OPERATIONAL" | "MAINTENANCE" | "OUT_OF_SERVICE" | "RETIRED";
}
export interface Resource {
  version: number;
  id: number;
  name: string;
  code: string;
  category: Category;
  unit: string;
  description: string | null;
  is_active: boolean;
  category_code: string | null;
  medicine: MedicineDetails | null;
  medical_equipment: EquipmentDetails | null;
  created_at: string;
  updated_at: string;
}
export interface Location {
  id: number;
  organization_id: number;
  name: string;
  location_type: string;
  address: string | null;
}
export interface Balance {
  id: number;
  location_id: number;
  location_name: string;
  resource_id: number;
  resource_name: string;
  resource_code: string;
  category: Category;
  unit: string;
  batch_id: number | null;
  batch_number: string | null;
  expiry_date: string | null;
  unit_cost: number | null;
  quantity: number;
  reserved_quantity: number;
  available_quantity: number;
  is_expired: boolean;
  updated_at: string;
  use_first: boolean;
}
export interface ExpiringItem extends Balance {
  days_to_expiry: number;
}
export interface LocationTotal {
  location_id: number;
  location_name: string;
  quantity: number;
  reserved_quantity: number;
  available_quantity: number;
  expired_quantity: number;
  batch_count: number;
  nearest_expiry: string | null;
}
export interface ResourceSummary {
  resource_id: number;
  resource_name: string;
  resource_code: string;
  category: Category;
  unit: string;
  is_active: boolean;
  total_quantity: number;
  total_reserved: number;
  total_available: number;
  expired_quantity: number;
  usable_available: number;
  location_count: number;
  batch_count: number;
  nearest_expiry: string | null;
  locations: LocationTotal[];
}
export interface Movement {
  created_by_name?: string | null;
  id: number;
  resource_id: number;
  resource_name: string;
  batch_id: number | null;
  batch_number: string | null;
  location_id: number;
  location_name: string;
  movement_type: MovementType;
  quantity: number;
  reference_type: string | null;
  reference_id: number | null;
  operation_id: string;
  document_number: string | null;
  note: string | null;
  created_at: string;
}
export interface OperationResult {
  operation_id: string;
  movements: Movement[];
  balances: Balance[];
}
export interface Supplier {
  id: number;
  name: string;
  tax_id: string | null;
  email: string | null;
  phone: string | null;
  address: string | null;
  is_active: boolean;
}
export interface Offer {
  id: number;
  supplier_id: number;
  supplier_name: string;
  resource_id: number;
  unit_price: number;
  available_quantity: number | null;
  lead_time_days: number;
  minimum_order_quantity: number;
  last_updated_at: string;
  withdrawn_at: string | null;
  is_current: boolean;
}
export interface Delivery {
  received_by_name?: string | null;
  id: number;
  supplier_id: number;
  supplier_name: string;
  resource_id: number;
  resource_name: string;
  unit: string;
  destination_location_id: number;
  destination_location_name: string;
  purchase_order_item_id: number | null;
  purchase_order_id: number | null;
  quantity: number;
  received_quantity: number | null;
  ordered_at: string;
  expected_date: string;
  actual_received_at: string | null;
  status: DeliveryStatus;
  is_overdue: boolean;
  note: string | null;
}
export interface PurchaseOrder {
  created_by_name?: string | null;
  id: number;
  supplier_id: number;
  supplier_name: string;
  status: POStatus;
  recommendation_id: number | null;
  note: string | null;
  total_cost: number | null;
  created_at: string;
  updated_at: string;
  items: {
    id: number;
    resource_id: number;
    resource_name: string;
    unit: string;
    destination_location_id: number;
    quantity: number;
    unit_price: number | null;
    deliveries: Delivery[];
  }[];
}
export interface ForecastPoint {
  horizon_days: number;
  predicted_quantity: number;
  lower_bound: number | null;
  upper_bound: number | null;
}
export interface ForecastRun {
  request_id: string;
  resource_id: number | null;
  location_id: number | null;
  category_code: string | null;
  aggregation_level: string;
  frequency: "DAILY" | "WEEKLY";
  forecast_date: string;
  model_name: string;
  model_version: string;
  is_simulated: boolean;
  generated_at: string;
  points: ForecastPoint[];
  // ML contract v2 (null/empty for 1.0 runs)
  schema_version?: string;
  as_of_date?: string | null;
  daily_forecast?: number[] | null;
  calibration?: Calibration | null;
  lead_time_days?: number | null;
  warnings?: string[];
}
export interface Calibration {
  alpha: number;
  historical_bias: number;
  backtesting_windows: number;
  lead_time_days: number;
  criticality: Criticality;
  minimum_required_stock: number;
  safety_stock: number;
  reorder_point: number;
  safety_stock_details: { service_level: number; sample_size: number; method: string; limited_data: boolean };
}
export interface PlanRisk {
  stockout_date?: string | null;
  shortage_quantity?: number;
  below_safety_date?: string | null;
  expired_quantity?: number;
  [key: string]: unknown;
}
export interface PlanSummary {
  warnings: string[];
  initial_risk: PlanRisk | null;
  final_risk: PlanRisk | null;
  expected_impact: Record<string, unknown> | null;
  skipped_locations: { location_id: number; reason?: string }[];
  reorder_point: number | null;
}
export interface OptimizeResult {
  request_id: string;
  schema_version: string;
  is_simulated: boolean;
  warnings: string[];
  plan: PlanSummary | null;
  recommendations: Recommendation[];
}
export interface PurchaseOption {
  supplier_id: number;
  supplier_name: string;
  unit_price: number;
  lead_time_days: number;
  minimum_order_quantity: number;
  available_quantity: number | null;
  estimated_cost: number;
  fits_quantity: boolean;
  slower_than_plan: boolean;
}
export interface HistoryPoint {
  date: string;
  quantity: number;
}
export interface ResourceForecastView {
  resource_id: number;
  location_id: number | null;
  unit: string;
  history: HistoryPoint[];
  latest_run: ForecastRun | null;
}
export interface RecommendationBrief {
  id: number;
  recommendation_type: RecType;
  status: RecStatus;
  suggested_quantity: number;
  unit: string;
  supplier_name: string | null;
  source_location_name: string | null;
  is_simulated: boolean;
}
export interface AlertBrief {
  id: number;
  alert_type: string;
  severity: Severity;
  status: AlertStatus;
  title: string;
}
export interface Alert {
  open_request_id?: number | null;
  version: number;
  status_changed_by_name?: string | null;
  id: number;
  resource_id: number | null;
  resource_name: string | null;
  location_id: number | null;
  location_name: string | null;
  alert_type: string;
  severity: Severity;
  title: string;
  description: string | null;
  status: AlertStatus;
  source: "RULE" | "ML";
  is_simulated: boolean;
  created_at: string;
  resolved_at: string | null;
  suggested_actions: RecommendationBrief[];
}
export interface Recommendation {
  version: number;
  decided_by_name?: string | null;
  id: number;
  resource_id: number;
  resource_name: string;
  unit: string;
  recommendation_type: RecType;
  destination_location_id: number;
  destination_location_name: string;
  source_location_id: number | null;
  source_location_name: string | null;
  supplier_id: number | null;
  supplier_name: string | null;
  suggested_quantity: number;
  safety_stock: number | null;
  order_by: string | null;
  reason: string | null;
  expected_impact: Record<string, unknown> | null;
  status: RecStatus;
  original_values: Record<string, unknown> | null;
  decision_note: string | null;
  model_name: string;
  model_version: string;
  is_simulated: boolean;
  request_id: string;
  generated_at: string;
  created_at: string;
  purchase_order_id: number | null;
  related_alerts: AlertBrief[];
  plan_warning?: string | null;
  plan?: PlanSummary | null;
  alternatives: { id: number; status: RecStatus; recommendation_type: RecType; suggested_quantity: number; generated_at: string; is_newer: boolean }[];
}
export interface AttentionCounts {
  open_alerts: number;
  urgent_open_alerts: number;
  acknowledged_alerts: number;
  pending_recommendations: number;
  total: number;
  submitted_requests: number;
}
export interface DashboardSummary {
  active_resources: number;
  by_category: { category: Category; active_resources: number; total_quantity: number; total_available: number }[];
  total_stock_quantity: number;
  total_stock_value: number | null;
  currency: string;
  stock_lines_without_price: number;
  open_alerts: number;
  open_alerts_by_severity: Record<string, number>;
  pending_purchase_recommendations: number;
  pending_transfer_recommendations: number;
  open_purchase_orders: number;
  open_deliveries: number;
  shortage_risks: {
    resource_id: number;
    resource_name: string;
    location_id: number | null;
    location_name: string | null;
    available_quantity: number | null;
    reason: string;
    alert_id: number;
  }[];
  expiring_soon: ExpiringItem[];
  recent_movements: Movement[];
  attention: AttentionCounts;
  recent_alerts: Alert[];
  pending_recommendations: Recommendation[];
  latest_forecasts: ForecastRun[];
}
export interface RefreshSummary {
  pairs_total: number;
  processed: number;
  failed: number;
  recommendations_created: number;
  alerts_raised: number;
  failures: { stage?: "forecast" | "optimize"; resource_id: number; resource_name: string; location_id: number; location_name: string; error: string }[];
  forecasts_made?: number;
  as_of_date?: string;
  forecast_seconds?: number;
  duration_seconds: number;
  is_simulated: boolean;
  error?: string;
}
export interface JobRun {
  id: number;
  job_name: string;
  trigger: "SCHEDULED" | "MANUAL";
  run_date: string;
  status: "RUNNING" | "SUCCEEDED" | "PARTIAL" | "FAILED";
  attempts: number;
  started_at: string;
  finished_at: string | null;
  summary: RefreshSummary | null;
}
export interface RefreshStatus {
  daily_enabled: boolean;
  daily_time: string;
  timezone: string;
  next_scheduled_at: string | null;
  running: boolean;
  last_scheduled_run: JobRun | null;
  last_run: JobRun | null;
}
export type Role = "ADMIN" | "LOCAL_USER";
export interface Me {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  location_id: number | null;
  location_name: string | null;
}
export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  location_id: number | null;
  location_name: string | null;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  version: number;
}
export interface LocationDashboard {
  location_id: number;
  location_name: string;
  attention: AttentionCounts;
  resources_in_stock: number;
  total_stock_quantity: number;
  alerts: Alert[];
  open_deliveries: Delivery[];
  expiring_soon: ExpiringItem[];
  recent_movements: Movement[];
}
export type RequestStatus = "SUBMITTED" | "APPROVED" | "REJECTED" | "CANCELLED";
export interface OrderRequest {
  id: number;
  location_id: number;
  location_name: string;
  resource_id: number;
  resource_name: string;
  unit: string;
  quantity: number;
  needed_by: string | null;
  note: string | null;
  status: RequestStatus;
  requested_by_user_id: number | null;
  requested_by_name: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  purchase_order_id: number | null;
  alert_id: number | null;
  created_at: string;
  updated_at: string;
  version: number;
}
export interface AppNotification {
  id: number;
  type: string;
  title: string;
  body: string | null;
  link: string | null;
  created_at: string;
  read_at: string | null;
}

// Planning policies (ML contract v2 planning_policy).
export type Criticality = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type LeadTimeSource = "INSTITUTION" | "HISTORICAL_ESTIMATE" | "SUPPLIER_OFFER_ESTIMATE";
export interface PolicyValue { value: number | string | null; source: "LOCATION" | "RESOURCE" | null }
export interface EffectivePolicy {
  resource_id: number;
  resource_name: string;
  category: Category;
  location_id: number;
  location_name: string;
  supported: boolean;
  tracks_expiry: boolean;
  criticality: PolicyValue;
  minimum_required_stock: PolicyValue;
  coverage_days: PolicyValue;
  lead_time_days: PolicyValue;
  lead_time_source: LeadTimeSource | null;
  is_synthetic: boolean;
  missing: string[];
  warnings: string[];
  complete: boolean;
  default_policy_id: number | null;
  default_policy_version: number | null;
  location_policy_id: number | null;
  location_policy_version: number | null;
}
export interface PlanningPolicy {
  id: number;
  version: number;
  resource_id: number;
  resource_name: string;
  location_id: number | null;
  location_name: string | null;
  criticality: Criticality | null;
  minimum_required_stock: number | null;
  coverage_days: number | null;
  lead_time_days: number | null;
  lead_time_source: LeadTimeSource | null;
  is_synthetic: boolean;
  note: string | null;
  updated_at: string;
  updated_by_name: string | null;
}
export interface LeadTimeEstimate { resource_id: number; lead_time_days: number | null; supplier_count: number; note: string }

export interface ExpiredWriteOffItem {
  resource_id: number;
  resource_name: string;
  unit: string;
  location_id: number;
  location_name: string;
  batch_id: number;
  batch_number: string;
  expiry_date: string;
  quantity: number;
  reserved_kept: number;
}
export interface ExpiredWriteOffResult {
  dry_run: boolean;
  operation_id: string | null;
  items: ExpiredWriteOffItem[];
  total_quantity: number;
  reserved_kept_total: number;
}
