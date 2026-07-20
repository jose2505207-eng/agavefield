"""Agave Field Copilot — FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.rbac import require_tenant
from app.api import (
    alert_routes,
    assignee_routes,
    auth_routes,
    audit_routes,
    carbon_routes,
    catalog_routes,
    completion_routes,
    crop_routes,
    execution_routes,
    ops_photo_routes,
    org_routes,
    review_routes,
    season_routes,
    system_routes,
    timeline_routes,
    work_order_routes,
    dashboard_routes,
    lot_routes,
    map_routes,
    module_v1,
    observation_routes,
    outcome_routes,
    passport_routes,
    planting_routes,
    report_routes,
    sync_v1,
    task_routes,
    telegram_routes,
    weather_routes,
    whatsapp_routes,
)
from app.config import settings, validate_runtime
from app.db import init_db
from app.integrations.storage_client import STORAGE_ROOT

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("agave")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on critical misconfiguration in production (insecure SECRET_KEY,
    # open RBAC). In dev/test this only logs warnings, so the app still boots on
    # empty defaults.
    validate_runtime(settings)
    # Module contract: the manifest is validated at startup (and in CI). An
    # invalid manifest is a broken published contract — refuse in production.
    try:
        from app.services import module_manifest

        module_manifest.load_manifest()
    except Exception as exc:
        if settings.is_production:  # pragma: no cover - prod-only guard
            raise RuntimeError(f"module-manifest.json is invalid: {exc}")
        logger.warning("module-manifest.json problem (non-prod, not blocking): %s", exc)
    # Best-effort schema ensure. Must never crash startup: on serverless
    # (Vercel) the filesystem is read-only and the DB schema already exists
    # (created via supabase_schema.sql), so a failure here is non-fatal.
    try:
        init_db()
    except Exception as exc:  # pragma: no cover - depends on runtime env
        logger.warning("Startup init_db skipped (%s); assuming schema already exists", exc)
    # Ensure the DEMO account (and a real admin if configured) exist. Best-effort:
    # a failure here (e.g. table not yet migrated) must never crash startup.
    try:
        from app.db import SessionLocal
        from app.services import auth_service

        with SessionLocal() as _db:
            auth_service.seed_users(_db)
    except Exception as exc:  # pragma: no cover - depends on runtime env
        logger.warning("Startup user seeding skipped (%s)", exc)
    # Seed the demo organization + five role profiles so the RBAC system is
    # explorable out of the box. Best-effort; never crashes startup.
    try:
        from app.db import SessionLocal
        from app.services import demo_seed_service

        with SessionLocal() as _db:
            demo_seed_service.seed_demo_org(_db)
    except Exception as exc:  # pragma: no cover - depends on runtime env
        logger.warning("Startup demo RBAC seeding skipped (%s)", exc)
    # Production refusal (Phase 1): with open mode removed, a prod deployment
    # with no real (non-demo) login would be a bricked tenant — refuse to boot
    # so the operator notices at deploy time, not when a field worker calls.
    if settings.is_production:  # pragma: no cover - prod-only guard
        from sqlalchemy import func as _func, select as _select

        from app.db import SessionLocal
        from app.models.operations import AppUser

        with SessionLocal() as _db:
            real_users = _db.execute(
                _select(_func.count())
                .select_from(AppUser)
                .where(AppUser.is_demo.is_(False), AppUser.is_active.is_(True))
            ).scalar()
        if not real_users:
            raise RuntimeError(
                "Refusing to start in production: no active non-demo users exist "
                "and open mode has been removed. Set AUTH_ADMIN_USERNAME / "
                "AUTH_ADMIN_PASSWORD (seeded at startup) or create a tenant via "
                "signup, then redeploy."
            )
    logger.info(
        "Agave Field Copilot started (env=%s, telegram=%s, whatsapp=%s, vision=%s)",
        settings.app_env,
        settings.telegram_enabled,
        settings.whatsapp_enabled,
        settings.vision_provider,
    )
    yield


app = FastAPI(
    title="Agave Field Copilot",
    description="AI-powered field intelligence for agave agronomists in Jalisco.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Demo accounts are read-only. Enforced server-side (authoritative): any
# write request carrying a valid demo session token is refused, so the demo
# experience can never mutate the live dataset even if the UI guard is bypassed.
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@app.middleware("http")
async def demo_readonly_guard(request: Request, call_next):
    if request.method not in _SAFE_METHODS and not request.url.path.startswith("/api/auth/"):
        from app.services import auth_service

        auth = request.headers.get("authorization") or ""
        scheme, _, token = auth.partition(" ")
        if scheme.lower() == "bearer" and token:
            payload = auth_service.decode_token(token.strip())
            if payload and payload.get("is_demo"):
                return JSONResponse(
                    {"detail": "Demo account is read-only."}, status_code=403
                )
    return await call_next(request)


# Read-only ORGANIZATION ROLES (auditor, bare worker) are also blocked from
# mutating requests server-side — the authoritative twin of the demo guard.
# A member with no write-capable permission may never POST/PATCH/DELETE, even if
# the UI lets them try. Non-members and write-capable roles are unaffected.
# Exempt: auth endpoints and the public invite-accept (anonymous → no member).
_MEMBER_GUARD_EXEMPT = ("/api/auth/", "/api/org/invitations/accept")


@app.middleware("http")
async def member_readonly_guard(request: Request, call_next):
    if request.method not in _SAFE_METHODS and not any(
        request.url.path.startswith(p) for p in _MEMBER_GUARD_EXEMPT
    ):
        auth = request.headers.get("authorization") or ""
        scheme, _, token = auth.partition(" ")
        if scheme.lower() == "bearer" and token:
            from app.services import auth_service, rbac_service

            payload = auth_service.decode_token(token.strip())
            # Demo tokens are already handled by demo_readonly_guard; only do the
            # (DB-touching) membership lookup for real sessions.
            if payload and not payload.get("is_demo"):
                from app.db import SessionLocal

                try:
                    with SessionLocal() as db:
                        member = rbac_service.membership_from_token(db, token.strip())
                        if rbac_service.is_read_only(member):
                            return JSONResponse(
                                {"detail": "Read-only role: writes are not permitted."},
                                status_code=403,
                            )
                except Exception:  # pragma: no cover - never block on guard failure
                    pass
    return await call_next(request)


# Serve locally-stored images/thumbnails for the dashboard and message links.
if settings.storage_provider.lower() == "local":
    Path(STORAGE_ROOT).mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(STORAGE_ROOT)), name="media")


@app.get("/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "env": settings.app_env,
        "telegram_enabled": settings.telegram_enabled,
        "whatsapp_enabled": settings.whatsapp_enabled,
        "vision_provider": settings.vision_provider,
        "storage_provider": settings.storage_provider,
    }


# ---------------------------------------------------------------------------
# Router mounting (Phase 1: every tenant-scoped router requires a resolved
# TenantContext — session for humans, machine key + X-Organization-Id for
# scripts. No open mode. Fine-grained permissions are per-route via
# require_ctx_permission(...); read-only roles are additionally blocked from
# writes by member_readonly_guard above.)
# ---------------------------------------------------------------------------
_tenant = [Depends(require_tenant)]

# Public by design: login/session lifecycle; weather is non-tenant data.
app.include_router(auth_routes.router)  # public: login / me / logout
app.include_router(weather_routes.router)
# Machine webhooks (shared-secret / platform verification, org via intake config).
app.include_router(telegram_routes.router)
app.include_router(whatsapp_routes.router)
# Token-authorized worker surface (per-work-order token, no session).
app.include_router(ops_photo_routes.router)           # upload is token-authorized
app.include_router(completion_routes.router)          # public worker page (token)
# Session-auth org management (has its own current_user/require_permission deps).
app.include_router(org_routes.router)
# Open Roots module surface: service-token machine auth (503 when unconfigured);
# discovery endpoints (manifest/health/readiness/capabilities) are public.
app.include_router(module_v1.router)
# Offline device sync: worker-token authorized per mutation, per-IP rate limited.
app.include_router(sync_v1.router)

# Observation / intake layer — tenant data, was previously unauthenticated.
app.include_router(observation_routes.router, dependencies=_tenant)
app.include_router(dashboard_routes.router, dependencies=_tenant)
app.include_router(lot_routes.router, dependencies=_tenant)
app.include_router(passport_routes.router, dependencies=_tenant)
app.include_router(task_routes.router, dependencies=_tenant)
app.include_router(alert_routes.router, dependencies=_tenant)
app.include_router(report_routes.router, dependencies=_tenant)
app.include_router(map_routes.router, dependencies=_tenant)

# Operations / traceability layer.
app.include_router(assignee_routes.router, dependencies=_tenant)
app.include_router(catalog_routes.router, dependencies=_tenant)
# Multi-crop layer: crop identity + planting/crop-cycle context.
app.include_router(crop_routes.router, dependencies=_tenant)
app.include_router(planting_routes.router, dependencies=_tenant)
# Field Outcomes & Learning: WO outcome specs + follow-up measurements.
app.include_router(outcome_routes.router, dependencies=_tenant)
app.include_router(season_routes.router, dependencies=_tenant)
app.include_router(audit_routes.router, dependencies=_tenant)
app.include_router(work_order_routes.router, dependencies=_tenant)
app.include_router(review_routes.router, dependencies=_tenant)
app.include_router(timeline_routes.router, dependencies=_tenant)
app.include_router(carbon_routes.router, dependencies=_tenant)
app.include_router(execution_routes.router, dependencies=_tenant)
app.include_router(system_routes.router, dependencies=_tenant)
