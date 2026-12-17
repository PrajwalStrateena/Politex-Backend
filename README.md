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
  Searching by mobile number is only possible for those roles.
- **Audit log** (`dbo.audit_log`): sign-ins, failed sign-ins, sign-outs, reveals, password changes and resets,
  refused calls, and every change to master data.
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
                             all limited to the user's area; no citizen contact data)
  api/routes/alerts.py  GET  /api/alerts (status, rule, from, to, paging), /api/alerts/rules
                        PATCH /api/alerts/{id}/seen (audited, safe to repeat)
  services/alert_job.py runs dbo.usp_run_alert_rules hourly in the API (APScheduler; SQL Server app lock so
                             only one process runs it; ALERT_JOB_ENABLED / ALERT_JOB_MINUTES)
  api/routes/masters.py GET  /api/masters/{key} (page, pageSize, sort, search, filter.<field>),
                             /api/masters/{key}/options, /api/masters/{key}/{id},
                             /api/masters/geography/{id|root}/children, /{id}/path, /search?q=
                        POST /api/masters/{key}, PUT /{id}, POST /{id}/activate|deactivate, DELETE /{id},
                             POST /{key}/import, POST /geography/{id}/move
  api/routes/complaints.py
                        GET  /api/complaints (filters, paging), /meta, /{ticket}
                        POST /api/complaints, PATCH /{ticket}, POST /{ticket}/status, /{ticket}/events,
                             /{ticket}/attachments (multipart); GET /{ticket}/attachments/{id}
  api/routes/imports.py Excel / CSV office registers: POST /api/imports (multipart upload),
                             POST /{id}/preview (column mapping, defaults, per-row fixes), POST /{id}/commit;
                             GET /api/imports (history), /{id}
  services/cleaning.py  Marathi/Hindi text cleanup, mobile and date standardisation, place-name and
                             category matching used by the import
  core/db.py            SQL Server connection (pyodbc, ODBC Driver 18), transactions
  core/errors.py        ApiProblem: errors returned as {message, code, details}
storage/attachments/    complaint photos and PDFs (not in git; back it up with the database)
db/                     Politex.bak, politex_schema_and_seed.sql, README.md
  schemas/chat.py       request / response models
  services/llm.py       OpenAI-compatible client with provider fallback and streaming
  services/prompts.py   system prompts per mode + ground rules
```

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
