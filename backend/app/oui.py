"""MAC vendor names from the public IEEE OUI registry.

The registry is a public CSV (about 4 MB) listing hardware address prefixes
and the organisation they were assigned to. NEXUS downloads it once, keeps a
copy next to the database, and refreshes it at most once a month.

Scans only ever read the local copy: if it is missing or the download fails,
devices simply show no vendor. Nothing here inspects the network.
"""

from __future__ import annotations

import csv
import os
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import DB_PATH

REGISTRY_URL = "https://standards-oui.ieee.org/oui/oui.csv"
CACHE_PATH = Path(
    os.getenv("NEXUS_OUI_PATH", str(DB_PATH.parent / "oui.csv"))
).expanduser()
MAX_AGE = timedelta(days=30)
DOWNLOAD_TIMEOUT = 25
PRIVATE_VENDOR = "Private address (randomised)"
ENABLED = os.getenv("NEXUS_OUI_ENABLED", "true").strip().lower() not in {
    "0", "false", "no", "off"
}


def _positive_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


# A registry page that is unmistakably not the IEEE CSV is discarded before it
# replaces the cache. 20 MB is generous for the ~4 MB file.
MAX_BYTES = _positive_int("NEXUS_OUI_MAX_BYTES", 20 * 1024 * 1024)
MIN_ROWS = _positive_int("NEXUS_OUI_MIN_ROWS", 1000)

_lock = threading.Lock()
_registry: dict[str, str] | None = None
_refreshing = False


def _digits(mac: str) -> str:
    return "".join(ch for ch in mac.lower() if ch in "0123456789abcdef")


def is_locally_administered(mac: str) -> bool:
    """True for MACs Windows/phones generate per network (bit 1 of octet 0)."""
    digits = _digits(mac)

    if len(digits) < 2:
        return False

    try:
        return bool(int(digits[:2], 16) & 0x02)
    except ValueError:
        return False


def _load() -> dict[str, str]:
    global _registry

    with _lock:
        if _registry is not None:
            return _registry

        table: dict[str, str] = {}

        try:
            with CACHE_PATH.open(
                newline="", encoding="utf-8", errors="replace"
            ) as handle:
                for row in csv.DictReader(handle):
                    prefix = (row.get("Assignment") or "").strip().upper()
                    vendor = (row.get("Organization Name") or "").strip()

                    if prefix and vendor:
                        table[prefix] = vendor
        except OSError:
            table = {}

        _registry = table
        return table


def vendor_for(mac: str) -> str | None:
    """Registered vendor for a MAC, or a note for randomised addresses."""
    digits = _digits(mac).upper()

    if len(digits) < 6:
        return None

    if is_locally_administered(mac):
        return PRIVATE_VENDOR

    table = _load()

    # MA-L uses 6 hex digits, MA-M 7, MA-S 9. Longest match wins.
    for length in (9, 7, 6):
        if len(digits) >= length:
            vendor = table.get(digits[:length])

            if vendor:
                return vendor

    return None


def registry_state() -> dict:
    """Small status dict for diagnostics (not used by scans)."""
    try:
        modified = datetime.fromtimestamp(CACHE_PATH.stat().st_mtime, timezone.utc)
        age = datetime.now(timezone.utc) - modified
        return {"path": str(CACHE_PATH), "age_days": round(age.total_seconds() / 86400, 1)}
    except OSError:
        return {"path": str(CACHE_PATH), "age_days": None}


def _has_header(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            header = handle.readline()
    except OSError:
        return False

    return "Assignment" in header and "Organization Name" in header


def _valid_registry(path: Path) -> bool:
    """Reject HTML error pages and truncated files before replacing the cache."""
    try:
        with path.open(newline="", encoding="utf-8", errors="replace") as handle:
            reader = csv.DictReader(handle)
            rows = 0

            for row in reader:
                prefix = (row.get("Assignment") or "").strip()
                vendor = (row.get("Organization Name") or "").strip()

                if prefix and vendor:
                    rows += 1

                    if rows >= MIN_ROWS:
                        return True
    except OSError:
        return False

    return False


def refresh_registry(force: bool = False) -> bool:
    """Download and validate the registry if missing or older than MAX_AGE."""
    global _registry, _refreshing

    if not ENABLED:
        return False

    with _lock:
        if _refreshing:
            return False

        try:
            age = datetime.now(timezone.utc) - datetime.fromtimestamp(
                CACHE_PATH.stat().st_mtime, timezone.utc
            )
        except OSError:
            age = None

        if (
            not force
            and age is not None
            and age < MAX_AGE
            and _has_header(CACHE_PATH)
        ):
            return False

        _refreshing = True

    temporary = CACHE_PATH.with_suffix(".csv.tmp")
    downloaded = False

    try:
        request = urllib.request.Request(
            REGISTRY_URL, headers={"User-Agent": "NEXUS/1.0 (+local dashboard)"}
        )

        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            total = 0

            with temporary.open("wb") as handle:
                while True:
                    chunk = response.read(262144)

                    if not chunk:
                        break

                    total += len(chunk)

                    if total > MAX_BYTES:
                        raise ValueError("Registry download exceeded the size limit.")

                    handle.write(chunk)

        if not _valid_registry(temporary):
            raise ValueError("Downloaded file is not a valid IEEE OUI registry.")

        temporary.replace(CACHE_PATH)
        downloaded = True
    except (OSError, ValueError):
        downloaded = False
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass

        with _lock:
            _refreshing = False

            if downloaded:
                _registry = None

    return downloaded
