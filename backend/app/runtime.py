"""Process-local state shared by API routes and background workers."""

import asyncio

# IDs of automations with an in-process run. Restore refuses to run while any
# automation is mid-flight.
running_jobs: set[str] = set()

# Serializes database restores so two requests cannot swap the database at once.
restore_lock = asyncio.Lock()
