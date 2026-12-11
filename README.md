# IIT Madras BS Degree MAD-1 — Examination Management Portal (EMP)

Foundational Flask application structure for the Examination Management Portal.

## Project Structure

```text
EMP/
├── app.py              # Application factory, landing page, and /health route
├── config.py           # Environment-backed configuration & session security
├── extensions.py       # Flask-SQLAlchemy and Flask-Login initialization
├── requirements.txt    # Minimal project dependencies
├── models/             # SQLAlchemy data models (placeholders)
├── routes/             # Flask Blueprints (auth, admin, examiner, student)
├── services/           # Reusable business logic layer (placeholders)
├── templates/          # Jinja2 templates (Bootstrap 5 base + role folders)
├── static/             # CSS, JS, and image assets
├── instance/           # Local SQLite database directory
└── tests/              # Test suite directory
```

## Setup & Installation

1. Navigate to the `EMP` directory:
   ```powershell
   cd EMP
   ```

2. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```

## Environment Variables (Optional for Local Development)

- `SECRET_KEY`: Flask session signing secret (falls back to a development key if unset).
- `DATABASE_URL`: Database URI (defaults to `sqlite:///emp.db` inside `instance/`).
- `SESSION_COOKIE_SECURE`: Set to `true` in HTTPS production environments (defaults to `false`).
- `ADMIN_EMAIL`: Initial Admin login email (development-only fallback: `admin@emp.local`).
- `ADMIN_PASSWORD`: Initial Admin login password (development-only fallback: `admin123` — **change in non-development environments**).
- `ADMIN_NAME`: Display name for seeded Admin account (defaults to `System Administrator`).

## Running the Application

Initialize the SQLite database and seed the Admin account:
```powershell
flask --app app init-db
```

Run with Flask CLI:
```powershell
flask --app app run --debug
```

Or run directly with Python (initializes the database automatically):
```powershell
python app.py
```

Verify in your browser or curl:
- Landing page: `http://127.0.0.1:5000/`
- Health check: `http://127.0.0.1:5000/health`
