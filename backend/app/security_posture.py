"""Windows security posture parsing and rules.

Extracted from security.py. Pure parsing/cleaning helpers and posture finding
rules live here; collection (PowerShell/subprocess side effects) stays in
security.py so existing monkeypatch points keep working.
"""

import ipaddress
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor

SEVERITIES = ("high", "medium", "low", "info")

SIGNATURE_MAX_AGE_DAYS = 7
ROUTER_PROBE_PORTS = (23, 80, 443)
ROUTER_PORT_SERVICES = {23: "Telnet", 80: "HTTP admin", 443: "HTTPS admin"}
ROUTER_PROBE_TIMEOUT = 0.5
ROUTER_PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)



_EOL_SOFTWARE_RULES = (
    (
        re.compile(r"^internet explorer\b", re.IGNORECASE),
        "Internet Explorer is end-of-life and no longer receives security fixes.",
    ),
    (
        re.compile(r"^adobe flash\b", re.IGNORECASE),
        "Adobe Flash Player is end-of-life and no longer receives security fixes.",
    ),
    (
        re.compile(r"^microsoft silverlight\b", re.IGNORECASE),
        "Microsoft Silverlight is end-of-life and no longer receives security fixes.",
    ),
    (
        re.compile(r"^python 2(?:\.|$)", re.IGNORECASE),
        "Python 2 is end-of-life and no longer receives security fixes.",
    ),
)

# Conservative minimum versions for common consumer software. These flag
# clearly old installs without needing an internet connection or an update
# catalog; current releases should never match.
_OUTDATED_SOFTWARE_RULES = (
    (re.compile(r"^google chrome$", re.IGNORECASE), (120,), "medium"),
    (re.compile(r"^mozilla firefox\b", re.IGNORECASE), (115,), "medium"),
    (re.compile(r"^microsoft edge$", re.IGNORECASE), (120,), "medium"),
    (re.compile(r"^brave$", re.IGNORECASE), (1, 60), "low"),
    (re.compile(r"^7-zip\b", re.IGNORECASE), (23,), "low"),
    (re.compile(r"^winrar\b", re.IGNORECASE), (6,), "low"),
    (re.compile(r"^vlc media player\b", re.IGNORECASE), (3,), "low"),
    (re.compile(r"^adobe acrobat\b", re.IGNORECASE), (23,), "low"),
    (re.compile(r"^teamviewer\b", re.IGNORECASE), (15,), "low"),
    (re.compile(r"^anydesk\b", re.IGNORECASE), (7,), "low"),
    (re.compile(r"^putty\b", re.IGNORECASE), (0, 78), "low"),
    (re.compile(r"^filezilla\b", re.IGNORECASE), (3, 60), "low"),
    (re.compile(r"^notepad\+\+", re.IGNORECASE), (8, 5), "low"),
    (re.compile(r"^zoom$", re.IGNORECASE), (5, 10), "low"),
)
_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")
_WIFI_FIELDS = {
    "name": "Name",
    "state": "State",
    "ssid": "SSID",
    "authentication": "Authentication",
    "cipher": "Cipher",
    "signal": "Signal",
}



def _load_json(raw: str | None):
    if not raw:
        return None

    try:
        return json.loads(raw)
    except ValueError:
        return None


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _clean_bitlocker(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {
            "ok": False,
            "available": False,
            "error": "BitLocker status unavailable.",
            "volumes": [],
        }

    volumes = []

    for item in _as_list(parsed.get("volumes")):
        if not isinstance(item, dict):
            continue

        mount = str(item.get("MountPoint") or "").strip()

        if not mount:
            continue

        try:
            percent = int(item.get("EncryptionPercentage"))
        except (TypeError, ValueError):
            percent = None

        volumes.append({
            "MountPoint": mount,
            "VolumeType": str(item.get("VolumeType") or ""),
            "ProtectionStatus": str(item.get("ProtectionStatus") or ""),
            "EncryptionPercentage": percent,
            "EncryptionMethod": str(item.get("EncryptionMethod") or ""),
        })

    available = bool(parsed.get("available"))
    error = parsed.get("error")

    if not available:
        error = error or "BitLocker cmdlets are not available on this Windows edition."

    error = str(error).strip() if error else None
    return {
        "ok": available and not error,
        "available": available,
        "error": error,
        "volumes": [] if error else volumes,
    }


def _clean_shares(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {"ok": False, "items": [], "error": "Share list unavailable."}

    error = str(parsed.get("error") or "").strip() or None

    if parsed.get("ok") is False or error:
        return {
            "ok": False,
            "items": [],
            "error": error or "Share list unavailable.",
        }

    items = []

    for item in _as_list(parsed.get("shares")):
        if not isinstance(item, dict):
            continue

        name = str(item.get("Name") or "").strip()

        if not name:
            continue

        items.append({
            "Name": name,
            "Path": str(item.get("Path") or "").strip(),
            "Description": str(item.get("Description") or "").strip(),
        })

    return {"ok": True, "items": items, "error": None}


def _clean_rdp(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {"ok": False, "enabled": None, "nla": None, "port": None}

    deny = parsed.get("Deny")
    enabled = None if deny is None else bool(deny == 0 or str(deny) == "0")

    try:
        port = int(parsed.get("Port")) if parsed.get("Port") is not None else None
    except (TypeError, ValueError):
        port = None

    nla = parsed.get("Nla")
    return {
        "ok": enabled is not None,
        "enabled": enabled,
        "nla": bool(nla) if nla is not None else None,
        "port": port,
    }


def _clean_admins(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {
            "ok": False,
            "members": [],
            "builtin_administrator": None,
            "error": "Administrator list unavailable.",
        }

    error = str(parsed.get("error") or "").strip() or None

    if parsed.get("ok") is False or error:
        return {
            "ok": False,
            "members": [],
            "builtin_administrator": None,
            "error": error or "Administrator list unavailable.",
        }

    members = []
    seen: set[str] = set()

    for item in _as_list(parsed.get("members")):
        if not isinstance(item, dict):
            continue

        name = str(item.get("Name") or "").strip()

        if not name or name.lower() in seen:
            continue

        seen.add(name.lower())
        members.append({
            "Name": name,
            "ObjectClass": str(item.get("ObjectClass") or ""),
            "PrincipalSource": str(item.get("PrincipalSource") or ""),
        })

    builtin = parsed.get("builtin_administrator")

    if isinstance(builtin, dict) and builtin.get("Name"):
        builtin = {
            "Name": str(builtin.get("Name")),
            "Enabled": bool(builtin.get("Enabled")),
        }
    else:
        builtin = None

    return {
        "ok": True,
        "members": sorted(members, key=lambda item: item["Name"].lower()),
        "builtin_administrator": builtin,
        "error": None,
    }


def _parse_wifi(text: str | None) -> list[dict]:
    """Parse `netsh wlan show interfaces` blocks into dictionaries."""
    items: list[dict] = []
    current: dict | None = None

    for line in str(text or "").splitlines():
        key, separator, value = line.partition(":")

        if not separator:
            continue

        key = key.strip().lower()
        value = value.strip()

        if key == "name":
            if current and (current.get("Name") or current.get("State")):
                items.append(current)
            current = {}

        if current is None:
            continue

        field = _WIFI_FIELDS.get(key)

        if field and value and not current.get(field):
            current[field] = value

    if current and (current.get("Name") or current.get("State")):
        items.append(current)

    return items


def _clean_gateways(value) -> list[dict]:
    gateways = []

    for item in _as_list(value):
        if not isinstance(item, dict):
            continue

        dns = _as_list(item.get("DNS"))
        gateways.append({
            "Interface": str(item.get("Interface") or ""),
            "IPv4Gateway": item.get("IPv4Gateway") or None,
            "IPv6Gateway": item.get("IPv6Gateway") or None,
            "DNS": [str(server) for server in dns if server],
        })

    return gateways


def _clean_network(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {
            "ok": False,
            "interfaces": [],
            "gateways": [],
            "error": "Network information unavailable.",
        }

    return {
        "ok": True,
        "interfaces": _parse_wifi(parsed.get("wifi_text") or ""),
        "gateways": _clean_gateways(parsed.get("gateways")),
        "error": None,
    }


def _tcp_open(host: str, port: int, timeout: float = ROUTER_PROBE_TIMEOUT) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_router(gateways, probe=None) -> dict:
    """Check a few admin ports on this PC's default gateway.

    Only private IPv4 default gateways are considered, the fixed port list is
    tiny, and only a TCP connection is opened: no bytes are sent and no login
    is attempted.
    """
    probe = probe or _tcp_open
    targets: list[str] = []

    for gateway in gateways or []:
        if not isinstance(gateway, dict):
            continue

        address = str(gateway.get("IPv4Gateway") or "").strip()

        if not address or address in targets:
            continue

        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue

        if ip.version != 4 or not any(
            ip in network for network in ROUTER_PRIVATE_NETWORKS
        ):
            continue

        targets.append(address)

    if not targets:
        return {"ok": True, "error": None, "gateways": []}

    jobs = [(target, port) for target in targets for port in ROUTER_PROBE_PORTS]
    open_by_target = {target: set() for target in targets}

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [
            (target, port, pool.submit(probe, target, port))
            for target, port in jobs
        ]

        for target, port, future in futures:
            try:
                is_open = bool(future.result())
            except Exception:
                is_open = False

            if is_open:
                open_by_target[target].add(port)

    return {
        "ok": True,
        "error": None,
        "gateways": [
            {
                "Address": target,
                "OpenPorts": sorted(open_by_target[target]),
                "Ports": [
                    {
                        "Port": port,
                        "Service": ROUTER_PORT_SERVICES[port],
                        "Open": port in open_by_target[target],
                    }
                    for port in ROUTER_PROBE_PORTS
                ],
            }
            for target in targets
        ],
    }


def _version_tuple(value: str | None) -> tuple[int, ...]:
    match = _VERSION_RE.search(str(value or ""))
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def _older_than(version: tuple[int, ...], minimum: tuple[int, ...]) -> bool:
    if not version:
        return False

    size = max(len(version), len(minimum))
    padded_version = version + (0,) * (size - len(version))
    padded_minimum = minimum + (0,) * (size - len(minimum))
    return padded_version < padded_minimum


def _flag_outdated_software(apps: list[dict]) -> list[dict]:
    flagged: list[dict] = []

    for app in apps:
        name = str(app.get("Name") or "").strip()
        version = str(app.get("Version") or "").strip()

        if not name:
            continue

        reason = None
        severity = "low"

        for pattern, message in _EOL_SOFTWARE_RULES:
            if pattern.search(name):
                reason, severity = message, "medium"
                break

        if reason is None:
            parsed = _version_tuple(version)

            for pattern, minimum, level in _OUTDATED_SOFTWARE_RULES:
                if pattern.search(name) and _older_than(parsed, minimum):
                    minimum_text = ".".join(str(part) for part in minimum)
                    reason = (
                        f"Installed version {version or 'unknown'} is older than "
                        f"{minimum_text}."
                    )
                    severity = level
                    break

        if reason:
            flagged.append({
                "Name": name,
                "Version": version or "unknown",
                "Reason": reason,
                "Severity": severity,
            })

    return sorted(flagged, key=lambda item: item["Name"].lower())


def _clean_software(parsed) -> dict:
    if not isinstance(parsed, dict):
        return {"ok": False, "installed_count": None, "outdated": []}

    unique: dict[str, dict] = {}

    for item in _as_list(parsed.get("apps")):
        if not isinstance(item, dict):
            continue

        name = " ".join(str(item.get("Name") or "").split())

        if not name:
            continue

        unique.setdefault(
            name.lower(),
            {"Name": name, "Version": str(item.get("Version") or "").strip()},
        )

    installed = list(unique.values())
    return {
        "ok": True,
        "installed_count": len(installed),
        "outdated": _flag_outdated_software(installed),
    }


def _unsupported_posture(error: str) -> dict:
    return {
        "ok": False,
        "supported": False,
        "error": error,
        "firewall": [],
        "defender": None,
        "antivirus": [],
        "pending_updates": None,
        "bitlocker": {"ok": False, "available": False, "error": error, "volumes": []},
        "shares": {"ok": False, "items": [], "error": error},
        "rdp": {"ok": False, "enabled": None, "nla": None, "port": None},
        "admins": {
            "ok": False,
            "members": [],
            "builtin_administrator": None,
            "error": error,
        },
        "wifi": {"ok": False, "interfaces": [], "gateways": [], "error": error},
        "router": {"ok": False, "error": error, "gateways": []},
        "software": {"ok": False, "installed_count": None, "outdated": []},
    }


def _posture_findings(posture: dict) -> list[tuple]:
    findings = []

    for profile in posture.get("firewall") or []:
        if not profile.get("Enabled"):
            name = profile.get("Name", "Unknown")
            findings.append((
                "high", f"Firewall disabled: {name} profile",
                f"The Windows Firewall {name} profile is turned off.",
                f"posture:firewall:{name}",
            ))

    defender = posture.get("defender")
    products = posture.get("antivirus") or []
    active = [item for item in products if item.get("Enabled")]
    third_party = [
        item for item in active
        if "defender" not in str(item.get("Name", "")).lower()
    ]

    if third_party:
        for item in third_party:
            if item.get("UpToDate") is False:
                findings.append((
                    "medium", f"{item.get('Name')} definitions are out of date",
                    "Windows Security Center reports this antivirus is not up to date.",
                    "posture:signatures",
                ))
    elif defender and defender.get("AntivirusEnabled") and defender.get("RealTimeProtectionEnabled"):
        age = defender.get("AntivirusSignatureAge")

        # Windows reports 65535 when the age is unknown.
        if isinstance(age, int) and SIGNATURE_MAX_AGE_DAYS < age < 65535:
            findings.append((
                "medium", "Antivirus definitions are out of date",
                f"Signatures are {age} days old.", "posture:signatures",
            ))
    elif defender or products:
        findings.append((
            "high", "No active antivirus detected",
            "Neither Microsoft Defender nor another registered antivirus reports real-time protection.",
            "posture:antivirus",
        ))

    pending = posture.get("pending_updates")

    if isinstance(pending, int) and pending > 0:
        findings.append((
            "low", f"{pending} Windows update(s) pending",
            "Install pending updates to receive security fixes.", "posture:updates",
        ))

    bitlocker = posture.get("bitlocker") or {}

    if bitlocker.get("ok"):
        for volume in bitlocker.get("volumes") or []:
            mount = str(volume.get("MountPoint") or "").strip()
            status = str(volume.get("ProtectionStatus") or "").strip()

            if not mount or status.lower() == "on":
                continue

            kind = volume.get("VolumeType") or "volume"
            findings.append((
                "medium",
                f"BitLocker is not protecting {mount}",
                f"Drive {mount} ({kind}) has BitLocker status "
                f"'{status or 'unknown'}'. Turn on device encryption or "
                "BitLocker in Windows Settings.",
                f"posture:bitlocker:{mount.lower()}",
            ))

    rdp = posture.get("rdp") or {}

    if rdp.get("ok") and rdp.get("enabled"):
        port = rdp.get("port") or 3389
        findings.append((
            "medium", "Remote Desktop is enabled",
            f"Remote Desktop (RDP) accepts connections on port {port}. "
            "Disable it in Windows Settings if you do not use it.",
            "posture:rdp",
        ))

    shares = posture.get("shares") or {}

    if shares.get("ok"):
        for share in shares.get("items") or []:
            name = str(share.get("Name") or "").strip()

            if not name:
                continue

            path = share.get("Path") or "unknown path"
            detail = (
                f"Shared folder '{name}' ({path}) is reachable over SMB "
                "from the network."
            )
            description = share.get("Description") or ""

            if description:
                detail += f" {description}"

            findings.append((
                "low", f"Network share open: {name}", detail,
                f"posture:share:{name.lower()}",
            ))

    admins = posture.get("admins") or {}
    builtin = admins.get("builtin_administrator")

    if admins.get("ok") and builtin and builtin.get("Enabled"):
        findings.append((
            "medium", "Built-in Administrator account is enabled",
            "The built-in Administrator account is active. Disable it unless "
            "you need it for recovery.",
            "posture:admin:builtin",
        ))

    wifi = posture.get("wifi") or {}

    if wifi.get("ok"):
        for interface in wifi.get("interfaces") or []:
            if str(interface.get("State") or "").lower() != "connected":
                continue

            ssid = interface.get("SSID") or interface.get("Name") or "Wi-Fi"
            authentication = str(interface.get("Authentication") or "")
            cipher = str(interface.get("Cipher") or "")
            auth_lower = authentication.lower()
            cipher_lower = cipher.lower()
            severity = None

            if auth_lower in ("open", "wep") or "open" in auth_lower or "wep" in auth_lower:
                severity = "high"
            elif auth_lower == "wpa-personal" or "tkip" in cipher_lower:
                severity = "medium"

            if severity:
                description = authentication or "unknown authentication"

                if cipher:
                    description += f" with {cipher}"

                findings.append((
                    severity, f"Weak Wi-Fi security on '{ssid}'",
                    f"Connection uses {description}. Use WPA2 or WPA3.",
                    f"posture:wifi:{str(interface.get('Name') or ssid).lower()}",
                ))

    router = posture.get("router") or {}

    if router.get("ok"):
        for gateway in router.get("gateways") or []:
            address = str(gateway.get("Address") or "").strip()

            if not address:
                continue

            for port in gateway.get("OpenPorts") or []:
                if port == 23:
                    findings.append((
                        "high", f"Router Telnet admin port is open on {address}",
                        "The router on your default gateway accepts Telnet (port 23) "
                        "connections, which send credentials unencrypted. Disable "
                        "remote/Telnet administration on the router.",
                        f"posture:router:{address}:23",
                    ))
                elif port == 80:
                    findings.append((
                        "low", f"Router HTTP admin page is open on {address}",
                        "The router on your default gateway serves its admin page "
                        "over unencrypted HTTP (port 80). Prefer HTTPS and change "
                        "the default admin password.",
                        f"posture:router:{address}:80",
                    ))

    software = posture.get("software") or {}

    if software.get("ok"):
        for item in software.get("outdated") or []:
            name = str(item.get("Name") or "").strip()

            if not name:
                continue

            version = str(item.get("Version") or "unknown")
            reason = str(item.get("Reason") or "This version is old.")
            severity = item.get("Severity")
            severity = severity if severity in SEVERITIES else "low"
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "app"
            findings.append((
                severity, f"Outdated software: {name} {version}",
                f"{reason} Update it from the vendor's website or Microsoft Store.",
                f"posture:outdated:{slug}",
            ))

    return findings


def _posture_resolvable(posture: dict) -> list[str]:
    """Fingerprint prefixes whose check actually ran in this scan.

    A check that was unavailable (for example BitLocker without elevation) must
    not resolve earlier findings just because its data is missing.
    """
    prefixes = ["posture:firewall"]
    defender = posture.get("defender")
    products = posture.get("antivirus") or []

    if defender or products:
        prefixes += ["posture:antivirus", "posture:signatures"]

    if isinstance(posture.get("pending_updates"), int):
        prefixes.append("posture:updates")

    if (posture.get("bitlocker") or {}).get("ok"):
        prefixes.append("posture:bitlocker")

    rdp = posture.get("rdp") or {}

    if rdp.get("ok") and rdp.get("enabled") is not None:
        prefixes.append("posture:rdp")

    if (posture.get("shares") or {}).get("ok"):
        prefixes.append("posture:share")

    if (posture.get("admins") or {}).get("ok"):
        prefixes.append("posture:admin")

    if (posture.get("wifi") or {}).get("ok"):
        prefixes.append("posture:wifi")

    if (posture.get("router") or {}).get("ok"):
        prefixes.append("posture:router")

    if (posture.get("software") or {}).get("ok"):
        prefixes.append("posture:outdated")

    return prefixes
