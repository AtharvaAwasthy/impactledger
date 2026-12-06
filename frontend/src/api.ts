import { clearAccessToken, getAccessToken } from "./tokenStore";
import type {
  Account,
  Allocation,
  AuditLog,
  AuthenticatedUser,
  Expenditure,
  JournalEntry,
  Organization,
  Project,
  ProjectSummary,
  TokenResponse,
} from "./types";

const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();
const rawBaseUrl = configuredBaseUrl || "http://127.0.0.1:8000";

function normalizeBaseUrl(value: string): string {
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error("VITE_API_BASE_URL must be an absolute HTTP or HTTPS URL.");
  }
  if (
    !["http:", "https:"].includes(parsed.protocol)
    || parsed.username
    || parsed.password
    || parsed.search
    || parsed.hash
  ) {
    throw new Error("VITE_API_BASE_URL must be an HTTP or HTTPS origin without credentials.");
  }
  return value.replace(/\/+$/, "");
}

export const API_BASE_URL = normalizeBaseUrl(rawBaseUrl);

function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

function userMessage(status: number, path: string): string {
  if (status === 401) {
    return path === "/auth/login"
      ? "Email or password is incorrect."
      : "Your session has expired. Please sign in again.";
  }
  if (status === 403) return "You do not have permission to do that.";
  if (status === 404) return "The requested record could not be found.";
  if (status === 409) return "This record conflicts with existing data. Check the details and try again.";
  if (status === 422) return "Please check the form fields and try again.";
  if (status >= 500) return "The server could not complete the request. Please try again.";
  return "The request could not be completed. Please try again.";
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  authenticated?: boolean;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { authenticated = true, body, headers: inputHeaders, ...rest } = options;
  const headers = new Headers(inputHeaders);
  if (body !== undefined) headers.set("Content-Type", "application/json");

  const token = authenticated ? getAccessToken() : null;
  if (token) headers.set("Authorization", `Bearer ${token}`);

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...rest,
      headers,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch {
    throw new ApiError("Cannot reach the API. Check the backend and API URL.", 0);
  }

  if (response.status === 401 && token) {
    clearAccessToken();
    unauthorizedHandler?.();
  }

  if (!response.ok) {
    throw new ApiError(userMessage(response.status, path), response.status);
  }
  if (response.status === 204) return undefined as T;

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError("The server returned an unreadable response.", response.status);
  }
}

function organizationPath(path: string, organizationId: number): string {
  return `${path}?organization_id=${encodeURIComponent(organizationId)}`;
}

export const api = {
  register(input: { full_name: string; email: string; password: string }) {
    return request<TokenResponse>("/auth/register", {
      method: "POST",
      body: input,
      authenticated: false,
    });
  },
  login(input: { email: string; password: string }) {
    return request<TokenResponse>("/auth/login", {
      method: "POST",
      body: input,
      authenticated: false,
    });
  },
  currentUser() {
    return request<AuthenticatedUser>("/auth/me");
  },
  organizations() {
    return request<Organization[]>("/organizations");
  },
  createOrganization(input: { name: string }) {
    return request<{ id: number; name: string }>("/organizations", {
      method: "POST",
      body: input,
    });
  },
  projects(organizationId: number) {
    return request<Project[]>(organizationPath("/projects", organizationId));
  },
  transparency(organizationId: number) {
    return request<ProjectSummary[]>(organizationPath("/transparency/projects", organizationId));
  },
  accounts(organizationId: number) {
    return request<Account[]>(organizationPath("/accounts", organizationId));
  },
  journalEntries(organizationId: number) {
    return request<JournalEntry[]>(organizationPath("/journal-entries", organizationId));
  },
  allocations(organizationId: number) {
    return request<Allocation[]>(organizationPath("/allocations", organizationId));
  },
  expenditures(organizationId: number) {
    return request<Expenditure[]>(organizationPath("/expenditures", organizationId));
  },
  auditLogs(organizationId: number) {
    return request<AuditLog[]>(organizationPath("/audit-logs", organizationId));
  },
  createProject(input: {
    organization_id: number;
    name: string;
    description: string;
    budget_minor: number;
  }) {
    return request<Project>("/projects", { method: "POST", body: input });
  },
  createAccount(input: {
    organization_id: number;
    code: string;
    name: string;
    account_type: Account["account_type"];
    restricted: boolean;
    project_id: number | null;
  }) {
    return request<Account>("/accounts", { method: "POST", body: input });
  },
  createJournalEntry(input: {
    organization_id: number;
    reference: string;
    description: string;
    lines: Array<{
      account_id: number;
      debit_minor: number;
      credit_minor: number;
      project_id: number | null;
      memo: string;
    }>;
  }) {
    return request<{ id: number; reference: string; description: string; status: string }>(
      "/journal-entries",
      { method: "POST", body: input },
    );
  },
  createAllocation(input: {
    organization_id: number;
    project_id: number;
    source_account_id: number;
    amount_minor: number;
    note: string;
  }) {
    return request<Allocation>("/allocations", { method: "POST", body: input });
  },
  createExpenditure(input: {
    organization_id: number;
    project_id: number;
    expense_account_id: number;
    cash_account_id: number;
    amount_minor: number;
    category: string;
    vendor_reference: string;
  }) {
    return request<Expenditure>("/expenditures", {
      method: "POST",
      headers: { "Idempotency-Key": createIdempotencyKey() },
      body: input,
    });
  },
};
