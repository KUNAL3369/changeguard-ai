import { Link, Outlet } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

export function Layout() {
  const { session, signOut } = useAuth();

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <header className="topbar">
        <div className="topbar-brand">
          <Link to="/projects">ChangeGuard AI</Link>
          <span className="badge badge-info">Invoice Regression Gate</span>
        </div>
        <nav className="topbar-nav" aria-label="Primary navigation">
          <Link to="/projects">Projects</Link>
          {session && (
            <>
              <span className="muted" aria-label="Signed in user">
                {session.user.email ?? session.user.id}
              </span>
              <button type="button" className="btn" onClick={() => void signOut()}>
                Sign out
              </button>
            </>
          )}
        </nav>
      </header>
      <main id="main-content" className="main-content" tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}
