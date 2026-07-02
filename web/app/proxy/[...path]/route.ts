import { NextRequest, NextResponse } from "next/server";

// Server-side proxy to the FastAPI backend. Injects the RBAC API key from a
// server-only env var so it never reaches the browser; client code calls
// same-origin `/proxy/api/...` (no CORS, key-safe).
//
// SECURITY: the API key is a privileged, admin-scoped credential. It is injected
// ONLY after the caller's session is verified against the backend — otherwise an
// anonymous visitor (or one presenting a forged `af_session` cookie) could reach
// key-gated admin endpoints simply by hitting this public proxy. Public backend
// endpoints (login/register/password-reset, invite validate + accept) need no
// key and are forwarded keyless, so unauthenticated flows keep working.
const BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://localhost:8000"; // dev default; set API_BASE_URL to the real backend in prod
const API_KEY = process.env.API_KEY || "";

export const dynamic = "force-dynamic";

// Backend paths that are public (no API key) and must work for anonymous users.
// These are forwarded with the session bearer (if any) but never the API key,
// and skip session validation to avoid a needless round-trip.
const PUBLIC_PATHS = [
  "api/auth/", // login / me / logout / register / password-reset
  "api/org/invitations/validate",
  "api/org/invitations/accept",
];

function isPublicPath(path: string): boolean {
  return PUBLIC_PATHS.some((p) => path === p || path.startsWith(p));
}

// Verify the session token with the backend. Returns true only for a live,
// decodable session — a forged/expired cookie fails here, so no key is injected.
async function sessionIsValid(session: string): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/api/auth/me`, {
      headers: { Authorization: `Bearer ${session}` },
      cache: "no-store",
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function forward(req: NextRequest, path: string[]) {
  const joined = path.join("/");
  const url = `${BASE}/${joined}${req.nextUrl.search}`;
  const headers: Record<string, string> = { "Content-Type": "application/json" };

  // Forward the logged-in user's session so the backend knows who they are
  // (demo read-only guard, org RBAC, /api/auth/me).
  const session = req.cookies.get("af_session")?.value;
  if (session) headers["Authorization"] = `Bearer ${session}`;

  // Inject the privileged API key only for verified sessions on non-public paths.
  if (API_KEY && session && !isPublicPath(joined) && (await sessionIsValid(session))) {
    headers["X-API-Key"] = API_KEY;
  }

  const init: RequestInit = { method: req.method, headers, cache: "no-store" };
  if (!["GET", "HEAD"].includes(req.method)) {
    init.body = await req.text();
  }

  try {
    const res = await fetch(url, init);
    const body = await res.text();
    return new NextResponse(body, {
      status: res.status,
      headers: { "Content-Type": res.headers.get("content-type") || "application/json" },
    });
  } catch {
    return NextResponse.json({ detail: "Upstream API unreachable" }, { status: 502 });
  }
}

type Ctx = { params: { path: string[] } };
export const GET = (req: NextRequest, { params }: Ctx) => forward(req, params.path);
export const POST = (req: NextRequest, { params }: Ctx) => forward(req, params.path);
export const PATCH = (req: NextRequest, { params }: Ctx) => forward(req, params.path);
export const DELETE = (req: NextRequest, { params }: Ctx) => forward(req, params.path);
