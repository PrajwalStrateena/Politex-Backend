"""
Administration from the command line (run on the server, from Politex-Backend).

Accounts (in a multi-office installation, name the office first with --tenant CODE):

  .venv\\Scripts\\python -m app.cli create-user --code USR-001 --name "Full Name" --email name@office.in --role ADMIN
  .venv\\Scripts\\python -m app.cli reset-password --code USR-001
  .venv\\Scripts\\python -m app.cli list-users
  .venv\\Scripts\\python -m app.cli encrypt-pii      (once, after migration 006)
  .venv\\Scripts\\python -m app.cli --tenant SANGAMNER import-families Families.pdf
  .venv\\Scripts\\python -m app.cli check-purpose-wall   (complaints and campaign data kept apart in SQL Server)

Each account command prints a one-time password. The person must choose their own password when they first sign
in. Use this for the first administrator; after that, administrators manage accounts under Masters > Users.

Offices (tenants; see app/core/tenancy.py and docs/ONBOARDING.md):

  python -m app.cli tenant init-catalog
  python -m app.cli tenant create --code KOPARGAON --name "Kopargaon MLA office" --ac-number 219 \\
         --constituency Kopargaon --district Ahilyanagar --state Maharashtra \\
         --admin-name "Office admin" --admin-email admin@example.in [--pack packs/kopargaon] [--host ...]
  python -m app.cli tenant register --code SANGAMNER --name "Sangamner MLA office" --db Politex \\
         --storage-dir storage --pii-key-file secrets/pii.key        (an office made before the catalog)
  python -m app.cli tenant list
  python -m app.cli tenant migrate --all                             (after every new version)
  python -m app.cli --tenant KOPARGAON tenant load-pack packs/kopargaon
  python -m app.cli --tenant SANGAMNER tenant export-pack packs/sangamner
  python -m app.cli tenant suspend --code KOPARGAON   /   tenant activate --code KOPARGAON
  python -m app.cli tenant hosts --code KOPARGAON --host kopargaon.politex.in --host office.example.org
"""

import argparse
import sys
from contextlib import nullcontext
from pathlib import Path

from app.core import tenancy
from app.core.auth import audit, end_all_sessions, hash_password, temporary_password
from app.core.config import get_settings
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


def _tenant_commands(args) -> None:
    from app.services import data_pack, provisioning as prov

    try:
        if args.tenant_command == 'init-catalog':
            print(f'Catalog ready in database {prov.init_catalog()}.')
        elif args.tenant_command == 'create':
            profile = {'acNumber': args.ac_number, 'name': args.constituency, 'nameMr': args.constituency_mr,
                       'nameHi': args.constituency_hi, 'district': args.district, 'districtMr': args.district_mr,
                       'state': args.state, 'lokSabha': args.lok_sabha, 'reservation': args.reservation,
                       'mlaName': args.mla}
            contact = {'name': args.contact_name, 'email': args.contact_email, 'phone': args.contact_phone,
                       'plan': args.plan}
            print(f'Creating office {args.code.upper()}: database, schema, shared lists...')
            tenant = prov.create_tenant(args.code, args.name, profile, args.host, args.db, contact)
            print(f'  database {tenant.db_name}, files in {tenant.attachments_dir.parent}, key {tenant.key_file}')
            print("  BACK UP THE KEY FILE apart from the database backups: without it the office's citizen "
                  'numbers cannot be read.')
            with tenancy.use_tenant(tenant):
                if args.pack:
                    _print_counts(data_pack.load(Path(args.pack)))
                    prov.log_action(tenant.code, 'PACK_LOADED', args.pack)
                create_user(args.admin_code, args.admin_name, args.admin_email, 'ADMIN', None)
            base = get_settings().tenant_base_domain
            hosts = list(tenant.hostnames) + ([f'{tenant.code.lower()}.{base}'] if base else [])
            print(f'Office {tenant.code} is ready' + (f' at {", ".join(hosts)}.' if hosts else
                  '. Give it a web address with `tenant hosts` (or set TENANT_BASE_DOMAIN).'))
        elif args.tenant_command == 'register':
            tenant = prov.register_existing(args.code, args.name, args.db, args.host, args.storage_dir,
                                            args.pii_key_file)
            print(f'Listed {tenant.code} (database {tenant.db_name}, files in {tenant.attachments_dir.parent}, '
                  f'key {tenant.key_file}).')
        elif args.tenant_command == 'list':
            for t in prov.list_tenants():
                print(f"{t['code']:<16} {t['status']:<10} {t['db_name']:<24} {t['display_name']}"
                      f"  {t['hostnames'] or ''}")
        elif args.tenant_command in ('suspend', 'activate', 'archive'):
            status = {'suspend': 'SUSPENDED', 'activate': 'ACTIVE', 'archive': 'ARCHIVED'}[args.tenant_command]
            prov.set_status(prov.check_code(args.code), status, args.note)
            print(f'{args.code.upper()} is now {status}.')
        elif args.tenant_command == 'hosts':
            prov.set_hostnames(prov.check_code(args.code), args.host)
            print(f'{args.code.upper()}: {", ".join(args.host) or "no hostnames"}.')
        elif args.tenant_command == 'migrate':
            every = args.all or not get_settings().multi_tenant
            offices = list(tenancy.tenants(refresh=True).values()) if every else [tenancy.current_tenant()]
            for t in offices:
                ran = prov.migrate_tenant(t)
                print(f"{t.code:<16} {t.db_name:<24} {', '.join(ran) if ran else 'up to date'}")
        elif args.tenant_command == 'load-pack':
            _print_counts(data_pack.load(Path(args.folder)))
            if get_settings().multi_tenant:
                prov.log_action(tenancy.current_code(), 'PACK_LOADED', args.folder)
        elif args.tenant_command == 'export-pack':
            for name, n in data_pack.export(Path(args.folder)).items():
                print(f'  {name:<22} {n:>6} rows')
    except (prov.ProvisioningError, data_pack.PackError, tenancy.UnknownTenant) as error:
        sys.exit(f'Error: {error}')


def _print_counts(counts: dict) -> None:
    for name, c in counts.items():
        print(f"  {name:<24} {c['added']:>5} added  {c['updated']:>5} updated  {c['same']:>5} unchanged")


def _tenant_parser(sub) -> None:
    t = sub.add_parser('tenant', help='offices: create, list, migrate, load data packs')
    ts = t.add_subparsers(dest='tenant_command', required=True)
    ts.add_parser('init-catalog', help='create the catalog database (CATALOG_DB) and its tables')
    tc = ts.add_parser('create', help='a new office with its own database, files and key')
    tc.add_argument('--code', required=True, help='e.g. KOPARGAON (capitals, digits, _)')
    tc.add_argument('--name', required=True, help='office name, e.g. "Kopargaon MLA office"')
    tc.add_argument('--ac-number', required=True, type=int, help='assembly constituency number')
    tc.add_argument('--constituency', required=True, help='constituency name in English')
    tc.add_argument('--constituency-mr')
    tc.add_argument('--constituency-hi')
    tc.add_argument('--district', required=True)
    tc.add_argument('--district-mr')
    tc.add_argument('--state', required=True)
    tc.add_argument('--lok-sabha', help='Lok Sabha seat, e.g. "Shirdi (SC)"')
    tc.add_argument('--reservation', help='General, SC or ST')
    tc.add_argument('--mla', help='sitting MLA')
    tc.add_argument('--host', action='append', default=[], help='web address of the office (repeat for more)')
    tc.add_argument('--db', help='database name (default Politex_<CODE>)')
    tc.add_argument('--pack', help='data pack folder to load straight away')
    tc.add_argument('--admin-code', default='ADMIN')
    tc.add_argument('--admin-name', required=True)
    tc.add_argument('--admin-email', required=True)
    tc.add_argument('--contact-name')
    tc.add_argument('--contact-email')
    tc.add_argument('--contact-phone')
    tc.add_argument('--plan', help='subscription plan name, for your records')
    tr = ts.add_parser('register', help='list an existing database (made before the catalog) as an office')
    tr.add_argument('--code', required=True)
    tr.add_argument('--name', required=True)
    tr.add_argument('--db', required=True)
    tr.add_argument('--host', action='append', default=[])
    tr.add_argument('--storage-dir', help='its files folder (holding attachments/ and documents/)')
    tr.add_argument('--pii-key-file', help='its encryption key file')
    ts.add_parser('list', help='every office in the catalog')
    for name, text in (('suspend', "refuse the office's requests (subscription lapsed); data kept"),
                       ('activate', 'serve the office again'), ('archive', 'office left; data kept until deleted')):
        ss = ts.add_parser(name, help=text)
        ss.add_argument('--code', required=True)
        ss.add_argument('--note')
    th = ts.add_parser('hosts', help='set the web addresses of an office')
    th.add_argument('--code', required=True)
    th.add_argument('--host', action='append', default=[])
    tm = ts.add_parser('migrate', help='bring the office database(s) up to date')
    tm.add_argument('--all', action='store_true', help='every office in the catalog')
    tl = ts.add_parser('load-pack', help='load a data pack folder into the office (--tenant)')
    tl.add_argument('folder')
    te = ts.add_parser('export-pack', help="write the office's public data as a data pack")
    te.add_argument('folder')


def main() -> None:
    parser = argparse.ArgumentParser(prog='python -m app.cli', description='Politex administration')
    parser.add_argument('--tenant', help='office code (installations serving several offices)')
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
    sub.add_parser('check-purpose-wall', help='prove complaints and campaign data cannot be read together')
    demo = sub.add_parser('demo-data', help='sample complaints, alerts, events, work done and AI suggestions to try '
                                         'the AI features; remove deletes exactly what load added')
    demo.add_argument('action', choices=['load', 'remove'])
    _tenant_parser(sub)
    args = parser.parse_args()

    multi = get_settings().multi_tenant
    office_work = args.command != 'tenant' or args.tenant_command in ('load-pack', 'export-pack') or (
        args.tenant_command == 'migrate' and not args.all)
    if office_work and multi and not args.tenant:
        sys.exit('This installation serves several offices: name one with --tenant CODE (see `tenant list`).')
    try:
        office = tenancy.use_tenant(args.tenant) if args.tenant and multi else nullcontext()
        with office:
            _run(args)
    except tenancy.UnknownTenant as error:
        sys.exit(f'Error: {error}')


def _run(args) -> None:
    if args.command == 'tenant':
        _tenant_commands(args)
    elif args.command == 'create-user':
        create_user(args.code, args.name, args.email, args.role, args.mobile)
    elif args.command == 'reset-password':
        reset_password(args.code)
    elif args.command == 'import-families':
        from app.services.families import load
        result = load(Path(args.file), args.by)
        print(f"Loaded {result['families']} families ({result['people']} people), {result['withVillage']} with a "
              f"village, {result['withLocality']} with a locality")
        for raw, code, how, n in result['matches']:
            print(f'  {n:>6}  {raw or "(blank)":<42} -> {code or "-":<24} {how}')
    elif args.command == 'check-purpose-wall':
        from app.services.purpose_check import run
        results = run()
        for ok, text in results:
            print(('PASS ' if ok else 'FAIL ') + text)
        failed = sum(1 for ok, _ in results if not ok)
        print(f'{len(results) - failed} passed, {failed} failed')
        if failed:
            sys.exit(1)
    elif args.command == 'demo-data':
        from app.services import demo_data
        if args.action == 'load':
            try:
                print('Demo data loaded:', demo_data.load())
            except RuntimeError as error:
                sys.exit(f'Error: {error}')
        else:
            print('Demo data removed:', demo_data.remove() or 'nothing was loaded')
    elif args.command == 'encrypt-pii':
        from app.services.privacy import encrypt_existing
        print('Encrypted: {complaints} complaints, {registerRows} imported register rows'.format(**encrypt_existing()))
    else:
        list_users()


if __name__ == '__main__':
    main()
