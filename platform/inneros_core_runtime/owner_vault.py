"""Bóveda de credenciales del owner — cifrado at-rest, solo Rafael."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from raphiia_openai import mongo_store

COL = "ralfia_owner_vault"
OWNER = "RAFAEL"
KEY_FILE = Path(os.getenv("OWNER_VAULT_KEY_FILE", "/home/rlopez/.config/ralfia/vault.key"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fernet() -> Fernet:
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    raw = os.getenv("OWNER_VAULT_KEY", "").strip()
    if not raw and KEY_FILE.is_file():
        raw = KEY_FILE.read_text(encoding="utf-8").strip()
    if not raw:
        # Generating a fresh key here silently orphaned every secret already
        # stored: the old ciphertexts stay in Mongo, _decrypt() swallows the
        # InvalidToken and returns "", and the caller reports "not found" or an
        # empty value. That is exactly the "sometimes the keys are not there"
        # symptom. A missing key file with an existing vault is data loss, not a
        # first run, so refuse instead of quietly rotating the key.
        existing = 0
        try:
            existing = mongo_store.get_db()[COL].count_documents({})
        except Exception:
            existing = 0
        if existing > 0:
            raise RuntimeError(
                "owner_vault_master_key_missing: "
                f"{existing} encrypted secrets exist but {KEY_FILE} is gone. "
                "Restore the key from backup; generating a new one would make "
                "every stored credential permanently unreadable."
            )
        raw = Fernet.generate_key().decode("ascii")
        KEY_FILE.write_text(raw, encoding="utf-8")
        KEY_FILE.chmod(0o600)
    if len(raw) != 44:
        digest = hashlib.sha256(raw.encode("utf-8")).digest()
        raw = base64.urlsafe_b64encode(digest).decode("ascii")
    return Fernet(raw.encode("ascii") if isinstance(raw, str) else raw)


def _cred_id(category: str, key: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", f"{category}_{key}".lower()).strip("_")[:80]
    return f"cred_{slug}"


def save_owner_credential(
    *,
    key: str,
    secret: str,
    category: str = "general",
    label: str = "",
    metadata: dict[str, Any] | None = None,
    actor: str = OWNER,
) -> dict[str, Any]:
    key = key.strip().lower()
    if not key or not secret or not secret.strip():
        return {"ok": False, "error": "key_and_nonempty_secret_required"}
    if actor.upper() != OWNER:
        return {"ok": False, "error": "owner_only"}

    f = _fernet()
    vault_id = _cred_id(category, key)
    doc = {
        "vault_id": vault_id,
        "owner_id": OWNER,
        "category": category.strip().lower(),
        "key": key,
        "label": label or key,
        "encrypted_secret": f.encrypt(secret.encode("utf-8")).decode("ascii"),
        "metadata": metadata or {},
        "privacy_scope": "PRIVATE_PERSONAL",
        "updated_at": _now(),
        "updated_by": actor.upper(),
    }
    db = mongo_store.get_db()
    db[COL].update_one({"vault_id": vault_id}, {"$set": doc, "$setOnInsert": {"created_at": _now()}}, upsert=True)

    # Never report success until the value can be read back and decrypted with
    # the active vault key. This prevents phantom/empty credential records.
    persisted = db[COL].find_one({"vault_id": vault_id}, {"_id": 0, "encrypted_secret": 1})
    recovered = ""
    try:
        blob = str((persisted or {}).get("encrypted_secret") or "")
        recovered = f.decrypt(blob.encode("ascii")).decode("utf-8") if blob else ""
    except (InvalidToken, UnicodeDecodeError, ValueError):
        recovered = ""
    if not recovered or not hmac.compare_digest(recovered, secret):
        return {
            "ok": False,
            "error": "persistence_verification_failed",
            "vault_id": vault_id,
            "key": key,
            "category": category.strip().lower(),
        }

    return {
        "ok": True,
        "vault_id": vault_id,
        "key": key,
        "category": category.strip().lower(),
        "label": doc["label"],
        "verified_persisted": True,
    }


def _decrypt(blob: str) -> str:
    try:
        return _fernet().decrypt(blob.encode("ascii")).decode("utf-8")
    except InvalidToken:
        # Returning "" here made a wrong-key failure indistinguishable from "no
        # secret stored", so callers reported the key as absent when it was
        # actually present and undecryptable. Callers that need to tell the two
        # apart must use decrypt_checked(); plain _decrypt keeps the old
        # behaviour of yielding an empty string.
        return ""
    except RuntimeError:
        # Master key missing while a vault exists: do not mask it as empty.
        raise


def decrypt_checked(blob: str) -> dict[str, Any]:
    """Decrypt a stored secret and say exactly why it failed, if it did.

    Distinguishes "no ciphertext", "master key missing" and "wrong master key"
    so a credential lookup can report a real cause instead of looking empty.
    """
    raw = str(blob or "").strip()
    if not raw:
        return {"ok": False, "error": "empty_ciphertext"}
    try:
        return {"ok": True, "secret": _fernet().decrypt(raw.encode("ascii")).decode("utf-8")}
    except InvalidToken:
        return {
            "ok": False,
            "error": "master_key_mismatch",
            "detail": "ciphertext present but not decryptable with the current vault key",
        }
    except RuntimeError as exc:
        return {"ok": False, "error": "master_key_missing", "detail": str(exc)[:200]}


def get_owner_credential(
    key: str,
    *,
    category: str = "",
    reveal: bool = True,
    actor: str = OWNER,
) -> dict[str, Any]:
    if actor.upper() != OWNER:
        return {"ok": False, "error": "owner_only"}
    key = key.strip().lower()
    db = mongo_store.get_db()
    filt: dict[str, Any] = {"owner_id": OWNER, "key": key}
    if category:
        filt["category"] = category.strip().lower()
    doc = db[COL].find_one(filt, {"_id": 0})
    if not doc:
        return {"ok": False, "error": "not_found", "key": key}
    out = {
        "ok": True,
        "vault_id": doc.get("vault_id"),
        "key": doc.get("key"),
        "category": doc.get("category"),
        "label": doc.get("label"),
        "metadata": doc.get("metadata") or {},
        "updated_at": doc.get("updated_at"),
    }
    if reveal:
        dec = decrypt_checked(str(doc.get("encrypted_secret") or ""))
        out["secret"] = dec.get("secret") or ""
        if not dec.get("ok"):
            out["ok"] = False
            out["error"] = dec.get("error")
            out["detail"] = dec.get("detail")
    return out


def list_owner_credentials(
    *,
    category: str = "",
    reveal: bool = False,
    actor: str = OWNER,
) -> dict[str, Any]:
    if actor.upper() != OWNER:
        return {"ok": False, "error": "owner_only"}
    filt: dict[str, Any] = {"owner_id": OWNER}
    if category:
        filt["category"] = category.strip().lower()
    rows = list(mongo_store.get_db()[COL].find(filt, {"_id": 0}).sort("category", 1))
    items: list[dict[str, Any]] = []
    for doc in rows:
        item = {
            "vault_id": doc.get("vault_id"),
            "key": doc.get("key"),
            "category": doc.get("category"),
            "label": doc.get("label"),
            "metadata": doc.get("metadata") or {},
            "updated_at": doc.get("updated_at"),
        }
        if reveal:
            item["secret"] = _decrypt(str(doc.get("encrypted_secret") or ""))
        items.append(item)
    return {"ok": True, "count": len(items), "items": items}


def import_email_accounts_to_vault(*, actor: str = OWNER) -> dict[str, Any]:
    """Importa email_accounts (IMAP) + email_secrets.json → bóveda cifrada."""
    if actor.upper() != OWNER:
        return {"ok": False, "error": "owner_only"}
    imported = 0
    db = mongo_store.get_db()
    for acc in db.email_accounts.find({}, {"_id": 0}):
        addr = str(acc.get("address") or "").lower()
        pw = str(acc.get("imap_password") or "").strip()
        if not addr or not pw:
            continue
        save_owner_credential(
            key=addr,
            secret=pw,
            category="email_imap",
            label=str(acc.get("label") or addr),
            metadata={
                "imap_host": acc.get("imap_host"),
                "imap_port": acc.get("imap_port", 993),
                "enabled": acc.get("enabled", False),
            },
            actor=actor,
        )
        imported += 1

    secrets_path = Path.home() / ".config/ralfia/email_secrets.json"
    if secrets_path.is_file():
        try:
            data = json.loads(secrets_path.read_text(encoding="utf-8"))
            for addr, pw in data.items():
                if not addr or not pw:
                    continue
                save_owner_credential(
                    key=str(addr).lower(),
                    secret=str(pw),
                    category="email_imap",
                    label=str(addr),
                    metadata={"source": "email_secrets.json"},
                    actor=actor,
                )
                imported += 1
        except (OSError, json.JSONDecodeError):
            pass

    return {"ok": True, "imported": imported, "collection": COL}


def get_owner_vault_summary(*, actor: str = OWNER) -> dict[str, Any]:
    """Resumen para Rafael — categorías, cuentas, sin exponer secretos en logs MCP por defecto."""
    listed = list_owner_credentials(actor=actor, reveal=False)
    if not listed.get("ok"):
        return listed
    by_cat: dict[str, list[str]] = {}
    for item in listed.get("items") or []:
        cat = str(item.get("category") or "general")
        by_cat.setdefault(cat, []).append(str(item.get("key") or ""))
    return {
        "ok": True,
        "owner_id": OWNER,
        "total": listed.get("count", 0),
        "by_category": {k: len(v) for k, v in by_cat.items()},
        "keys_by_category": by_cat,
        "hint": "Usa get_owner_credential(key=..., reveal=true) para el valor.",
    }
