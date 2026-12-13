"""
Quant Engine Configuration
"""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent

# Turso cloud database credentials (loaded from .env) — single source of truth.
# The legacy local SQLite (data/portfolio.db) was retired on 2026-04-18.
TURSO_URL = os.getenv("TURSO_DATABASE_URL", "")
TURSO_TOKEN = os.getenv("TURSO_AUTH_TOKEN", "")

# FastAPI settings
HOST = "0.0.0.0"
PORT = 5001
