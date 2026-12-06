# ChangeGuard AI Frontend (`frontend/`)

React + TypeScript + Vite web interface for ChangeGuard AI (M7: T38–T43).

## Prerequisites & Setup

- Node.js 24+ (or 20+ LTS) and npm
- Copy `.env.example` to `.env.local` for local development:
  - `VITE_API_BASE_URL`: leave empty in Vite dev mode (uses Vite proxy to `http://127.0.0.1:8000`), or set to an explicit API origin (`https://...`) in production.
  - `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY`: **public/anon** Supabase configuration only. Never place service-role keys, provider keys, or PATs in `VITE_*` variables.

## Commands

```bash
npm ci
npm run generate:api   # Regenerates src/api/schema.d.ts from openapi.json
npm run typecheck      # tsc --noEmit
npm run lint           # eslint .
npm test               # vitest run
npm run build          # tsc -b && vite build
npm run dev            # Vite dev server on http://localhost:5173
```

## Security Notes

- `@supabase/supabase-js` stores browser sessions in `localStorage` by default; mitigated by strict XSS hygiene (all model outputs, quotes, and Markdown reports are rendered as escaped plain text, never `dangerouslySetInnerHTML`).
- API calls use `redirect: "manual"` so bearer JWTs are never forwarded across redirects.
- Private PDF capability URLs (300s expiry) are fetched on demand and never persisted in `localStorage` or `sessionStorage`.
- Synthetic `v1`/`v2`/`v3` replay workflows evaluate deterministic recorded fixtures and are not measurements of live LLM accuracy.
