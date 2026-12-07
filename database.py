
import sqlite3
from pathlib import Path

DATABASE_PATH = Path(__file__).resolve().parent / "smartfactory.db"

# Existing demonstration machines from app.py
INITIAL_MACHINES = [
    {
        "name": "CNC Machine 01",
        "status": "Running",
        "efficiency": 96,
        "temperature": 65,
        "vibration": 2.1,
        "operating_hours": 1200,
        "last_service_days": 20
    },
    {
        "name": "Assembly Unit 02",
        "status": "Running",
        "efficiency": 92,
        "temperature": 72,
        "vibration": 3.2,
        "operating_hours": 1800,
        "last_service_days": 45
    },
    {
        "name": "Packaging Unit 03",
        "status": "Maintenance",
        "efficiency": 65,
        "temperature": 88,
        "vibration": 7.5,
        "operating_hours": 3200,
        "last_service_days": 150
    },
    {
        "name": "Welding Machine 04",
        "status": "Running",
        "efficiency": 89,
        "temperature": 76,
        "vibration": 4.1,
        "operating_hours": 2100,
        "last_service_days": 65
    },
    {
        "name": "Cutting Machine 05",
        "status": "Stopped",
        "efficiency": 40,
        "temperature": 91,
        "vibration": 8.2,
        "operating_hours": 4000,
        "last_service_days": 190
    }
]


def get_db_connection():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    connection = get_db_connection()

    try:
        # Machine information
        connection.execute("""
            CREATE TABLE IF NOT EXISTS machines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL,
                efficiency REAL NOT NULL
            )
        """)

        # Sensor readings
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sensor_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id INTEGER NOT NULL,
                temperature REAL,
                vibration REAL,
                operating_hours REAL,
                last_service_days INTEGER,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (machine_id) REFERENCES machines(id)
            )
        """)

        # Production records
        connection.execute("""
            CREATE TABLE IF NOT EXISTS production_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                units_produced INTEGER NOT NULL,
                target INTEGER NOT NULL,
                defects INTEGER DEFAULT 0,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Energy records
        connection.execute("""
            CREATE TABLE IF NOT EXISTS energy_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id INTEGER,
                energy_kwh REAL NOT NULL,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (machine_id) REFERENCES machines(id)
            )
        """)

        # Maintenance history
        connection.execute("""
            CREATE TABLE IF NOT EXISTS maintenance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id INTEGER NOT NULL,
                description TEXT NOT NULL,
                maintenance_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (machine_id) REFERENCES machines(id)
            )
        """)

        # Insert initial machines only once
        for machine in INITIAL_MACHINES:

            connection.execute("""
                INSERT OR IGNORE INTO machines
                (name, status, efficiency)
                VALUES (?, ?, ?)
            """, (
                machine["name"],
                machine["status"],
                machine["efficiency"]
            ))

            machine_row = connection.execute(
                "SELECT id FROM machines WHERE name = ?",
                (machine["name"],)
            ).fetchone()

            machine_id = machine_row["id"]

            # Avoid duplicating initial sensor readings
            reading_exists = connection.execute("""
                SELECT id FROM sensor_readings
                WHERE machine_id = ?
                LIMIT 1
            """, (machine_id,)).fetchone()

            if reading_exists is None:
                connection.execute("""
                    INSERT INTO sensor_readings (
                        machine_id,
                        temperature,
                        vibration,
                        operating_hours,
                        last_service_days
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    machine_id,
                    machine["temperature"],
                    machine["vibration"],
                    machine["operating_hours"],
                    machine["last_service_days"]
                ))

        # Insert initial factory production data once
        production_count = connection.execute(
            "SELECT COUNT(*) FROM production_records"
        ).fetchone()[0]

        if production_count == 0:
            connection.execute("""
                INSERT INTO production_records
                (units_produced, target, defects)
                VALUES (?, ?, ?)
            """, (3840, 4200, 86))

        # Insert initial factory energy data once
        energy_count = connection.execute(
            "SELECT COUNT(*) FROM energy_records"
        ).fetchone()[0]

        if energy_count == 0:
            connection.execute("""
                INSERT INTO energy_records (energy_kwh)
                VALUES (?)
            """, (3280,))

        connection.commit()

        print("SmartFactory database initialized successfully!")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    init_db()
