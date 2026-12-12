"""Fingerprint of the reference inputs that silver and gold depend on.

Silver and gold are incremental on bronze load keys, so a change to the company
metadata or to a YAML config would otherwise go unnoticed. The fingerprint is
stored per layer in ``ops.build_state``; a mismatch forces that layer to rebuild
fully.
"""

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from src.config import CONFIG_DIR

REFERENCE_CONFIGS = ("company_aliases.yml", "categories.yml", "currencies.yml")


def metadata_path_for(paths, metadata_path=None):
    """Use the given metadata file, otherwise the one in the same bucket."""
    if metadata_path:
        return Path(metadata_path)
    return paths.reference / "company_metadata.json"


def reference_fingerprint(metadata_path):
    digest = hashlib.sha256()
    for path in (Path(metadata_path), *(CONFIG_DIR / name for name in REFERENCE_CONFIGS)):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def stored_fingerprint(connection, layer):
    rows = connection.execute(
        "SELECT fingerprint FROM ops.build_state WHERE layer = ?", [layer]
    ).fetchall()
    return rows[0][0] if rows else None


def store_fingerprint(connection, layer, fingerprint):
    connection.execute("DELETE FROM ops.build_state WHERE layer = ?", [layer])
    connection.execute(
        "INSERT INTO ops.build_state (layer, fingerprint, updated_at) VALUES (?, ?, ?)",
        [layer, fingerprint, datetime.now(timezone.utc).replace(tzinfo=None)],
    )
