"use client";

import { useState } from "react";
import { Pencil, UserX, LogOut, Check } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { RolePermissionEditor } from "@/components/role-permission-editor";
import { deactivateOrgUser, forceLogoutOrgUser } from "@/lib/api";
import {
  ROLE_LABELS, SCOPE_LABELS, PERMISSION_KEYS, permsDivergeFromRole,
  type Member, type PermissionKey, type PermissionSet,
} from "@/lib/rbac";

type FullMember = Member & Record<PermissionKey, boolean>;

export function MemberManagementTable({
  members,
  canManage,
  onChanged,
}: {
  members: FullMember[];
  canManage: boolean;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState<FullMember | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Account-level deactivation (pinned /api/org/users/{id}/deactivate): disables
  // the AppUser, deactivates the membership, and revokes ALL their sessions.
  async function deactivate(m: FullMember) {
    if (!confirm(`Deactivate ${m.full_name || m.username}? Their account is disabled and all their sessions are revoked.`)) return;
    setBusyId(m.id);
    setNotice(null);
    setError(null);
    try {
      const res = await deactivateOrgUser(m.app_user_id);
      setNotice(`${m.full_name || m.username} deactivated (${res.revoked_sessions} session${res.revoked_sessions === 1 ? "" : "s"} revoked).`);
      onChanged();
    } catch (err: any) {
      setError(err.message || "Could not deactivate the user");
    } finally {
      setBusyId(null);
    }
  }

  // Revokes every session for the user without disabling the account — they can
  // log back in with their password.
  async function forceLogout(m: FullMember) {
    if (!confirm(`Force logout ${m.full_name || m.username}? All their active sessions are revoked; they can sign in again.`)) return;
    setBusyId(m.id);
    setNotice(null);
    setError(null);
    try {
      const res = await forceLogoutOrgUser(m.app_user_id);
      setNotice(`Revoked ${res.revoked_sessions} session${res.revoked_sessions === 1 ? "" : "s"} for ${m.full_name || m.username}.`);
    } catch (err: any) {
      setError(err.message || "Could not force logout the user");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Card>
      <CardContent className="overflow-x-auto pt-5">
        {notice && (
          <div className="mb-3 flex items-center gap-1.5 rounded-xl border border-agave/30 bg-agave-light p-3 text-sm text-agave-deep">
            <Check className="h-4 w-4 shrink-0" /> {notice}
          </div>
        )}
        {error && (
          <div className="mb-3 rounded-xl border border-danger/30 bg-[#F7E0E0] p-3 text-sm text-danger">
            {error}
          </div>
        )}
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-muted">
              <th className="py-2 pr-3 font-medium">Member</th>
              <th className="py-2 pr-3 font-medium">Role</th>
              <th className="py-2 pr-3 font-medium">Scope</th>
              <th className="py-2 pr-3 font-medium">Permissions</th>
              <th className="py-2 pr-3 font-medium">Status</th>
              {canManage && <th className="py-2 font-medium">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {members.map((m) => {
              const granted = PERMISSION_KEYS.filter((k) => m[k]).length;
              // Permissions are stored per member and may legitimately diverge
              // from the role template (e.g. an invite that granted extras).
              // Surface that instead of letting a Worker silently hold
              // reviewer/catalog rights that the role badge doesn't imply.
              const perms = Object.fromEntries(
                PERMISSION_KEYS.map((k) => [k, Boolean(m[k])]),
              ) as PermissionSet;
              const custom = permsDivergeFromRole(m.role, perms);
              return (
                <tr key={m.id} className="border-b border-line/60 last:border-0">
                  <td className="py-3 pr-3">
                    <div className="font-medium text-ink">{m.full_name || m.username}</div>
                    <div className="text-xs text-ink-muted">{m.username}</div>
                  </td>
                  <td className="py-3 pr-3"><Badge variant="agave">{ROLE_LABELS[m.role]}</Badge></td>
                  <td className="py-3 pr-3 text-ink-soft">{SCOPE_LABELS[m.data_scope]}</td>
                  <td className="py-3 pr-3 text-ink-soft">
                    <span className="inline-flex items-center gap-1.5">
                      {granted}/{PERMISSION_KEYS.length}
                      {custom && (
                        <Badge
                          variant="warn"
                          title={`Custom — differs from the ${ROLE_LABELS[m.role]} role default. Open Edit to review.`}
                        >
                          custom
                        </Badge>
                      )}
                    </span>
                  </td>
                  <td className="py-3 pr-3">
                    <Badge variant={m.is_active ? "ok" : "muted"}>{m.is_active ? "Active" : "Inactive"}</Badge>
                  </td>
                  {canManage && (
                    <td className="py-3">
                      <div className="flex items-center gap-1">
                        <Button size="sm" variant="ghost" onClick={() => setEditing(m)}>
                          <Pencil className="h-3.5 w-3.5" /> Edit
                        </Button>
                        {m.is_active && (
                          <>
                            <Button size="sm" variant="ghost" disabled={busyId === m.id} onClick={() => forceLogout(m)}>
                              <LogOut className="h-3.5 w-3.5" /> Force logout
                            </Button>
                            <Button size="sm" variant="ghost" disabled={busyId === m.id} onClick={() => deactivate(m)}>
                              <UserX className="h-3.5 w-3.5" /> Deactivate
                            </Button>
                          </>
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </CardContent>

      {editing && (
        <RolePermissionEditor
          member={editing}
          onClose={() => setEditing(null)}
          onSaved={onChanged}
        />
      )}
    </Card>
  );
}
