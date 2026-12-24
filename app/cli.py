"""
Account administration from the command line (run on the server, from Politex-Backend):

  .venv\\Scripts\\python -m app.cli create-user --code USR-001 --name "Full Name" --email name@office.in --role ADMIN
  .venv\\Scripts\\python -m app.cli reset-password --code USR-001
  .venv\\Scripts\\python -m app.cli list-users
  .venv\\Scripts\\python -m app.cli encrypt-pii      (once, after migration 006)

Each prints a one-time password. The person must choose their own password when they first sign in.
Use this for the first administrator; after that, administrators manage accounts under Masters > Users.
"""

import argparse
import sys

from app.core.auth import audit, end_all_sessions, hash_password, temporary_password
from app.core.db import query, query_one, transaction


def create_user(code: str, name: str, email: str, role: str, mobile: str | None) -> None:
    code, email = code.strip().upper(), email.strip().lower()
    if query_one('SELECT 1 AS ok FROM dbo.role WHERE code = ?', role) is None:
        sys.exit(f'Unknown role {role}. Roles: ' + ', '.join(r['code'] for r in query('SELECT code FROM dbo.role')))
    if query_one('SELECT 1 AS ok FROM dbo.app_user WHERE code = ? OR LOWER(email) = ?', code, email):
        sys.exit(f'A user with code {code} or e-mail {email} already exists. Use reset-password instead.')
    password = temporary_password()
    with transaction() as cur:
        cur.execute("""INSERT INTO dbo.app_user (code, full_name, email, mobile, role_code, password_hash,
                         must_change_password, password_changed_at) VALUES (?, ?, ?, ?, ?, ?, 1, SYSUTCDATETIME())""",
                    code, name.strip(), email, mobile, role, hash_password(password))
        audit('INSERT', 'app_user', code, 'cli', cur=cur, changes='created from the command line')
    print(f'Created {code} ({name}, {email}, role {role}).')
    print(f'One-time password: {password}')
    print('They must choose their own password when they first sign in.')


def reset_password(code: str) -> None:
    code = code.strip().upper()
    row = query_one('SELECT full_name, email FROM dbo.app_user WHERE code = ?', code)
    if row is None:
        sys.exit(f'No user {code}.')
    password = temporary_password()
    with transaction() as cur:
        cur.execute("""UPDATE dbo.app_user SET password_hash = ?, must_change_password = 1, failed_logins = 0,
                         locked_until = NULL, active = 1, password_changed_at = SYSUTCDATETIME() WHERE code = ?""",
                    hash_password(password), code)
        end_all_sessions(code, cur=cur)
        audit('PASSWORD_RESET', 'app_user', code, 'cli', cur=cur)
    print(f'Reset {code} ({row["full_name"]}, {row["email"]}).')
    print(f'One-time password: {password}')


def list_users() -> None:
    for r in query("""SELECT code, full_name, email, role_code, active, last_login_at FROM dbo.app_user ORDER BY code"""):
        state = 'active' if r['active'] else 'inactive'
        print(f"{r['code']:<10} {r['role_code']:<12} {state:<9} {r['email']:<36} {r['full_name']}"
              f"  last sign-in: {r['last_login_at'] or 'never'}")


def main() -> None:
    parser = argparse.ArgumentParser(prog='python -m app.cli', description='Politex account administration')
    sub = parser.add_subparsers(dest='command', required=True)
    c = sub.add_parser('create-user', help='create an account with a one-time password')
    c.add_argument('--code', required=True)
    c.add_argument('--name', required=True)
    c.add_argument('--email', required=True)
    c.add_argument('--role', required=True, help='ADMIN, MLA, PA, OFFICE_HEAD, OPERATOR, FIELD, VIEWER')
    c.add_argument('--mobile')
    r = sub.add_parser('reset-password', help='new one-time password; signs the user out everywhere')
    r.add_argument('--code', required=True)
    sub.add_parser('list-users', help='list accounts')
    sub.add_parser('encrypt-pii', help='encrypt citizen mobiles, addresses and register rows saved in plain text')
    fam = sub.add_parser('import-families', help='load the family list exported by the voter software (PDF or CSV)')
    fam.add_argument('file', help='Families.pdf (the "Voter Address Family" report) or families_flat.csv')
    fam.add_argument('--by', help='user code recorded as the loader')
    args = parser.parse_args()
    if args.command == 'create-user':
        create_user(args.code, args.name, args.email, args.role, args.mobile)
    elif args.command == 'reset-password':
        reset_password(args.code)
    elif args.command == 'import-families':
        from pathlib import Path
        from app.services.families import load
        result = load(Path(args.file), args.by)
        print(f"Loaded {result['families']} families ({result['people']} people), {result['withVillage']} with a "
              f"village, {result['withLocality']} with a locality")
        for raw, code, how, n in result['matches']:
            print(f'  {n:>6}  {raw or "(blank)":<42} -> {code or "-":<24} {how}')
    elif args.command == 'encrypt-pii':
        from app.services.privacy import encrypt_existing
        print('Encrypted: {complaints} complaints, {registerRows} imported register rows'.format(**encrypt_existing()))
    else:
        list_users()


if __name__ == '__main__':
    main()
