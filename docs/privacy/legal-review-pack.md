# Politex: pack for the legal review against the DPDP Act (tracker H12)

**For:** the office's lawyer. **Prepared:** 18 Dec 2026. **Asks:** confirm or correct each point in section 4,
and send back the wording to use. Nothing here is legal advice; it describes what the system does today.

## 1. What Politex is

A complaint (grievance) register for the MLA office, 217 Sangamner. Staff record complaints from walk-ins,
phone calls, WhatsApp and the Janata Darbar, forward them to government offices and follow up. Past paper or
Excel registers are imported. It runs on the office's own computer with SQL Server.

## 2. Personal data held

| Data | Why | Who can see it |
| --- | --- | --- |
| Citizen name | To identify and call back the complainant | Staff with access to the complaint |
| Mobile number | Follow-up calls | Masked (******1234); full number only for roles with "show contact", each view logged |
| Address (optional) | Site visits, letters | As for the mobile |
| Complaint text, place, category, dates | Handling the complaint | Staff; field staff only for their area |
| Photos / letters (optional) | Evidence for the office concerned | Staff with access to the complaint; each opening logged |
| Imported register rows | Bringing old registers in | Encrypted; removed with the complaint's citizen details |
| Staff accounts | Sign-in, who did what | Administrators |

Mobile numbers, addresses and imported register rows are encrypted in the database (AES-256). No Aadhaar,
caste, religion or political preference is asked for.

## 3. What happens to it

- **Shared with:** the government office the complaint is forwarded to (by staff, outside the system).
- **AI assistant (optional, off by default):** sends text typed by staff to Google Gemini or Groq (servers
  outside India). Mobiles, Aadhaar, PAN, e-mails and complainants' names are removed before sending. The
  developers recommend a paid tier or a local model before real complaints (tracker H04).
- **Retention:** citizen details are removed a set number of days after a complaint is closed; the period is
  not set yet (see 4c). Deletion on request is available to administrators.
- **Security:** see the breach response plan (`breach-response-plan.md`), section 8.

## 4. Questions for the lawyer

a. **Notice.** The draft notice (English below; a Marathi version is in the system as
`privacy_notice_mr`, version `2026-12-draft`). Does it meet Section 5 and the Rules (itemised data, purpose,
how to withdraw consent, how to complain to the Board, the privacy contact)? Please send the final Marathi and
English wording.

> The MLA office will use your name, mobile number, address and complaint only to follow up your complaint
> with the government office concerned. It will not be shared with anyone other than that office or used for
> any other purpose. You can ask the MLA office to remove your details at any time.

b. **Consent or legitimate use.** On 17 Dec 2026 the office asked to remove the consent tick-box from the
register form. What is the lawful basis for recording a complaint: consent (Section 6) or a legitimate use
(Section 7, e.g. the citizen voluntarily giving data for a purpose)? If consent, how should it be recorded for
phone and WhatsApp complaints, and how are citizens told (notice board, SMS, read aloud)? The system can store
the basis and notice version on each complaint.

c. **Retention period.** How long may citizen details be kept after a complaint is closed? The system needs
one number of days (minimum 30). What should happen to imported old registers?

d. **Deletion and other rights.** Citizens can ask for access, correction and deletion. Is deleting the name,
mobile, address and attachments while keeping the anonymous complaint (for counts) enough? What time limit
applies to answering a request?

e. **Breach reporting.** Please confirm the time limits in the breach plan (Board: without delay, detailed
report within 72 hours; citizens: without delay) and whether CERT-In's 6-hour reporting applies to the office.

f. **Data fiduciary.** Who is the Data Fiduciary: the MLA personally, the MLA office, or another body? Does
any part of the Act's exemptions for the State apply?

g. **Processors.** The developers and any AI provider: what written terms are needed?

h. **Children.** Complaints are sometimes made for or by a minor (e.g. a school issue). Does verifiable parental
consent apply, and how should staff handle it?

i. **Cross-border.** Does sending redacted text to an AI provider outside India need anything further?

## 5. What we need back

Final notice wording (Marathi and English); the lawful basis and how to record it; the retention period; the
answer time for requests; confirmed breach time limits; the name of the Data Fiduciary; processor terms.
These go into the system and the tracker (H06, H10, H11, H12).
