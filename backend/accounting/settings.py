"""Application-wide settings. Only the default currency exists so far.

The default currency is the last fallback for a staged row whose file states no currency and whose account (if
any) is not known: see ``staging._effective``. It starts unset, so nothing is assumed until the user chooses one.
Changing it only changes rows that are not yet posted; posted transactions keep the currency they were posted in.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

DEFAULT_CURRENCY = "default_currency"


def get_settings(connection: sqlite3.Connection) -> dict[str, Any]:
    row = connection.execute("SELECT value_json FROM application_settings WHERE key = ?", (DEFAULT_CURRENCY,)).fetchone()
    return {"default_currency": json.loads(row[0]) if row else None}


def set_default_currency(connection: sqlite3.Connection, currency: str | None) -> dict[str, Any]:
    """Set (or with None, clear) the default currency. The same value again writes nothing."""
    from accounting.imports import _audit  # one audit writer for the whole service

    before = get_settings(connection)["default_currency"]
    if currency == before:
        return get_settings(connection)
    try:
        connection.execute(
            "INSERT INTO application_settings(key, value_json) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
            "value_json = excluded.value_json, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (DEFAULT_CURRENCY, json.dumps(currency)))
        _audit(connection, "setting_changed", "application_setting", DEFAULT_CURRENCY,
               {"key": DEFAULT_CURRENCY, "value": currency}, before={"key": DEFAULT_CURRENCY, "value": before})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return get_settings(connection)
