# Politex-Backend

FastAPI backend for POLITEX. It serves:

- **Constituency and election data** for 217 – Sangamner from the SQL Server database (`db/`)
- **Grievance tracking**: register complaints by ward, status workflow, SLA due dates, timeline, attachments
- **Masters** (geography, offices, categories, priorities, users, roles, cadre…): read, add, edit, import
- **Dashboard** complaint summary
- The **AI assistant** used by the MLA office (schemes and procedures, issue analysis, message drafting,
  in Marathi, Hindi or English)

## Getting started

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env            # then add at least one API key; DB_* defaults to local SQL Server
uvicorn app.main:app --reload --port 8080
```

- API docs: http://localhost:8080/api/docs
- The frontend (`ems-frontend`, `npm run dev`) proxies `/api` to port 8080, so open the app at
  http://localhost:3000 and sign in.

## Sign-in and accounts

Every API call except `/api/health` and `/api/auth/login` needs a signed-in user.

Create the first administrator from the command line. It prints a one-time password; the person
must choose their own at first sign-in:

```bash
.venv\Scripts\python -m app.cli create-user --code ADMIN --name "System administrator" --email admin@office.in --role ADMIN
.venv\Scripts\python -m app.cli reset-password --code ADMIN      # forgotten password
.venv\Scripts\python -m app.cli list-users
```

After that, administrators add staff under **Masters → Users** and give each a one-time password from
the row menu (**Set one-time password**). Field coordinators can be limited to an area (**Area** field):
they then see only complaints in that place and the villages under it.

| Role | Can |
| --- | --- |
| System administrator, MLA, PA | everything, including staff accounts and full citizen numbers |
| Office coordinator | register, forward, resolve and close complaints; see full citizen numbers |
| Data entry operator | register, forward and follow up complaints |
| Field coordinator | view complaints in their area; manage cadre |
| Viewer | view complaints and dashboards |

## Security

- **Passwords** are hashed with scrypt; at least 10 characters, not the user's name or e-mail.
  5 wrong passwords lock the account for 15 minutes; 30 failures from one computer block it for 15 minutes.
- **Sessions** are random tokens in an httpOnly, SameSite=Strict cookie. Only a SHA-256 of the token is stored,
  so a copy of the database cannot be used to sign in. A session ends after 12 hours, or 2 hours unused.
  Changing a password, a password reset, a role change or deactivation signs the person out everywhere.
- **Permissions** are checked by the API on every call (`app/core/auth.py`: `require(...)`); the screens only hide
  buttons. Refused calls are written to `dbo.audit_log` as `DENIED`.
- **Citizen numbers and addresses** are always masked in API responses. The full contact is only returned by
  `GET /api/complaints/{ticket}/contact` to roles with `pii.reveal`, and every call is audited (`REVEAL`).
  Searching by mobile number is only possible for those roles (a full number, or its last 4 digits).
- **Encryption of citizen contact details** (`app/services/pii.py`): mobile numbers, addresses and imported
  register rows are encrypted by the API (AES-256-GCM) before they reach the database; a keyed hash finds the
  same number for duplicate checks. The key is `PII_KEY` in `.env`, or `secrets/pii.key` (created on first
  start). **Back the key up apart from the database backups**: without it the numbers cannot be read. After
  migration 006, run `python -m app.cli encrypt-pii` once to encrypt rows saved before it.
- **Audit log** (`dbo.audit_log`, **Administration → Audit log**): sign-ins, failed sign-ins, sign-outs, reveals,
  password changes and resets, refused calls, every change to master data, every complaint created or changed
  (status, notes, attachments), imports, CSV exports and attachments opened, and privacy erasures. Rows name the
  record and the fields changed, never citizen details.
- **Retention and deletion** (`app/services/privacy.py`, **Administration → Privacy**): citizen details of
  complaints closed longer than the agreed period are removed every night at 02:30 (off until a period is set);
  administrators delete a citizen's details on request, by ticket or by mobile number. The complaint itself stays.
- **Backups and TDE** (`db/ops`): `enable_tde.sql` encrypts the database files (SQL Server Standard 2019+),
  `backup.ps1` makes an encrypted, verified backup and copies it off the machine (schedule it nightly),
  `test_restore.ps1` proves a backup restores. See `docs/privacy/` for the breach plan and the legal review pack.
- **AI assistant**: mobile, Aadhaar and PAN numbers, e-mail addresses and the names of citizens with complaints
  are removed from every message before it is sent to the provider (`app/services/redact.py`). It is a safety
  net, not a guarantee. Use a paid tier or a local model (Ollama) before real complaints are entered.
- **Browser hardening**: `X-Frame-Options: DENY`, `nosniff`, no caching of API responses, and writes from other
  websites are refused (`BAD_ORIGIN`).
- **HTTPS**: serve the app and API over HTTPS before real use (a reverse proxy such as IIS or nginx with the
  office's certificate), then set `COOKIE_SECURE=true` in `.env`, which also turns on HSTS. Give SQL Server a
  proper certificate and set `DB_TRUST_SERVER_CERTIFICATE=false`.

## Structure

```
app/
  main.py               app factory: CORS, routers under /api
  core/config.py        settings from .env (constituency, LLM providers)
  api/routes/health.py  GET  /api/health
  api/routes/chat.py    GET  /api/chat/config, POST /api/chat, POST /api/chat/stream (SSE)
  api/routes/constituency.py
                        GET  /api/constituency, /api/elections?type=AC|PC, /api/elections/{id},
                             /api/representatives?office=MLA|MP, /api/lok-sabha/segments
  api/routes/dashboard.py
                        GET  /api/dashboard/summary (KPI counts), /api/dashboard/needs-action,
                             /api/dashboard/wards, /trend, /breakdown?by=category|department
                             (the last three take from/to India dates, default 30 days, max 366;
                             all limited to the user's area; no citizen contact data). Every one takes
                             `ward` (a ward code) for the dashboard ward filter
  api/routes/work_done.py
                        GET  /api/work-done (page, search, type, consent, from/to), /meta; POST, PUT /{id},
                             DELETE /{id}: help given to people (jobs, schemes…). Mobiles encrypted; the full
                             number only with pii.reveal (each page audited). Needs migrations 009 to 011
  api/routes/super_data.py
                        GET  /api/super-data: Super Data, one contact list of resolved complaints, work done
                             and people who invited the MLA (dbo.vw_super_data, source COMPLAINT | WORK | EVENT).
                             Full numbers with pii.reveal (each page audited). Needs 009 to 012
  api/routes/events.py  GET  /api/events (from/to India dates, max 100 days; status, type, search), /meta,
                             /summary, /{id}; POST, PUT /{id}, PATCH /{id}/status, DELETE /{id}: the MLA's
                             invitations and functions for the calendar. Inviter mobiles encrypted like Work done.
                             Permissions events.view / events.manage (not given to VIEWER or FIELD: the schedule
                             says where the MLA will be). Needs migration 012
  api/routes/ai.py      GET  /api/ai/status; POST /api/ai/complaint/suggest (category, priority, summary),
                             /api/ai/complaint/{ticket}/reply (status message for the citizen),
                             /api/ai/event/{id}/message (wishes or thanks), /api/ai/briefing (dashboard figures).
                             Complaint text goes only to a model on this computer (Ollama) unless
                             AI_CLOUD_FOR_CITIZEN_DATA=true; event messages use a placeholder for the inviter's name;
                             the briefing sends counts only. Every call is audited (action AI). Needs migration 014
  api/routes/notifications.py
                        GET  /api/notifications (latest, unread count, 30 days), POST /{id}/read, /read-all:
                             the header bell. Read state per user
  services/notifications.py
                             notify() from the API (new invitation, moved, cancelled, accepted, declined);
                             run_event_reminders() every 5 minutes from the scheduler: "coming up" within 24 h
                             and "starting soon" within the event's reminder time, once each per start time
  api/routes/alerts.py  GET  /api/alerts (status, rule, ward, from, to, paging), /api/alerts/rules
                        PATCH /api/alerts/{id}/seen (audited, safe to repeat)
  services/alert_job.py runs dbo.usp_run_alert_rules hourly in the API (APScheduler; SQL Server app lock so
                             only one process runs it; ALERT_JOB_ENABLED / ALERT_JOB_MINUTES)
  api/routes/masters.py GET  /api/masters/{key} (page, pageSize, sort, search, filter.<field>),
                             /api/masters/{key}/options, /api/masters/{key}/{id},
                             /api/masters/geography/{id|root}/children, /{id}/path, /search?q=
                             alertRule: the alert thresholds (% rise, days, minimum count), edit only
                        POST /api/masters/{key}, PUT /{id}, POST /{id}/activate|deactivate, DELETE /{id},
                             POST /{key}/import, POST /geography/{id}/move
  api/routes/complaints.py
                        GET  /api/complaints (filters, paging), /meta, /{ticket}
                        POST /api/complaints, PATCH /{ticket}, POST /{ticket}/status, /{ticket}/events,
                             /{ticket}/attachments (multipart); GET /{ticket}/attachments/{id}
  api/routes/imports.py Excel / CSV office registers: POST /api/imports (multipart upload),
                             POST /{id}/preview (column mapping, defaults, per-row fixes), POST /{id}/commit;
                             GET /api/imports (history), /{id}
  api/routes/reference.py
                        GET /api/reference: geography levels, permissions, cadre designations and the
                             constituency, read from the database (the web app keeps no copies);
                             GET /api/public/profile (no sign-in): name and size for the sign-in page
  api/routes/audit.py   GET /api/audit (users.manage), POST /api/audit/export (CSV downloads are recorded)
  api/routes/privacy.py privacy contact, retention period, erase on request (users.manage)
  services/pii.py       encryption of citizen mobiles, addresses and register rows; keyed hashes
  services/privacy.py   anonymise, retention, encrypt-pii
  services/cleaning.py  Marathi/Hindi text cleanup, mobile and date standardisation, place-name and
                             category matching used by the import
  services/legacy_fonts.py
                        Kruti Dev / DevLys text to Unicode; finds legacy-font columns from the Excel font
                             (or a guess for CSV). Shree-Lipi is detected and flagged, not converted
  services/language.py  MR / HI / EN from the text, incl. Marathi and Hindi typed in English letters; used by
                             the import and when a complaint is registered without a language
  core/db.py            SQL Server connection (pyodbc, ODBC Driver 18), transactions
  core/errors.py        ApiProblem: errors returned as {message, code, details}
storage/attachments/    complaint photos and PDFs (not in git; back it up with the database)
db/                     Politex.bak, politex_schema_and_seed.sql, README.md
  schemas/chat.py       request / response models
  services/llm.py       OpenAI-compatible client with provider fallback and streaming
  services/prompts.py   system prompts per mode + ground rules
```

## Document reader (PDF to checked data)

`/api/documents` (screen: **Document reader**) turns PDFs into data the office checks before saving:

| Type | Saved to | Checks |
| --- | --- | --- |
| **Voter roll** (one part, as downloaded from the CEO site) | `campaign.elector`, its own schema; only roles with `campaign.view` (ADMIN, MLA, PA). Never joined with complaints, Work done or Super Data. | EPIC format, ages 18-120, gender and relation read from the printed labels, repeated serials or EPICs, **serial gaps** (a skipped voter), **count against the totals printed on the roll** |
| **Form 20** (booth-wise result sheet) | `dbo.booth_result`, `dbo.booth_candidate_votes` against an election | each row's candidate votes against its valid total and total; repeated booths; **column totals against the declared result** in Election history (this also matches the sheet's Marathi names to the candidates) |
| **Any table** (beneficiary lists, office replies…) | not saved: Excel download | same number of cells and columns on every row and page |

How a page is read, cheapest first (`app/services/doc_reader.py`): a PDF with a real text layer goes to the
model as text; Kruti Dev text is converted first (`legacy_fonts.py`); a scanned page goes as a picture, voter
roll pages cut into three strips at the white space between rows of boxes so no box is skipped. The model only
copies what is printed; code decides relation, gender and every check. **Read twice** reads each picture again
at another resolution and flags every field the two readings disagree on (double the cost).

Nothing is saved while a record is flagged (the office corrects it, accepts it as read, or leaves it out), and a
failed check over the whole document must be confirmed; both are in the audit log.

**Which model:** Form 20 has no personal data, so it uses the primary model (Gemini). Voter rolls and tables
hold names, so they use only the model on this computer unless `AI_CLOUD_FOR_CITIZEN_DATA=true` (paid plan).
The local Gemma model is **not good enough for scanned pages**: in tests it took 1-2 minutes per strip, dropped
EPIC digits, misspelled names and shifted Form 20 columns (the checks flagged every such row). Use a paid
Gemini Flash plan for real rolls. Cost is shown before reading: roughly Rs 50-80 per 30-page roll part (90 strip reads; the
model's thinking adds to the estimate), about double with Read twice (`DOC_PRICE_*`, `USD_TO_INR`).

Settings: `DOCUMENTS_DIR` (PDFs are kept on disk, outside the database, under `storage/`), `DOC_MAX_MB`,
`DOC_MAX_PAGES`, `DOC_DPI` / `DOC_CHECK_DPI`, `DOC_CLOUD_PARALLEL`, `DOC_REASONING_EFFORT`.
Database: run `db/migrations/015_document_reader.sql`.

## Choosing a model (free options)

Any OpenAI-compatible chat API works. Providers are tried in order, so a free-tier quota on the
primary falls through to the fallback.

| Use | Provider | Why |
| --- | --- | --- |
| Default (primary) | **Google Gemini Flash** via AI Studio | Free tier with no card, strong in Marathi and Hindi, long context. Check current limits and model names in AI Studio. |
| Fallback / speed | **Groq** (`openai/gpt-oss-120b`, Qwen, Llama) | Free developer tier, very fast. |
| Many models, one key | **OpenRouter** `:free` models | Small daily free quota; useful for trying models. |
| Private / offline | **Ollama** with Qwen 3, Gemma or Sarvam (Indic) models | Nothing leaves the machine; needs a decent GPU or CPU. |

Free tiers change often, and free-tier prompts may be used by the provider to improve their
models. For anything confidential (voter data, internal strategy), use a paid tier or a local
model.

## Ground rules built into the prompts

Every answer follows `GROUND_RULES` in `app/services/prompts.py`:
- no invented facts or figures; unknowns become `[verify: …]` placeholders
- no false allegations or personal attacks
- no religion / caste / community appeals and nothing that incites hatred (RP Act s.123, Model
  Code of Conduct)
- no misleading voting information
- no personal details of private citizens

The model can still be wrong: treat drafts as drafts and check facts before publishing.
