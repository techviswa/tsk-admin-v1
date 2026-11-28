"""Encryption at rest for small credential documents (integration configs).

Uses the same key chain as two-factor secrets (MFA_ENCRYPTION_KEY, then JWT_SECRET, then
MFA_PREVIOUS_KEYS) so one documented key setting protects every stored credential.
"""
import json
from typing import Optional

from cryptography.fernet import InvalidToken

import mfa

CIPHERTEXT_FIELD = "config_ciphertext"


def seal_config(config: Optional[dict]) -> dict:
    """Fields to store for a config: ciphertext plus an empty plaintext placeholder."""
    payload = json.dumps(config or {}, separators=(",", ":"), sort_keys=True)
    return {CIPHERTEXT_FIELD: mfa._fernet().encrypt(payload.encode("utf-8")).decode("ascii"), "config": {}}


def open_config(row: dict) -> dict:
    """Return the stored config, decrypting when sealed. Legacy rows still hold plaintext `config`."""
    token = row.get(CIPHERTEXT_FIELD)
    if not token:
        return row.get("config") or {}
    try:
        return json.loads(mfa._fernet().decrypt(token.encode("ascii")).decode("utf-8"))
    except (InvalidToken, ValueError):
        return {"_unreadable": "Stored credentials cannot be decrypted with the configured keys; enter them again."}


def present(row: dict, *, reveal: bool) -> dict:
    """API view of a stored integration row."""
    view = {key: value for key, value in row.items() if key not in {CIPHERTEXT_FIELD, "_id"}}
    if reveal:
        view["config"] = open_config(row)
    else:
        view.pop("config", None)
        view["config_configured"] = bool(row.get(CIPHERTEXT_FIELD) or row.get("config"))
    return view
