"""Release metadata stays consistent across backend, frontend, and README."""

import json
from pathlib import Path

from app import main

ROOT = Path(__file__).resolve().parents[2]


def test_readme_milestone_matches_the_backend_version():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert f"## Current milestone (v{main.APP_VERSION})" in readme


def test_frontend_package_version_matches_the_backend():
    package = json.loads(
        (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    )

    assert package["version"] == main.APP_VERSION


def test_changelog_has_an_entry_for_the_current_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    assert f"## [{main.APP_VERSION}]" in changelog


def test_release_scripts_are_present():
    for name in ("package-release.ps1", "verify-release.ps1", "check.ps1"):
        assert (ROOT / "scripts" / name).is_file()


def test_api_status_is_documented_once():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert readme.count("`GET /api/ai/status`") == 1
