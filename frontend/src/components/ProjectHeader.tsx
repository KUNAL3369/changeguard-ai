import { Link, NavLink } from "react-router-dom";
import type { ProjectResult } from "../api/client";
import { StatusBadge } from "./StatusBadge";

export function ProjectHeader({ project }: { project: ProjectResult }) {
  const isArchived = project.archived_at !== null;
  const base = `/projects/${project.id}`;

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <p className="muted" style={{ margin: 0 }}>
            <Link to="/projects">Projects</Link> / {project.document_type}
          </p>
          <h1 style={{ margin: "0.25rem 0" }}>
            {project.name} {isArchived && <StatusBadge value="ARCHIVED" />}
          </h1>
          {project.description && (
            <p className="muted" style={{ margin: 0 }}>
              {project.description}
            </p>
          )}
        </div>
        <div className="mono muted">ID: {project.id}</div>
      </div>

      {isArchived && (
        <div className="alert alert-warn" role="status">
          This project is archived. Historical data and private downloads remain readable, but all
          write actions are disabled.
        </div>
      )}

      <nav className="tabs" aria-label="Project sections">
        <NavLink end to={base} className={({ isActive }) => `tab-link ${isActive ? "active" : ""}`}>
          Overview &amp; PDFs
        </NavLink>
        <NavLink
          to={`${base}/cases`}
          className={({ isActive }) => `tab-link ${isActive ? "active" : ""}`}
        >
          Cases &amp; Datasets
        </NavLink>
        <NavLink
          to={`${base}/workflows`}
          className={({ isActive }) => `tab-link ${isActive ? "active" : ""}`}
        >
          Workflows &amp; Runs
        </NavLink>
        <NavLink
          to={`${base}/comparisons`}
          className={({ isActive }) => `tab-link ${isActive ? "active" : ""}`}
        >
          Comparisons
        </NavLink>
      </nav>
    </div>
  );
}
