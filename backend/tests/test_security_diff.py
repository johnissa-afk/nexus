"""Structured scan diffs are persisted and returned by the API."""

from app import db, security


def test_scan_runs_persist_structured_diff():
    security.init_db()
    run_id = security._start_run("quick_scan", "localhost")
    diff = {
        "changed": True,
        "new_ports": [4444],
        "new_devices": [
            {"mac": "aa:bb:cc:dd:ee:ff", "ip": "192.168.1.50", "name": "phone"}
        ],
        "new_autoruns": [],
        "returned_devices": [],
        "ip_changes": [],
        "went_offline": [],
    }

    security._finish_run(run_id, "ok", "1 new device", "", diff)

    runs = security.list_runs(5)

    assert runs[0]["summary"] == "1 new device"
    assert runs[0]["diff"]["changed"] is True
    assert runs[0]["diff"]["new_ports"] == [4444]
    assert runs[0]["diff"]["new_devices"][0]["name"] == "phone"
    assert security.overview()["last_scan"]["diff"]["new_devices"][0]["ip"] == "192.168.1.50"


def test_unchanged_scan_records_changed_false():
    security.init_db()
    run_id = security._start_run("quick_scan", "localhost")

    security._finish_run(
        run_id,
        "ok",
        "no changes",
        "",
        {
            "changed": False,
            "new_ports": [],
            "new_devices": [],
            "new_autoruns": [],
            "returned_devices": [],
            "ip_changes": [],
            "went_offline": [],
        },
    )

    assert security.list_runs(1)[0]["diff"]["changed"] is False


def test_init_db_adds_diff_column_to_legacy_runs_table():
    db.init_db()

    with db.connection() as conn:
        conn.execute("DROP TABLE IF EXISTS security_runs")
        conn.execute(
            """
            CREATE TABLE security_runs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                kind        TEXT NOT NULL,
                target      TEXT,
                status      TEXT NOT NULL,
                summary     TEXT,
                error       TEXT,
                started_at  TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )

    security.init_db()

    with db.connection() as conn:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(security_runs)")
        }

    assert "diff" in columns
