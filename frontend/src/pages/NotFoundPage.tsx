import { Link } from "react-router-dom";

export function NotFoundPage() {
  return (
    <div className="card">
      <h1>Page not found</h1>
      <p className="muted">The requested route does not exist.</p>
      <Link className="btn btn-primary" to="/projects">
        Back to projects
      </Link>
    </div>
  );
}
