import { useEffect, useState } from "react";
import { ApiClientError, type ProjectResult } from "../api/client";
import { useAuth } from "../auth/AuthContext";

export function ProjectsPage() {
  const { api } = useAuth();
  const [projects, setProjects] = useState<ProjectResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    void api
      .listProjects()
      .then((res) => {
        if (active) setProjects(res.items);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof ApiClientError ? err.message : "Failed to load projects");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [api]);

  return (
    <div className="card">
      <h1>Projects</h1>
      {loading && <p role="status">Loading projects...</p>}
      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      {!loading && !error && projects.length === 0 && (
        <p className="muted">No projects yet.</p>
      )}
      {projects.length > 0 && (
        <ul>
          {projects.map((p) => (
            <li key={p.id}>{p.name}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
