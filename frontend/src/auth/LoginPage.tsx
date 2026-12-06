import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "./AuthContext";

export function LoginPage() {
  const { session, loading, isConfigured, authNotice, signIn } = useAuth();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!loading && session) {
    const dest =
      (location.state as { from?: { pathname?: string } } | null)?.from?.pathname || "/projects";
    return <Navigate to={dest} replace />;
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await signIn(email.trim(), password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="main-content" style={{ maxWidth: "460px", marginTop: "3rem" }}>
      <div className="card">
        <h1>Sign in to ChangeGuard AI</h1>
        <p className="muted">
          Authenticate with your Supabase account. Provider API keys and PATs are never stored in
          the browser.
        </p>

        {!isConfigured && (
          <div className="alert alert-warn" role="alert">
            Supabase public configuration is missing (<code>VITE_SUPABASE_URL</code> /{" "}
            <code>VITE_SUPABASE_ANON_KEY</code>).
          </div>
        )}

        {authNotice && (
          <div className="alert alert-warn" role="alert">
            {authNotice}
          </div>
        )}

        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="login-email">Email</label>
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button className="btn btn-primary" type="submit" disabled={submitting || !isConfigured}>
            {submitting ? "Signing in..." : "Sign in"}
          </button>
        </form>
      </div>
    </main>
  );
}
