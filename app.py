"""SmartFactory AI Flask application with persistent machine and sensor APIs."""
from __future__ import annotations

import csv
import io
import random
import sqlite3
import os
import functools
import click
import secrets
import hmac
from flask import Flask, render_template, jsonify, request, redirect, url_for, flash, session, g, abort
from werkzeug.security import generate_password_hash, check_password_hash

from database import init_db, get_db_connection

app = Flask(__name__)
if os.environ.get("APP_ENV") == "production" and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("Set a strong SECRET_KEY environment variable before production deployment.")

app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-this-secret-before-deployment"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB CSV limit
init_db()


def init_auth_db():
    con = get_db_connection()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('admin','user')),
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        con.commit()
    finally:
        con.close()


init_auth_db()


def current_user():
    if "current_user" not in g:
        user_id = session.get("user_id")
        if user_id:
            con = get_db_connection()
            try:
                row = con.execute("SELECT id,name,email,role,is_active FROM users WHERE id=?", (user_id,)).fetchone()
                g.current_user = dict(row) if row and row["is_active"] else None
            finally:
                con.close()
        else:
            g.current_user = None
    return g.current_user


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.context_processor
def inject_user():
    return {"current_user": current_user(), "csrf_token": csrf_token}


@app.before_request
def protect_state_changes():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("csrf_token")
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            abort(400, description="Security token missing or invalid. Refresh the page and try again.")


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return error("Please log in to continue.", 401)
            return redirect(url_for("login", next=request.full_path if request.query_string else request.path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @functools.wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if current_user()["role"] != "admin":
            if request.path.startswith("/api/"):
                return error("Administrator permission is required.", 403)
            flash("Administrator permission is required.", "error")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)
    return wrapped


@app.cli.command("create-admin")
@click.option("--name", prompt="Administrator name")
@click.option("--email", prompt="Administrator email")
@click.password_option()
def create_admin(name, email, password):
    """Create an administrator account without exposing admin signup publicly."""
    email = email.strip().lower()
    if len(password) < 10:
        raise click.ClickException("Password must be at least 10 characters.")
    con = get_db_connection()
    try:
        con.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,'admin')",
                    (name.strip(), email, generate_password_hash(password)))
        con.commit()
        click.echo(f"Administrator account created for {email}")
    except sqlite3.IntegrityError:
        raise click.ClickException("An account with that email already exists.")
    finally:
        con.close()


VALID_STATUSES = {"Running", "Stopped", "Maintenance"}


def error(message, status=400):
    return jsonify({"success": False, "error": message}), status


def json_payload():
    return request.get_json(silent=True) or {}


def validate_machine(payload, partial=False):
    fields = {}
    if not partial or "name" in payload:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Machine name is required.")
        fields["name"] = name
    if not partial or "status" in payload:
        status = str(payload.get("status", "Running")).strip().title()
        if status not in VALID_STATUSES:
            raise ValueError("Status must be Running, Stopped, or Maintenance.")
        fields["status"] = status
    if not partial or "efficiency" in payload:
        try:
            efficiency = float(payload.get("efficiency", 100))
        except (TypeError, ValueError):
            raise ValueError("Efficiency must be a number.")
        if not 0 <= efficiency <= 100:
            raise ValueError("Efficiency must be between 0 and 100.")
        fields["efficiency"] = efficiency
    return fields


def validate_reading(payload):
    values = {}
    for key, minimum, maximum in [
        ("temperature", -50, 500), ("vibration", 0, 100),
        ("operating_hours", 0, 1_000_000), ("last_service_days", 0, 100_000)
    ]:
        try:
            value = float(payload[key])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{key.replace('_', ' ').title()} must be a number.")
        if not minimum <= value <= maximum:
            raise ValueError(f"{key.replace('_', ' ').title()} is outside the accepted range.")
        values[key] = int(value) if key == "last_service_days" else value
    return values


def get_machines_from_db():
    connection = get_db_connection()
    try:
        rows = connection.execute("""
            SELECT m.id, m.name, m.status, m.efficiency,
                   s.temperature, s.vibration, s.operating_hours,
                   s.last_service_days, s.recorded_at
            FROM machines m
            LEFT JOIN sensor_readings s ON s.id = (
                SELECT MAX(id) FROM sensor_readings WHERE machine_id = m.id
            )
            ORDER BY m.id
        """).fetchall()
        return [{
            "id": r["id"], "name": r["name"], "status": r["status"],
            "efficiency": r["efficiency"], "temperature": r["temperature"] or 0,
            "vibration": r["vibration"] or 0, "operating_hours": r["operating_hours"] or 0,
            "last_service_days": r["last_service_days"] or 0,
            "recorded_at": r["recorded_at"]
        } for r in rows]
    finally:
        connection.close()


def analyze_machine(machine):
    temperature = machine.get("temperature", 0)
    vibration = machine.get("vibration", 0)
    efficiency = machine.get("efficiency", 100)
    operating_hours = machine.get("operating_hours", 0)
    last_service_days = machine.get("last_service_days", 0)
    status = machine.get("status", "Unknown")
    score, reasons, risk_factors = 0, [], []

    def add_factor(name, value, points, explanation):
        nonlocal score
        score += points
        risk_factors.append({"parameter": name, "value": value,
                             "points": points, "explanation": explanation})
        if points:
            reasons.append(explanation)

    add_factor("Temperature", temperature, 3 if temperature >= 85 else 2 if temperature >= 75 else 0,
               "Very high operating temperature" if temperature >= 85 else "Elevated operating temperature" if temperature >= 75 else "Temperature within demonstration threshold")
    add_factor("Vibration", vibration, 3 if vibration >= 7 else 2 if vibration >= 5 else 0,
               "High machine vibration" if vibration >= 7 else "Elevated machine vibration" if vibration >= 5 else "Vibration within demonstration threshold")
    add_factor("Efficiency", efficiency, 3 if efficiency < 60 else 2 if efficiency < 80 else 0,
               "Very low machine efficiency" if efficiency < 60 else "Below normal machine efficiency" if efficiency < 80 else "Efficiency within demonstration threshold")
    add_factor("Operating Hours", operating_hours, 2 if operating_hours >= 3500 else 1 if operating_hours >= 2500 else 0,
               "High accumulated operating hours" if operating_hours >= 3500 else "Considerable operating hours" if operating_hours >= 2500 else "Operating hours within demonstration threshold")
    add_factor("Last Service", last_service_days, 2 if last_service_days >= 150 else 1 if last_service_days >= 90 else 0,
               "Service overdue" if last_service_days >= 150 else "Service interval approaching" if last_service_days >= 90 else "Service interval within demonstration threshold")
    add_factor("Machine Status", status, 3 if status == "Stopped" else 2 if status == "Maintenance" else 0,
               "Machine is stopped" if status == "Stopped" else "Machine is under maintenance" if status == "Maintenance" else "Machine is running")
    risk_score = round((score / 16) * 100)
    if risk_score >= 60:
        risk, recommendation = "High", "Arrange maintenance inspection soon."
    elif risk_score >= 35:
        risk, recommendation = "Medium", "Schedule preventive maintenance."
    else:
        risk = "Low"
        recommendation = "Monitor the flagged parameters and continue routine maintenance." if reasons else "Continue routine monitoring."
    return {"id": machine.get("id"), "name": machine["name"], "status": status,
            "efficiency": efficiency, "temperature": temperature, "vibration": vibration,
            "operating_hours": operating_hours, "last_service_days": last_service_days,
            "risk_score": risk_score, "risk": risk,
            "reason": ", ".join(reasons) if reasons else "All monitored parameters are within demonstration thresholds.",
            "recommendation": recommendation, "risk_factors": risk_factors}


def factory_summary():
    con = get_db_connection()
    try:
        production = con.execute("SELECT units_produced, target, defects FROM production_records ORDER BY id DESC LIMIT 1").fetchone()
        energy = con.execute("SELECT COALESCE(SUM(energy_kwh),0) FROM energy_records").fetchone()[0]
        machines = con.execute("SELECT COUNT(*) total, SUM(CASE WHEN status='Running' THEN 1 ELSE 0 END) running, AVG(efficiency) efficiency FROM machines").fetchone()
        return {"production": production["units_produced"] if production else 0,
                "target": production["target"] if production else 0,
                "defects": production["defects"] if production else 0,
                "energy": round(energy, 2), "machines": machines["total"] or 0,
                "running": machines["running"] or 0,
                "efficiency": round(machines["efficiency"] or 0, 1)}
    finally:
        con.close()


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not name or len(name) > 80 or "@" not in email or len(email) > 254:
            flash("Enter a valid name and email address.", "error")
        elif len(password) < 10 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
            flash("Password must be at least 10 characters and include a letter and a number.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        else:
            con = get_db_connection()
            try:
                con.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,'user')",
                            (name, email, generate_password_hash(password)))
                con.commit()
                flash("Account created. You can now log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("An account with this email already exists.", "error")
            finally:
                con.close()
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        con = get_db_connection()
        try:
            user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        finally:
            con.close()
        if not user or not user["is_active"] or not check_password_hash(user["password_hash"], password):
            flash("Invalid email or password.", "error")
        else:
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            target = request.args.get("next", "")
            if not target.startswith("/") or target.startswith("//"):
                target = url_for("dashboard")
            return redirect(target)
    return render_template("auth.html", mode="login")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


@app.route("/admin/users", methods=["GET", "POST"])
@admin_required
def manage_users():
    con = get_db_connection()
    try:
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "user")
            if not name or "@" not in email or role not in ("user", "admin"):
                flash("Enter a valid name, email and role.", "error")
            elif len(password) < 10 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
                flash("Password must be at least 10 characters and include a letter and a number.", "error")
            else:
                try:
                    con.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)",
                                (name, email, generate_password_hash(password), role))
                    con.commit()
                    flash("Account created successfully.", "success")
                except sqlite3.IntegrityError:
                    flash("That email address is already registered.", "error")
        users = con.execute("SELECT id,name,email,role,is_active,created_at FROM users ORDER BY created_at DESC").fetchall()
        return render_template("users.html", users=users)
    finally:
        con.close()


@app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
@admin_required
def toggle_user(user_id):
    if user_id == current_user()["id"]:
        flash("You cannot deactivate your own account.", "error")
        return redirect(url_for("manage_users"))
    con = get_db_connection()
    try:
        row = con.execute("SELECT id,is_active FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            flash("Account not found.", "error")
        else:
            con.execute("UPDATE users SET is_active=? WHERE id=?", (0 if row["is_active"] else 1, user_id))
            con.commit()
            flash("Account status updated.", "success")
    finally:
        con.close()
    return redirect(url_for("manage_users"))


@app.route("/")
@login_required
def dashboard():
    machines = get_machines_from_db()
    return render_template("index.html", data=factory_summary(), machines=machines,
                           maintenance_report=[analyze_machine(m) for m in machines])


@app.route("/api/data")
@login_required
def api_data():
    machines = get_machines_from_db()
    return jsonify({"factory": factory_summary(), "machines": machines,
                    "maintenance_report": [analyze_machine(m) for m in machines]})


@app.route("/api/analytics")
@login_required
def api_analytics():
    """Return recent persisted production, energy and sensor history for charts."""
    machine_id = request.args.get("machine_id", type=int)
    con = get_db_connection()
    try:
        production_rows = con.execute(
            "SELECT units_produced, target, defects, recorded_at FROM production_records ORDER BY id DESC LIMIT 14"
        ).fetchall()
        energy_rows = con.execute(
            "SELECT energy_kwh, recorded_at FROM energy_records ORDER BY id DESC LIMIT 14"
        ).fetchall()
        if machine_id is None:
            latest = con.execute("SELECT id FROM machines ORDER BY id LIMIT 1").fetchone()
            machine_id = latest["id"] if latest else None
        sensor_rows = []
        selected_machine = None
        if machine_id is not None:
            selected_machine = con.execute("SELECT id, name FROM machines WHERE id=?", (machine_id,)).fetchone()
            if selected_machine:
                sensor_rows = con.execute(
                    "SELECT temperature, vibration, recorded_at FROM sensor_readings WHERE machine_id=? ORDER BY id DESC LIMIT 30",
                    (machine_id,)
                ).fetchall()
        return jsonify({
            "production": [dict(row) for row in reversed(production_rows)],
            "energy": [dict(row) for row in reversed(energy_rows)],
            "sensors": [dict(row) for row in reversed(sensor_rows)],
            "selected_machine": dict(selected_machine) if selected_machine else None,
            "available_machines": [{"id": m["id"], "name": m["name"]} for m in con.execute("SELECT id,name FROM machines ORDER BY name").fetchall()]
        })
    finally:
        con.close()


@app.route("/api/production", methods=["POST"])
@admin_required
def add_production_record():
    payload = json_payload()
    try:
        units = int(payload.get("units_produced"))
        target = int(payload.get("target"))
        defects = int(payload.get("defects", 0))
        if min(units, target, defects) < 0 or target == 0:
            raise ValueError
    except (TypeError, ValueError):
        return error("Production values must be non-negative whole numbers and target must be greater than zero.")
    con = get_db_connection()
    try:
        con.execute("INSERT INTO production_records(units_produced,target,defects) VALUES(?,?,?)", (units, target, defects))
        con.commit()
        return jsonify({"success": True, "message": "Production record saved."}), 201
    finally:
        con.close()


@app.route("/api/energy", methods=["POST"])
@admin_required
def add_energy_record():
    payload = json_payload()
    try:
        energy = float(payload.get("energy_kwh"))
        machine_id = payload.get("machine_id")
        if energy < 0:
            raise ValueError
        if machine_id not in (None, ""):
            machine_id = int(machine_id)
    except (TypeError, ValueError):
        return error("Energy must be a non-negative number and machine_id must be a valid ID.")
    con = get_db_connection()
    try:
        if machine_id is not None and not con.execute("SELECT id FROM machines WHERE id=?", (machine_id,)).fetchone():
            return error("Machine not found.", 404)
        con.execute("INSERT INTO energy_records(machine_id,energy_kwh) VALUES(?,?)", (machine_id, energy))
        con.commit()
        return jsonify({"success": True, "message": "Energy record saved."}), 201
    finally:
        con.close()


@app.route("/api/machine/<int:machine_id>")
@login_required
def machine_details(machine_id):
    machine = next((m for m in get_machines_from_db() if m["id"] == machine_id), None)
    if not machine:
        return error("Machine not found.", 404)
    return jsonify({"machine_details": analyze_machine(machine)})


@app.route("/api/machines", methods=["POST"])
@admin_required
def add_machine():
    try:
        fields = validate_machine(json_payload())
        con = get_db_connection()
        try:
            cur = con.execute("INSERT INTO machines(name,status,efficiency) VALUES(?,?,?)",
                              (fields["name"], fields["status"], fields["efficiency"]))
            machine_id = cur.lastrowid
            con.commit()
        finally:
            con.close()
        return jsonify({"success": True, "id": machine_id, "message": "Machine added."}), 201
    except ValueError as exc:
        return error(str(exc))
    except sqlite3.IntegrityError:
        return error("A machine with this name already exists.", 409)


@app.route("/api/machines/<int:machine_id>", methods=["PUT"])
@admin_required
def update_machine(machine_id):
    try:
        fields = validate_machine(json_payload(), partial=True)
        if not fields:
            return error("No machine fields were supplied.")
        con = get_db_connection()
        try:
            exists = con.execute("SELECT id FROM machines WHERE id=?", (machine_id,)).fetchone()
            if not exists:
                return error("Machine not found.", 404)
            assignments = ", ".join(f"{key}=?" for key in fields)
            con.execute(f"UPDATE machines SET {assignments} WHERE id=?", (*fields.values(), machine_id))
            con.commit()
        finally:
            con.close()
        return jsonify({"success": True, "message": "Machine updated."})
    except ValueError as exc:
        return error(str(exc))
    except sqlite3.IntegrityError:
        return error("A machine with this name already exists.", 409)


@app.route("/api/machines/<int:machine_id>", methods=["DELETE"])
@admin_required
def delete_machine(machine_id):
    con = get_db_connection()
    try:
        if not con.execute("SELECT id FROM machines WHERE id=?", (machine_id,)).fetchone():
            return error("Machine not found.", 404)
        # Explicitly remove dependent rows for compatibility with existing DBs.
        for table in ("sensor_readings", "energy_records", "maintenance_logs"):
            con.execute(f"DELETE FROM {table} WHERE machine_id=?", (machine_id,))
        con.execute("DELETE FROM machines WHERE id=?", (machine_id,))
        con.commit()
        return jsonify({"success": True, "message": "Machine and its related records deleted."})
    finally:
        con.close()


@app.route("/api/machine/<int:machine_id>/readings", methods=["GET", "POST"])
@login_required
def machine_readings(machine_id):
    con = get_db_connection()
    try:
        if not con.execute("SELECT id FROM machines WHERE id=?", (machine_id,)).fetchone():
            return error("Machine not found.", 404)
        if request.method == "POST":
            if current_user()["role"] != "admin":
                return error("Administrator permission is required.", 403)
            try:
                values = validate_reading(json_payload())
            except ValueError as exc:
                return error(str(exc))
            con.execute("INSERT INTO sensor_readings(machine_id,temperature,vibration,operating_hours,last_service_days) VALUES(?,?,?,?,?)",
                        (machine_id, values["temperature"], values["vibration"], values["operating_hours"], values["last_service_days"]))
            con.commit()
            return jsonify({"success": True, "message": "Sensor reading saved."}), 201
        limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
        rows = con.execute("SELECT id,machine_id,temperature,vibration,operating_hours,last_service_days,recorded_at FROM sensor_readings WHERE machine_id=? ORDER BY id DESC LIMIT ?", (machine_id, limit)).fetchall()
        return jsonify({"readings": [dict(r) for r in rows]})
    finally:
        con.close()


@app.route("/api/simulate/<int:machine_id>", methods=["POST"])
@admin_required
def simulate_sensor(machine_id):
    con = get_db_connection()
    try:
        machine = con.execute("SELECT * FROM machines WHERE id=?", (machine_id,)).fetchone()
        if not machine:
            return error("Machine not found.", 404)
        previous = con.execute("SELECT * FROM sensor_readings WHERE machine_id=? ORDER BY id DESC LIMIT 1", (machine_id,)).fetchone()
        values = {"temperature": round(max(20, min(110, (previous["temperature"] if previous else 65) + random.uniform(-3, 3))), 1),
                  "vibration": round(max(0, min(12, (previous["vibration"] if previous else 2) + random.uniform(-0.5, 0.5))), 2),
                  "operating_hours": round((previous["operating_hours"] if previous else 0) + random.uniform(0.1, 1), 1),
                  "last_service_days": previous["last_service_days"] if previous else 0}
        con.execute("INSERT INTO sensor_readings(machine_id,temperature,vibration,operating_hours,last_service_days) VALUES(?,?,?,?,?)", (machine_id, *values.values()))
        con.commit()
        return jsonify({"success": True, "reading": values, "message": "Simulated sensor reading saved."}), 201
    finally:
        con.close()


@app.route("/api/import-csv", methods=["POST"])
@admin_required
def import_csv():
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename.lower().endswith(".csv"):
        return error("Please select a .csv file.")
    try:
        stream = io.StringIO(uploaded.stream.read().decode("utf-8-sig"))
        reader = csv.DictReader(stream)
        required = {"machine_name", "status", "efficiency", "temperature", "vibration", "operating_hours", "last_service_days"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            return error("CSV must include: " + ", ".join(sorted(required)))
        rows = list(reader)
        if not rows:
            return error("CSV contains no data rows.")
        con = get_db_connection()
        imported = 0
        try:
            for line_number, row in enumerate(rows, start=2):
                machine_fields = validate_machine({"name": row.get("machine_name"), "status": row.get("status"), "efficiency": row.get("efficiency")})
                reading = validate_reading({k: row.get(k) for k in ("temperature", "vibration", "operating_hours", "last_service_days")})
                con.execute("INSERT INTO machines(name,status,efficiency) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET status=excluded.status, efficiency=excluded.efficiency",
                            (machine_fields["name"], machine_fields["status"], machine_fields["efficiency"]))
                mid = con.execute("SELECT id FROM machines WHERE name=?", (machine_fields["name"],)).fetchone()["id"]
                con.execute("INSERT INTO sensor_readings(machine_id,temperature,vibration,operating_hours,last_service_days) VALUES(?,?,?,?,?)", (mid, *reading.values()))
                if row.get("units_produced") and row.get("target"):
                    units, target, defects = int(row["units_produced"]), int(row["target"]), int(row.get("defects") or 0)
                    if min(units, target, defects) < 0:
                        raise ValueError(f"Row {line_number}: production values cannot be negative.")
                    con.execute("INSERT INTO production_records(units_produced,target,defects) VALUES(?,?,?)", (units, target, defects))
                if row.get("energy_kwh"):
                    energy = float(row["energy_kwh"])
                    if energy < 0: raise ValueError(f"Row {line_number}: energy_kwh cannot be negative.")
                    con.execute("INSERT INTO energy_records(machine_id,energy_kwh) VALUES(?,?)", (mid, energy))
                imported += 1
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return jsonify({"success": True, "imported": imported, "message": f"Imported {imported} CSV row(s)."})
    except (UnicodeDecodeError, csv.Error, ValueError, sqlite3.Error) as exc:
        return error(f"CSV import failed: {exc}")


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")
