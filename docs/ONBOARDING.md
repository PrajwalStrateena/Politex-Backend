# Onboarding a new politician's office

One Politex installation serves many offices. Each office (a *tenant*) gets:

| | Where | Shared with other offices? |
| --- | --- | --- |
| Its own SQL Server database (`Politex_<CODE>`) | same SQL Server | No: users, sessions, complaints, voters, families, audit log are all in it |
| Its own files (attachments, PDFs) | `storage/tenants/<CODE>/` | No |
| Its own encryption key for citizen numbers | `secrets/tenants/<CODE>/pii.key` | No: one office's key opens nothing of another's |
| Its web address | `<code>.<TENANT_BASE_DOMAIN>` or a hostname you list | – |

The catalog database (`CATALOG_DB`) only lists offices and how to reach them; it holds no citizen data.
Rival politicians on the same installation can never see each other's data, even through a bug in a query,
because their data is not in the same database.

## Once per installation

In `Politex-Backend/.env`:

```ini
CATALOG_DB=PolitexCatalog
TENANT_BASE_DOMAIN=politex.in        # offices open at <code>.politex.in
```

```bash
python -m app.cli tenant init-catalog
```

The existing Sangamner database keeps working as an office, with its files and key where they are:

```bash
python -m app.cli tenant register --code SANGAMNER --name "Sangamner MLA office" --db Politex \
       --storage-dir storage --pii-key-file secrets/pii.key --host sangamner.politex.in
```

## For each new office (about 15 minutes plus data gathering)

### 1. Collect the data (the data pack)

Copy `db/tenant/data-pack-template/` to a new folder and fill the CSV files from public sources. Every file is
optional; start with what you have and load more later (loading again updates rows, never duplicates them).

| File | What | Where to get it |
| --- | --- | --- |
| `sources.csv` | where each figure came from (source 1's notes = "area covered") | – |
| `geography.csv` | tehsils, council, villages (with Marathi names and other spellings in `aliases`) | Census 2011 village directory, LGD, Wikipedia taluka pages |
| `circles.csv`, `ac_villages.csv` | revenue circles, which villages are in the AC, polling station (part) numbers | the AC map of the District Election Officer (CEO site → maps), CEO polling station list |
| `local_bodies.csv` | Zilla Parishad gats, Panchayat Samiti gans (with their villages) and Nagar Parishad prabhags (with their parts); the Voter roll then splits voters by them | the State Election Commission's ward / gat-gan formation order (Collector or SEC site, before each local election); can also be entered or imported on the Voter roll page |
| `boundaries.geojson` | village / circle / constituency outlines | DataMeet village boundaries (ODbL) |
| `elections.csv`, `candidates.csv` | assembly and Lok Sabha results | ECI results |
| `representatives.csv`, `pc_segments.csv` | MLAs and MPs by year; the Lok Sabha seat's segments | ECI, Wikipedia citing ECI |
| `facts.csv` | population, area, SC/ST share… | Census 2011 |
| `departments.csv` | the government offices complaints go to, with local names | the office itself |
| `profile.json` | Marathi name, Lok Sabha seat, MLA, office address | – |

Codes are yours to choose but must stay the same: `VIL-POHEGAON`, `TAL-KOPARGAON`, `ULB-KOPARGAON`. A village's
`parent` is its tehsil; a tehsil's parent is the constituency, `AC-<number>`.

`python -m app.cli --tenant SANGAMNER tenant export-pack packs/sangamner` writes Sangamner's pack: a complete,
working example of every file.

### 2. Create the office

```bash
python -m app.cli tenant create --code KOPARGAON --name "Kopargaon MLA office" \
       --ac-number 219 --constituency Kopargaon --constituency-mr कोपरगाव \
       --district Ahilyanagar --state Maharashtra --lok-sabha "Shirdi (SC)" \
       --admin-name "Office administrator" --admin-email admin@office.example \
       --pack packs/kopargaon
```

This creates the database with every migration, removes the sample constituency, loads the pack, creates the
key and folders, and prints the administrator's one-time password. **Back up the new key file** apart from the
database backups.

A pack for another constituency is refused (its `profile.json` AC number must match). A mistake in any file is
reported with its file and line, and nothing from that pack is loaded.

### 3. Load the office's own records (in the app, by the office)

- **Family list**: `python -m app.cli --tenant KOPARGAON import-families Families.pdf` (the voter software's
  "Voter Address Family" export). Unmatched village spellings are listed: add them as `aliases` in
  `geography.csv` and load the pack again, then re-import.
- **Voter roll**: Document reader → upload each part PDF from voters.eci.gov.in.
- **Form 20** (booth results): Document reader.
- **Old complaint registers**: Import (Excel / CSV).
- **Staff accounts**: Masters → Users.

### 4. Give it to the office

Point DNS for `kopargaon.politex.in` (or a wildcard `*.politex.in`) at the server. To add the office's own
domain: `python -m app.cli tenant hosts --code KOPARGAON --host kopargaon.politex.in --host seva.example.org`.

## Running the service

| Task | Command |
| --- | --- |
| List offices | `python -m app.cli tenant list` |
| Subscription lapsed: stop the office (data kept) | `python -m app.cli tenant suspend --code KOPARGAON --note "unpaid Dec"` |
| Restore it | `python -m app.cli tenant activate --code KOPARGAON` |
| After deploying a new version | `python -m app.cli tenant migrate --all` |
| Any account command for one office | `python -m app.cli --tenant KOPARGAON reset-password --code ADMIN` |

The hourly alert rules, nightly retention and event reminders run for every active office, each in its own
database.

**Rule for new migrations**: a migration in `db/migrations` changes the schema or the lists every office shares.
Never put one office's places or results in a migration: they go in that office's data pack.

## Limits today

- One assembly constituency per office. An MP's office (six segments) would need the profile and the voter map
  to take several ACs.
- Offices are created from the command line by Politex staff, not by a self-service sign-up page.
- Shared lists (complaint categories, departments' kinds, parties) start the same for every office; each office
  edits its own copy under Masters.
- Marathi is the second language throughout. Another state needs its language added to the app's translations.
