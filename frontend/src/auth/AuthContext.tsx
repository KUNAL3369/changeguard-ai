/* eslint-disable react-refresh/only-export-components */
import { createClient, type AuthChangeEvent, type Session } from "@supabase/supabase-js";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ChangeGuardApiClient } from "../api/client";

export interface AuthUser {
  id: string;
  email: string | null;
}

export interface AuthSession {
  accessToken: string;
  user: AuthUser;
}

export interface AuthAdapter {
  isConfigured: boolean;
  getSession: () => Promise<AuthSession | null>;
  signInWithPassword: (email: string, password: string) => Promise<AuthSession>;
  signOut: () => Promise<void>;
  onAuthStateChange: (cb: (session: AuthSession | null) => void) => () => void;
}

function mapSupabaseSession(session: Session | null): AuthSession | null {
  if (!session?.access_token || !session.user?.id) {
    return null;
  }
  return {
    accessToken: session.access_token,
    user: { id: session.user.id, email: session.user.email ?? null },
  };
}

export function createSupabaseAuthAdapter(): AuthAdapter {
  const url = (import.meta.env.VITE_SUPABASE_URL ?? "").trim();
  const anonKey = (import.meta.env.VITE_SUPABASE_ANON_KEY ?? "").trim();
  if (!url || !anonKey) {
    return {
      isConfigured: false,
      async getSession() {
        return null;
      },
      async signInWithPassword() {
        throw new Error(
          "Supabase auth is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY."
        );
      },
      async signOut() {},
      onAuthStateChange() {
        return () => {};
      },
    };
  }

  // Note: @supabase/supabase-js persists sessions in localStorage by default;
  // mitigated by strict XSS hygiene (no unsafe HTML injection) and short-lived JWTs.
  const supabase = createClient(url, anonKey);
  return {
    isConfigured: true,
    async getSession() {
      const { data, error } = await supabase.auth.getSession();
      if (error) return null;
      return mapSupabaseSession(data.session);
    },
    async signInWithPassword(email: string, password: string) {
      const { data, error } = await supabase.auth.signInWithPassword({ email, password });
      if (error || !data.session) {
        throw new Error(error?.message ?? "Authentication failed");
      }
      const mapped = mapSupabaseSession(data.session);
      if (!mapped) throw new Error("Invalid session returned");
      return mapped;
    },
    async signOut() {
      await supabase.auth.signOut();
    },
    onAuthStateChange(cb) {
      const { data } = supabase.auth.onAuthStateChange(
        (_event: AuthChangeEvent, session: Session | null) => {
          cb(mapSupabaseSession(session));
        }
      );
      return () => data.subscription.unsubscribe();
    },
  };
}

export interface AuthContextValue {
  session: AuthSession | null;
  loading: boolean;
  isConfigured: boolean;
  authNotice: string | null;
  api: ChangeGuardApiClient;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({
  children,
  adapter,
  apiClient,
}: {
  children: ReactNode;
  adapter?: AuthAdapter;
  apiClient?: ChangeGuardApiClient;
}) {
  const authAdapter = useMemo(() => adapter ?? createSupabaseAuthAdapter(), [adapter]);
  const [session, setSession] = useState<AuthSession | null>(null);
  const [loading, setLoading] = useState(true);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);

  useEffect(() => {
    tokenRef.current = session?.accessToken ?? null;
  }, [session]);

  const signOut = useCallback(async () => {
    tokenRef.current = null;
    setSession(null);
    await authAdapter.signOut();
  }, [authAdapter]);

  const handleUnauthorized = useCallback(() => {
    tokenRef.current = null;
    setSession(null);
    setAuthNotice("Your session expired or was rejected (401). Please sign in again.");
    void authAdapter.signOut();
  }, [authAdapter]);

  const api = useMemo(
    () =>
      apiClient ??
      new ChangeGuardApiClient({
        getToken: () => tokenRef.current,
        onUnauthorized: handleUnauthorized,
      }),
    [apiClient, handleUnauthorized]
  );

  useEffect(() => {
    let active = true;
    void authAdapter.getSession().then((initial) => {
      if (!active) return;
      tokenRef.current = initial?.accessToken ?? null;
      setSession(initial);
      setLoading(false);
    });
    const unsubscribe = authAdapter.onAuthStateChange((next) => {
      if (!active) return;
      tokenRef.current = next?.accessToken ?? null;
      setSession(next);
    });
    return () => {
      active = false;
      unsubscribe();
    };
  }, [authAdapter]);

  const signIn = useCallback(
    async (email: string, password: string) => {
      setAuthNotice(null);
      const next = await authAdapter.signInWithPassword(email, password);
      tokenRef.current = next.accessToken;
      setSession(next);
    },
    [authAdapter]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      loading,
      isConfigured: authAdapter.isConfigured,
      authNotice,
      api,
      signIn,
      signOut,
    }),
    [session, loading, authAdapter.isConfigured, authNotice, api, signIn, signOut]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
