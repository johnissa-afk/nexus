"""Defensive security checks for NEXUS (your own machine and network only).

Safety model:
- Read-only inspection: listening ports, ARP table, reverse-DNS/NetBIOS name
  queries, Windows posture queries. Nothing is written to other machines.
- PowerShell is only ever run with fixed, hard-coded scripts. No user input
  reaches a shell, and subprocesses are never started with shell=True.
- The network port scan accepts IP/CIDR literals in private ranges only
  (max /24), a fixed port list, and an explicit authorization flag.
  Public addresses and hostnames are rejected.
- The router check only opens a TCP connection to this PC's default gateway
  on ports 23, 80, and 443. It sends no data, does not log in, and ignores
  non-private addresses.
- Every scan is logged, including failures and rejected requests.
"""

import asyncio
import hashlib
import ipaddress
import json
import platform
import re
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import psutil

from . import alerts, notifications, oui
from .db import connection
from .security_posture import (  # noqa: F401
    _EOL_SOFTWARE_RULES,
    _OUTDATED_SOFTWARE_RULES,
    _VERSION_RE,
    _WIFI_FIELDS,
    _as_list,
    _clean_admins,
    _clean_bitlocker,
    _clean_gateways,
    _clean_network,
    _clean_rdp,
    _clean_shares,
    _clean_software,
    _flag_outdated_software,
    _load_json,
    _older_than,
    _parse_wifi,
    _posture_findings,
    _posture_resolvable,
    _probe_router,
    _tcp_open,
    _unsupported_posture,
    _version_tuple,
)

IS_WINDOWS = platform.system() == "Windows"
HOSTNAME_BUDGET = 2.5

SEVERITIES = ("high", "medium", "low", "info")
SEVERITY_ORDER = {name: index for index, name in enumerate(SEVERITIES)}
MAX_RUNS = 200

# Ports that should rarely be reachable from other machines.
RISKY_PORTS = {
    21: ("FTP", "high"),
    23: ("Telnet", "high"),
    3389: ("Remote Desktop", "high"),
    5900: ("VNC", "high"),
    135: ("RPC", "medium"),
    139: ("NetBIOS", "medium"),
    445: ("SMB file sharing", "medium"),
    1433: ("SQL Server", "medium"),
    3306: ("MySQL", "medium"),
    5432: ("PostgreSQL", "medium"),
    5985: ("WinRM", "medium"),
    6379: ("Redis", "medium"),
    9200: ("Elasticsearch", "medium"),
    27017: ("MongoDB", "medium"),
}

# Remote-access software that is worth knowing about when it listens.
REMOTE_TOOLS = {
    "anydesk.exe": "AnyDesk",
    "teamviewer.exe": "TeamViewer",
    "teamviewer_service.exe": "TeamViewer",
    "rustdesk.exe": "RustDesk",
    "winvnc.exe": "UltraVNC",
    "tvnserver.exe": "TightVNC",
    "vncserver.exe": "VNC",
    "parsecd.exe": "Parsec",
}
EPHEMERAL_PORT_START = 49152

SCAN_PORTS = [
    21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 443, 445, 993, 995,
    1433, 1723, 3306, 3389, 5432, 5900, 5985, 6379, 8000, 8080, 8443,
    9200, 27017,
]
MAX_SCAN_HOSTS = 256
SCAN_TIMEOUT = 0.6
SCAN_CONCURRENCY = 200
SCHEMA = """
CREATE TABLE IF NOT EXISTS security_findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category    TEXT NOT NULL,
    severity    TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low', 'info')),
    title       TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL UNIQUE,
    status      TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'dismissed', 'resolved')),
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_findings_status
    ON security_findings (status, severity);

CREATE TABLE IF NOT EXISTS security_ports (
    port       INTEGER PRIMARY KEY,
    process    TEXT,
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_devices (
    mac        TEXT PRIMARY KEY,
    ip         TEXT NOT NULL,
    label      TEXT NOT NULL DEFAULT '',
    hostname   TEXT NOT NULL DEFAULT '',
    vendor     TEXT NOT NULL DEFAULT '',
    trusted    INTEGER NOT NULL DEFAULT 0,
    present    INTEGER NOT NULL DEFAULT 1,
    note       TEXT NOT NULL DEFAULT '',
    tags       TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_autoruns (
    fingerprint TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    command     TEXT NOT NULL,
    location    TEXT NOT NULL,
    user        TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_snapshot (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    data       TEXT NOT NULL,
    scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    target      TEXT,
    status      TEXT NOT NULL,
    summary     TEXT,
    diff        TEXT,
    error       TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT
);
"""

scan_lock = asyncio.Lock()
_latest: dict = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(security_devices)")
        }

        for name in ("hostname", "vendor", "note", "tags"):
            if name not in columns:
                conn.execute(
                    f"ALTER TABLE security_devices ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
                )

        if "present" not in columns:
            conn.execute(
                "ALTER TABLE security_devices ADD COLUMN present INTEGER NOT NULL DEFAULT 1"
            )

        run_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(security_runs)")
        }

        if "diff" not in run_columns:
            conn.execute("ALTER TABLE security_runs ADD COLUMN diff TEXT")

        # Fill vendor names for devices recorded before this column existed.
        for row in conn.execute(
            "SELECT mac FROM security_devices WHERE vendor = ''"
        ).fetchall():
            vendor = oui.vendor_for(row["mac"])

            if vendor:
                conn.execute(
                    "UPDATE security_devices SET vendor = ? WHERE mac = ?",
                    (vendor, row["mac"]),
                )

        for row in conn.execute(
            "SELECT mac, ip, hostname, vendor FROM security_devices WHERE trusted = 0"
        ).fetchall():
            title, detail = _device_text(dict(row))
            conn.execute(
                """
                UPDATE security_findings SET title = ?, detail = ?
                 WHERE fingerprint = ? AND status = 'open'
                """,
                (title, detail, f"new_device:{row['mac']}"),
            )

        conn.execute(
            """
            UPDATE security_runs
               SET status = 'error',
                   error = 'Interrupted by server restart',
                   finished_at = ?
             WHERE status = 'running'
            """,
            (_now(),),
        )


# ----------------------------------------------------------------- runs log


def _start_run(kind: str, target: str | None = None) -> int:
    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO security_runs (kind, target, status, started_at)
            VALUES (?, ?, 'running', ?)
            """,
            (kind, target, _now()),
        )
        return cursor.lastrowid


def _finish_run(
    run_id: int,
    status: str,
    summary: str = "",
    error: str = "",
    diff: dict | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            UPDATE security_runs
               SET status = ?, summary = ?, diff = ?, error = ?, finished_at = ?
             WHERE id = ?
            """,
            (
                status,
                summary or None,
                json.dumps(diff) if diff is not None else None,
                error or None,
                _now(),
                run_id,
            ),
        )
        conn.execute(
            """
            DELETE FROM security_runs
             WHERE id NOT IN (
                 SELECT id FROM security_runs ORDER BY id DESC LIMIT ?
             )
            """,
            (MAX_RUNS,),
        )


def _save_snapshot(snapshot: dict) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO security_snapshot (id, data, scanned_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data, scanned_at = excluded.scanned_at",
            (json.dumps(snapshot), snapshot["scanned_at"]),
        )


def _load_snapshot() -> dict | None:
    """The last scan's ports and posture, so the page is not blank after a restart."""
    with connection() as conn:
        row = conn.execute("SELECT data FROM security_snapshot WHERE id = 1").fetchone()

    if not row:
        return None

    try:
        return json.loads(row["data"])
    except ValueError:
        return None


def _run_dict(row) -> dict:
    """A run row with its stored JSON diff decoded for the API/UI."""
    item = dict(row)

    raw = item.pop("diff", None)
    item["diff"] = None

    if raw:
        try:
            item["diff"] = json.loads(raw)
        except (TypeError, ValueError):
            item["diff"] = None

    return item


def list_runs(limit: int = 15) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM security_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_run_dict(row) for row in rows]


# ---------------------------------------------------------------- collectors


def collect_ports() -> dict:
    """Listening TCP/UDP-bound sockets with their owning process."""
    try:
        connections = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):
        return {"ok": False, "error": "Access denied reading connections (try running as administrator).",
                "ports": [], "established": 0}

    names: dict[int, str] = {}

    def process_name(pid: int | None) -> str:
        if not pid:
            return "unknown"
        if pid not in names:
            try:
                names[pid] = psutil.Process(pid).name()
            except (psutil.Error, OSError):
                names[pid] = "unknown"
        return names[pid]

    listening: dict[int, dict] = {}
    established = 0

    for conn in connections:
        if conn.status == psutil.CONN_ESTABLISHED:
            established += 1
            continue

        if conn.status != psutil.CONN_LISTEN or not conn.laddr:
            continue

        host, port = conn.laddr.ip, conn.laddr.port

        try:
            exposed = not ipaddress.ip_address(host).is_loopback
        except ValueError:
            exposed = True

        entry = listening.setdefault(
            port,
            {"port": port, "process": process_name(conn.pid), "pid": conn.pid,
             "binds": [], "exposed": False},
        )
        if host not in entry["binds"]:
            entry["binds"].append(host)
        entry["exposed"] = entry["exposed"] or exposed

    ports = sorted(listening.values(), key=lambda item: item["port"])

    for entry in ports:
        risky = RISKY_PORTS.get(entry["port"])
        entry["service"] = risky[0] if risky else None

    return {"ok": True, "error": None, "ports": ports, "established": established}


_ARP_WINDOWS = re.compile(
    r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\s+\w+"
)
_ARP_UNIX = re.compile(r"\((\d+\.\d+\.\d+\.\d+)\)\s+at\s+([0-9a-fA-F:]{11,17})")
_NBTSTAT_NAME = re.compile(r"^\s*(\S{1,15})\s+<00>\s+UNIQUE", re.IGNORECASE)


def _reverse_dns(ip: str) -> str | None:
    try:
        name = socket.gethostbyaddr(ip)[0]
    except (OSError, socket.herror):
        return None

    name = name.strip().rstrip(".")
    return name or None


def _netbios_name(ip: str) -> str | None:
    """NetBIOS name of a Windows host, read-only (nbtstat adapter status)."""
    if not IS_WINDOWS:
        return None

    try:
        completed = subprocess.run(
            ["nbtstat", "-A", ip],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=4,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    for line in completed.stdout.splitlines():
        match = _NBTSTAT_NAME.match(line)

        if match:
            name = match.group(1).strip()

            if name and name.upper() != "WORKGROUP":
                return name

    return None


def resolve_hostnames(ips: list[str], budget: float = HOSTNAME_BUDGET) -> dict[str, str]:
    """Best-effort reverse DNS and NetBIOS names, bounded by one deadline.

    Both lookups are read-only queries. Threads that outlive the budget are
    daemons and are abandoned, so a slow DNS server cannot stall a scan.
    """
    results: dict[str, str] = {}
    lock = threading.Lock()

    def worker(ip: str, lookup) -> None:
        name = lookup(ip)

        if name:
            with lock:
                results.setdefault(ip, name[:64])

    threads = [
        threading.Thread(target=worker, args=(ip, lookup), daemon=True)
        for ip in ips
        for lookup in (_netbios_name, _reverse_dns)
    ]

    for thread in threads:
        thread.start()

    deadline = time.monotonic() + budget

    for thread in threads:
        remaining = deadline - time.monotonic()

        if remaining <= 0:
            break

        thread.join(remaining)

    with lock:
        return dict(results)


def collect_devices() -> dict:
    """Neighbours from the ARP table (hosts this machine recently talked to)."""
    try:
        completed = subprocess.run(
            ["arp", "-a"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"ok": False, "error": f"Could not read ARP table: {error}", "devices": []}

    devices: dict[str, dict] = {}

    for line in completed.stdout.splitlines():
        match = _ARP_WINDOWS.match(line) or _ARP_UNIX.search(line)
        if not match:
            continue

        ip_text = match.group(1)
        mac = match.group(2).lower().replace("-", ":")

        try:
            ip = ipaddress.ip_address(ip_text)
        except ValueError:
            continue

        if (
            not ip.is_private
            or ip.is_multicast
            or ip.is_loopback
            or ip_text.endswith(".255")
            or mac == "ff:ff:ff:ff:ff:ff"
            or mac.startswith("01:00:5e")
        ):
            continue

        devices[mac] = {"mac": mac, "ip": ip_text}

    with connection() as conn:
        known = {
            row["mac"]: row["hostname"]
            for row in conn.execute(
                "SELECT mac, hostname FROM security_devices WHERE hostname <> ''"
            )
        }

    pending = [
        entry["ip"] for entry in devices.values() if not known.get(entry["mac"])
    ]
    resolved = resolve_hostnames(pending) if pending else {}

    for entry in devices.values():
        entry["hostname"] = known.get(entry["mac"]) or resolved.get(entry["ip"], "")
        entry["vendor"] = oui.vendor_for(entry["mac"]) or ""

    return {"ok": True, "error": None, "devices": list(devices.values())}


_PS_POSTURE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$mp = Get-MpComputerStatus | Select-Object AntivirusEnabled, RealTimeProtectionEnabled, AntivirusSignatureAge
$fw = Get-NetFirewallProfile | Select-Object Name, @{n='Enabled';e={$_.Enabled.ToString() -eq 'True'}}
$av = Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | Select-Object @{n='Name';e={$_.displayName}}, @{n='Enabled';e={([int]$_.productState -band 0x1000) -ne 0}}, @{n='UpToDate';e={([int]$_.productState -band 0x10) -eq 0}}
[pscustomobject]@{ defender = $mp; firewall = @($fw); antivirus = @($av) } | ConvertTo-Json -Depth 4 -Compress
"""

_PS_UPDATES = r"""
$ErrorActionPreference = 'Stop'
(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0').Updates.Count
"""

_PS_BITLOCKER = r"""
$ErrorActionPreference = 'SilentlyContinue'
$available = [bool](Get-Command Get-BitLockerVolume -ErrorAction SilentlyContinue)
$volumes = @()
$errorText = $null
if ($available) {
    try {
        $volumes = @(Get-BitLockerVolume -ErrorAction Stop | Select-Object `
            @{n='MountPoint';e={$_.MountPoint}}, `
            @{n='VolumeType';e={ if ($_.VolumeType) { $_.VolumeType.ToString() } else { '' } }}, `
            @{n='ProtectionStatus';e={ if ($_.ProtectionStatus) { $_.ProtectionStatus.ToString() } else { '' } }}, `
            @{n='EncryptionPercentage';e={$_.EncryptionPercentage}}, `
            @{n='EncryptionMethod';e={ if ($_.EncryptionMethod) { $_.EncryptionMethod.ToString() } else { '' } }})
    } catch {
        $errorText = $_.Exception.Message
    }
}
[pscustomobject]@{ available = $available; volumes = @($volumes); error = $errorText } | ConvertTo-Json -Depth 4 -Compress
"""

_PS_SHARES = r"""
$ErrorActionPreference = 'Stop'
try {
    $null = Get-Command Get-SmbShare -ErrorAction Stop
    $shares = @(Get-SmbShare -ErrorAction Stop | Where-Object { -not $_.Special } | Select-Object `
        @{n='Name';e={$_.Name}}, @{n='Path';e={$_.Path}}, @{n='Description';e={$_.Description}})
    [pscustomobject]@{ ok = $true; shares = @($shares); error = $null } | ConvertTo-Json -Depth 3 -Compress
} catch {
    [pscustomobject]@{ ok = $false; shares = @(); error = $_.Exception.Message } | ConvertTo-Json -Depth 3 -Compress
}
"""

_PS_RDP = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ts = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$rdp = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp'
$deny = $null
if ($ts -and $null -ne $ts.fDenyTSConnections) { $deny = [int]$ts.fDenyTSConnections }
$port = $null
if ($rdp -and $null -ne $rdp.PortNumber) { $port = [int]$rdp.PortNumber }
$nla = $null
if ($rdp -and $null -ne $rdp.UserAuthentication) { $nla = [bool]$rdp.UserAuthentication }
[pscustomobject]@{
    Deny = $deny
    Enabled = ($null -ne $deny -and $deny -eq 0)
    Nla = $nla
    Port = $port
} | ConvertTo-Json -Compress
"""

_PS_ADMINS = r"""
$ErrorActionPreference = 'Stop'
try {
    $group = Get-LocalGroup -SID 'S-1-5-32-544' -ErrorAction Stop
    $members = @($group | Get-LocalGroupMember -ErrorAction Stop | Select-Object `
        @{n='Name';e={$_.Name}}, `
        @{n='ObjectClass';e={ if ($_.ObjectClass) { $_.ObjectClass.ToString() } else { '' } }}, `
        @{n='PrincipalSource';e={ if ($_.PrincipalSource) { $_.PrincipalSource.ToString() } else { '' } }})
    $builtin = Get-LocalUser -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value.EndsWith('-500') } | Select-Object -First 1 `
        @{n='Name';e={$_.Name}}, @{n='Enabled';e={[bool]$_.Enabled}}
    [pscustomobject]@{ ok = $true; members = @($members); builtin_administrator = $builtin; error = $null } | ConvertTo-Json -Depth 4 -Compress
} catch {
    [pscustomobject]@{ ok = $false; members = @(); builtin_administrator = $null; error = $_.Exception.Message } | ConvertTo-Json -Depth 3 -Compress
}
"""

_PS_NETWORK = r"""
$ErrorActionPreference = 'SilentlyContinue'
$gateways = @(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -ne $null -or $_.IPv6DefaultGateway -ne $null } | ForEach-Object {
    [pscustomobject]@{
        Interface = $_.InterfaceAlias
        IPv4Gateway = $_.IPv4DefaultGateway.NextHop
        IPv6Gateway = $_.IPv6DefaultGateway.NextHop
        DNS = @($_.DNSServer | ForEach-Object { $_.ServerAddresses } | Where-Object { $_ })
    }
})
$wifiText = (& netsh wlan show interfaces 2>$null) -join "`n"
[pscustomobject]@{ gateways = @($gateways); wifi_text = $wifiText } | ConvertTo-Json -Depth 5 -Compress
"""

_PS_SOFTWARE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$paths = @(
    'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
$apps = @(Get-ItemProperty $paths | Where-Object { $_.DisplayName -and -not $_.SystemComponent } | Select-Object `
    @{n='Name';e={[string]$_.DisplayName}}, `
    @{n='Version';e={[string]$_.DisplayVersion}})
[pscustomobject]@{ apps = @($apps) } | ConvertTo-Json -Depth 3 -Compress
"""

_PS_AUTORUNS = r"""
$ErrorActionPreference = 'SilentlyContinue'
Get-CimInstance Win32_StartupCommand |
  Select-Object @{n='Name';e={$_.Name}}, @{n='Command';e={$_.Command}},
                @{n='Location';e={$_.Location}}, @{n='User';e={$_.User}} |
  ConvertTo-Json -Depth 3 -Compress
"""

_SUSPICIOUS_AUTORUN = re.compile(
    r"(\\temp\\|\\tmp\\|\\appdata\\local\\temp\\|\\downloads\\|\\public\\)",
    re.IGNORECASE,
)


def _run_powershell(script: str, timeout: int) -> str | None:
    script = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n" + script

    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    return completed.stdout.strip() if completed.returncode == 0 else None


def _clean_antivirus(items: list) -> list[dict]:
    """Normalise names and merge duplicate Security Center entries."""
    merged: dict[str, dict] = {}

    for item in items:
        if not isinstance(item, dict) or not item.get("Name"):
            continue

        name = re.sub(r"[\s\u00a0\u00ff]+", " ", str(item["Name"])).strip()
        entry = merged.setdefault(name, {"Name": name, "Enabled": False, "UpToDate": True})
        entry["Enabled"] = entry["Enabled"] or bool(item.get("Enabled"))
        entry["UpToDate"] = entry["UpToDate"] and item.get("UpToDate") is not False

    return list(merged.values())


def collect_autoruns() -> dict:
    """Windows startup entries from Run keys and the Startup folders (read-only)."""
    if not IS_WINDOWS:
        return {"ok": False, "supported": False,
                "error": "The autorun audit is available on Windows only.",
                "items": []}

    raw = _run_powershell(_PS_AUTORUNS, timeout=25)

    if not raw:
        return {"ok": False, "supported": True,
                "error": "Autorun list unavailable (try running as administrator).",
                "items": []}

    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"ok": False, "supported": True,
                "error": "Autorun list could not be parsed.", "items": []}

    if isinstance(parsed, dict):
        parsed = [parsed]

    items = []

    for entry in parsed or []:
        if not isinstance(entry, dict):
            continue

        name = str(entry.get("Name") or "").strip()
        command = str(entry.get("Command") or "").strip()
        location = str(entry.get("Location") or "").strip()
        user = str(entry.get("User") or "").strip()

        if not name and not command:
            continue

        digest = hashlib.sha1(
            f"{name}|{command}|{location}".encode("utf-8", "replace")
        ).hexdigest()[:16]
        items.append({
            "name": name or "(unnamed)",
            "command": command,
            "location": location,
            "user": user,
            "fingerprint": digest,
        })

    return {"ok": True, "supported": True, "error": None, "items": items}


def collect_posture() -> dict:
    """Windows security posture using fixed, read-only PowerShell queries."""
    if not IS_WINDOWS:
        return _unsupported_posture("Posture checks are available on Windows only.")

    scripts = {
        "core": (_PS_POSTURE, 30),
        "updates": (_PS_UPDATES, 60),
        "bitlocker": (_PS_BITLOCKER, 30),
        "shares": (_PS_SHARES, 20),
        "rdp": (_PS_RDP, 15),
        "admins": (_PS_ADMINS, 25),
        "network": (_PS_NETWORK, 25),
        "software": (_PS_SOFTWARE, 40),
    }
    raw: dict[str, str | None] = {}

    with ThreadPoolExecutor(max_workers=len(scripts)) as pool:
        futures = {
            key: pool.submit(_run_powershell, script, timeout)
            for key, (script, timeout) in scripts.items()
        }

        for key, future in futures.items():
            try:
                raw[key] = future.result()
            except Exception:
                raw[key] = None

    parsed = _load_json(raw.get("core"))
    parsed = parsed if isinstance(parsed, dict) else {}
    firewall = _as_list(parsed.get("firewall"))
    defender = parsed.get("defender")
    if isinstance(defender, list):
        defender = defender[0] if defender else None
    antivirus = _clean_antivirus(_as_list(parsed.get("antivirus")))

    updates_raw = raw.get("updates")
    pending = int(updates_raw) if updates_raw and updates_raw.isdigit() else None
    core_ok = bool(firewall or defender or antivirus)
    wifi = _clean_network(_load_json(raw.get("network")))

    if wifi["ok"]:
        router = _probe_router(wifi["gateways"], probe=_tcp_open)
    else:
        router = {"ok": False, "error": wifi["error"], "gateways": []}

    return {
        "ok": core_ok,
        "supported": True,
        "error": None if core_ok else "Posture data unavailable (try running as administrator).",
        "firewall": firewall,
        "defender": defender,
        "antivirus": antivirus,
        "pending_updates": pending,
        "bitlocker": _clean_bitlocker(_load_json(raw.get("bitlocker"))),
        "shares": _clean_shares(_load_json(raw.get("shares"))),
        "rdp": _clean_rdp(_load_json(raw.get("rdp"))),
        "admins": _clean_admins(_load_json(raw.get("admins"))),
        "wifi": wifi,
        "router": router,
        "software": _clean_software(_load_json(raw.get("software"))),
    }


# ------------------------------------------------------------------ findings


def _upsert_finding(conn, category, severity, title, detail, fingerprint, now) -> None:
    row = conn.execute(
        "SELECT id, status FROM security_findings WHERE fingerprint = ?",
        (fingerprint,),
    ).fetchone()

    if row is None:
        conn.execute(
            """
            INSERT INTO security_findings
                (category, severity, title, detail, fingerprint, status, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, 'open', ?, ?)
            """,
            (category, severity, title, detail, fingerprint, now, now),
        )
        return

    status = "open" if row["status"] == "resolved" else row["status"]
    conn.execute(
        """
        UPDATE security_findings
           SET severity = ?, title = ?, detail = ?, status = ?, last_seen = ?
         WHERE id = ?
        """,
        (severity, title, detail, status, now, row["id"]),
    )


def _resolve_missing(
    conn,
    category: str,
    active: set[str],
    prefixes: tuple[str, ...] | list[str] | None = None,
) -> None:
    rows = conn.execute(
        """
        SELECT id, fingerprint FROM security_findings
         WHERE category = ? AND status IN ('open', 'dismissed')
        """,
        (category,),
    ).fetchall()
    allowed = tuple(prefixes) if prefixes else None

    for row in rows:
        if allowed is not None and not row["fingerprint"].startswith(allowed):
            continue

        if row["fingerprint"] not in active:
            conn.execute(
                "UPDATE security_findings SET status = 'resolved' WHERE id = ?",
                (row["id"],),
            )


def _device_text(device: dict) -> tuple[str, str]:
    """Human title/detail for a device finding, using name and vendor if known."""
    hostname = (device.get("hostname") or "").strip()
    vendor = (device.get("vendor") or "").strip()
    ip = device["ip"]
    mac = device["mac"]

    if hostname:
        title = f"New device on network: {hostname} ({ip})"
    else:
        title = f"New device on network: {ip}"

    detail = f"MAC {mac}."

    if vendor == oui.PRIVATE_VENDOR:
        detail += (
            " The hardware address is locally administered, which usually means"
            " the device randomises its Wi-Fi MAC."
        )
    elif vendor:
        detail += f" Vendor: {vendor}"
        detail += "" if vendor.endswith((".", "!", "?")) else "."
    else:
        detail += " Vendor not found in the IEEE registry."

    detail += " Mark it trusted if you recognise it."
    return title, detail


def _apply_autoruns(conn, autoruns: dict, now: str) -> list[dict]:
    if not autoruns.get("ok"):
        return []

    baseline_empty = conn.execute(
        "SELECT COUNT(*) FROM security_autoruns"
    ).fetchone()[0] == 0
    known = {
        row["fingerprint"]
        for row in conn.execute("SELECT fingerprint FROM security_autoruns")
    }
    new_items: list[dict] = []
    active: set[str] = set()

    for item in autoruns["items"]:
        active.add(f"new_autorun:{item['fingerprint']}")

        if item["fingerprint"] in known:
            conn.execute(
                "UPDATE security_autoruns SET last_seen = ? WHERE fingerprint = ?",
                (now, item["fingerprint"]),
            )
            continue

        conn.execute(
            """
            INSERT INTO security_autoruns
                (fingerprint, name, command, location, user, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["fingerprint"], item["name"], item["command"],
                item["location"], item["user"], now, now,
            ),
        )

        if baseline_empty:
            continue

        new_items.append(item)
        suspicious = bool(_SUSPICIOUS_AUTORUN.search(item["command"]))
        detail = f"{item['name']} starts with Windows. Command: {item['command']}"
        if item["location"]:
            detail += f" Location: {item['location']}."
        if suspicious:
            detail += (
                " It runs from a temporary, download, or public folder, which "
                "is unusual for a legitimate startup entry."
            )

        _upsert_finding(
            conn, "new_autorun", "medium" if suspicious else "low",
            f"New startup entry: {item['name']}", detail[:500],
            f"new_autorun:{item['fingerprint']}", now,
        )

    _resolve_missing(conn, "new_autorun", active)
    return new_items


def _apply_scan(ports: dict, devices: dict, posture: dict, autoruns: dict) -> dict:
    """Persist baselines and findings. Returns what changed."""
    now = _now()
    new_ports: list[int] = []
    new_devices: list[dict] = []
    returned_devices: list[dict] = []
    ip_changes: list[dict] = []
    went_offline: list[str] = []

    with connection() as conn:
        # ---- listening ports
        if ports["ok"]:
            baseline_empty = conn.execute(
                "SELECT COUNT(*) FROM security_ports"
            ).fetchone()[0] == 0
            known = {row["port"] for row in conn.execute("SELECT port FROM security_ports")}
            profiles = posture.get("firewall") or []
            firewall_on = bool(profiles) and all(item.get("Enabled") for item in profiles)
            active: set[str] = set()
            remote_active: set[str] = set()

            for entry in ports["ports"]:
                port = entry["port"]

                if port in known:
                    conn.execute(
                        "UPDATE security_ports SET process = ?, last_seen = ? WHERE port = ?",
                        (entry["process"], now, port),
                    )
                else:
                    conn.execute(
                        "INSERT INTO security_ports (port, process, first_seen, last_seen) VALUES (?, ?, ?, ?)",
                        (port, entry["process"], now, now),
                    )
                    if not baseline_empty and entry["exposed"] and port < EPHEMERAL_PORT_START:
                        new_ports.append(port)
                        _upsert_finding(
                            conn, "new_port", "low",
                            f"New port listening: {port}",
                            f"{entry['process']} started listening on port {port} and is reachable from the network.",
                            f"new_port:{port}", now,
                        )

                risky = RISKY_PORTS.get(port)

                if entry["exposed"] and risky:
                    fingerprint = f"exposed_port:{port}"
                    active.add(fingerprint)
                    severity = risky[1]
                    note = "Close it or restrict it with the firewall if you do not need it."

                    if severity == "medium" and firewall_on:
                        severity = "low"
                        note = "Windows Firewall is on for all profiles, which normally blocks outside access."

                    _upsert_finding(
                        conn, "exposed_port", severity,
                        f"{risky[0]} listening on port {port}",
                        f"{entry['process']} accepts connections on all network interfaces. {note}",
                        fingerprint, now,
                    )

            for entry in ports["ports"]:
                tool = REMOTE_TOOLS.get(str(entry["process"]).lower())

                if tool and entry["exposed"]:
                    fingerprint = f"remote_tool:{tool}"
                    remote_active.add(fingerprint)
                    _upsert_finding(
                        conn, "remote_tool", "low",
                        f"Remote access tool listening: {tool} (port {entry['port']})",
                        f"{tool} accepts network connections. If you do not use it, quit or uninstall it. "
                        "If you do, make sure unattended access has a strong password and two-factor sign-in.",
                        fingerprint, now,
                    )

            _resolve_missing(conn, "exposed_port", active)
            _resolve_missing(conn, "remote_tool", remote_active)

        # ---- LAN devices
        if devices["ok"]:
            baseline_empty = conn.execute(
                "SELECT COUNT(*) FROM security_devices"
            ).fetchone()[0] == 0
            existing = {
                row["mac"]: row
                for row in conn.execute(
                    "SELECT mac, ip, trusted, present, label FROM security_devices"
                )
            }
            seen: set[str] = set()

            for device in devices["devices"]:
                hostname = device.get("hostname") or ""
                vendor = device.get("vendor") or ""
                seen.add(device["mac"])
                row = existing.get(device["mac"])

                if row:
                    changed_ip = bool(device["ip"]) and device["ip"] != row["ip"]
                    came_back = not bool(row["present"])
                    conn.execute(
                        """
                        UPDATE security_devices
                           SET ip = ?, last_seen = ?, present = 1,
                               hostname = COALESCE(NULLIF(?, ''), hostname),
                               vendor = COALESCE(NULLIF(?, ''), vendor)
                         WHERE mac = ?
                        """,
                        (device["ip"], now, hostname, vendor, device["mac"]),
                    )

                    name = row["label"] or hostname or device["mac"]

                    if came_back:
                        returned_devices.append({
                            **device, "trusted": bool(row["trusted"]),
                            "name": name,
                        })

                    if changed_ip:
                        ip_changes.append({
                            **device, "trusted": bool(row["trusted"]),
                            "name": name, "previous_ip": row["ip"],
                        })

                    # Keep the open finding's description current as names arrive.
                    if not row["trusted"]:
                        title, detail = _device_text(device)
                        _upsert_finding(
                            conn, "new_device", "medium", title, detail,
                            f"new_device:{device['mac']}", now,
                        )

                    continue

                conn.execute(
                    """
                    INSERT INTO security_devices
                        (mac, ip, hostname, vendor, trusted, present, first_seen, last_seen)
                    VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        device["mac"], device["ip"], hostname, vendor,
                        1 if baseline_empty else 0, now, now,
                    ),
                )

                if not baseline_empty:
                    new_devices.append(device)
                    title, detail = _device_text(device)
                    _upsert_finding(
                        conn, "new_device", "medium", title, detail,
                        f"new_device:{device['mac']}", now,
                    )

            for mac, row in existing.items():
                if mac not in seen and row["present"]:
                    conn.execute(
                        "UPDATE security_devices SET present = 0 WHERE mac = ?",
                        (mac,),
                    )
                    went_offline.append(mac)

        # ---- startup entries
        new_autoruns = _apply_autoruns(conn, autoruns, now)

        # ---- posture
        if posture.get("ok"):
            active = set()

            for severity, title, detail, fingerprint in _posture_findings(posture):
                active.add(fingerprint)
                _upsert_finding(conn, "posture", severity, title, detail, fingerprint, now)

            _resolve_missing(
                conn, "posture", active, prefixes=_posture_resolvable(posture)
            )

    return {
        "new_ports": new_ports,
        "new_devices": new_devices,
        "new_autoruns": new_autoruns,
        "returned_devices": returned_devices,
        "ip_changes": ip_changes,
        "went_offline": went_offline,
    }


def list_findings(status: str = "open") -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM security_findings WHERE status = ?", (status,)
        ).fetchall()

    items = [dict(row) for row in rows]
    items.sort(key=lambda item: (SEVERITY_ORDER[item["severity"]], item["last_seen"]))
    return items


def update_finding(finding_id: int, status: str) -> dict | None:
    with connection() as conn:
        cursor = conn.execute(
            "UPDATE security_findings SET status = ? WHERE id = ?", (status, finding_id)
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM security_findings WHERE id = ?", (finding_id,)
        ).fetchone()
    return dict(row)


MAX_DEVICE_TAGS = 8


def _normalize_tags(value) -> str | None:
    """Store tags as a lowercase, deduplicated comma list."""
    if value is None:
        return None

    raw = value.split(",") if isinstance(value, str) else list(value)
    tags = []

    for item in raw:
        tag = " ".join(str(item).strip().lower().split())[:24]

        if tag and tag not in tags:
            tags.append(tag)

        if len(tags) >= MAX_DEVICE_TAGS:
            break

    return ",".join(tags)


def _as_device(row) -> dict:
    item = dict(row)
    item["trusted"] = bool(item["trusted"])
    item["present"] = bool(item["present"])
    item["tags"] = [tag for tag in (item.get("tags") or "").split(",") if tag]
    return item


def list_devices() -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM security_devices ORDER BY trusted ASC, last_seen DESC"
        ).fetchall()
    return [_as_device(row) for row in rows]


def update_device(
    mac: str,
    trusted: bool | None,
    label: str | None,
    note: str | None = None,
    tags=None,
) -> dict | None:
    mac = mac.lower()

    with connection() as conn:
        row = conn.execute("SELECT * FROM security_devices WHERE mac = ?", (mac,)).fetchone()

        if row is None:
            return None

        if trusted is not None:
            conn.execute(
                "UPDATE security_devices SET trusted = ? WHERE mac = ?",
                (1 if trusted else 0, mac),
            )

            if trusted:
                conn.execute(
                    """
                    UPDATE security_findings SET status = 'resolved'
                     WHERE fingerprint = ? AND status IN ('open', 'dismissed')
                    """,
                    (f"new_device:{mac}",),
                )

        if label is not None:
            conn.execute(
                "UPDATE security_devices SET label = ? WHERE mac = ?",
                (label.strip(), mac),
            )

        if note is not None:
            conn.execute(
                "UPDATE security_devices SET note = ? WHERE mac = ?",
                (note.strip()[:500], mac),
            )

        normalized_tags = _normalize_tags(tags)

        if normalized_tags is not None:
            conn.execute(
                "UPDATE security_devices SET tags = ? WHERE mac = ?",
                (normalized_tags, mac),
            )

        row = conn.execute("SELECT * FROM security_devices WHERE mac = ?", (mac,)).fetchone()

    return _as_device(row)


def overview() -> dict:
    with connection() as conn:
        counts = {name: 0 for name in SEVERITIES}

        for row in conn.execute(
            "SELECT severity, COUNT(*) AS n FROM security_findings WHERE status = 'open' GROUP BY severity"
        ):
            counts[row["severity"]] = row["n"]

        devices = conn.execute("SELECT COUNT(*) FROM security_devices").fetchone()[0]
        untrusted = conn.execute(
            "SELECT COUNT(*) FROM security_devices WHERE trusted = 0"
        ).fetchone()[0]
        autoruns = conn.execute("SELECT COUNT(*) FROM security_autoruns").fetchone()[0]
        last = conn.execute(
            "SELECT * FROM security_runs WHERE kind = 'quick_scan' AND status = 'ok' ORDER BY id DESC LIMIT 1"
        ).fetchone()

    return {
        "open_counts": counts,
        "open_total": sum(counts.values()),
        "device_count": devices,
        "untrusted_devices": untrusted,
        "autorun_count": autoruns,
        "last_scan": _run_dict(last) if last else None,
        "latest": _latest or _load_snapshot(),
        "platform_supported": IS_WINDOWS,
    }


# ---------------------------------------------------------------------- scans


async def run_quick_scan() -> dict:
    run_id = await asyncio.to_thread(_start_run, "quick_scan", "localhost")

    try:
        ports, devices, posture, autoruns = await asyncio.gather(
            asyncio.to_thread(collect_ports),
            asyncio.to_thread(collect_devices),
            asyncio.to_thread(collect_posture),
            asyncio.to_thread(collect_autoruns),
        )
        changes = await asyncio.to_thread(
            _apply_scan, ports, devices, posture, autoruns
        )
    except Exception as error:
        await asyncio.to_thread(_finish_run, run_id, "error", "", str(error))
        raise

    _latest.clear()
    _latest.update({
        "ports": ports,
        "devices": devices,
        "posture": posture,
        "autoruns": autoruns,
        "scanned_at": _now(),
    })
    await asyncio.to_thread(_save_snapshot, dict(_latest))

    new_autoruns = changes.get("new_autoruns") or []
    returned = [d for d in changes.get("returned_devices") or [] if d.get("trusted")]
    moved = [d for d in changes.get("ip_changes") or [] if d.get("trusted")]
    summary = (
        f"{len(ports['ports'])} listening ports, {len(devices['devices'])} neighbours, "
        f"{len(autoruns.get('items') or [])} startup entries, "
        f"{len(changes['new_ports'])} new port(s), {len(changes['new_devices'])} new device(s), "
        f"{len(new_autoruns)} new startup entry(ies)"
    )

    # Persist a compact, structured diff so the UI and later scans can show
    # exactly what changed since the previous scan, not just aggregate counts.
    diff = {
        "new_ports": list(changes.get("new_ports") or []),
        "new_devices": [
            {
                "mac": item.get("mac"),
                "ip": item.get("ip"),
                "hostname": item.get("hostname") or "",
                "vendor": item.get("vendor") or "",
                "name": (
                    item.get("name")
                    or item.get("hostname")
                    or item.get("mac")
                    or item.get("ip")
                ),
            }
            for item in changes.get("new_devices") or []
        ],
        "new_autoruns": [
            {
                "name": item.get("name"),
                "location": item.get("location") or "",
                "fingerprint": item.get("fingerprint"),
            }
            for item in new_autoruns
        ],
        "returned_devices": [
            {
                "mac": item.get("mac"),
                "ip": item.get("ip"),
                "name": item.get("name") or item.get("hostname") or item.get("mac"),
            }
            for item in returned
        ],
        "ip_changes": [
            {
                "mac": item.get("mac"),
                "name": item.get("name") or item.get("hostname") or item.get("mac"),
                "previous_ip": item.get("previous_ip"),
                "ip": item.get("ip"),
            }
            for item in moved
        ],
        "went_offline": list(changes.get("went_offline") or []),
    }
    diff["changed"] = bool(
        diff["new_ports"]
        or diff["new_devices"]
        or diff["new_autoruns"]
        or diff["returned_devices"]
        or diff["ip_changes"]
        or diff["went_offline"]
    )

    await asyncio.to_thread(_finish_run, run_id, "ok", summary, "", diff)

    parts = []

    if changes["new_devices"]:
        parts.append(f"{len(changes['new_devices'])} new device(s)")
    if changes["new_ports"]:
        parts.append(f"{len(changes['new_ports'])} new port(s)")
    if new_autoruns:
        parts.append(f"{len(new_autoruns)} new startup entry(ies)")
    if returned:
        names = ", ".join(item.get("name") or item["mac"] for item in returned[:3])
        parts.append(f"trusted back online: {names}")
    if moved:
        names = ", ".join(
            f"{item.get('name') or item['mac']} {item['previous_ip']} -> {item['ip']}"
            for item in moved[:3]
        )
        parts.append(f"IP changed: {names}")

    if parts:
        await asyncio.to_thread(
            notifications.notify,
            "Security scan: review needed",
            "; ".join(parts)[:200],
            "security",
            "warning",
        )

    new_devices = changes.get("new_devices") or []

    if new_devices:
        names = ", ".join(
            (item.get("name") or item.get("hostname") or item.get("mac") or "unknown")
            for item in new_devices[:5]
        )
        await alerts.fire_event(
            "new_lan_device",
            f"{len(new_devices)} new LAN device(s): {names}"[:220],
            len(new_devices),
        )

    return {"changes": changes, "diff": diff, "summary": summary}


def parse_scan_target(target: str) -> list[ipaddress.IPv4Address]:
    """Validate a scan target. Raises ValueError with a user-facing reason."""
    text = target.strip()

    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise ValueError("Target must be an IP address or CIDR range such as 192.168.1.0/24. Hostnames are not accepted.")

    if network.version != 4:
        raise ValueError("Only IPv4 targets are supported.")

    if network.num_addresses > MAX_SCAN_HOSTS:
        raise ValueError("Range too large. The largest allowed range is a /24 (256 addresses).")

    first, last = network.network_address, network.broadcast_address

    for edge in (first, last):
        if not edge.is_private or edge.is_multicast or edge.is_unspecified:
            raise ValueError("Only private network addresses can be scanned (10.x, 172.16-31.x, 192.168.x, or this machine).")

    return list(network.hosts()) or list(network)


async def _probe(host: str, port: int, semaphore: asyncio.Semaphore) -> bool:
    async with semaphore:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=SCAN_TIMEOUT
            )
        except (asyncio.TimeoutError, OSError):
            return False

        writer.close()

        try:
            await writer.wait_closed()
        except OSError:
            pass

        return True


async def run_port_scan(target: str, authorized: bool) -> dict:
    run_id = await asyncio.to_thread(_start_run, "port_scan", target.strip()[:64])

    try:
        if not authorized:
            raise ValueError("Confirm that you own or are authorized to scan this network.")

        hosts = parse_scan_target(target)
    except ValueError as error:
        await asyncio.to_thread(_finish_run, run_id, "rejected", "", str(error))
        raise

    semaphore = asyncio.Semaphore(SCAN_CONCURRENCY)
    jobs = [(str(host), port) for host in hosts for port in SCAN_PORTS]

    try:
        results = await asyncio.gather(*(_probe(host, port, semaphore) for host, port in jobs))
    except Exception as error:
        await asyncio.to_thread(_finish_run, run_id, "error", "", str(error))
        raise

    open_ports: dict[str, list[int]] = {}

    for (host, port), is_open in zip(jobs, results):
        if is_open:
            open_ports.setdefault(host, []).append(port)

    hosts_out = [
        {
            "host": host,
            "ports": [
                {"port": port, "service": RISKY_PORTS[port][0] if port in RISKY_PORTS else None,
                 "risky": port in RISKY_PORTS}
                for port in sorted(ports)
            ],
        }
        for host, ports in sorted(open_ports.items(), key=lambda item: ipaddress.ip_address(item[0]))
    ]

    def record_findings() -> None:
        now = _now()

        with connection() as conn:
            for item in hosts_out:
                for port in item["ports"]:
                    risky = RISKY_PORTS.get(port["port"])

                    if risky and risky[1] == "high":
                        _upsert_finding(
                            conn, "lan_exposure", "high",
                            f"{risky[0]} open on {item['host']}:{port['port']}",
                            "Found by an authorized scan of your own network.",
                            f"lan:{item['host']}:{port['port']}", now,
                        )

    await asyncio.to_thread(record_findings)

    summary = (
        f"{len(hosts)} host(s) scanned on {len(SCAN_PORTS)} ports, "
        f"{len(hosts_out)} with open ports"
    )
    await asyncio.to_thread(_finish_run, run_id, "ok", summary)

    return {
        "target": target.strip(),
        "hosts_scanned": len(hosts),
        "ports_checked": len(SCAN_PORTS),
        "hosts": hosts_out,
        "summary": summary,
    }
