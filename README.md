# SmartFactory AI

Flask + SQLite factory monitoring and predictive-maintenance demo.

## Features

- Factory dashboard with database-backed production, energy and machine KPIs
- Automatic dashboard refresh every 5 seconds
- Production and energy charts populated from stored factory records
- Per-machine temperature and vibration history chart
- Optional simulated sensor mode (writes synthetic readings to SQLite)
- Rule-based explainable predictive-maintenance scores and refreshed alerts
- Machine create, edit and delete
- Manual sensor readings and per-machine reading history
- CSV import for machine, sensor, optional production and energy records
- SQLite persistence across Flask restarts

## Setup

Python 3.9+ is recommended.

```bash
python -m venv venv
# Windows:
venv\\Scripts\\activate
# macOS/Linux:
source venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 in your browser. The database file `smartfactory.db` is created beside `database.py` on first run. Keep this file to retain your data between restarts. The project ZIP intentionally omits a database snapshot so your local database is not accidentally overwritten when updating source files.

## Phase 3 APIs

- `GET /api/analytics` — recent production, energy and sensor history for charts
- `GET /api/analytics?machine_id=1` — sensor history for a selected machine
- `POST /api/production` — save `{ "units_produced": 500, "target": 600, "defects": 4 }`
- `POST /api/energy` — save `{ "energy_kwh": 125.5, "machine_id": 1 }`
- `GET /api/data` — latest factory KPIs, machines and predictive-maintenance report

The browser refreshes database-backed data every five seconds. Use **Start Demo Simulation** to generate synthetic sensor readings for all registered machines every five seconds. Stop it when finished; simulation is not a connection to physical IoT hardware.

## CSV format

Use the downloadable `static/factory_import_template.csv` as a starting point. Required columns:

- `machine_name`, `status`, `efficiency`
- `temperature`, `vibration`, `operating_hours`, `last_service_days`

Optional columns: `units_produced`, `target`, `defects`, `energy_kwh`. If the same machine name is imported again, its machine information is updated and the new sensor reading is appended to its history. Production and energy values are inserted as new records when supplied.

## Notes and limitations

- Existing seed production and energy data contains only a small number of records. Charts become more informative as production and energy records are imported or posted to the APIs.
- The sensor simulator creates synthetic demonstration readings; it is not connected to physical IoT hardware.
- Predictive-maintenance scores use explainable threshold/rule logic and are not a certified industrial safety assessment.
- Back up `smartfactory.db` before replacing project files or making schema changes.


## Authentication and roles

- Public registration creates a standard `user` account. Standard users can view the dashboard and history but cannot change factory data.
- Administrators can add/edit/delete machines, enter readings, run simulations, import CSV files, and manage accounts.
- Public registration can never create an administrator. Create the first administrator from the project directory with:

  ```powershell
  python -m flask --app app create-admin
  ```

- Set a strong random `SECRET_KEY` environment variable before deployment. On HTTPS hosting, set `COOKIE_SECURE=1`. Do not deploy with the development fallback secret.
- For production, use HTTPS and a persistent disk/database for SQLite, or migrate to a managed database.
- Factory records are currently shared across all accounts in this version; accounts control access, not per-company data isolation.

Install local dependencies with `pip install -r requirements.txt`. For Render, use build command `pip install -r requirements.txt gunicorn` and start command `gunicorn app:app`.

### First-time setup after installing dependencies

1. Install requirements: `pip install -r requirements.txt`
2. Create the first admin: `python -m flask --app app create-admin`
3. Start the app: `python app.py`
4. Open `http://127.0.0.1:5000/login` and sign in with the admin credentials you created.
5. Use **Manage users** in the dashboard to create more user or administrator accounts.
6. Anyone can use **Create an account** on the login page; public sign-ups are always standard read-only users.

The first admin command must be run from the same project directory and against the same persistent database used by the web app. Back up `smartfactory.db` before upgrading an existing installation.
