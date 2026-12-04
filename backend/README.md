# PCCIS Backend

## Setup (run from `backend/`)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # Windows: copy .env.example .env  (then edit it)
alembic upgrade head             # creates pccis.db with all tables
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000/api/health and http://localhost:8000/docs.

## Tests

```bash
pytest -v
```

## Migrations

After changing a model: `alembic revision --autogenerate -m "describe change"`, review the
generated file, then `alembic upgrade head`.

## Email/password authentication

Set `JWT_SECRET_KEY` to a random secret of at least 32 characters in `.env`. The frontend uses email
and password; Google login is not required. The optional legacy `/api/auth/google` endpoint remains
available and requires `GOOGLE_CLIENT_ID` only if you choose to use it. No authentication migration
is needed.

Public registration at `POST /api/auth/register` always creates an Inspector and accepts no role
selection. Email ownership is not verified: a registered email address is not proof that the user
controls that mailbox.

Create the first Admin (public signup can only create Inspectors):

```powershell
python -m app.scripts.create_admin --email you@college.edu --full-name "Your Name"
```

An Inspector can be registered publicly and then promoted to Senior Officer by an Admin through
the Admin-protected user-role endpoint. The command-line bootstrap script above can create or
promote Admin accounts.

Endpoints: `POST /api/auth/register`, `/login`, `/logout`, `GET /api/auth/me`,
`GET /api/users` (Admin), `PATCH /api/users/{id}/role` (Admin).
Send the token as `Authorization: Bearer <access_token>`.

Inspection reports are available to the inspection owner, Senior Officers, and Admins:
`GET /api/inspections/{id}/report` returns JSON and
`GET /api/inspections/{id}/report/pdf` downloads an `application/pdf` file.
ReportLab is installed with the backend dependencies in `requirements.txt`.

For isolated OCR testing, set `ENABLE_GROQ_EXTRACTION=false` to skip Groq field
enrichment and `PADDLEOCR_ONLY=true` to make PaddleOCR failures visible without
falling back to Tesseract. These settings are process-scoped for the E2E run;
they do not require editing `.env`.
