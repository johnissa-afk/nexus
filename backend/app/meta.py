"""Application identity shared by the API app and health route."""

import os

APP_NAME = os.getenv("APP_NAME", "NEXUS")
APP_VERSION = "0.13.1"
