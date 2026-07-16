import { NextRequest, NextResponse } from "next/server";

// Server-side proxy to the FastAPI backend. Client code calls same-origin
// `/proxy/api/...` (no CORS); this handler forwards the logged-in user's
// session token (httpOnly `af_session` cookie) as a Bearer Authorization
// header. Humans authenticate ONLY via per-user session tokens — the proxy
// never injects an API key (X-API-Key + X-Organization-Id is reserved for
// machine scripts talking to the backend directly).
const BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://localhost:8000"; // dev default; set API_BASE_URL to the real backend in prod

export const dynamic = "force-dynamic";

async function forward(req: NextRequest, path: string[]) {
  const joined = path.join("/");
  const url = `${BASE}/${joined}${req.nextUrl.search}`;
  const headers: Record<string, string> = { "Content-Type": "application/json" };

  // Forward the logged-in user's session so the backend knows who they are
  // (auth, org RBAC, data-scope filtering, read-only guards). Public endpoints
  // (login/register/password-reset, invite validate + accept) work without it.
  const session = req.cookies.get("af_session")?.value;
  if (session) headers["Authorization"] = `Bearer ${session}`;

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
