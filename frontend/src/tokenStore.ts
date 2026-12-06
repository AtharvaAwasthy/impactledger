const ACCESS_TOKEN_KEY = "impactledger.access_token";

let inMemoryToken: string | null = null;
let storageHydrated = false;

export function getAccessToken(): string | null {
  if (storageHydrated) return inMemoryToken;
  storageHydrated = true;
  if (typeof window === "undefined") return null;

  try {
    inMemoryToken = window.sessionStorage.getItem(ACCESS_TOKEN_KEY);
  } catch {
    // Keep the in-memory session working when browser storage is unavailable.
  }
  return inMemoryToken;
}

export function setAccessToken(token: string): void {
  storageHydrated = true;
  inMemoryToken = token;
  if (typeof window === "undefined") return;

  try {
    window.sessionStorage.setItem(ACCESS_TOKEN_KEY, token);
  } catch {
    // The token remains in memory for this tab if storage is unavailable.
  }
}

export function clearAccessToken(): void {
  storageHydrated = true;
  inMemoryToken = null;
  if (typeof window === "undefined") return;

  try {
    window.sessionStorage.removeItem(ACCESS_TOKEN_KEY);
  } catch {
    // Clearing in-memory state still logs the user out in this tab.
  }
}
