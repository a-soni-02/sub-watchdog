"""Persistent SQLite storage seeded with strictly synthetic subscription data."""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Iterator


DEFAULT_DB_PATH = Path("data/sub_watchdog.db")

SYNTHETIC_SEED_SUBSCRIPTIONS = [
    # (sub_id, name, category, tier, monthly_usd, prev_monthly_usd, downgrade_usd, days_unused, is_trial, trial_days_left, status)
    ("SUB-101", "StreamFlix Ultra", "streaming", "4K Family", 22.99, 17.99, 12.99, 2, 0, None, "active"),
    ("SUB-102", "FitPulse VIP", "fitness", "All-Access", 29.99, 29.99, 9.99, 68, 0, None, "active"),
    ("SUB-103", "CloudBox 2TB", "cloud_storage", "2TB Personal", 9.99, 9.99, 2.99, 1, 0, None, "active"),
    ("SUB-104", "VaultDrive Pro", "cloud_storage", "2TB Vault", 11.99, 11.99, 4.99, 52, 0, None, "active"),
    ("SUB-105", "TuneWave HiFi", "music", "Lossless", 10.99, 10.99, 5.99, 3, 0, None, "active"),
    ("SUB-106", "BeatStream Plus", "music", "Ad-Free", 10.99, 10.99, 4.99, 45, 0, None, "active"),
    ("SUB-107", "DailyBrief Pro Trial", "news", "Pro Trial", 14.99, 14.99, 4.99, 12, 1, 3, "active"),
    ("SUB-108", "NoteCraft Essential", "productivity", "Standard", 8.00, 8.00, 0.00, 1, 0, None, "active"),
]


def get_db_path() -> Path:
    """Resolve persistent SQLite path from env or local data directory."""
    raw = os.environ.get("SUB_WATCHDOG_DB_PATH", str(DEFAULT_DB_PATH))
    path = Path(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Open SQLite connection, ensure tables exist, and seed synthetic rows once."""
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    try:
        _init_and_seed(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _init_and_seed(conn: sqlite3.Connection) -> None:
    """Initialize schema and populate synthetic data if the table is empty."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            sub_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            tier TEXT NOT NULL,
            monthly_usd REAL NOT NULL,
            previous_monthly_usd REAL NOT NULL,
            downgrade_monthly_usd REAL NOT NULL,
            days_since_last_use INTEGER NOT NULL,
            is_trial INTEGER NOT NULL,
            trial_days_remaining INTEGER,
            status TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS watchdog_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            sub_id TEXT NOT NULL,
            action TEXT NOT NULL,
            target_tier TEXT NOT NULL,
            monthly_savings_usd REAL NOT NULL,
            recipient_redacted TEXT NOT NULL,
            reason TEXT NOT NULL,
            delivery_mode TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )

    count = conn.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
    if count == 0:
        now = utc_now_iso()
        conn.executemany(
            """
            INSERT INTO subscriptions (
                sub_id, user_id, name, category, tier, monthly_usd,
                previous_monthly_usd, downgrade_monthly_usd,
                days_since_last_use, is_trial, trial_days_remaining,
                status, updated_at
            )
            VALUES (?, 'synthetic_user_default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*row, now) for row in SYNTHETIC_SEED_SUBSCRIPTIONS],
        )
