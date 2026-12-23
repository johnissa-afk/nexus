"""Typed registry of the actions JARVIS is allowed to request.

Every entry declares its module, risk class, and exact confirmation phrase.
Adding an action here never executes it: execution still requires a preview,
the typed phrase, and the safety checks inside the owning module.
"""

from dataclasses import dataclass

RISK_READ = "read"
RISK_NETWORK = "network"
RISK_WRITE = "write"
RISK_AUTOMATION = "automation"


@dataclass(frozen=True)
class ActionSpec:
    key: str
    title: str
    description: str
    confirm: str
    module: str
    risk: str
    needs_target: bool = False

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "description": self.description,
            "confirm": self.confirm,
            "module": self.module,
            "risk": self.risk,
            "needs_target": self.needs_target,
        }


FIXED_SPECS: tuple[ActionSpec, ...] = (
    ActionSpec(
        key="security_scan",
        title="Run a security scan",
        description="Read-only ports, devices, posture, and startup check.",
        confirm="SCAN",
        module="security",
        risk=RISK_READ,
    ),
    ActionSpec(
        key="qa_scan",
        title="Run an authorized QA scan",
        description="Passive GET/HEAD scan of a site you own or may test.",
        confirm="SCAN",
        module="qa",
        risk=RISK_NETWORK,
        needs_target=True,
    ),
    ActionSpec(
        key="backup",
        title="Save a local database backup",
        description="Write a consistent snapshot to the local backup folder.",
        confirm="BACKUP",
        module="system",
        risk=RISK_WRITE,
    ),
    ActionSpec(
        key="backup_verify",
        title="Verify the newest backup",
        description="Integrity-check and test-restore the latest snapshot.",
        confirm="VERIFY",
        module="system",
        risk=RISK_READ,
    ),
    ActionSpec(
        key="monitor_report",
        title="Generate a system report",
        description="Read CPU, memory, disks, and top processes now.",
        confirm="REPORT",
        module="system",
        risk=RISK_READ,
    ),
)

FIXED_ACTIONS: dict[str, dict] = {
    spec.key: spec.as_dict() for spec in FIXED_SPECS
}
AUTOMATION_RISK = RISK_AUTOMATION


def get(key: str) -> dict | None:
    return FIXED_ACTIONS.get(key)


def keys() -> tuple[str, ...]:
    return tuple(FIXED_ACTIONS)
