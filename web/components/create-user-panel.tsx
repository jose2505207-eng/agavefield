"use client";

import { useState } from "react";
import { UserPlus, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { createOrgUser } from "@/lib/api";
import {
  ROLE_LABELS, SCOPE_LABELS, ROLE_DEFAULT_SCOPE,
  type OrgRole, type DataScope,
} from "@/lib/rbac";

const ROLES: OrgRole[] = ["worker", "supervisor", "engineer", "admin", "auditor"];
const SCOPES: DataScope[] = ["self", "team", "ranch", "organization"];

// Direct user provisioning (no invite link): the admin sets the credentials and
// the backend creates the AppUser + OrganizationMember in one step. Requires
// can_manage_members — enforcement is server-side; this panel is only shown to
// admins as a cosmetic gate.
export function CreateUserPanel({ onCreated }: { onCreated?: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<OrgRole>("worker");
  const [scope, setScope] = useState<DataScope>(ROLE_DEFAULT_SCOPE.worker);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdUsername, setCreatedUsername] = useState<string | null>(null);

  // Picking a role pre-fills its default data scope (still overridable below).
  function pickRole(next: OrgRole) {
    setRole(next);
    setScope(ROLE_DEFAULT_SCOPE[next]);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setCreatedUsername(null);
    try {
      const res = await createOrgUser({
        username: username.trim(),
        password,
        full_name: fullName.trim() || undefined,
        email: email.trim() || undefined,
        role,
        data_scope: scope,
      });
      setCreatedUsername(res.username);
      setUsername("");
      setPassword("");
      setFullName("");
      setEmail("");
      onCreated?.();
    } catch (err: any) {
      setError(err.message || "Could not create the user");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Create a user</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Username</span>
              <input
                required
                autoComplete="off"
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="jmartinez"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Password</span>
              <input
                required
                type="password"
                autoComplete="new-password"
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Full name (optional)</span>
              <input
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Juan Martinez"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Email (optional)</span>
              <input
                type="email"
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@ranch.mx"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Role</span>
              <select
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={role}
                onChange={(e) => pickRole(e.target.value as OrgRole)}
              >
                {ROLES.map((r) => (
                  <option key={r} value={r}>{ROLE_LABELS[r]}</option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-ink-soft">Data scope</span>
              <select
                className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm"
                value={scope}
                onChange={(e) => setScope(e.target.value as DataScope)}
              >
                {SCOPES.map((s) => (
                  <option key={s} value={s}>{SCOPE_LABELS[s]}</option>
                ))}
              </select>
            </label>
          </div>

          {error && (
            <div className="rounded-xl border border-danger/30 bg-[#F7E0E0] p-3 text-sm text-danger">
              {error}
            </div>
          )}

          {createdUsername && (
            <div className="flex items-center gap-1.5 rounded-xl border border-agave/30 bg-agave-light p-3 text-sm text-agave-deep">
              <Check className="h-4 w-4" /> User <span className="font-medium">{createdUsername}</span>{" "}
              created — share the credentials with them securely.
            </div>
          )}

          <Button type="submit" disabled={busy}>
            <UserPlus className="h-4 w-4" /> {busy ? "Creating…" : "Create user"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
