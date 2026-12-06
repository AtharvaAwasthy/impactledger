import type { OrganizationRole } from "./types";

export type ActionPermission = "manageProjects" | "manageFinance" | "viewAudit";

const rolePermissions: Record<OrganizationRole, ReadonlySet<ActionPermission>> = {
  owner: new Set(["manageProjects", "manageFinance", "viewAudit"]),
  admin: new Set(["manageProjects", "manageFinance", "viewAudit"]),
  finance: new Set(["manageFinance"]),
  viewer: new Set(),
};

// These checks only shape the user experience. The API enforces every permission.
export function canPerform(
  role: OrganizationRole | undefined,
  action: ActionPermission,
): boolean {
  return role ? rolePermissions[role].has(action) : false;
}
