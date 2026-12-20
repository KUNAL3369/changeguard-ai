<div align="center">

# 🛡️ ChangeGuard AI

**Release-readiness and regression-gating platform for AI document-extraction workflows.**

Built to simulate how AI engineering teams catch prompt, model, and schema regressions before shipping using deterministic field-level evaluation, baseline-vs-candidate diffs, and CI/CD policy gates.

![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-61DAFB?style=for-the-badge&logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)
![Python 3.12](https://img.shields.io/badge/Python%203.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL%2016-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Supabase](https://img.shields.io/badge/Supabase-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)

</div>

---

## 🧠 The Problem It Solves

Changing a prompt, model version, or extraction schema can silently break invoice totals, dates, or line items on edge-case PDFs. Standard LLM evals rely on vague scores instead of deterministic pass/fail checks tied to release gates.

- Catches field-level regressions between a pinned baseline workflow and a candidate change
- Separates deterministic evaluation logic from LLM provider calls (`mock`, `replay`, and `gemini`)
- Enforces automated `PASS`, `FAIL`, and `REVIEW_REQUIRED` decisions in both the web dashboard and CI/CD

---

## 🔥 Key Highlights

- **Pure Python evaluation core (`backend/app/core/`)** — isolates normalizers, JSON schema checks, regression classification, and policy decisions from database and HTTP layers
- **Deterministic replay & mock adapters** — runs repeatable evaluations against recorded invoice outputs (`sample_data/recordings/`) without needing live LLM API keys
- **Scoped CI/CD CLI (`changeguard`)** — Typer CLI authenticates with API tokens and returns stable exit codes (`0` pass, `1` fail, `2` error, `3` review required) for GitHub Actions gating
- **Evidence-linked failure drilldowns** — traces each failed field back to expected ground truth, baseline vs. candidate outputs, and PDF evidence quotes
- **Private document storage & JWT auth** — supports local filesystem or private Supabase Storage buckets with JWKS/HS256 JWT verification

---

## ✨ Features

| Feature | Description |
|---|---|
| 📁 **Projects & Datasets** | Organize PDF documents, ground-truth test cases, and versioned datasets |
| ⚙️ **Workflow Versioning** | Register baseline and candidate workflows with model, prompt, and schema configs |
| 🧪 **Evaluation Runs** | Execute runs across `mock`, `replay`, or live `gemini` adapters with retry handling |
| 🔍 **Regression Comparisons** | Classify every field as `IMPROVED`, `UNCHANGED_PASS`, `UNCHANGED_FAIL`, or `REGRESSION` |
| 🚦 **Release Policies & Reports** | Evaluate pass-rate thresholds and severity rules into auditable decision reports |
| 🤖 **CI/CD CLI Gate** | Trigger and poll candidate-vs-baseline evaluations directly from GitHub Actions |

---

## 🏗️ How It Works

```
Upload PDFs & Ground Truth Cases
        │
        ▼
Run Baseline & Candidate Workflows (mock / replay / gemini)
        │
        ▼
Normalize & Validate Fields (core/normalizers.py + core/case_checks.py)
        │
        ▼
Compare Field Results & Apply Release Policy
        ├── PASS (exit 0)             →  Approve workflow release
        ├── REVIEW_REQUIRED (exit 3)  →  Flag for human inspection in UI
        └── FAIL (exit 1)             →  Block merge in CI & inspect failure diff
```

---

## 🧰 Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, React Router |
| Backend | FastAPI, Python 3.12, Uvicorn, Pydantic v2 |
| Database & ORM | PostgreSQL 16, SQLAlchemy 2.0 (sync), psycopg 3, Alembic |
| Auth & Storage | Supabase Auth (JWKS / HS256 JWT), API Tokens, Local / Supabase Storage |
| AI Providers | Gemini adapter, deterministic Replay & Mock adapters |
| CLI & CI/CD | Typer, httpx, GitHub Actions, Docker Compose |
| Testing & Quality | pytest, Vitest, Testing Library, Playwright, axe-core, Ruff, ESLint |

---

## 📁 Project Structure

```
changeguard-ai/
├── backend/          # FastAPI API, pure evaluation core, adapters, Alembic, pytest suite
├── frontend/         # React + TypeScript dashboard, Vitest unit tests, Playwright E2E
├── cli/              # `changeguard` Typer CLI for CI/CD regression gating
├── docs/             # Architecture, API contracts, data model, evaluation engine specs
├── .github/          # CI workflow and example ChangeGuard regression-gate workflow
└── docker-compose.yml
```

---

## 🚀 Run Locally

```bash
git clone https://github.com/KUNAL3369/changeguard-ai.git
cd changeguard-ai
cp .env.example .env
```

Fill in required values in `.env` (minimum for local backend + DB):

```env
POSTGRES_USER=changeguard
POSTGRES_PASSWORD=your_local_password
POSTGRES_DB=changeguard
POSTGRES_HOST=localhost
POSTGRES_PORT=5433
SECRET_KEY=your_32_plus_char_secret_key
STORAGE_MODE=local
STORAGE_LOCAL_ROOT=./local_storage
GEMINI_API_KEY=optional_for_live_gemini_runs
```

Start PostgreSQL, run migrations, and launch the API + frontend:

```bash
# 1. Start PostgreSQL
docker compose up -d db

# 2. Start Backend API (port 8000 matches Vite's /api proxy)
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000

# 3. Start Frontend (in a new terminal)
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

Frontend `.env.local` variables (when connecting to Supabase Auth):

```env
VITE_API_BASE_URL=
VITE_SUPABASE_URL=https://your-project.supabase.co
VITE_SUPABASE_ANON_KEY=your-public-anon-key
```

Open [http://localhost:5173](http://localhost:5173) for the web dashboard and [http://localhost:8000/docs](http://localhost:8000/docs) for the FastAPI Swagger docs.

---

## 🎯 Why This Project Matters

- **Clean architectural boundaries** — keeps `app/core/` pure Python with zero database or HTTP imports, verified by dedicated boundary tests (`test_core_boundary.py`)
- **Reproducible AI testing** — uses synthetic invoice PDFs, recorded outputs, and `Decimal`-precise pass-rate math so regression checks stay deterministic
- **Full-stack + CLI delivery** — pairs a React/TypeScript review UI with a FastAPI backend and a `changeguard` CLI built for automated PR gating

---

## 🔮 Planned Improvements

- [ ] Add live hosted demo deployment with pre-seeded read-only showcase project
- [ ] Support additional document types beyond invoices (receipts, purchase orders)
- [ ] Add OpenAI and Anthropic provider adapters alongside Gemini
- [ ] Export comparison decision reports as downloadable JSON and PDF summaries

---

## 📬 Let's Connect

🟢 **Open to:** Applied AI Engineer · Forward Deployed Engineer (FDE) · LLM Applications · RAG & Agentic Workflows · AI Evaluation & Full-Stack AI Roles (FDE roles & Applied AI teams)

[![Portfolio](https://img.shields.io/badge/Portfolio-kunal3369.github.io-FF6B6B?style=for-the-badge&logo=google-chrome&logoColor=white)](https://kunal3369.github.io/kunal_portfolio/)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Kunal%20Prabhakar-0077B5?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/prabhakarkunal/)
[![Email](https://img.shields.io/badge/Email-kunal.prabhakar3082%40gmail.com-D14836?style=for-the-badge&logo=gmail&logoColor=white)](mailto:kunal.prabhakar3082@gmail.com)

---

<div align="center">

⭐ **Thanks for visiting — feel free to reach out via [email](mailto:kunal.prabhakar3082@gmail.com) or [LinkedIn](https://www.linkedin.com/in/prabhakarkunal/).**

</div>
