# Politex-Backend

FastAPI backend for POLITEX. It currently serves the **AI assistant** used by the MLA office:
questions about schemes and procedures, political issue analysis and narrative / message drafting,
in Marathi, Hindi or English.

## Getting started

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env            # then add at least one API key
uvicorn app.main:app --reload --port 8080
```

- API docs: http://localhost:8080/api/docs
- The frontend (`ems-frontend`, `npm run dev`) proxies `/api` to port 8080, so open the app at
  http://localhost:3000 and go to **AI Assistant**.

## Structure

```
app/
  main.py               app factory: CORS, routers under /api
  core/config.py        settings from .env (constituency, LLM providers)
  api/routes/health.py  GET  /api/health
  api/routes/chat.py    GET  /api/chat/config, POST /api/chat, POST /api/chat/stream (SSE)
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
