import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { AuthProvider } from "./auth";
import { api } from "./api";
import { clearAccessToken, setAccessToken } from "./tokenStore";
import type { Organization } from "./types";

const profile = { id: 7, email: "owner@example.test", full_name: "Alex Owner" };

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

function defaultFetch(organizations: Organization[] = []) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = init?.method ?? "GET";
    if (url.pathname === "/auth/login" || url.pathname === "/auth/register") {
      return jsonResponse({ access_token: "test-access-token", token_type: "bearer" }, 200);
    }
    if (url.pathname === "/auth/me") return jsonResponse(profile);
    if (url.pathname === "/organizations" && method === "GET") return jsonResponse(organizations);
    if (url.pathname === "/organizations" && method === "POST") return jsonResponse({ id: 12, name: "New Organization" }, 201);
    if (url.pathname === "/audit-logs") return jsonResponse([]);
    if (["/projects", "/transparency/projects", "/accounts", "/journal-entries", "/allocations", "/expenditures"].includes(url.pathname)) {
      return jsonResponse([]);
    }
    return jsonResponse({ detail: "Not found" }, 404);
  });
}

function renderApp() {
  return render(<AuthProvider><App /></AuthProvider>);
}

beforeEach(() => {
  clearAccessToken();
  window.sessionStorage.clear();
  vi.stubGlobal("fetch", defaultFetch());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ImpactLedger authentication and dashboard", () => {
  it("logs in and loads the authenticated workspace", async () => {
    const user = userEvent.setup();
    renderApp();
    await user.type(screen.getByLabelText("Email"), "owner@example.test");
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Create your organization" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem("impactledger.access_token")).toBe("test-access-token");
  });

  it("shows a useful message when login fails", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ detail: "Invalid email or password" }, 401));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderApp();
    await user.type(screen.getByLabelText("Email"), "wrong@example.test");
    await user.type(screen.getByLabelText("Password"), "bad-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is incorrect.");
    expect(window.sessionStorage.getItem("impactledger.access_token")).toBeNull();
  });

  it("logs out and removes the stored authenticated state", async () => {
    const fetchMock = defaultFetch();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderApp();
    await user.type(screen.getByLabelText("Email"), "owner@example.test");
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Create your organization" });
    await user.click(screen.getByRole("button", { name: "Sign out" }));

    expect(await screen.findByRole("tab", { name: "Sign in" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem("impactledger.access_token")).toBeNull();
  });

  it("adds the bearer token to protected API calls", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => jsonResponse([]));
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("bearer-sample");

    await api.projects(42);

    expect(fetchMock).toHaveBeenCalledOnce();
    const request = fetchMock.mock.calls[0];
    expect(new Headers(request[1]?.headers).get("Authorization")).toBe("Bearer bearer-sample");
    expect(String(request[0])).toContain("organization_id=42");
  });

  it("returns to sign in and clears state when a protected request gets 401", async () => {
    setAccessToken("expired-token");
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ detail: "Invalid or expired" }, 401)));
    renderApp();

    expect(await screen.findByText("Your session ended. Sign in to continue.")).toBeInTheDocument();
    expect(window.sessionStorage.getItem("impactledger.access_token")).toBeNull();
  });

  it("hides mutation and audit actions for a viewer", async () => {
    const organizations: Organization[] = [{ id: 4, name: "Viewer Org", role: "viewer" }];
    const fetchMock = defaultFetch(organizations);
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("viewer-token");
    renderApp();

    expect(await screen.findByRole("heading", { name: "Financial records" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Create project" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Account" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Journal entry" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Allocation" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Expenditure" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Audit trail" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/audit-logs"))).toBe(false);
  });

  it("loads the selected organization when the user switches context", async () => {
    const organizations: Organization[] = [
      { id: 1, name: "First Org", role: "owner" },
      { id: 2, name: "Second Org", role: "finance" },
    ];
    const fetchMock = defaultFetch(organizations);
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("multi-org-token");
    const user = userEvent.setup();
    renderApp();

    const selector = await screen.findByRole("combobox", { name: "Organization" });
    await user.selectOptions(selector, "2");
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input]) => String(input).includes("organization_id=2"))).toBe(true);
    });
    expect(within(selector).getByRole("option", { name: "Second Org · finance" })).toBeInTheDocument();
  });

  it("registers a user, creates an organization, and opens the owner dashboard", async () => {
    let organizationCreated = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      if (url.pathname === "/auth/register") return jsonResponse({ access_token: "new-token", token_type: "bearer" }, 201);
      if (url.pathname === "/auth/me") return jsonResponse({ ...profile, full_name: "New Owner" });
      if (url.pathname === "/organizations" && init?.method === "POST") {
        organizationCreated = true;
        return jsonResponse({ id: 12, name: "New Organization" }, 201);
      }
      if (url.pathname === "/organizations") return jsonResponse(organizationCreated ? [{ id: 12, name: "New Organization", role: "owner" }] : []);
      if (url.pathname === "/audit-logs") return jsonResponse([]);
      if (["/projects", "/transparency/projects", "/accounts", "/journal-entries", "/allocations", "/expenditures"].includes(url.pathname)) return jsonResponse([]);
      return jsonResponse([], 200);
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("tab", { name: "Create account" }));
    await user.type(screen.getByLabelText("Full name"), "New Owner");
    await user.type(screen.getByLabelText("Email"), "new@example.test");
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    await screen.findByRole("heading", { name: "Create your organization" });
    await user.type(screen.getByLabelText("Organization name"), "New Organization");
    await user.click(screen.getByRole("button", { name: "Create organization" }));

    expect(await screen.findByText("New Organization · owner")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Your role is owner.");
    expect(fetchMock.mock.calls.some(([input, init]) => String(input).endsWith("/organizations") && init?.method === "POST")).toBe(true);
  });
});
