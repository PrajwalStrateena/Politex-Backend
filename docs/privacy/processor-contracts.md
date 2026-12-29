# Data processor contracts (P03)

The MLA office is the **data fiduciary**: it decides why and how citizens' data is used. Every company that
handles that data for it is a **data processor**. Under the DPDP Act 2023 (s.8(2)) a fiduciary may use a processor
only under a valid contract. This page lists what to sign and what each contract must say. It is a checklist for
the office and its lawyer, not legal advice; the lawyer's review (tracker task H12) decides the final wording.

The app keeps the list and its status under **Administration > Privacy > Who processes citizens' data**. AI
providers appear there automatically from the server settings; the office adds the others and marks each contract
**Signed** (with the date) once it is in place. Citizens see the names, purposes and places with the privacy notice
at intake and at `/api/public/processors`.

## Who needs a contract

| Processor | Used for | Status today | How it is usually signed |
| --- | --- | --- | --- |
| Google (Gemini API / Vertex AI) | AI drafting, briefing, reading documents; complaint text once `AI_CLOUD_FOR_CITIZEN_DATA=true` | Pending | Accept Google Cloud's data processing terms in the Cloud console (billing account) |
| The model on the office computer (Ollama) | AI on complaint text | Not needed | Runs on the office's own machine: no third party |
| Meta (WhatsApp Business Cloud API) | Status updates to citizens who agreed (task P07) | Not started | Meta's business and data processing terms, accepted with the Business account |
| Speech-to-text provider (e.g. Sarvam, Bhashini) | Voice notes (task W04) | Not started | Written agreement or the provider's processing terms |
| Hosting (cloud server or data centre) | Runs the app and database, if not on the office's own server | Not started | The host's data processing agreement |
| SMS gateway, if used | Status updates | Not started | Written agreement |

Check each provider's current terms before signing; they change.

## What each contract must cover

- **Purpose only**: the processor uses the data only to provide its service to the office, never for its own
  purposes (no training models on it, no marketing).
- **No retention beyond need**: delete or return the data when the service ends; zero data retention where the
  provider offers it (some AI providers offer this on paid plans).
- **Where the data is processed**: country or cloud region (for AI: Mumbai, `asia-south1`, where available).
- **Security**: encryption in transit and at rest, access limited to staff who need it.
- **Breach notice**: the processor tells the office without delay, so the office can meet its own duty to inform
  the Data Protection Board and the citizens (see `breach-response-plan.md`).
- **Sub-processors**: listed, and the office told before new ones are added.
- **Audits and records**: the office can ask how its data was handled.
- **Election period**: nothing the processor receives is used for campaigning (Model Code of Conduct).

## After signing

1. Mark the contract **Signed** with its date under Administration > Privacy.
2. Keep the signed copy (or the accepted terms with the date and account) with the privacy papers.
3. Only then allow citizen data to go to that provider: for the cloud AI, set `AI_CLOUD_FOR_CITIZEN_DATA=true`.
