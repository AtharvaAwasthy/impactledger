import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api, setUnauthorizedHandler } from "./api";
import { clearAccessToken, getAccessToken, setAccessToken } from "./tokenStore";
import type { AuthenticatedUser } from "./types";

export type AuthStatus = "loading" | "authenticated" | "anonymous" | "unauthorized";

interface AuthContextValue {
  user: AuthenticatedUser | null;
  status: AuthStatus;
  login: (input: { email: string; password: string }) => Promise<void>;
  register: (input: { full_name: string; email: string; password: string }) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");

  const expireSession = useCallback(() => {
    clearAccessToken();
    setUser(null);
    setStatus("unauthorized");
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(expireSession);
    const existingToken = getAccessToken();
    if (!existingToken) {
      setStatus("anonymous");
      return () => setUnauthorizedHandler(null);
    }

    let active = true;
    void api.currentUser().then(
      (profile) => {
        if (!active) return;
        setUser(profile);
        setStatus("authenticated");
      },
      () => {
        if (!active) return;
        clearAccessToken();
        setUser(null);
        setStatus("unauthorized");
      },
    );
    return () => {
      active = false;
      setUnauthorizedHandler(null);
    };
  }, [expireSession]);

  const establishSession = useCallback(async (token: string) => {
    setAccessToken(token);
    const profile = await api.currentUser();
    setUser(profile);
    setStatus("authenticated");
  }, []);

  const login = useCallback(async (input: { email: string; password: string }) => {
    try {
      const token = await api.login(input);
      await establishSession(token.access_token);
    } catch (error) {
      if (getAccessToken()) {
        clearAccessToken();
        setUser(null);
      }
      setStatus("anonymous");
      throw error;
    }
  }, [establishSession]);

  const register = useCallback(async (input: {
    full_name: string;
    email: string;
    password: string;
  }) => {
    try {
      const token = await api.register(input);
      await establishSession(token.access_token);
    } catch (error) {
      clearAccessToken();
      setUser(null);
      setStatus("anonymous");
      throw error;
    }
  }, [establishSession]);

  const logout = useCallback(() => {
    clearAccessToken();
    setUser(null);
    setStatus("anonymous");
  }, []);

  const value = useMemo(
    () => ({ user, status, login, register, logout }),
    [user, status, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within AuthProvider.");
  return context;
}
