"""Device notes and tags persist and survive schema migration."""

from app import security
from app.db import connection


def _seed_device(mac="aa:bb:cc:dd:ee:ff"):
    security.init_db()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO security_devices
                (mac, ip, hostname, vendor, trusted, present, first_seen, last_seen)
            VALUES (?, '192.168.1.20', 'laptop', 'Acme', 0, 1,
                    '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')
            """,
            (mac,),
        )

    return mac


def test_notes_and_tags_round_trip():
    mac = _seed_device()

    device = security.update_device(
        mac,
        None,
        None,
        "Work laptop, dock in the office",
        ["Work", "office", "work", "  "],
    )

    assert device["note"] == "Work laptop, dock in the office"
    assert device["tags"] == ["work", "office"]

    listed = security.list_devices()[0]
    assert listed["note"] == device["note"]
    assert listed["tags"] == ["work", "office"]


def test_tags_are_capped_and_idempotent():
    mac = _seed_device()

    security.update_device(mac, None, None, tags=[f"tag{i}" for i in range(20)])
    tags = security.list_devices()[0]["tags"]

    assert len(tags) == security.MAX_DEVICE_TAGS
    assert tags[0] == "tag0"


def test_init_db_keeps_existing_notes_and_tags():
    mac = _seed_device()
    security.update_device(mac, None, None, "Desk PC", ["desk"])

    security.init_db()

    device = security.list_devices()[0]
    assert device["note"] == "Desk PC"
    assert device["tags"] == ["desk"]


def test_trust_and_label_still_update():
    mac = _seed_device()

    device = security.update_device(mac, True, "  Living room TV  ")

    assert device["trusted"] is True
    assert device["label"] == "Living room TV"
    assert device["note"] == ""
    assert device["tags"] == []
