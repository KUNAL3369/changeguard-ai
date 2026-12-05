import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import {
  ApiClientError,
  resolveTrustedDownloadUrl,
  type DocumentResult,
  type ProjectResult,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ProjectHeader } from "../components/ProjectHeader";

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const DOC_PAGE_SIZE = 20;

function formatUploadError(err: unknown): string {
  if (!(err instanceof ApiClientError)) return "Failed to upload PDF";
  if (err.status === 409) {
    const existing = err.details.existing_document_id;
    return existing
      ? `Duplicate PDF detected (already uploaded as document ${String(existing)}).`
      : "Duplicate PDF detected in this project.";
  }
  if (err.status === 413) return "File exceeds the 10 MiB upload limit.";
  if (err.status === 415) return "Unsupported media type. Only valid PDF files are accepted.";
  if (err.status === 422) return err.message || "PDF is encrypted, empty, or malformed.";
  if (err.status === 503) return "Private storage or database is temporarily unavailable.";
  return err.message;
}

export function ProjectDetailPage() {
  const { projectId = "" } = useParams();
  const { api } = useAuth();

  const [project, setProject] = useState<ProjectResult | null>(null);
  const [docs, setDocs] = useState<DocumentResult[]>([]);
  const [docTotal, setDocTotal] = useState(0);
  const [docOffset, setDocOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [saving, setSaving] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadErr, setUploadErr] = useState<string | null>(null);
  const [downloadNote, setDownloadNote] = useState<{ filename: string; url: string; expiresIn: number } | null>(
    null
  );

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [proj, docPage] = await Promise.all([
        api.getProject(projectId),
        api.listDocuments(projectId, { limit: DOC_PAGE_SIZE, offset: docOffset }),
      ]);
      setProject(proj);
      setEditName(proj.name);
      setEditDesc(proj.description ?? "");
      setDocs(docPage.items);
      setDocTotal(docPage.total);
    } catch (err) {
      setError(
        err instanceof ApiClientError && err.status === 404
          ? "Project not found or not accessible."
          : err instanceof ApiClientError
            ? err.message
            : "Failed to load project"
      );
    } finally {
      setLoading(false);
    }
  }, [api, projectId, docOffset]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleUpdate = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at) return;
    setSaving(true);
    setActionErr(null);
    setActionMsg(null);
    try {
      const updated = await api.updateProject(project.id, {
        name: editName.trim(),
        description: editDesc.trim() || null,
      });
      setProject(updated);
      setActionMsg("Project settings updated.");
    } catch (err) {
      setActionErr(err instanceof ApiClientError ? err.message : "Update failed");
    } finally {
      setSaving(false);
    }
  };

  const handleArchive = async () => {
    if (!project || project.archived_at) return;
    setSaving(true);
    setActionErr(null);
    try {
      await api.archiveProject(project.id);
      await loadData();
      setActionMsg("Project archived.");
    } catch (err) {
      setActionErr(err instanceof ApiClientError ? err.message : "Archive failed");
    } finally {
      setSaving(false);
    }
  };

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at || !selectedFile) return;
    setUploadErr(null);
    if (!selectedFile.name.toLowerCase().endsWith(".pdf") && selectedFile.type !== "application/pdf") {
      setUploadErr("Please select a .pdf file.");
      return;
    }
    if (selectedFile.size > MAX_UPLOAD_BYTES) {
      setUploadErr("File exceeds the 10 MiB client upload guidance.");
      return;
    }
    setUploading(true);
    try {
      await api.uploadDocument(project.id, selectedFile);
      setSelectedFile(null);
      setDocOffset(0);
      await loadData();
    } catch (err) {
      setUploadErr(formatUploadError(err));
    } finally {
      setUploading(false);
    }
  };

  const handleDownload = async (doc: DocumentResult) => {
    setActionErr(null);
    setDownloadNote(null);
    try {
      const cap = await api.getDocumentDownloadUrl(doc.id);
      const trustedUrl = resolveTrustedDownloadUrl(cap.url, api.baseUrl);
      setDownloadNote({ filename: doc.original_filename, url: trustedUrl, expiresIn: cap.expires_in });
    } catch (err) {
      setActionErr(err instanceof ApiClientError ? err.message : "Failed to obtain signed PDF link");
    }
  };

  if (loading) return <p role="status">Loading project...</p>;
  if (error || !project) {
    return (
      <div className="alert alert-error" role="alert">
        {error ?? "Project not found"}
      </div>
    );
  }

  const isArchived = project.archived_at !== null;

  return (
    <div>
      <ProjectHeader project={project} />

      {actionMsg && (
        <div className="alert alert-info" role="status">
          {actionMsg}
        </div>
      )}
      {actionErr && (
        <div className="alert alert-error" role="alert">
          {actionErr}
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <h2>Project settings</h2>
          <form onSubmit={handleUpdate}>
            <div className="field">
              <label htmlFor="edit-project-name">Name</label>
              <input
                id="edit-project-name"
                required
                maxLength={120}
                disabled={isArchived || saving}
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="edit-project-desc">Description</label>
              <textarea
                id="edit-project-desc"
                rows={2}
                disabled={isArchived || saving}
                value={editDesc}
                onChange={(e) => setEditDesc(e.target.value)}
              />
            </div>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={isArchived || saving || !editName.trim()}
              >
                Save changes
              </button>
              {!isArchived && (
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={saving}
                  onClick={() => void handleArchive()}
                >
                  Archive project
                </button>
              )}
            </div>
          </form>
        </div>

        <div className="card">
          <h2>Upload invoice PDF</h2>
          <p className="muted">
            Selectable-text PDF up to 10 MiB. Server validates PDF signature, encryption, and
            project SHA-256 deduplication.
          </p>
          {uploadErr && (
            <div className="alert alert-error" role="alert">
              {uploadErr}
            </div>
          )}
          <form onSubmit={handleUpload}>
            <div className="field">
              <label htmlFor="pdf-upload-input">PDF file</label>
              <input
                id="pdf-upload-input"
                type="file"
                accept="application/pdf,.pdf"
                disabled={isArchived || uploading}
                onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              />
            </div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || uploading || !selectedFile}
            >
              {uploading ? "Uploading..." : "Upload PDF"}
            </button>
          </form>
        </div>
      </div>

      <div className="card">
        <h2>Documents ({docTotal})</h2>
        {downloadNote && (
          <div className="alert alert-info" role="status">
            Temporary link for <strong>{downloadNote.filename}</strong> (expires in{" "}
            {downloadNote.expiresIn}s, not stored):{" "}
            <a href={downloadNote.url} target="_blank" rel="noopener noreferrer">
              Open PDF
            </a>
          </div>
        )}
        {docs.length === 0 ? (
          <p className="muted">No PDFs uploaded to this project yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Filename</th>
                  <th>Pages</th>
                  <th>Size</th>
                  <th>SHA-256</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => (
                  <tr key={doc.id}>
                    <td>{doc.original_filename}</td>
                    <td>{doc.page_count}</td>
                    <td>{(doc.size_bytes / 1024).toFixed(1)} KiB</td>
                    <td className="mono">{doc.sha256.slice(0, 12)}…</td>
                    <td>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => void handleDownload(doc)}
                      >
                        Get PDF link
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {docTotal > DOC_PAGE_SIZE && (
          <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem" }}>
            <button
              type="button"
              className="btn"
              disabled={docOffset === 0}
              onClick={() => setDocOffset(Math.max(0, docOffset - DOC_PAGE_SIZE))}
            >
              Previous
            </button>
            <button
              type="button"
              className="btn"
              disabled={docOffset + DOC_PAGE_SIZE >= docTotal}
              onClick={() => setDocOffset(docOffset + DOC_PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
