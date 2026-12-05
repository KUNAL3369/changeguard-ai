import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiClientError, type ProjectResult } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { StatusBadge } from "../components/StatusBadge";

const PAGE_SIZE = 20;

export function ProjectsPage() {
  const { api } = useAuth();
  const [projects, setProjects] = useState<ProjectResult[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listProjects({ includeArchived, limit: PAGE_SIZE, offset });
      setProjects(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load projects");
    } finally {
      setLoading(false);
    }
  }, [api, includeArchived, offset]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    setCreateError(null);
    setCreating(true);
    try {
      await api.createProject({
        name: name.trim(),
        description: description.trim() || null,
        document_type: "invoice",
      });
      setName("");
      setDescription("");
      setOffset(0);
      await loadProjects();
    } catch (err) {
      setCreateError(err instanceof ApiClientError ? err.message : "Failed to create project");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <div>
            <h1 style={{ margin: 0 }}>Projects</h1>
            <p className="muted" style={{ margin: "0.25rem 0 0" }}>
              Manage invoice extraction evaluation projects and immutable test datasets.
            </p>
          </div>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(e) => {
                setIncludeArchived(e.target.checked);
                setOffset(0);
              }}
            />
            Include archived
          </label>
        </div>

        {loading && <p role="status">Loading projects...</p>}
        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}
        {!loading && !error && projects.length === 0 && (
          <p className="muted">No projects found. Create your first invoice project below.</p>
        )}

        {projects.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <Link to={`/projects/${p.id}`}>
                        <strong>{p.name}</strong>
                      </Link>
                      {p.description && <div className="muted">{p.description}</div>}
                    </td>
                    <td>{p.document_type}</td>
                    <td>
                      {p.archived_at ? (
                        <StatusBadge value="ARCHIVED" />
                      ) : (
                        <StatusBadge value="PASS" />
                      )}
                    </td>
                    <td className="mono">{new Date(p.created_at).toLocaleDateString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {total > PAGE_SIZE && (
          <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem", alignItems: "center" }}>
            <button
              type="button"
              className="btn"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              Previous
            </button>
            <span className="muted">
              Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
            </span>
            <button
              type="button"
              className="btn"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        )}
      </div>

      <div className="card">
        <h2>New project</h2>
        {createError && (
          <div className="alert alert-error" role="alert">
            {createError}
          </div>
        )}
        <form onSubmit={handleCreate}>
          <div className="field">
            <label htmlFor="project-name">Project name</label>
            <input
              id="project-name"
              required
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Invoice Extraction MVP"
            />
          </div>
          <div className="field">
            <label htmlFor="project-desc">Description (optional)</label>
            <textarea
              id="project-desc"
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={creating || !name.trim()}>
            {creating ? "Creating..." : "Create project"}
          </button>
        </form>
      </div>
    </div>
  );
}
