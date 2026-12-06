export type OrganizationRole = "owner" | "admin" | "finance" | "viewer";

export interface AuthenticatedUser {
  id: number;
  email: string;
  full_name: string;
}

export interface Organization {
  id: number;
  name: string;
  role: OrganizationRole;
}

export interface Project {
  id: number;
  organization_id: number;
  name: string;
  description: string;
  budget_minor: number;
  active: boolean;
}

export interface ProjectSummary {
  project_id: number;
  name: string;
  budget_minor: number;
  allocated_minor: number;
  spent_minor: number;
  remaining_allocation_minor: number;
  unallocated_budget_minor: number;
  budget_remaining_minor: number;
}

export interface Account {
  id: number;
  organization_id: number;
  code: string;
  name: string;
  account_type: "asset" | "liability" | "equity" | "revenue" | "expense";
  restricted: boolean;
  project_id: number | null;
}

export interface JournalLine {
  account_id: number;
  debit_minor: number;
  credit_minor: number;
  project_id: number | null;
  memo: string;
}

export interface JournalEntry {
  id: number;
  organization_id: number;
  reference: string;
  description: string;
  status: string;
  created_at: string;
  lines: JournalLine[];
}

export interface Allocation {
  id: number;
  organization_id: number;
  project_id: number;
  source_account_id: number;
  amount_minor: number;
  note: string;
  created_at: string;
}

export interface Expenditure {
  id: number;
  organization_id: number;
  project_id: number;
  expense_account_id: number;
  cash_account_id: number;
  amount_minor: number;
  category: string;
  vendor_reference: string;
  journal_entry_id: number;
  created_at: string;
}

export interface AuditLog {
  id: number;
  organization_id: number;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string | number;
  details: string | null;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
}
