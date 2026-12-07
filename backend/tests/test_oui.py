"""Vendor registry download validation and opt-out."""

import io

import pytest

from app import oui


def registry_csv(rows=None):
    rows = oui.MIN_ROWS if rows is None else rows
    lines = ["Assignment,Organization Name"]

    for index in range(rows):
        lines.append(f"{index:06X},Vendor {index}")

    return ("\n".join(lines) + "\n").encode("utf-8")


@pytest.fixture(autouse=True)
def clean_oui(tmp_path, monkeypatch):
    monkeypatch.setattr(oui, "CACHE_PATH", tmp_path / "oui.csv")
    monkeypatch.setattr(oui, "_registry", None)
    yield


def test_valid_registry_is_cached(monkeypatch):
    monkeypatch.setattr(
        oui.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(registry_csv()),
    )

    assert oui.refresh_registry(force=True) is True
    assert oui.CACHE_PATH.is_file()
    assert oui._valid_registry(oui.CACHE_PATH) is True


def test_html_login_page_is_rejected_and_old_cache_kept(monkeypatch):
    oui.CACHE_PATH.write_bytes(registry_csv())
    original = oui.CACHE_PATH.read_bytes()
    monkeypatch.setattr(
        oui.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(b"<html>Hotel Wi-Fi login</html>"),
    )

    assert oui.refresh_registry(force=True) is False
    assert oui.CACHE_PATH.read_bytes() == original


def test_truncated_registry_is_rejected(monkeypatch):
    oui.CACHE_PATH.write_bytes(b"old-cache")
    monkeypatch.setattr(
        oui.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(registry_csv(rows=10)),
    )

    assert oui.refresh_registry(force=True) is False
    assert oui.CACHE_PATH.read_bytes() == b"old-cache"


def test_oversized_download_is_rejected(monkeypatch):
    oui.CACHE_PATH.write_bytes(b"old-cache")
    monkeypatch.setattr(oui, "MAX_BYTES", 100)
    monkeypatch.setattr(
        oui.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(b"x" * 500),
    )

    assert oui.refresh_registry(force=True) is False
    assert oui.CACHE_PATH.read_bytes() == b"old-cache"


def test_registry_refresh_can_be_disabled(monkeypatch):
    monkeypatch.setattr(oui, "ENABLED", False)

    def fail(*args, **kwargs):
        raise AssertionError("the network must not be used")

    monkeypatch.setattr(oui.urllib.request, "urlopen", fail)

    assert oui.refresh_registry(force=True) is False
