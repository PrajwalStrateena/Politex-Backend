"""
Encryption of citizen contact details (mobile numbers and addresses) before they reach the database.

- encrypt / decrypt: AES-256-GCM, a fresh random nonce per value. Stored as 'e1:' + base64(nonce, ciphertext).
  A copy of the database or a backup on its own shows no numbers or addresses.
- mobile_hash: keyed HMAC-SHA256 of a cleaned 10-digit number. Same number, same hash, so duplicate checks and
  search by full number still work; without the key the hash cannot be reversed by trying every number.
- The key: one per office (app.core.tenancy): its key file (secrets/tenants/<CODE>/pii.key), created on first
  use; a single-office installation uses PII_KEY in .env, else secrets/pii.key. Keep keys out of the database
  backups and back them up separately: without its key an office's numbers cannot be read again. One office's
  key opens nothing of another's.

Values without the 'e1:' prefix are returned as they are (rows saved before encryption; `python -m app.cli
encrypt-pii` encrypts them).
"""

import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.tenancy import current_tenant

log = logging.getLogger('politex.pii')
PREFIX = 'e1:'


_keys: dict[str, bytes] = {}


def _key() -> bytes:
    tenant = current_tenant()
    cached = _keys.get(tenant.code)
    if cached is not None:
        return cached
    if tenant.key_value:
        key = base64.b64decode(tenant.key_value)
    else:
        path = Path(tenant.key_file)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(base64.b64encode(os.urandom(32)).decode())
            log.warning('Created a new encryption key for citizen contact details at %s. Back it up separately '
                        'from the database: without it the numbers cannot be read.', path.resolve())
        key = base64.b64decode(path.read_text().strip())
    if len(key) != 32:
        raise RuntimeError(f'The encryption key of office {tenant.code} must be 32 bytes, base64-encoded')
    _keys[tenant.code] = key
    return key


def _hash_key() -> bytes:
    # A separate key for hashing, derived from the main one
    return hmac.new(_key(), b'politex mobile hash v1', hashlib.sha256).digest()


def is_encrypted(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value: str | None) -> str | None:
    if value is None or value == '' or is_encrypted(value):
        return value
    nonce = os.urandom(12)
    sealed = AESGCM(_key()).encrypt(nonce, value.encode('utf-8'), None)
    return PREFIX + base64.b64encode(nonce + sealed).decode('ascii')


def decrypt(value: str | None) -> str | None:
    if not is_encrypted(value):
        return value
    data = base64.b64decode(value[len(PREFIX):])
    return AESGCM(_key()).decrypt(data[:12], data[12:], None).decode('utf-8')


def mobile_hash(mobile: str | None) -> bytes | None:
    return None if not mobile else hmac.new(_hash_key(), mobile.encode('ascii'), hashlib.sha256).digest()


def mobile_columns(mobile: str | None) -> tuple[str | None, bytes | None, str | None]:
    """(encrypted number, hash, last 4 digits) for a cleaned 10-digit mobile."""
    if not mobile:
        return None, None, None
    return encrypt(mobile), mobile_hash(mobile), mobile[-4:]


# A whole imported register row as JSON: {"enc": "e1:..."} keeps the column valid JSON (ISJSON check)

def seal_json(data: dict) -> str:
    return json.dumps({'enc': encrypt(json.dumps(data, ensure_ascii=False))})


def open_json(text: str | None) -> dict | None:
    if text is None:
        return None
    data = json.loads(text)
    if isinstance(data, dict) and set(data) == {'enc'} and is_encrypted(data['enc']):
        return json.loads(decrypt(data['enc']))
    return data


def dedupe_hash(mobile: str | None, category: str, clean_text: str) -> bytes:
    """Same citizen, category and (cleaned) complaint text → same value. Keyed, so a copy of the database cannot
    be used to recover the mobile number by trying every one (the category and text are in the same row)."""
    message = f'{mobile or ""}|{category}|{clean_text}'.encode('utf-16-le')
    return hmac.new(_hash_key(), message, hashlib.sha256).digest()
