"""Windows posture expansion: BitLocker, shares, RDP, admins, Wi-Fi, software."""

import json

from app import db, security


def _posture(**overrides):
    posture = {
        "ok": True,
        "supported": True,
        "error": None,
        "firewall": [{"Name": "Domain", "Enabled": True}],
        "defender": {
            "AntivirusEnabled": True,
            "RealTimeProtectionEnabled": True,
            "AntivirusSignatureAge": 1,
        },
        "antivirus": [],
        "pending_updates": 0,
        "bitlocker": {
            "ok": True,
            "available": True,
            "error": None,
            "volumes": [
                {
                    "MountPoint": "C:",
                    "VolumeType": "OperatingSystem",
                    "ProtectionStatus": "On",
                    "EncryptionPercentage": 100,
                    "EncryptionMethod": "XtsAes256",
                }
            ],
        },
        "shares": {"ok": True, "items": []},
        "rdp": {"ok": True, "enabled": False, "nla": True, "port": 3389},
        "admins": {
            "ok": True,
            "members": [
                {
                    "Name": "PC\\User",
                    "ObjectClass": "User",
                    "PrincipalSource": "Local",
                }
            ],
            "builtin_administrator": {"Name": "Administrator", "Enabled": False},
        },
        "wifi": {
            "ok": True,
            "interfaces": [
                {
                    "Name": "Wi-Fi",
                    "State": "connected",
                    "SSID": "HomeNet",
                    "Authentication": "WPA2-Personal",
                    "Cipher": "CCMP",
                }
            ],
            "gateways": [
                {
                    "Interface": "Wi-Fi",
                    "IPv4Gateway": "192.168.1.1",
                    "IPv6Gateway": None,
                    "DNS": ["1.1.1.1"],
                }
            ],
        },
        "software": {"ok": True, "installed_count": 3, "outdated": []},
    }
    posture.update(overrides)
    return posture


def test_healthy_posture_has_no_findings():
    assert security._posture_findings(_posture()) == []


def test_posture_flags_new_hardening_checks():
    posture = _posture(
        bitlocker={
            "ok": True,
            "available": True,
            "error": None,
            "volumes": [
                {
                    "MountPoint": "C:",
                    "VolumeType": "OperatingSystem",
                    "ProtectionStatus": "FullyDecrypted",
                    "EncryptionPercentage": 0,
                    "EncryptionMethod": "",
                }
            ],
        },
        rdp={"ok": True, "enabled": True, "nla": False, "port": 3389},
        shares={
            "ok": True,
            "items": [
                {
                    "Name": "Shared",
                    "Path": "D:\\Shared",
                    "Description": "Team files",
                }
            ],
        },
        admins={
            "ok": True,
            "members": [],
            "builtin_administrator": {"Name": "Administrator", "Enabled": True},
        },
        wifi={
            "ok": True,
            "interfaces": [
                {
                    "Name": "Wi-Fi",
                    "State": "connected",
                    "SSID": "Cafe",
                    "Authentication": "Open",
                    "Cipher": "None",
                }
            ],
            "gateways": [],
        },
        software={
            "ok": True,
            "installed_count": 5,
            "outdated": [
                {
                    "Name": "Google Chrome",
                    "Version": "90.0.4430.93",
                    "Reason": "Installed version 90.0.4430.93 is older than 120.",
                    "Severity": "medium",
                }
            ],
        },
    )

    by_id = {
        item[3]: item for item in security._posture_findings(posture)
    }

    assert set(by_id) == {
        "posture:bitlocker:c:",
        "posture:rdp",
        "posture:share:shared",
        "posture:admin:builtin",
        "posture:wifi:wi-fi",
        "posture:outdated:google-chrome",
    }
    assert by_id["posture:bitlocker:c:"][0] == "medium"
    assert by_id["posture:rdp"][0] == "medium"
    assert "port 3389" in by_id["posture:rdp"][2]
    assert by_id["posture:share:shared"][0] == "low"
    assert "Team files" in by_id["posture:share:shared"][2]
    assert by_id["posture:admin:builtin"][0] == "medium"
    assert by_id["posture:wifi:wi-fi"][0] == "high"
    assert by_id["posture:outdated:google-chrome"][0] == "medium"
    assert "older than 120" in by_id["posture:outdated:google-chrome"][2]


def test_posture_wifi_legacy_security_is_medium():
    for auth, cipher in (("WPA-Personal", "CCMP"), ("WPA2-Personal", "TKIP")):
        posture = _posture(
            wifi={
                "ok": True,
                "interfaces": [
                    {
                        "Name": "Wi-Fi",
                        "State": "connected",
                        "SSID": "OldNet",
                        "Authentication": auth,
                        "Cipher": cipher,
                    }
                ],
                "gateways": [],
            }
        )

        findings = security._posture_findings(posture)

        assert [item[0] for item in findings] == ["medium"]


def test_posture_skips_weak_wifi_when_disconnected():
    posture = _posture(
        wifi={
            "ok": True,
            "interfaces": [
                {
                    "Name": "Wi-Fi",
                    "State": "disconnected",
                    "Authentication": "Open",
                }
            ],
            "gateways": [],
        }
    )

    assert security._posture_findings(posture) == []


def test_resolvable_prefixes_skip_unavailable_checks():
    unavailable = _posture(
        defender=None,
        antivirus=[],
        pending_updates=None,
        bitlocker={
            "ok": False,
            "available": True,
            "error": "Access denied",
            "volumes": [],
        },
        shares={"ok": False, "items": []},
        rdp={"ok": False, "enabled": None, "nla": None, "port": None},
        admins={"ok": False, "members": [], "builtin_administrator": None},
        wifi={"ok": False, "interfaces": [], "gateways": []},
        software={"ok": False, "installed_count": None, "outdated": []},
    )

    assert security._posture_resolvable(unavailable) == ["posture:firewall"]
    assert set(security._posture_resolvable(_posture())) >= {
        "posture:bitlocker",
        "posture:rdp",
        "posture:share",
        "posture:admin",
        "posture:wifi",
        "posture:outdated",
        "posture:updates",
    }


def test_apply_scan_keeps_findings_for_unavailable_checks_then_resolves():
    security.init_db()
    now = security._now()
    empty = {"ok": False}
    unavailable = _posture(
        bitlocker={
            "ok": False,
            "available": True,
            "error": "Access denied",
            "volumes": [],
        },
        rdp={"ok": False, "enabled": None, "nla": None, "port": None},
    )

    with db.connection() as conn:
        security._upsert_finding(
            conn,
            "posture",
            "medium",
            "BitLocker is not protecting C:",
            "Drive C: is not encrypted.",
            "posture:bitlocker:c:",
            now,
        )
        security._upsert_finding(
            conn,
            "posture",
            "medium",
            "Remote Desktop is enabled",
            "RDP accepts connections.",
            "posture:rdp",
            now,
        )

    security._apply_scan(empty, empty, unavailable, empty)

    open_after_unavailable = {
        item["fingerprint"] for item in security.list_findings("open")
    }
    assert open_after_unavailable == {
        "posture:bitlocker:c:",
        "posture:rdp",
    }

    security._apply_scan(empty, empty, _posture(), empty)

    assert security.list_findings("open") == []


def test_collect_posture_parses_all_scripts(monkeypatch):
    responses = {
        security._PS_POSTURE: json.dumps({
            "firewall": [{"Name": "Private", "Enabled": True}],
            "defender": {
                "AntivirusEnabled": True,
                "RealTimeProtectionEnabled": True,
                "AntivirusSignatureAge": 0,
            },
            "antivirus": [
                {"Name": "Windows Defender", "Enabled": True, "UpToDate": True}
            ],
        }),
        security._PS_UPDATES: "2",
        security._PS_BITLOCKER: json.dumps({
            "available": True,
            "volumes": [
                {
                    "MountPoint": "C:",
                    "VolumeType": "OperatingSystem",
                    "ProtectionStatus": "On",
                    "EncryptionPercentage": 100,
                    "EncryptionMethod": "XtsAes256",
                }
            ],
            "error": None,
        }),
        security._PS_SHARES: json.dumps({
            "shares": [
                {"Name": "Media", "Path": "D:\\Media", "Description": "Films"}
            ]
        }),
        security._PS_RDP: json.dumps({
            "Deny": 1, "Enabled": False, "Nla": True, "Port": 3389
        }),
        security._PS_ADMINS: json.dumps({
            "members": [
                {
                    "Name": "PC\\User",
                    "ObjectClass": "User",
                    "PrincipalSource": "Local",
                }
            ],
            "builtin_administrator": {"Name": "Administrator", "Enabled": False},
        }),
        security._PS_NETWORK: json.dumps({
            "gateways": [
                {
                    "Interface": "Wi-Fi",
                    "IPv4Gateway": "192.168.1.1",
                    "IPv6Gateway": None,
                    "DNS": ["1.1.1.1", "8.8.8.8"],
                }
            ],
            "wifi_text": (
                "    Name                   : Wi-Fi\n"
                "    State                  : connected\n"
                "    SSID                   : HomeNet\n"
                "    BSSID                  : aa:bb:cc:dd:ee:ff\n"
                "    Authentication         : WPA2-Personal\n"
                "    Cipher                 : CCMP\n"
                "    Signal                 : 82%\n"
            ),
        }),
        security._PS_SOFTWARE: json.dumps({
            "apps": [
                {"Name": "Google Chrome", "Version": "90.0.4430.93"},
                {"Name": "Google Chrome", "Version": "90.0.4430.93"},
                {"Name": "VLC media player", "Version": "3.0.24"},
            ]
        }),
    }
    seen = []

    def fake_powershell(script, timeout):
        seen.append(script)
        return responses.get(script)

    monkeypatch.setattr(security, "_run_powershell", fake_powershell)
    probed = []

    def fake_tcp(host, port, timeout=0.5):
        probed.append((host, port))
        return port == 80

    monkeypatch.setattr(security, "_tcp_open", fake_tcp)
    monkeypatch.setattr(security, "IS_WINDOWS", True)

    posture = security.collect_posture()

    assert posture["ok"] is True
    assert posture["pending_updates"] == 2
    assert posture["bitlocker"]["ok"] is True
    assert posture["bitlocker"]["volumes"][0]["MountPoint"] == "C:"
    assert posture["shares"]["items"][0]["Name"] == "Media"
    assert posture["rdp"] == {
        "ok": True,
        "enabled": False,
        "nla": True,
        "port": 3389,
    }
    assert posture["admins"]["members"][0]["Name"] == "PC\\User"
    assert posture["admins"]["builtin_administrator"]["Enabled"] is False
    assert posture["wifi"]["interfaces"][0]["SSID"] == "HomeNet"
    assert posture["wifi"]["interfaces"][0]["Signal"] == "82%"
    assert posture["wifi"]["gateways"][0]["DNS"] == ["1.1.1.1", "8.8.8.8"]
    assert set(probed) == {
        ("192.168.1.1", 23),
        ("192.168.1.1", 80),
        ("192.168.1.1", 443),
    }
    assert posture["router"]["ok"] is True
    assert posture["router"]["gateways"] == [
        {
            "Address": "192.168.1.1",
            "OpenPorts": [80],
            "Ports": [
                {"Port": 23, "Service": "Telnet", "Open": False},
                {"Port": 80, "Service": "HTTP admin", "Open": True},
                {"Port": 443, "Service": "HTTPS admin", "Open": False},
            ],
        }
    ]
    assert posture["software"]["installed_count"] == 2
    assert [item["Name"] for item in posture["software"]["outdated"]] == [
        "Google Chrome"
    ]
    assert set(seen) == set(responses)


def test_bitlocker_access_denied_is_not_reported_as_off(monkeypatch):
    responses = {
        security._PS_POSTURE: json.dumps({
            "firewall": [{"Name": "Private", "Enabled": True}],
            "defender": None,
            "antivirus": [],
        }),
        security._PS_UPDATES: "0",
        security._PS_BITLOCKER: json.dumps({
            "available": True,
            "volumes": [],
            "error": "Access denied ",
        }),
    }
    monkeypatch.setattr(
        security, "_run_powershell", lambda script, timeout: responses.get(script)
    )
    monkeypatch.setattr(security, "IS_WINDOWS", True)

    posture = security.collect_posture()

    assert posture["bitlocker"]["ok"] is False
    assert posture["bitlocker"]["error"] == "Access denied"
    assert "posture:bitlocker" not in security._posture_resolvable(posture)
    assert security._posture_findings(posture) == []


def test_parse_wifi_multiple_interfaces():
    text = (
        "    Name                   : Wi-Fi 1\n"
        "    State                  : connected\n"
        "    SSID                   : HomeNet\n"
        "    Authentication         : WPA3-Personal\n"
        "    Cipher                 : CCMP\n"
        "    Signal                 : 90%\n"
        "\n"
        "    Name                   : Wi-Fi 2\n"
        "    State                  : disconnected\n"
    )

    interfaces = security._parse_wifi(text)

    assert [item["Name"] for item in interfaces] == ["Wi-Fi 1", "Wi-Fi 2"]
    assert interfaces[0]["Authentication"] == "WPA3-Personal"
    assert "SSID" not in interfaces[1]


def test_probe_router_only_checks_private_gateway_ports():
    probed = []

    def fake_probe(host, port):
        probed.append((host, port))
        return port == 23

    result = security._probe_router(
        [
            {"IPv4Gateway": "192.168.4.1"},
            {"IPv4Gateway": "192.168.4.1"},
            {"IPv4Gateway": "8.8.8.8"},
            {"IPv4Gateway": "127.0.0.1"},
            {"IPv4Gateway": "not-an-ip"},
            {"IPv4Gateway": None},
        ],
        probe=fake_probe,
    )

    assert set(probed) == {(host, port) for host in {"192.168.4.1"} for port in (23, 80, 443)}
    assert result["ok"] is True
    assert [item["Address"] for item in result["gateways"]] == ["192.168.4.1"]
    assert result["gateways"][0]["OpenPorts"] == [23]


def test_probe_router_without_gateway_does_nothing():
    def fail(host, port):
        raise AssertionError("no probe expected")

    assert security._probe_router([], probe=fail) == {
        "ok": True,
        "error": None,
        "gateways": [],
    }
    assert security._probe_router(
        [{"IPv4Gateway": "203.0.113.5"}], probe=fail
    )["gateways"] == []


def test_posture_router_open_admin_ports_create_findings():
    posture = _posture(
        router={
            "ok": True,
            "error": None,
            "gateways": [
                {
                    "Address": "192.168.1.1",
                    "OpenPorts": [23, 80, 443],
                    "Ports": [],
                }
            ],
        }
    )

    findings = {
        item[3]: item for item in security._posture_findings(posture)
    }

    assert findings["posture:router:192.168.1.1:23"][0] == "high"
    assert findings["posture:router:192.168.1.1:80"][0] == "low"
    assert "posture:router:192.168.1.1:443" not in findings
    assert "posture:router" in security._posture_resolvable(posture)


def test_router_findings_are_not_resolved_when_network_unavailable():
    posture = _posture(
        wifi={"ok": False, "interfaces": [], "gateways": [], "error": "Unavailable"},
        router={"ok": False, "gateways": [], "error": "Unavailable"},
    )

    assert "posture:router" not in security._posture_resolvable(posture)


def test_unavailable_shares_and_admins_expose_errors():
    shares = security._clean_shares({
        "ok": False,
        "shares": [],
        "error": "Access denied",
    })
    admins = security._clean_admins({
        "ok": False,
        "members": [],
        "builtin_administrator": None,
        "error": "Access denied",
    })

    assert shares == {"ok": False, "items": [], "error": "Access denied"}
    assert admins["ok"] is False
    assert admins["error"] == "Access denied"
    assert admins["members"] == []
    assert admins["builtin_administrator"] is None

    posture = _posture(shares=shares, admins=admins)
    assert "posture:share" not in security._posture_resolvable(posture)
    assert "posture:admin" not in security._posture_resolvable(posture)
    assert security._posture_findings(posture) == []


def test_outdated_software_rules_are_conservative():
    apps = [
        {"Name": "Google Chrome", "Version": "90.0.4430.93"},
        {"Name": "Google Chrome Beta", "Version": "90.0"},
        {"Name": "Mozilla Firefox (x64 en-US)", "Version": "161.0.1"},
        {"Name": "AnyDesk", "Version": "ad 9.0.17"},
        {"Name": "Adobe Acrobat X Professional", "Version": "10.0.0"},
        {"Name": "Adobe Flash Player 32 NPAPI", "Version": "32.0.0.465"},
        {"Name": "Python 2.7.18", "Version": "2.7.18"},
        {"Name": "VLC media player", "Version": "3.0.24"},
        {"Name": "WinRAR 7.30 (x64)", "Version": "7.30.0"},
        {"Name": "Notepad++ (64-bit x64)", "Version": "8.9.9.1"},
    ]

    flagged = {
        item["Name"]: item
        for item in security._flag_outdated_software(apps)
    }

    assert set(flagged) == {
        "Google Chrome",
        "Adobe Acrobat X Professional",
        "Adobe Flash Player 32 NPAPI",
        "Python 2.7.18",
    }
    assert flagged["Adobe Flash Player 32 NPAPI"]["Severity"] == "medium"
    assert "older than 120" in flagged["Google Chrome"]["Reason"]
    assert "AnyDesk" not in flagged
