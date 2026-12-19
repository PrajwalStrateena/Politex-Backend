# Politex: personal data breach response plan

**Status: DRAFT, 18 Dec 2026.** The named people and the legal time limits below must be confirmed by the office
and by the lawyer (tracker H11 and H12) before real citizen data is entered.

## 1. Who

| Role | Person | Phone | E-mail |
| --- | --- | --- | --- |
| Privacy contact (receives requests, leads a breach response) | _to be named by the MLA office_ | | |
| Deputy (when the privacy contact is away) | _to be named_ | | |
| Technical lead (server, database, backups) | _to be named_ | | |
| MLA / PA (decides on public statements) | | | |
| Lawyer | | | |

The privacy contact's name, phone and e-mail are also entered in Politex under **Administration → Privacy**.
Every signed-in user can see them there, so staff know whom to call.

## 2. What counts as a breach

Anything that exposes, loses or changes citizen data without authority. For example:
- a laptop, phone, USB drive or **backup** with Politex data is lost or stolen
- someone signs in with another person's account, or an account behaves strangely (unknown sign-ins in
  **Administration → Audit log**, many "Refused" or "Failed sign-in" entries)
- citizen numbers or complaint lists are sent, printed, posted or exported to someone who should not have them
- the server, the database or `secrets/pii.key` (the key for citizen numbers) is copied by anyone not authorised
- ransomware, or data deleted or changed without explanation

**When in doubt, treat it as a breach and call the privacy contact.**

## 3. The first hour: contain

1. **Call the privacy contact.** Do not try to investigate alone. Do not delete anything.
2. Write down what you saw, when, and on which computer.
3. The technical lead, as needed:
   - deactivates suspected accounts (**Masters → Users → Deactivate** signs them out everywhere at once)
   - resets passwords (`python -m app.cli reset-password --code <user>`)
   - disconnects an infected computer from the network (do not switch it off: memory may hold evidence)
   - if `secrets/pii.key` may be exposed: plan a new key with the developer (all numbers must be re-encrypted)
4. Keep the evidence: export the **Audit log** for the period (filter by dates) and copy `db/ops/backup.log`.

## 4. Within 24 hours: assess

Answer these and record the answers in the incident log (section 6):
- What data: names, mobile numbers, addresses, complaint text, attachments? How many citizens?
- Was it readable? Citizen mobiles and addresses are **encrypted in the database** and backups are encrypted
  (once H08 is switched on). A copy of the database alone does not show them, unless the key leaked too.
- How did it happen, is it still going on, and is it contained?
- What harm can it cause the citizens (calls, threats, fraud, embarrassment)?

## 5. Who is told, and how fast

The Digital Personal Data Protection Act, 2023 and the DPDP Rules, 2025 require a breach to be reported to
**the Data Protection Board of India** and to **each affected citizen**. As we understand the Rules (the lawyer
confirms in H12):

| Who | When | How |
| --- | --- | --- |
| Each affected citizen | Without delay | Phone call or SMS in Marathi: what happened, what data, what we are doing, what they can do, the privacy contact's number |
| Data Protection Board of India | Without delay; a detailed report **within 72 hours** of becoming aware | As the Board prescribes (online). Nature, extent, timing, likely impact, what was done, and the citizen notifications |
| CERT-In | Within **6 hours** for listed cyber incidents, **if it applies to the office** (lawyer to confirm) | incident@cert-in.org.in |
| Police (cyber cell) | Theft, hacking, threats | Complaint at the cyber police station |

The MLA or PA approves any public statement. Staff do not talk to the media.

## 6. Incident log

Keep one entry per incident (a register in the office is fine):
date and time found · found by · what happened · data and number of citizens · contained when and how ·
Board notified (date, reference) · citizens notified (date, how many) · cause · what was changed so it does
not happen again · closed by and when.

## 7. After every incident

Within two weeks the privacy contact and the technical lead review what happened and what changes:
accounts and roles, training, backups, the server, this plan. Record it in the incident log.

## 8. Ongoing protections already in Politex

- Sign-in per person, lock after 5 wrong passwords, sessions end after 12 h (2 h unused)
- Every API call checks the role; field staff see only their area
- Citizen mobiles and addresses masked on screen; "Show contact" only for permitted roles and audited
- Mobiles and addresses **encrypted in the database** (key kept apart from backups)
- **Audit log** of every change, export, contact reveal and sign-in (Administration → Audit log)
- Retention: citizen details removed after the agreed period; deletion on request (Administration → Privacy)
- Encrypted, checked, off-machine backups and a monthly restore test (`db/ops`, tracker H08)
