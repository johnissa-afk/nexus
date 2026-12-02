"""Parsers and heuristics that do not touch the network."""

from app import oui, security


def test_windows_arp_lines():
    match = security._ARP_WINDOWS.match(
        "  192.168.1.10           aa-bb-cc-dd-ee-ff     dynamic"
    )

    assert match is not None
    assert match.group(1) == "192.168.1.10"
    assert match.group(2).lower().replace("-", ":") == "aa:bb:cc:dd:ee:ff"


def test_unix_arp_lines():
    match = security._ARP_UNIX.search(
        "? (192.168.1.20) at 11:22:33:44:55:66 [ether] on wlan0"
    )

    assert match is not None
    assert match.group(1) == "192.168.1.20"
    assert match.group(2) == "11:22:33:44:55:66"


def test_arp_patterns_ignore_unrelated_lines():
    assert security._ARP_WINDOWS.match("Interface: 192.168.1.1 --- 0x5") is None
    assert security._ARP_UNIX.search("no hardware address here") is None


def test_locally_administered_macs():
    assert oui.is_locally_administered("02:11:22:33:44:55")
    assert oui.is_locally_administered("da-11-22-33-44-55")
    assert not oui.is_locally_administered("00:1a:2b:3c:4d:5e")
    assert oui.vendor_for("02:11:22:33:44:55") == oui.PRIVATE_VENDOR


def test_vendor_lookup_prefers_the_longest_prefix(monkeypatch):
    monkeypatch.setattr(
        oui, "_registry", {"001A2B": "Acme Networks", "001A2BC": "Acme Mobile"}
    )

    assert oui.vendor_for("00:1a:2b:cc:dd:ee") == "Acme Mobile"
    assert oui.vendor_for("00:1a:2b:00:00:00") == "Acme Networks"
    assert oui.vendor_for("00:00:00:00:00:00") is None
    assert oui.vendor_for("not-a-mac") is None


def test_suspicious_autorun_paths():
    assert security._SUSPICIOUS_AUTORUN.search(
        r"C:\Users\me\AppData\Local\Temp\updater.exe"
    )
    assert security._SUSPICIOUS_AUTORUN.search(
        r"C:\Users\me\Downloads\setup.exe"
    )
    assert not security._SUSPICIOUS_AUTORUN.search(
        r"C:\Program Files\Vendor\app.exe"
    )
