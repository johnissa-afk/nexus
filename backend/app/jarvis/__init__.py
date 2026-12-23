"""JARVIS intelligence layer: action registry, context, memory, execution.

Modules stay responsible for their own work and safety checks. JARVIS only
retrieves a compact read-only view of their state, remembers which confirmed
actions it executed, and asks the execution layer to run allowlisted actions
after an exact typed confirmation.
"""

from . import actions, context, execution, intent, memory, registry

__all__ = ["actions", "context", "execution", "intent", "memory", "registry"]
