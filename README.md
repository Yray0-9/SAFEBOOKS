# SafeBooks

**A Web-Based Financial Records and Compliance Monitoring System with Forecasting Analytics**

SafeBooks helps bookkeepers manage client profiles, record financial transactions, track periods that need follow-up, and prepare reports from saved records. Administrators review bookkeeper applications, manage workspace access, and monitor system activity.

[Hosted SafeBooks](https://safebooks-usability.onrender.com/) · [User Manual (PDF)](static/docs/safebooks-user-manual.pdf)

## Features and user roles

| Module | What it does |
| --- | --- |
| Public landing page | Introduces the system, opens registration and login, and provides workspace previews, browser requirements, and the user manual. |
| Registration and account recovery | Supports bookkeeper registration, email verification, and email-code password recovery. Google sign-up and sign-in are available when OAuth is configured. |
| Sign-in and account security | Supports password sign-in, authenticator-based two-factor authentication, password changes, and sign-out. Administrators can manage authenticator recovery codes. |
| Bookkeeper onboarding | Verified applicants submit supporting documents for manual review. The Pending Approval page shows their application status before workspace access is granted. |
| Bookkeeper dashboard | Summarizes clients, recent entries, record status, and work that needs follow-up. |
| Client management | Add, search, filter, and update owned client profiles by name, trade name, or TIN. Review client details and status, close or reopen profiles, and optionally require password confirmation to view private client details. |
| Financial records | Add, edit, delete, or copy a previous entry. Review records by month and year, record sales, expenses, and tax details, and maintain coverage, worksheet amounts, and remarks. |
| Financial analytics and forecasting | Review sales and expense trends, recorded tax breakdowns, and record schedules. View SARIMA projections for supported monthly and quarterly series with enough consecutive history. |
| Reports and worksheets | Preview, print, or save financial summary, record status, client status, and client worksheet reports through the browser. Select a report year or period where offered. |
| Notifications and email | Receive relevant in-app updates and manage unread notices. The Bookkeeper inbox uses server-sent events for live updates. Configured email delivery supports verification, password recovery, approval decisions, and eligible client-record updates. |
| Activity logs | Bookkeepers review activity in their own workspace. Administrators review administrative actions, including approval and account-management events. |
| Bookkeeper profile and settings | Update profile information, workspace defaults, notification preferences, password and 2FA settings, and the Client Details Lock. Bookkeepers can request account deactivation. |
| Admin dashboard and approvals | Monitor queue and workload summaries, review submitted proof, and approve or reject applications. |
| Admin bookkeeper management and settings | Review bookkeeper accounts and deactivation requests, manage account access, and update the administrator’s profile, appearance, and security settings. |

## Technology and requirements

- Python 3.14 and Git. [.python-version](.python-version) records the repository’s pinned Python version. The local commands below cover Windows, macOS, and Linux.
- Django 6, Django templates, vanilla JavaScript and CSS, and Bootstrap for the web interface.
- SQLite for the default local database. PostgreSQL is supported for local development and required with TLS in production. Production also uses a shared TLS Redis cache.
- Statsmodels SARIMA with NumPy, pandas, and SciPy for forecasting. See [requirements.txt](requirements.txt) for pinned dependencies.
- A current browser with JavaScript and cookies enabled. Use internet access for hosted SafeBooks, CDN assets, and configured email or Google integrations.
- An SMTP service for actual email delivery and a Google OAuth client if Google sign-in is enabled. Gunicorn and WhiteNoise serve the production application and static assets.

## Run locally

Clone the repository and enter the project directory.

~~~bash
git clone https://github.com/Yray0-9/SAFEBOOKS.git
cd SAFEBOOKS
~~~

Create and activate a Python virtual environment.

**Windows PowerShell**

~~~powershell
py -3.14 -m venv .venv
./.venv/Scripts/Activate.ps1
if (!(Test-Path .env)) { Copy-Item env.example .env }
~~~

**macOS and Linux**

~~~sh
python3.14 -m venv .venv
. .venv/bin/activate
[ -f .env ] || cp env.example .env
~~~

Install dependencies and initialize the database. The Python command generates a local encryption key directly in `.env` when its entry is empty. Keep that key with the database so saved private client fields remain readable.

~~~sh
python -m pip install -r requirements.txt
python -c "from pathlib import Path; from cryptography.fernet import Fernet; p = Path('.env'); key = 'SAFEBOOKS_CLIENT_CREDENTIAL_KEY='; config = p.read_text(encoding='utf-8'); p.write_text(config.replace(key + chr(10), key + Fernet.generate_key().decode('ascii') + chr(10), 1), encoding='utf-8')"
python manage.py migrate
python manage.py check
python manage.py runserver
~~~

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). The migrations create an empty `db.sqlite3` for local use. To use PostgreSQL locally, create an empty database and role, set `SAFEBOOKS_USE_POSTGRESQL=1` and the `SAFEBOOKS_DB_*` values in `.env`, then run the same migration command.

### Try both roles

- **Admin** — Run `python manage.py create_admin_account` and enter the account details at the prompts. Use Login on the landing page to open the SafeBooks Admin console.
- **Bookkeeper** — Use Create an Account, verify your email, and submit a sample supporting document on Pending Approval. Sign in as the administrator to review the document and approve the test application.
- For local email verification and password-reset tests, use a disposable account and read the preview in the server terminal. Configure SMTP to test delivery to an inbox. Treat terminal previews as private.

## Environment configuration

Copy [env.example](env.example) to `.env` for local development. Keep `.env`, test account credentials, keys, database copies, and exported client records out of Git.

| Settings | Purpose |
| --- | --- |
| `SAFEBOOKS_CLIENT_CREDENTIAL_KEY` | A Fernet key used to protect stored private client password fields. Generate it locally or set it in the host’s secret store. |
| `SAFEBOOKS_USE_POSTGRESQL`, `SAFEBOOKS_DB_*` | Keep SQLite for local setup or configure the PostgreSQL database, role, host, port, and TLS. |
| `SAFEBOOKS_EMAIL_*`, `SAFEBOOKS_DEFAULT_FROM_EMAIL` | Leave the mail host empty for local console previews. Set the provider’s SMTP host, port, credentials, sender, and TLS mode for inbox delivery. |
| `SAFEBOOKS_CLIENT_RECORD_EMAILS_ENABLED`, `SAFEBOOKS_APPROVAL_DECISION_EMAILS_ENABLED` | Enable the corresponding email workflow when a delivery backend is configured. |
| `SAFEBOOKS_GOOGLE_OAUTH_CLIENT_ID`, `SAFEBOOKS_GOOGLE_OAUTH_CLIENT_SECRET`, `SAFEBOOKS_GOOGLE_OAUTH_REDIRECT_URI` | Optional Google sign-in and sign-up. Register the matching `/auth/google/callback/` URL with Google. |
| `DJANGO_SETTINGS_MODULE`, `SAFEBOOKS_SECRET_KEY`, `SAFEBOOKS_ALLOWED_HOSTS`, `SAFEBOOKS_CSRF_TRUSTED_ORIGINS`, `SAFEBOOKS_REDIS_URL`, `SAFEBOOKS_CACHE_KEY_PREFIX` | Production settings module, host secrets, hostname and origin configuration, and the shared TLS Redis cache. |

Production uses `safebooks.settings_production` and the hosting provider’s environment variables. Follow the [production deployment guide](Changes/DEPLOYMENT.md) for the release process, database migrations, static collection, and service checks.

## Repository layout and tests

| Path | Contents |
| --- | --- |
| [safebooks/](safebooks/) | Django settings, routes, request handlers, validators, and business services. |
| [safebooks/models/](safebooks/models/) and [safebooks/migrations/](safebooks/migrations/) | Database models and versioned schema and data migrations. |
| [safebooks/management/commands/](safebooks/management/commands/) | Admin account provisioning and deployment service checks. |
| [templates/](templates/) and [static/](static/) | Public pages, Bookkeeper and Admin screens, JavaScript, CSS, and documentation assets. |
| [safebooks/tests/](safebooks/tests/) | Tests for authentication, approvals, client records, forecasts, reports, and other workflows. |
| [Changes/](Changes/) | Deployment and implementation notes. |

Install [requirements-dev.txt](requirements-dev.txt) to run the test suite. Use the local configuration and a disposable test database.

~~~sh
python -m pip install -r requirements-dev.txt
python manage.py test
~~~

## Development team

Institute of Computing, Davao del Norte State College

- **Jose Niño A. Agbas** — Systems Analyst
- **Romulo Y. Magos Jr.** — Programmer / Developer
- **Jandrie P. Daro** — Documentarian
