-- Production catch-up: Alembic c5d1e2f3a4b6 -> b7d4e9f10a23
-- Project sqpsztuoshpmuiajuyok. Reconstructs the 4 missing migrations, tailored
-- to the ACTUAL prod state (work_orders already has organization_id; only
-- products/activities/assignees hold legacy rows). Idempotent guards throughout.
-- Legacy NULL-org rows -> organization 4 ("hhh", the only non-demo tenant).
-- Safe to run in the Supabase SQL editor or via psql. Additive except the
-- tenancy NOT-NULL alters (safe: tables are empty or backfilled first).
BEGIN;

-- ========================================================================
-- e7a9c4d5f6b8 — tenancy: organization_id on all tenant tables
-- ========================================================================
ALTER TABLE assignees ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE products ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE seasons ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE work_order_items ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE execution_records ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE photo_evidence ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE ops_weather_snapshots ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE timeline_events ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE farms ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE lots ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE field_zones ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE agave_passports ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE users ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE field_observations ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE model_outputs ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE weather_snapshots ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE escalations ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE human_validations ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE weekly_reports ADD COLUMN IF NOT EXISTS organization_id integer;

UPDATE assignees SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE products SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE activities SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE seasons SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE work_order_items SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE execution_records SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE photo_evidence SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE ops_weather_snapshots SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE reviews SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE timeline_events SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE farms SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE lots SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE field_zones SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE agave_passports SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE users SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE field_observations SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE model_outputs SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE weather_snapshots SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE escalations SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE tasks SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE alerts SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE human_validations SET organization_id = 4 WHERE organization_id IS NULL;
UPDATE weekly_reports SET organization_id = 4 WHERE organization_id IS NULL;

ALTER TABLE assignees ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE products ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE activities ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE seasons ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE work_order_items ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE execution_records ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE photo_evidence ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE ops_weather_snapshots ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE reviews ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE timeline_events ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE farms ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE lots ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE field_zones ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE agave_passports ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE users ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE field_observations ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE model_outputs ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE weather_snapshots ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE escalations ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE tasks ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE alerts ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE human_validations ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE weekly_reports ALTER COLUMN organization_id SET NOT NULL;
ALTER TABLE work_orders ALTER COLUMN organization_id SET NOT NULL;

CREATE INDEX IF NOT EXISTS ix_assignees_organization_id ON assignees (organization_id);
CREATE INDEX IF NOT EXISTS ix_products_organization_id ON products (organization_id);
CREATE INDEX IF NOT EXISTS ix_activities_organization_id ON activities (organization_id);
CREATE INDEX IF NOT EXISTS ix_seasons_organization_id ON seasons (organization_id);
CREATE INDEX IF NOT EXISTS ix_work_order_items_organization_id ON work_order_items (organization_id);
CREATE INDEX IF NOT EXISTS ix_execution_records_organization_id ON execution_records (organization_id);
CREATE INDEX IF NOT EXISTS ix_photo_evidence_organization_id ON photo_evidence (organization_id);
CREATE INDEX IF NOT EXISTS ix_ops_weather_snapshots_organization_id ON ops_weather_snapshots (organization_id);
CREATE INDEX IF NOT EXISTS ix_reviews_organization_id ON reviews (organization_id);
CREATE INDEX IF NOT EXISTS ix_timeline_events_organization_id ON timeline_events (organization_id);
CREATE INDEX IF NOT EXISTS ix_farms_organization_id ON farms (organization_id);
CREATE INDEX IF NOT EXISTS ix_lots_organization_id ON lots (organization_id);
CREATE INDEX IF NOT EXISTS ix_field_zones_organization_id ON field_zones (organization_id);
CREATE INDEX IF NOT EXISTS ix_agave_passports_organization_id ON agave_passports (organization_id);
CREATE INDEX IF NOT EXISTS ix_users_organization_id ON users (organization_id);
CREATE INDEX IF NOT EXISTS ix_field_observations_organization_id ON field_observations (organization_id);
CREATE INDEX IF NOT EXISTS ix_model_outputs_organization_id ON model_outputs (organization_id);
CREATE INDEX IF NOT EXISTS ix_weather_snapshots_organization_id ON weather_snapshots (organization_id);
CREATE INDEX IF NOT EXISTS ix_escalations_organization_id ON escalations (organization_id);
CREATE INDEX IF NOT EXISTS ix_tasks_organization_id ON tasks (organization_id);
CREATE INDEX IF NOT EXISTS ix_alerts_organization_id ON alerts (organization_id);
CREATE INDEX IF NOT EXISTS ix_human_validations_organization_id ON human_validations (organization_id);
CREATE INDEX IF NOT EXISTS ix_weekly_reports_organization_id ON weekly_reports (organization_id);

ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS organization_id integer;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS changed_by_user_id integer;
CREATE INDEX IF NOT EXISTS ix_audit_logs_organization_id ON audit_logs (organization_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_changed_by_user_id ON audit_logs (changed_by_user_id);

-- ========================================================================
-- f1c8b2d3e4a5 — rate_limit_events
-- ========================================================================
CREATE TABLE IF NOT EXISTS rate_limit_events (
    id serial PRIMARY KEY,
    bucket varchar(200) NOT NULL,
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_rate_limit_events_bucket ON rate_limit_events (bucket);
CREATE INDEX IF NOT EXISTS ix_rate_limit_events_created_at ON rate_limit_events (created_at);
CREATE INDEX IF NOT EXISTS ix_rate_limit_events_bucket_created_at ON rate_limit_events (bucket, created_at);

-- ========================================================================
-- a9c8d7e6f5b4 — Open Roots module slice
-- ========================================================================
CREATE TABLE IF NOT EXISTS external_references (
    id serial PRIMARY KEY,
    provider varchar(32) NOT NULL,
    resource_type varchar(40) NOT NULL,
    external_id varchar(64) NOT NULL,
    local_entity_type varchar(40) NOT NULL,
    local_entity_id integer,
    organization_id integer,
    metadata_json json,
    created_at timestamp NOT NULL DEFAULT now(),
    updated_at timestamp NOT NULL DEFAULT now(),
    CONSTRAINT uq_external_ref_provider_type_id UNIQUE (provider, resource_type, external_id)
);
CREATE INDEX IF NOT EXISTS ix_external_references_provider ON external_references (provider);
CREATE INDEX IF NOT EXISTS ix_external_references_resource_type ON external_references (resource_type);
CREATE INDEX IF NOT EXISTS ix_external_references_external_id ON external_references (external_id);
CREATE INDEX IF NOT EXISTS ix_external_references_local_entity_id ON external_references (local_entity_id);
CREATE INDEX IF NOT EXISTS ix_external_references_organization_id ON external_references (organization_id);

CREATE TABLE IF NOT EXISTS event_outbox (
    id serial PRIMARY KEY,
    event_id varchar(36) NOT NULL,
    event_type varchar(64) NOT NULL,
    event_version varchar(8) NOT NULL,
    occurred_at timestamp NOT NULL DEFAULT now(),
    organization_id integer,
    correlation_id varchar(64),
    causation_id varchar(64),
    payload_json json NOT NULL,
    status varchar(16) NOT NULL,
    attempts integer NOT NULL,
    next_attempt_at timestamp,
    last_error text,
    delivered_at timestamp,
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_event_outbox_event_id ON event_outbox (event_id);
CREATE INDEX IF NOT EXISTS ix_event_outbox_event_type ON event_outbox (event_type);
CREATE INDEX IF NOT EXISTS ix_event_outbox_organization_id ON event_outbox (organization_id);
CREATE INDEX IF NOT EXISTS ix_event_outbox_correlation_id ON event_outbox (correlation_id);
CREATE INDEX IF NOT EXISTS ix_event_outbox_status ON event_outbox (status);
CREATE INDEX IF NOT EXISTS ix_event_outbox_status_next_attempt ON event_outbox (status, next_attempt_at);

CREATE TABLE IF NOT EXISTS sync_mutations (
    id serial PRIMARY KEY,
    mutation_id varchar(64) NOT NULL,
    device_id varchar(64),
    entity_type varchar(40) NOT NULL,
    operation varchar(40) NOT NULL,
    base_version integer,
    client_timestamp timestamp,
    organization_id integer,
    work_order_id integer,
    status varchar(16) NOT NULL,
    result_json json,
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_sync_mutations_mutation_id ON sync_mutations (mutation_id);
CREATE INDEX IF NOT EXISTS ix_sync_mutations_device_id ON sync_mutations (device_id);
CREATE INDEX IF NOT EXISTS ix_sync_mutations_organization_id ON sync_mutations (organization_id);
CREATE INDEX IF NOT EXISTS ix_sync_mutations_work_order_id ON sync_mutations (work_order_id);
CREATE INDEX IF NOT EXISTS ix_sync_mutations_status ON sync_mutations (status);

CREATE TABLE IF NOT EXISTS work_order_transitions (
    id serial PRIMARY KEY,
    work_order_id integer NOT NULL,
    organization_id integer NOT NULL,
    from_status varchar(24) NOT NULL,
    to_status varchar(24) NOT NULL,
    actor varchar(128),
    actor_type varchar(24) NOT NULL,
    reason text,
    device_id varchar(64),
    gps_latitude double precision,
    gps_longitude double precision,
    correlation_id varchar(64),
    source varchar(24) NOT NULL,
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_work_order_transitions_work_order_id ON work_order_transitions (work_order_id);
CREATE INDEX IF NOT EXISTS ix_work_order_transitions_organization_id ON work_order_transitions (organization_id);
CREATE INDEX IF NOT EXISTS ix_work_order_transitions_to_status ON work_order_transitions (to_status);

ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS source varchar(24) NOT NULL DEFAULT 'local';
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS source_module varchar(64);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS source_resource_type varchar(64);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS source_resource_id varchar(64);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS external_workflow_id varchar(64);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS sync_version integer NOT NULL DEFAULT 1;
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS started_at timestamp;
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS completed_at timestamp;
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS cancelled_at timestamp;
CREATE INDEX IF NOT EXISTS ix_work_orders_source_resource_id ON work_orders (source_resource_id);
CREATE INDEX IF NOT EXISTS ix_work_orders_external_workflow_id ON work_orders (external_workflow_id);

-- ========================================================================
-- b7d4e9f10a23 — multi-crop foundation
-- ========================================================================
CREATE TABLE IF NOT EXISTS crop_definitions (
    id serial PRIMARY KEY,
    code varchar(64) NOT NULL,
    common_name varchar(255) NOT NULL,
    scientific_name varchar(255),
    description text,
    default_tracking_level varchar(16) NOT NULL DEFAULT 'lot',
    active boolean NOT NULL DEFAULT true,
    created_by varchar(128),
    created_at timestamp NOT NULL DEFAULT now(),
    updated_at timestamp NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_crop_definitions_code ON crop_definitions (code);
CREATE INDEX IF NOT EXISTS ix_crop_definitions_active ON crop_definitions (active);

CREATE TABLE IF NOT EXISTS crop_varieties (
    id serial PRIMARY KEY,
    crop_id integer NOT NULL REFERENCES crop_definitions (id),
    code varchar(64) NOT NULL,
    name varchar(255) NOT NULL,
    description text,
    active boolean NOT NULL DEFAULT true,
    metadata_json json,
    created_at timestamp NOT NULL DEFAULT now(),
    updated_at timestamp NOT NULL DEFAULT now(),
    CONSTRAINT uq_crop_variety_crop_code UNIQUE (crop_id, code)
);
CREATE INDEX IF NOT EXISTS ix_crop_varieties_crop_id ON crop_varieties (crop_id);
CREATE INDEX IF NOT EXISTS ix_crop_varieties_active ON crop_varieties (active);

CREATE TABLE IF NOT EXISTS plantings (
    id serial PRIMARY KEY,
    planting_code varchar(64) NOT NULL,
    organization_id integer REFERENCES organizations (id),
    farm_id integer REFERENCES farms (id),
    lot_id integer REFERENCES lots (id),
    crop_id integer NOT NULL REFERENCES crop_definitions (id),
    variety_id integer REFERENCES crop_varieties (id),
    season_id integer REFERENCES seasons (id),
    planted_at timestamp,
    ended_at timestamp,
    status varchar(16) NOT NULL DEFAULT 'active',
    tracking_level varchar(16) NOT NULL DEFAULT 'lot',
    estimated_age_months integer,
    notes text,
    metadata_json json,
    created_by varchar(128),
    created_at timestamp NOT NULL DEFAULT now(),
    updated_at timestamp NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_plantings_planting_code ON plantings (planting_code);
CREATE INDEX IF NOT EXISTS ix_plantings_organization_id ON plantings (organization_id);
CREATE INDEX IF NOT EXISTS ix_plantings_farm_id ON plantings (farm_id);
CREATE INDEX IF NOT EXISTS ix_plantings_lot_id ON plantings (lot_id);
CREATE INDEX IF NOT EXISTS ix_plantings_crop_id ON plantings (crop_id);
CREATE INDEX IF NOT EXISTS ix_plantings_status ON plantings (status);

ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS planting_id integer;
DO $$ BEGIN
    ALTER TABLE work_orders ADD CONSTRAINT fk_work_orders_planting_id
        FOREIGN KEY (planting_id) REFERENCES plantings (id);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE INDEX IF NOT EXISTS ix_work_orders_planting_id ON work_orders (planting_id);

-- ========================================================================
-- Stamp Alembic head so future `alembic upgrade` starts from here.
-- ========================================================================
UPDATE alembic_version SET version_num = 'b7d4e9f10a23';

COMMIT;
