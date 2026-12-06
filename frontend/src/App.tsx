import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api, ApiError } from "./api";
import { useAuth } from "./auth";
import { canPerform } from "./roles";
import type {
  Account,
  Allocation,
  AuditLog,
  Expenditure,
  JournalEntry,
  Organization,
  Project,
  ProjectSummary,
} from "./types";
import "./styles.css";

function money(amount: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(amount / 100);
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "Something went wrong. Please try again.";
}

function amountInMinorUnits(value: string): number | null {
  const amount = Number(value);
  return Number.isFinite(amount) && amount > 0 ? Math.round(amount * 100) : null;
}

function AuthScreen() {
  const { login, register, status } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      if (mode === "login") {
        await login({ email: email.trim(), password });
      } else {
        await register({ full_name: fullName.trim(), email: email.trim(), password });
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  const expired = status === "unauthorized";

  return (
    <main className="auth-page">
      <section className="auth-card" aria-labelledby="auth-title">
        <p className="eyebrow">NONPROFIT FINANCE</p>
        <h1 id="auth-title">ImpactLedger</h1>
        <p className="auth-intro">Transparent funds. Accountable impact.</p>
        {expired && <p className="notice" role="status">Your session ended. Sign in to continue.</p>}
        <div className="auth-tabs" role="tablist" aria-label="Account access">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            onClick={() => { setMode("login"); setError(""); }}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            onClick={() => { setMode("register"); setError(""); }}
          >
            Create account
          </button>
        </div>
        <form className="auth-form" onSubmit={submit}>
          {mode === "register" && (
            <label>
              Full name
              <input
                autoComplete="name"
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
                maxLength={120}
                required
              />
            </label>
          )}
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              maxLength={254}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              minLength={mode === "register" ? 8 : 1}
              maxLength={128}
              required
            />
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary-button" type="submit" disabled={submitting}>
            {submitting ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>
        <p className="auth-footnote">Use a unique password for this account.</p>
      </section>
    </main>
  );
}

function OrganizationForm({
  onCreated,
  compact = false,
}: {
  onCreated: (organization: { id: number; name: string }) => void | Promise<void>;
  compact?: boolean;
}) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const organization = await api.createOrganization({ name: name.trim() });
      setName("");
      await onCreated(organization);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className={`project-form organization-form${compact ? " compact" : ""}`} onSubmit={submit}>
      <h2>{compact ? "Add an organization" : "Create your organization"}</h2>
      {!compact && <p>Creating an organization makes you its owner. You can add projects and financial records next.</p>}
      <label htmlFor={compact ? "new-org-name" : "first-org-name"}>Organization name</label>
      <input
        id={compact ? "new-org-name" : "first-org-name"}
        value={name}
        onChange={(event) => setName(event.target.value)}
        minLength={2}
        maxLength={160}
        required
        placeholder="e.g. Community Learning Trust"
      />
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary-button" type="submit" disabled={submitting}>
        {submitting ? "Creating…" : "Create organization"}
      </button>
    </form>
  );
}

function readableAction(action: string): string {
  return action.replace(/[._-]/g, " ");
}

function readableDetails(details: string | null): string {
  if (!details) return "—";
  try {
    const parsed: unknown = JSON.parse(details);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return details;
    return Object.entries(parsed as Record<string, unknown>).map(([key, value]) => {
      const label = key.replace(/[_-]/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
      const display = key.endsWith("_minor") && typeof value === "number"
        ? money(value)
        : value !== null && typeof value === "object" ? JSON.stringify(value) : String(value);
      return `${label}: ${display}`;
    }).join(" · ");
  } catch {
    return details;
  }
}

function spendingByCategory(expenditures: Expenditure[]) {
  const totals = new Map<string, number>();
  for (const expenditure of expenditures) {
    totals.set(expenditure.category, (totals.get(expenditure.category) ?? 0) + expenditure.amount_minor);
  }
  return Array.from(totals, ([category, amount]) => ({ category, amount }));
}

function Dashboard() {
  const { user, logout } = useAuth();
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selectedOrganizationId, setSelectedOrganizationId] = useState("");
  const [organizationLoading, setOrganizationLoading] = useState(true);
  const [organizationError, setOrganizationError] = useState("");
  const [showOrganizationForm, setShowOrganizationForm] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [summaries, setSummaries] = useState<ProjectSummary[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [journals, setJournals] = useState<JournalEntry[]>([]);
  const [allocations, setAllocations] = useState<Allocation[]>([]);
  const [expenditures, setExpenditures] = useState<Expenditure[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [loading, setLoading] = useState(false);
  const [refreshCount, setRefreshCount] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selectedAction, setSelectedAction] = useState("all");

  const [showProjectForm, setShowProjectForm] = useState(false);
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [projectBudget, setProjectBudget] = useState("");
  const [showAccountForm, setShowAccountForm] = useState(false);
  const [accountCode, setAccountCode] = useState("");
  const [accountName, setAccountName] = useState("");
  const [accountType, setAccountType] = useState<Account["account_type"]>("asset");
  const [accountProjectId, setAccountProjectId] = useState("");
  const [showJournalForm, setShowJournalForm] = useState(false);
  const [journalReference, setJournalReference] = useState("");
  const [journalDescription, setJournalDescription] = useState("");
  const [journalDebitAccount, setJournalDebitAccount] = useState("");
  const [journalCreditAccount, setJournalCreditAccount] = useState("");
  const [journalAmount, setJournalAmount] = useState("");
  const [journalProjectId, setJournalProjectId] = useState("");
  const [showAllocationForm, setShowAllocationForm] = useState(false);
  const [allocationProjectId, setAllocationProjectId] = useState("");
  const [allocationAccountId, setAllocationAccountId] = useState("");
  const [allocationAmount, setAllocationAmount] = useState("");
  const [allocationNote, setAllocationNote] = useState("");
  const [showExpenditureForm, setShowExpenditureForm] = useState(false);
  const [expenditureProjectId, setExpenditureProjectId] = useState("");
  const [expenseAccountId, setExpenseAccountId] = useState("");
  const [cashAccountId, setCashAccountId] = useState("");
  const [expenditureAmount, setExpenditureAmount] = useState("");
  const [expenditureCategory, setExpenditureCategory] = useState("");
  const [vendorReference, setVendorReference] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    setOrganizationLoading(true);
    void api.organizations().then((items) => {
      if (!active) return;
      setOrganizations(items);
      setSelectedOrganizationId((current) =>
        items.some((item) => String(item.id) === current) ? current : String(items[0]?.id ?? ""),
      );
      setOrganizationError("");
    }).catch((err: unknown) => {
      if (active) setOrganizationError(errorText(err));
    }).finally(() => {
      if (active) setOrganizationLoading(false);
    });
    return () => { active = false; };
  }, [user?.id]);

  const organization = organizations.find((item) => String(item.id) === selectedOrganizationId);
  const canManageProjects = canPerform(organization?.role, "manageProjects");
  const canManageFinance = canPerform(organization?.role, "manageFinance");
  const canViewAudit = canPerform(organization?.role, "viewAudit");

  useEffect(() => {
    const organizationId = Number(selectedOrganizationId);
    if (!Number.isInteger(organizationId) || organizationId <= 0) {
      setLoading(false);
      return;
    }

    let active = true;
    setLoading(true);
    setError("");
    void Promise.all([
      api.projects(organizationId),
      api.transparency(organizationId),
      api.accounts(organizationId),
      api.journalEntries(organizationId),
      api.allocations(organizationId),
      api.expenditures(organizationId),
      canViewAudit ? api.auditLogs(organizationId) : Promise.resolve([] as AuditLog[]),
    ]).then(([projectRows, transparencyRows, accountRows, journalRows, allocationRows, expenditureRows, logRows]) => {
      if (!active) return;
      setProjects(projectRows);
      setSummaries(transparencyRows);
      setAccounts(accountRows);
      setJournals(journalRows);
      setAllocations(allocationRows);
      setExpenditures(expenditureRows);
      setAuditLogs(logRows);
    }).catch((err: unknown) => {
      if (active) setError(errorText(err));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [selectedOrganizationId, refreshCount, canViewAudit]);

  const totals = useMemo(() => summaries.reduce((sum, project) => ({
    budget: sum.budget + project.budget_minor,
    allocated: sum.allocated + project.allocated_minor,
    spent: sum.spent + project.spent_minor,
    remaining: sum.remaining + project.remaining_allocation_minor,
  }), { budget: 0, allocated: 0, spent: 0, remaining: 0 }), [summaries]);
  const categoryTotals = spendingByCategory(expenditures);
  const totalCategorySpend = categoryTotals.reduce((sum, item) => sum + item.amount, 0);
  const actionTypes = Array.from(new Set(auditLogs.map((log) => log.action))).sort();
  const filteredAuditLogs = selectedAction === "all"
    ? auditLogs
    : auditLogs.filter((log) => log.action === selectedAction);
  const assetAccounts = accounts.filter((account) => account.account_type === "asset");
  const expenseAccounts = accounts.filter((account) => account.account_type === "expense");

  async function handleOrganizationCreated(created: { id: number; name: string }) {
    const items = await api.organizations();
    setOrganizations(items);
    setSelectedOrganizationId(String(created.id));
    setShowOrganizationForm(false);
    setNotice(`${created.name} is ready. Your role is owner.`);
  }

  async function perform(event: FormEvent<HTMLFormElement>, action: () => Promise<unknown>, message: string) {
    event.preventDefault();
    setError("");
    setNotice("");
    setSubmitting(true);
    try {
      await action();
      setNotice(message);
      setRefreshCount((count) => count + 1);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  function exportAuditLogs() {
    const headers = ["ID", "Action", "Actor", "Entity Type", "Entity ID", "Details", "Timestamp"];
    const quote = (value: unknown) => {
      const text = String(value ?? "");
      const spreadsheetSafe = /^[\s]*[=+\-@]/.test(text) ? `'${text}` : text;
      return `"${spreadsheetSafe.replace(/"/g, '""')}"`;
    };
    const rows = auditLogs.map((log) => [log.id, log.action, log.actor, log.entity_type, log.entity_id, readableDetails(log.details), log.created_at]);
    const csv = [headers, ...rows].map((row) => row.map(quote).join(",")).join("\r\n");
    const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "impactledger-audit-trail.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="app">
      <aside>
        <p className="logo">Impact<span>Ledger</span></p>
        <p className="navlabel">WORKSPACE</p>
        <span className="nav active">Overview</span>
        <span className="nav">Projects &amp; finance</span>
        {canViewAudit && <span className="nav">Audit trail</span>}
        <div className="asidebottom">Transparent funds.<br />Accountable impact.</div>
      </aside>
      <main className="dashboard">
        <header className="dashboard-header">
          <div>
            <p className="eyebrow">NONPROFIT FINANCE</p>
            <h1>ImpactLedger</h1>
            <p>Transparent funds. Accountable impact.</p>
          </div>
          <div className="header-actions">
            {organizations.length > 0 && (
              <label className="organization-picker">
                Organization
                <select
                  aria-label="Organization"
                  value={selectedOrganizationId}
                  onChange={(event) => setSelectedOrganizationId(event.target.value)}
                >
                  {organizations.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.role}</option>)}
                </select>
              </label>
            )}
            {organization && <span className="user-summary">{user?.full_name} · {organization.role}</span>}
            <button type="button" onClick={() => setRefreshCount((count) => count + 1)} disabled={!organization}>Refresh</button>
            <button type="button" onClick={logout}>Sign out</button>
          </div>
        </header>

        {organizationError && <p className="error" role="alert">{organizationError}</p>}
        {notice && <p className="notice" role="status">{notice}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {organizationLoading && <p>Loading your organizations…</p>}

        {!organizationLoading && organizations.length === 0 && (
          <section className="onboarding-card">
            <p className="eyebrow">GET STARTED</p>
            <h2>Your workspace starts with an organization</h2>
            <p>After creation, you will be its owner and can set up projects and financial records.</p>
            <OrganizationForm onCreated={handleOrganizationCreated} />
          </section>
        )}

        {!organizationLoading && organization && (
          <>
            {showOrganizationForm && <OrganizationForm compact onCreated={handleOrganizationCreated} />}
            <section className="banner">
              <div><h2>Every rupee should be accountable.</h2><p>Financial transparency, backed by recorded transactions.</p></div>
              <button type="button" onClick={() => setShowOrganizationForm((shown) => !shown)}>
                {showOrganizationForm ? "Cancel" : "+ Add organization"}
              </button>
            </section>

            <div className="section-heading"><div><h2>Financial overview</h2><p>{organization.name}</p></div><span>{organization.role.toUpperCase()}</span></div>
            <section className="stats">
              <article><p>Project budgets</p><strong>{money(totals.budget)}</strong></article>
              <article><p>Funds allocated</p><strong>{money(totals.allocated)}</strong></article>
              <article><p>Funds spent</p><strong>{money(totals.spent)}</strong></article>
              <article><p>Allocation remaining</p><strong>{money(totals.remaining)}</strong></article>
            </section>

            <section className="spending-section">
              <h2>Spending by category</h2>
              <p>Recorded expenditure grouped by category.</p>
              {categoryTotals.length === 0 ? <p>No expenditure records available yet.</p> : (
                <div className="spending-list">
                  {categoryTotals.map((item) => {
                    const percentage = totalCategorySpend ? item.amount / totalCategorySpend * 100 : 0;
                    return <article className="spending-item" key={item.category}>
                      <div className="spending-label"><strong>{item.category}</strong><span>{money(item.amount)}</span></div>
                      <div className="spending-track"><div className="spending-fill" style={{ width: `${percentage}%` }} /></div>
                      <small>{percentage.toFixed(1)}% of recorded spending</small>
                    </article>;
                  })}
                </div>
              )}
            </section>

            <div className="section-heading">
              <div><h2>Project transparency</h2><p>Project budgets, allocations, and spending.</p></div>
              {canManageProjects && <button type="button" onClick={() => setShowProjectForm((shown) => !shown)}>{showProjectForm ? "Cancel" : "+ Create project"}</button>}
            </div>
            {showProjectForm && canManageProjects && (
              <form className="project-form" onSubmit={(event) => perform(event, async () => {
                const amount = amountInMinorUnits(projectBudget);
                if (!amount || !organization) throw new Error("Enter a budget greater than zero.");
                await api.createProject({ organization_id: organization.id, name: projectName.trim(), description: projectDescription.trim(), budget_minor: amount });
                setProjectName(""); setProjectDescription(""); setProjectBudget(""); setShowProjectForm(false);
              }, "Project created successfully.")}>
                <h3>Create a project</h3>
                <label>Project name<input value={projectName} onChange={(event) => setProjectName(event.target.value)} maxLength={160} required /></label>
                <label>Description<textarea value={projectDescription} onChange={(event) => setProjectDescription(event.target.value)} maxLength={1000} /></label>
                <label>Budget (₹)<input type="number" min="0.01" step="0.01" value={projectBudget} onChange={(event) => setProjectBudget(event.target.value)} required /></label>
                <button className="primary-button" type="submit" disabled={submitting}>{submitting ? "Creating…" : "Create project"}</button>
              </form>
            )}
            {loading ? <p>Loading organization records…</p> : summaries.length === 0 ? <p className="empty">No projects yet. Create a project to start tracking funds.</p> : (
              <section className="projects">
                {summaries.map((project) => {
                  const utilization = project.budget_minor > 0 ? project.spent_minor / project.budget_minor * 100 : 0;
                  const status = project.budget_minor <= 0 ? "No budget" : utilization >= 100 ? "Budget exhausted" : utilization >= 80 ? "Near budget limit" : "On track";
                  const statusClass = utilization >= 100 ? "exhausted" : utilization >= 80 ? "warning" : "healthy";
                  return <article className="project" key={project.project_id}>
                    <div className="project-heading"><h3>{project.name}</h3><span className={`budget-status ${statusClass}`}>{status}</span></div>
                    <div className="metrics">
                      <div><small>Budget</small><strong>{money(project.budget_minor)}</strong></div>
                      <div><small>Allocated</small><strong>{money(project.allocated_minor)}</strong></div>
                      <div><small>Spent</small><strong>{money(project.spent_minor)}</strong></div>
                      <div><small>Unspent allocation</small><strong>{money(project.remaining_allocation_minor)}</strong></div>
                    </div>
                    <div className="budget-progress-heading"><span>Budget utilization</span><strong>{project.budget_minor > 0 ? `${utilization.toFixed(1)}%` : "N/A"}</strong></div>
                    <div className="budget-progress-track" role="progressbar" aria-label={`${project.name} budget utilization`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.max(0, utilization))}>
                      <div className={`budget-progress-fill ${statusClass}`} style={{ width: `${Math.min(100, Math.max(0, utilization))}%` }} />
                    </div>
                    {utilization > 100 && <p className="budget-overrun">Spending exceeds the project budget by {money(project.spent_minor - project.budget_minor)}.</p>}
                  </article>;
                })}
              </section>
            )}

            <section className="records-section">
              <div className="section-heading"><div><h2>Financial records</h2><p>Accounts, journal entries, allocations, and expenditures for this organization.</p></div></div>
              {canManageFinance && <div className="action-row">
                <button type="button" onClick={() => setShowAccountForm((shown) => !shown)}>{showAccountForm ? "Close account form" : "+ Account"}</button>
                <button type="button" onClick={() => setShowJournalForm((shown) => !shown)} disabled={accounts.length < 2}>{showJournalForm ? "Close journal form" : "+ Journal entry"}</button>
                <button type="button" onClick={() => setShowAllocationForm((shown) => !shown)} disabled={!projects.length || !assetAccounts.length}>{showAllocationForm ? "Close allocation form" : "+ Allocation"}</button>
                <button type="button" onClick={() => setShowExpenditureForm((shown) => !shown)} disabled={!projects.length || !assetAccounts.length || !expenseAccounts.length}>{showExpenditureForm ? "Close expenditure form" : "+ Expenditure"}</button>
              </div>}

              {showAccountForm && canManageFinance && <form className="project-form" onSubmit={(event) => perform(event, async () => {
                if (!organization) return;
                await api.createAccount({ organization_id: organization.id, code: accountCode.trim(), name: accountName.trim(), account_type: accountType, restricted: false, project_id: accountProjectId ? Number(accountProjectId) : null });
                setAccountCode(""); setAccountName(""); setShowAccountForm(false);
              }, "Account created successfully.")}>
                <h3>Create an account</h3>
                <label>Account code<input value={accountCode} onChange={(event) => setAccountCode(event.target.value)} maxLength={32} required /></label>
                <label>Account name<input value={accountName} onChange={(event) => setAccountName(event.target.value)} maxLength={120} required /></label>
                <label>Type<select value={accountType} onChange={(event) => setAccountType(event.target.value as Account["account_type"])}><option value="asset">Asset</option><option value="liability">Liability</option><option value="equity">Equity</option><option value="revenue">Revenue</option><option value="expense">Expense</option></select></label>
                <label>Project, if assigned<select value={accountProjectId} onChange={(event) => setAccountProjectId(event.target.value)}><option value="">Organization-wide</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                <button className="primary-button" type="submit" disabled={submitting}>{submitting ? "Creating…" : "Create account"}</button>
              </form>}

              {showJournalForm && canManageFinance && <form className="project-form" onSubmit={(event) => perform(event, async () => {
                const amount = amountInMinorUnits(journalAmount);
                if (!organization || !amount) throw new Error("Enter an amount greater than zero.");
                await api.createJournalEntry({ organization_id: organization.id, reference: journalReference.trim(), description: journalDescription.trim(), lines: [
                  { account_id: Number(journalDebitAccount), debit_minor: amount, credit_minor: 0, project_id: journalProjectId ? Number(journalProjectId) : null, memo: journalDescription.trim() },
                  { account_id: Number(journalCreditAccount), debit_minor: 0, credit_minor: amount, project_id: journalProjectId ? Number(journalProjectId) : null, memo: journalDescription.trim() },
                ] });
                setJournalReference(""); setJournalDescription(""); setJournalAmount(""); setShowJournalForm(false);
              }, "Journal entry posted successfully.")}>
                <h3>Post a balanced journal entry</h3>
                <label>Reference<input value={journalReference} onChange={(event) => setJournalReference(event.target.value)} maxLength={100} required /></label>
                <label>Description<input value={journalDescription} onChange={(event) => setJournalDescription(event.target.value)} maxLength={300} required /></label>
                <label>Debit account<select value={journalDebitAccount} onChange={(event) => setJournalDebitAccount(event.target.value)} required><option value="">Choose account</option>{accounts.map((account) => <option key={account.id} value={account.id}>{account.code} · {account.name}</option>)}</select></label>
                <label>Credit account<select value={journalCreditAccount} onChange={(event) => setJournalCreditAccount(event.target.value)} required><option value="">Choose account</option>{accounts.map((account) => <option key={account.id} value={account.id}>{account.code} · {account.name}</option>)}</select></label>
                <label>Project, if applicable<select value={journalProjectId} onChange={(event) => setJournalProjectId(event.target.value)}><option value="">No project</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                <label>Amount (₹)<input type="number" min="0.01" step="0.01" value={journalAmount} onChange={(event) => setJournalAmount(event.target.value)} required /></label>
                <button className="primary-button" type="submit" disabled={submitting || accounts.length < 2}>{submitting ? "Posting…" : "Post journal entry"}</button>
              </form>}

              {showAllocationForm && canManageFinance && <form className="project-form" onSubmit={(event) => perform(event, async () => {
                const amount = amountInMinorUnits(allocationAmount);
                if (!organization || !amount) throw new Error("Enter an amount greater than zero.");
                await api.createAllocation({ organization_id: organization.id, project_id: Number(allocationProjectId), source_account_id: Number(allocationAccountId), amount_minor: amount, note: allocationNote.trim() });
                setAllocationAmount(""); setAllocationNote(""); setShowAllocationForm(false);
              }, "Funds allocated successfully.")}>
                <h3>Allocate funds to a project</h3>
                <label>Project<select value={allocationProjectId} onChange={(event) => setAllocationProjectId(event.target.value)} required><option value="">Choose project</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                <label>Source asset account<select value={allocationAccountId} onChange={(event) => setAllocationAccountId(event.target.value)} required><option value="">Choose account</option>{assetAccounts.map((account) => <option key={account.id} value={account.id}>{account.code} · {account.name}</option>)}</select></label>
                <label>Amount (₹)<input type="number" min="0.01" step="0.01" value={allocationAmount} onChange={(event) => setAllocationAmount(event.target.value)} required /></label>
                <label>Note<input value={allocationNote} onChange={(event) => setAllocationNote(event.target.value)} maxLength={250} /></label>
                <button className="primary-button" type="submit" disabled={submitting}>{submitting ? "Saving…" : "Allocate funds"}</button>
              </form>}

              {showExpenditureForm && canManageFinance && <form className="project-form" onSubmit={(event) => perform(event, async () => {
                const amount = amountInMinorUnits(expenditureAmount);
                if (!organization || !amount) throw new Error("Enter an amount greater than zero.");
                await api.createExpenditure({ organization_id: organization.id, project_id: Number(expenditureProjectId), expense_account_id: Number(expenseAccountId), cash_account_id: Number(cashAccountId), amount_minor: amount, category: expenditureCategory.trim(), vendor_reference: vendorReference.trim() });
                setExpenditureAmount(""); setExpenditureCategory(""); setVendorReference(""); setShowExpenditureForm(false);
              }, "Expenditure recorded successfully.")}>
                <h3>Record a project expenditure</h3>
                <label>Project<select value={expenditureProjectId} onChange={(event) => setExpenditureProjectId(event.target.value)} required><option value="">Choose project</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></label>
                <label>Expense account<select value={expenseAccountId} onChange={(event) => setExpenseAccountId(event.target.value)} required><option value="">Choose account</option>{expenseAccounts.map((account) => <option key={account.id} value={account.id}>{account.code} · {account.name}</option>)}</select></label>
                <label>Cash asset account<select value={cashAccountId} onChange={(event) => setCashAccountId(event.target.value)} required><option value="">Choose account</option>{assetAccounts.map((account) => <option key={account.id} value={account.id}>{account.code} · {account.name}</option>)}</select></label>
                <label>Amount (₹)<input type="number" min="0.01" step="0.01" value={expenditureAmount} onChange={(event) => setExpenditureAmount(event.target.value)} required /></label>
                <label>Category<input value={expenditureCategory} onChange={(event) => setExpenditureCategory(event.target.value)} maxLength={120} required /></label>
                <label>Vendor reference, optional<input value={vendorReference} onChange={(event) => setVendorReference(event.target.value)} maxLength={120} /></label>
                <button className="primary-button" type="submit" disabled={submitting}>{submitting ? "Recording…" : "Record expenditure"}</button>
              </form>}

              <div className="records-grid">
                <section className="record-card"><h3>Accounts <span>{accounts.length}</span></h3>{accounts.length === 0 ? <p>No accounts yet.</p> : <div className="table-scroll"><table><thead><tr><th>Code</th><th>Name</th><th>Type</th></tr></thead><tbody>{accounts.map((account) => <tr key={account.id}><td>{account.code}</td><td>{account.name}</td><td>{account.account_type}</td></tr>)}</tbody></table></div>}</section>
                <section className="record-card"><h3>Journal entries <span>{journals.length}</span></h3>{journals.length === 0 ? <p>No journal entries yet.</p> : <div className="table-scroll"><table><thead><tr><th>Reference</th><th>Description</th><th>Date</th></tr></thead><tbody>{journals.map((entry) => <tr key={entry.id}><td>{entry.reference}</td><td>{entry.description}</td><td>{formatDate(entry.created_at)}</td></tr>)}</tbody></table></div>}</section>
                <section className="record-card"><h3>Allocations <span>{allocations.length}</span></h3>{allocations.length === 0 ? <p>No allocations yet.</p> : <div className="table-scroll"><table><thead><tr><th>Project</th><th>Source account</th><th>Amount</th></tr></thead><tbody>{allocations.map((allocation) => <tr key={allocation.id}><td>{projects.find((item) => item.id === allocation.project_id)?.name ?? `Project ${allocation.project_id}`}</td><td>{accounts.find((item) => item.id === allocation.source_account_id)?.name ?? `Account ${allocation.source_account_id}`}</td><td>{money(allocation.amount_minor)}</td></tr>)}</tbody></table></div>}</section>
                <section className="record-card"><h3>Expenditures <span>{expenditures.length}</span></h3>{expenditures.length === 0 ? <p>No expenditures yet.</p> : <div className="table-scroll"><table><thead><tr><th>Category</th><th>Project</th><th>Amount</th></tr></thead><tbody>{expenditures.map((item) => <tr key={item.id}><td>{item.category}</td><td>{projects.find((project) => project.id === item.project_id)?.name ?? `Project ${item.project_id}`}</td><td>{money(item.amount_minor)}</td></tr>)}</tbody></table></div>}</section>
              </div>
            </section>

            {canViewAudit && <section className="audit-section">
              <div className="audit-heading">
                <div><p className="eyebrow">ACCOUNTABILITY</p><h2>Audit trail</h2><p>A chronological record of actions stored by the system.</p></div>
                <div className="audit-controls">
                  <label htmlFor="audit-action-filter">Filter by action</label>
                  <select id="audit-action-filter" value={selectedAction} onChange={(event) => setSelectedAction(event.target.value)}><option value="all">All actions</option>{actionTypes.map((action) => <option key={action} value={action}>{readableAction(action)}</option>)}</select>
                  <span className="audit-count">{auditLogs.length} records</span>
                  <button type="button" onClick={exportAuditLogs} disabled={!auditLogs.length}>Export CSV</button>
                </div>
              </div>
              {filteredAuditLogs.length === 0 ? <p>No audit records match this view.</p> : <div className="audit-table-wrapper"><table className="audit-table"><thead><tr><th>Action</th><th>Actor</th><th>Record</th><th>Details</th><th>Timestamp</th></tr></thead><tbody>{filteredAuditLogs.map((log) => <tr key={log.id}><td>{readableAction(log.action)}</td><td>{log.actor || "System"}</td><td>{log.entity_type} · {log.entity_id}</td><td className="audit-details">{readableDetails(log.details)}</td><td>{formatDate(log.created_at)}</td></tr>)}</tbody></table></div>}
            </section>}
            <footer>ImpactLedger · Nonprofit fund transparency</footer>
          </>
        )}
      </main>
    </div>
  );
}

export default function App() {
  const { status } = useAuth();
  if (status === "loading") return <main className="auth-page"><p role="status">Loading your session…</p></main>;
  if (status === "anonymous" || status === "unauthorized") return <AuthScreen />;
  return <Dashboard />;
}
