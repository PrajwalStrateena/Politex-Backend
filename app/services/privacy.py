"""
Retention and deletion of citizen data.

- anonymise(): removes a complaint's citizen details for good: name, mobile, address, the register row it was
  imported from, and its attachments (letters and photos the citizen gave). Mobile numbers, Aadhaar, PAN and
  e-mail addresses written inside the complaint text are replaced with labels. The complaint itself (place,
  category, dates, status) stays, so the counts on the dashboard do not change.
- run_retention(): complaints closed or resolved more than `retention_closed_days` ago (app_setting; empty =
  off until the office agrees a period) are anonymised. Runs daily with the alert job, or on demand.
- encrypt_existing(): encrypts contact details saved before migration 006 (python -m app.cli encrypt-pii).

Not covered: names or details staff typed into timeline notes, and copies outside Politex (paper registers,
exported CSV files, backups until they expire).
"""

import logging
import re
from pathlib import Path

from app.core.auth import audit
from app.core.config import get_settings
from app.core.db import query, query_one, transaction
from app.services import pii
from app.services.redact import _PATTERNS

log = logging.getLogger('politex.privacy')


def _scrub(text: str | None, name: str | None) -> str | None:
    """Complaint text without numbers, e-mails and the citizen's own name."""
    if not text:
        return text
    for label, pattern in _PATTERNS:
        text = pattern.sub(f'[{label} removed]', text)
    if name and len(name.strip()) >= 3:
        # The full name, then each part of it ("Ramesh" on its own); removing a common word too is the safe side
        parts = [name.strip()] + sorted({p for p in re.split(r'\s+', name.strip()) if len(p) >= 3}, key=len,
                                        reverse=True)
        for part in parts:
            text = re.sub(rf'(?<!\w){re.escape(part)}(?!\w)', '[name removed]', text, flags=re.IGNORECASE)
    return text


def anonymise(complaint_ids: list[int], reason: str, user_code: str | None, cur) -> int:
    """Removes citizen details from these complaints inside the caller's transaction. Returns how many changed."""
    root = Path(get_settings().attachments_dir).resolve()
    done = 0
    for complaint_id in complaint_ids:
        cur.execute('SELECT citizen_name, description, description_clean, anonymised_at FROM dbo.complaint '
                    'WHERE complaint_id = ?', complaint_id)
        row = cur.fetchone()
        if row is None or row.anonymised_at is not None:
            continue
        cur.execute("""UPDATE dbo.complaint SET citizen_name = NULL, citizen_mobile = NULL, citizen_mobile_hash = NULL,
                         citizen_mobile_last4 = NULL, citizen_address = NULL, dedupe_hash = NULL,
                         description = ?, description_clean = ?, anonymised_at = SYSUTCDATETIME(),
                         updated_at = SYSUTCDATETIME()
                       WHERE complaint_id = ?""",
                    _scrub(row.description, row.citizen_name), _scrub(row.description_clean, row.citizen_name),
                    complaint_id)
        cur.execute("UPDATE dbo.import_row SET raw_data = N'{}', cleaned_data = NULL WHERE complaint_id = ?",
                    complaint_id)
        cur.execute('SELECT storage_path FROM dbo.complaint_attachment WHERE complaint_id = ?', complaint_id)
        for (path,) in cur.fetchall():
            file = (root / path).resolve()
            if root in file.parents:
                file.unlink(missing_ok=True)
        cur.execute('DELETE FROM dbo.complaint_attachment WHERE complaint_id = ?', complaint_id)
        cur.execute("INSERT INTO dbo.complaint_event (complaint_id, event_type, note, created_by) "
                    "VALUES (?, 'ANONYMISED', ?, ?)", complaint_id, f'Citizen details removed: {reason}'[:1000],
                    user_code)
        done += 1
    return done


def retention_days() -> int | None:
    row = query_one("SELECT setting_value AS v FROM dbo.app_setting WHERE setting_key = 'retention_closed_days'")
    value = (row or {}).get('v') or ''
    return int(value) if value.strip().isdigit() and int(value) > 0 else None


def run_retention(user_code: str | None = None, request=None) -> dict:
    days = retention_days()
    if days is None:
        return {'days': None, 'anonymised': 0}
    ids = [r['id'] for r in query(
        """SELECT c.complaint_id AS id FROM dbo.complaint c
           JOIN dbo.complaint_status s ON s.code = c.status_code AND s.is_open = 0
           WHERE c.anonymised_at IS NULL
             AND COALESCE(c.closed_at, c.resolved_at, c.updated_at) < DATEADD(DAY, -?, SYSUTCDATETIME())""", days)]
    if not ids:
        return {'days': days, 'anonymised': 0}
    with transaction() as cur:
        done = anonymise(ids, f'retention period of {days} days after closing', user_code, cur)
        audit('ANONYMISE', 'complaint', f'{done} complaints', user_code, request,
              f'Retention: closed more than {days} days ago', cur=cur)
    log.info('retention: %s complaints anonymised (closed more than %s days ago)', done, days)
    return {'days': days, 'anonymised': done}


def encrypt_existing() -> dict:
    """Encrypts contact details and register rows saved in plain text. Safe to run again."""
    complaints = 0
    with transaction() as cur:
        cur.execute("""SELECT complaint_id, citizen_mobile, citizen_address, category_code, description_clean
                       FROM dbo.complaint
                       WHERE (citizen_mobile IS NOT NULL AND citizen_mobile NOT LIKE 'e1:%')
                          OR (citizen_address IS NOT NULL AND citizen_address NOT LIKE N'e1:%')""")
        for r in cur.fetchall():
            mobile = None if pii.is_encrypted(r.citizen_mobile) else r.citizen_mobile
            sets, params = [], []
            if mobile:
                sealed, digest, last4 = pii.mobile_columns(mobile)
                sets += ['citizen_mobile = ?', 'citizen_mobile_hash = ?', 'citizen_mobile_last4 = ?',
                         'dedupe_hash = ?']
                params += [sealed, digest, last4, pii.dedupe_hash(mobile, r.category_code, r.description_clean or '')]
            if r.citizen_address and not pii.is_encrypted(r.citizen_address):
                sets.append('citizen_address = ?')
                params.append(pii.encrypt(r.citizen_address))
            cur.execute(f'UPDATE dbo.complaint SET {", ".join(sets)} WHERE complaint_id = ?', *params, r.complaint_id)
            complaints += 1
        # Complaints without a mobile still need the keyed duplicate hash
        cur.execute("""SELECT complaint_id, category_code, description_clean FROM dbo.complaint
                       WHERE citizen_mobile IS NULL AND anonymised_at IS NULL""")
        for r in cur.fetchall():
            cur.execute('UPDATE dbo.complaint SET dedupe_hash = ? WHERE complaint_id = ?',
                        pii.dedupe_hash(None, r.category_code, r.description_clean or ''), r.complaint_id)
        cur.execute("""SELECT row_id, raw_data, cleaned_data FROM dbo.import_row
                       WHERE raw_data NOT LIKE N'{"enc"%' AND raw_data <> N'{}'
                          OR (cleaned_data IS NOT NULL AND cleaned_data NOT LIKE N'{"enc"%')""")
        rows = cur.fetchall()
        for r in rows:
            raw = r.raw_data if r.raw_data in ('{}',) else pii.seal_json(pii.open_json(r.raw_data))
            cleaned = None if r.cleaned_data is None else pii.seal_json(pii.open_json(r.cleaned_data))
            cur.execute('UPDATE dbo.import_row SET raw_data = ?, cleaned_data = ? WHERE row_id = ?',
                        raw, cleaned, r.row_id)
    return {'complaints': complaints, 'registerRows': len(rows)}
