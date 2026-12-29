"""
Demo data: realistic sample complaints, alerts, events, Work done (with scheme work) and AI suggestions, so the
AI briefing, AI drafts and AI statistics can be tried on a fresh office.

  python -m app.cli demo-data load      adds the sample rows (once; refuses if already loaded)
  python -m app.cli demo-data remove    deletes exactly the rows it added

What was added is listed in app_setting 'demo_data' (ids per table), so removing it never touches real work.
Mobiles are made-up numbers 90000 0xxxx and are marked as test data in the details; never call them.
Everything is written through the same encryption as the screens (app/services/pii.py).
"""

import json
import random
from datetime import date, datetime, timedelta, timezone

from app.core.db import query, query_one, transaction
from app.services import pii

KEY = 'demo_data'
TAG = '[demo]'
IST = timedelta(minutes=330)

FIRST = ['Sunita', 'Rahul', 'Savita', 'Ganesh', 'Mangal', 'Sachin', 'Kavita', 'Dnyaneshwar', 'Rekha', 'Prakash',
         'Asha', 'Vikas', 'Shobha', 'Balasaheb', 'Pooja', 'Santosh', 'Lata', 'Nitin', 'Jyoti', 'Bhausaheb',
         'Anita', 'Sandip', 'Meena', 'Rajendra', 'Kalpana', 'Amol', 'Sarika', 'Dattatray', 'Usha', 'Kiran']
LAST = ['Thorat', 'Gunjal', 'Kanawade', 'Dighe', 'Khemnar', 'Waghchaure', 'Sangle', 'Deshmukh', 'Shelke',
        'Kolhe', 'Varpe', 'Navale', 'Pawar', 'Jadhav', 'Bhalerao', 'Shinde', 'Gaikwad', 'Kale']

# category: (texts, channel, priority) — Marathi as citizens write it, some English
COMPLAINTS = {
    'CAT-WATER': ['गावात आठ दिवसांपासून पिण्याचे पाणी नाही, टँकर पाठवावा.',
                  'Tanker comes only once a week for the wadi; 40 families without drinking water.',
                  'विहिरीचे पाणी आटले आहे, ग्रामपंचायतीकडे टँकरची मागणी केली पण उत्तर नाही.'],
    'CAT-TRANSFORMER': ['गावातील डीपी जळाली आहे, चार दिवसांपासून वीज नाही.',
                        'Transformer failed near the school; farm pumps and houses without power.'],
    'CAT-AGRI-PUMP': ['शेती पंपाला रात्रीच वीज मिळते, दिवसा आठ तास वीज द्यावी.',
                      'Three-phase supply for farm pumps only 4 hours, crops drying.'],
    'CAT-CANAL': ['कालव्याचे आवर्तन वेळेवर सुटले नाही, शेवटच्या भागात पाणी पोहोचत नाही.',
                  'Canal rotation skipped our tail-end fields for the second time this season.'],
    'CAT-ROAD': ['वाडीकडे जाणारा रस्ता पूर्ण खराब झाला आहे, शाळकरी मुलांना त्रास होतो.',
                 'Village road full of potholes after the rains; ambulance cannot reach.'],
    'CAT-LADKI-BAHIN': ['लाडकी बहीण योजनेचा मागील दोन महिन्यांचा हप्ता जमा झाला नाही.',
                        'Ladki Bahin instalment stopped after Aadhaar seeding; bank says check with office.'],
    'CAT-RATION': ['रेशन कार्डमध्ये मुलीचे नाव जोडायचे आहे, तहसील कार्यालयात अर्ज प्रलंबित.',
                   'Ration shop gives less grain than the entitlement for three months.'],
    'CAT-SATBARA': ['सातबारा उताऱ्यावर नावात चूक आहे, दुरुस्तीसाठी तलाठ्याकडे अर्ज दिला आहे.'],
    'CAT-FERFAR': ['वडिलांच्या निधनानंतर वारस नोंदीचा फेरफार सहा महिन्यांपासून प्रलंबित.'],
    'CAT-JJM': ['जल जीवन मिशनची पाईपलाईन अर्धवट सोडली आहे, नळ जोडणी झाली नाही.',
                'Jal Jeevan Mission tank built but no water supply started yet.'],
    'CAT-HEALTH': ['प्राथमिक आरोग्य केंद्रात डॉक्टर नियमित येत नाहीत.',
                   'PHC has no snake-bite medicine in stock; patients sent to Sangamner.'],
    'CAT-CROP-INSURANCE': ['पीक विमा दावा मंजूर होऊनही रक्कम खात्यात जमा झाली नाही.'],
    'CAT-CERTIFICATE': ['उत्पन्नाचा दाखला मिळण्यास उशीर होत आहे, शिष्यवृत्तीची मुदत संपत आहे.'],
    'CAT-PIPELINE': ['मुख्य पाईपलाईन फुटली आहे, रस्त्यावर पाणी वाहत आहे.'],
    'CAT-CULVERT': ['ओढ्यावरील मोरी पावसात वाहून गेली, गावाचा संपर्क तुटला.'],
}
# Hot spots: several fresh complaints of one kind in one village, so the alert rules raise a spike
HOT_SPOTS = [('CAT-WATER', 6), ('CAT-TRANSFORMER', 4)]
CHANNELS = ['WALK_IN', 'WALK_IN', 'PHONE', 'WHATSAPP', 'JANATA_DARBAR', 'LETTER']

EVENTS = [  # (type, title, days from today, hour, status, organisation)
    ('WEDDING', 'Wedding of the Thorat family', 2, 12, 'INVITED', None),
    ('RELIGIOUS', 'Harinam saptah closing kirtan', 3, 19, 'ACCEPTED', 'Vitthal Mandir trust'),
    ('INAUGURATION', 'Inauguration of the new water tank (JJM)', 5, 10, 'INVITED', 'Gram Panchayat'),
    ('PUBLIC', 'Janata Darbar at the village hall', 6, 11, 'ACCEPTED', None),
    ('SAMAJ', 'Maratha samaj melava', 12, 17, 'INVITED', 'Samaj mandal'),
    ('SPORTS', 'Kabaddi tournament prize distribution', -4, 18, 'ATTENDED', 'Yuva mandal'),
    ('EDUCATION', 'School annual gathering', -9, 10, 'ATTENDED', 'Zilla Parishad school'),
    ('CONDOLENCE', 'Dashkriya vidhi', -2, 9, 'ATTENDED', None),
]

WORK = [  # (type, description)
    ('JOB', 'Recommendation letter for the MIDC job fair; selected as machine operator'),
    ('MEDICAL', 'Mahatma Phule Jan Arogya Yojana approval for heart surgery at Ahilyanagar'),
    ('EDUCATION', 'Admission in the government ITI, electrician trade'),
    ('DOCUMENT', 'Caste validity certificate issued after follow-up with the committee'),
    ('FINANCIAL', 'Help from the Chief Minister Relief Fund after the house fire'),
    ('SCHEME', 'Sanjay Gandhi Niradhar pension sanctioned'),
    ('MEDICAL', 'Free cataract operation arranged at the district hospital'),
    ('JOB', 'Apprenticeship at the sugar factory'),
]

SCHEMES = [  # (title, type, description, people, days ago)
    ('PM Awas Yojana (Gramin): houses sanctioned', 'SCHEME',
     'Follow-up with the Panchayat Samiti for the pending 2026-27 list; first instalment released', 10, 20),
    ('Ladki Bahin Yojana: applications approved at the camp', 'SCHEME',
     'Camp at the Gram Panchayat; forms filled, Aadhaar seeding fixed and applications approved', 12, 8),
    ('Free health check-up camp: spectacles given', 'MEDICAL',
     'Eye check-up camp with the district hospital; spectacles given free', 8, 3),
]


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _people(rng: random.Random, n: int, counter: list[int]) -> list[tuple[str, str]]:
    out = []
    for _ in range(n):
        counter[0] += 1
        out.append((f'{rng.choice(FIRST)} {rng.choice(LAST)}', f'90000{counter[0]:05d}'))
    return out


def loaded() -> dict | None:
    row = query_one('SELECT setting_value AS v FROM dbo.app_setting WHERE setting_key = ?', KEY)
    return json.loads(row['v']) if row else None


def load(user_code: str = 'ADMIN') -> dict:
    if loaded():
        raise RuntimeError('Demo data is already loaded. Remove it first: python -m app.cli demo-data remove')
    rng = random.Random(217)
    counter = [0]
    villages = [r['code'] for r in query(
        """SELECT av.geo_code AS code FROM dbo.ac_village av JOIN dbo.geo_node g ON g.code = av.geo_code
           WHERE g.level_code = 'village' AND g.active = 1 ORDER BY av.part_from, g.code""")]
    if len(villages) < 5:
        raise RuntimeError('Load the constituency villages (data pack) before the demo data.')
    villages = villages[:40]
    categories = {r['code']: r for r in query(
        'SELECT code, default_department AS dept, default_priority AS priority FROM dbo.complaint_category')}
    now = _now()
    ids: dict[str, list] = {'complaint': [], 'event': [], 'work_record': [], 'scheme_work': [], 'ai_suggestion': []}

    # Complaints: about 45 days of them, older ones mostly resolved, some left overdue
    plan = []
    for cat, n in HOT_SPOTS:
        place = villages[len(plan) % 7]
        plan += [(cat, place, timedelta(hours=rng.randint(1, 70))) for _ in range(n)]
    for _ in range(46):
        cat = rng.choice(list(COMPLAINTS))
        plan.append((cat, rng.choice(villages), timedelta(days=rng.randint(0, 45), hours=rng.randint(0, 20))))
    notice = query_one("SELECT setting_value AS v FROM dbo.app_setting WHERE setting_key = 'privacy_notice_version'")

    with transaction() as cur:
        for cat, place, age in plan:
            if cat not in categories:
                continue
            name, mobile = _people(rng, 1, counter)[0]
            received = now - age
            text = rng.choice(COMPLAINTS[cat])
            cur.execute(
                """SET NOCOUNT ON;
                   INSERT INTO dbo.complaint (category_code, department_code, priority_code, geo_code, source_channel,
                     language_code, citizen_name, citizen_mobile, citizen_mobile_hash, citizen_mobile_last4,
                     description, received_at, dept_reference_no, consent_basis, consent_at, notice_version,
                     consent_taken_by, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OFFICE_DEFAULT', ?, ?, ?, ?);
                   SELECT complaint_id FROM dbo.complaint WHERE complaint_id = SCOPE_IDENTITY();""",
                cat, categories[cat]['dept'], categories[cat]['priority'], place, rng.choice(CHANNELS),
                'EN' if text.isascii() else 'MR', name, *pii.mobile_columns(mobile), text, received, TAG,
                received, notice['v'] if notice else None, user_code, user_code)
            while cur.description is None:
                cur.nextset()
            cid = cur.fetchone()[0]
            ids['complaint'].append(cid)
            days = age.days
            if days >= 3 and rng.random() < 0.65:
                # Resolved between a day after it came in and today, so some fall in this week
                done = now - timedelta(days=rng.randint(0, days - 1), hours=rng.randint(1, 8))
                closed = rng.random() < 0.5
                cur.execute("""UPDATE dbo.complaint SET status_code = ?, resolved_at = ?, closed_at = ?,
                                 resolution_remarks = ?, contact_consent = ?
                               WHERE complaint_id = ?""",
                            'CLOSED' if closed else 'RESOLVED', done, done + timedelta(hours=6) if closed else None,
                            'Work done by the department after follow-up by the MLA office',
                            rng.choice([1, 1, None]), cid)
            elif days >= 1:
                cur.execute('UPDATE dbo.complaint SET status_code = ? WHERE complaint_id = ?',
                            rng.choice(['FORWARDED', 'FORWARDED', 'FOLLOW_UP']), cid)

        # Events: some this week still awaiting a reply
        types = {r['code'] for r in query('SELECT code FROM dbo.event_type')}
        today = (now + IST).date()
        for kind, title, days, hour, status, org in EVENTS:
            if kind not in types:
                continue
            name, mobile = _people(rng, 1, counter)[0]
            starts = datetime.combine(today + timedelta(days=days), datetime.min.time()) + timedelta(hours=hour) - IST
            cur.execute("""SET NOCOUNT ON;
                           INSERT INTO dbo.event (event_type, title, starts_at, ends_at, venue, geo_code, status,
                             remind_minutes, inviter_name, inviter_org, inviter_mobile, mobile_hash, mobile_last4,
                             invited_on, notes, created_by)
                           VALUES (?, ?, ?, ?, ?, ?, ?, 120, ?, ?, ?, ?, ?, ?, ?, ?);
                           SELECT SCOPE_IDENTITY();""",
                        kind, title, starts, starts + timedelta(hours=2), None, rng.choice(villages), status,
                        name, org, *pii.mobile_columns(mobile), today - timedelta(days=abs(days) + 5), TAG,
                        user_code)
            while cur.description is None:
                cur.nextset()
            ids['event'].append(int(cur.fetchone()[0]))

        # Work done: people helped one by one
        for kind, text in WORK:
            name, mobile = _people(rng, 1, counter)[0]
            cur.execute("""SET NOCOUNT ON;
                           INSERT INTO dbo.work_record (work_type, person_name, person_mobile, mobile_hash,
                             mobile_last4, geo_code, description, work_date, created_by)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?); SELECT SCOPE_IDENTITY();""",
                        kind, name, *pii.mobile_columns(mobile), rng.choice(villages), f'{text} {TAG}',
                        today - timedelta(days=rng.randint(2, 60)), user_code)
            while cur.description is None:
                cur.nextset()
            ids['work_record'].append(int(cur.fetchone()[0]))

        # Scheme work: one piece of work, many people helped
        for title, kind, text, n, ago in SCHEMES:
            place = rng.choice(villages)
            when = today - timedelta(days=ago)
            cur.execute("""SET NOCOUNT ON;
                           INSERT INTO dbo.scheme_work (work_type, title, description, geo_code, work_date, created_by)
                           VALUES (?, ?, ?, ?, ?, ?); SELECT SCOPE_IDENTITY();""",
                        kind, title, f'{text} {TAG}', place, when, user_code)
            while cur.description is None:
                cur.nextset()
            gid = int(cur.fetchone()[0])
            ids['scheme_work'].append(gid)
            for name, mobile in _people(rng, n, counter):
                cur.execute("""SET NOCOUNT ON;
                               INSERT INTO dbo.work_record (work_type, person_name, person_mobile, mobile_hash,
                                 mobile_last4, geo_code, description, work_date, created_by, scheme_work_id)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?); SELECT SCOPE_IDENTITY();""",
                            kind, name, *pii.mobile_columns(mobile), place, f'{text} {TAG}', when, user_code, gid)
                while cur.description is None:
                    cur.nextset()
                ids['work_record'].append(int(cur.fetchone()[0]))

        # AI suggestions already decided, so the accept / edit / reject statistics have something to show
        tasks = [('COMPLAINT_TRIAGE', 'complaint', 0.86), ('CITIZEN_REPLY', 'complaint', None),
                 ('EVENT_MESSAGE', 'event', None), ('BRIEFING', 'dashboard', None)]
        for i in range(18):
            task, table, conf = tasks[i % len(tasks)]
            outcome = rng.choice(['ACCEPTED', 'ACCEPTED', 'ACCEPTED', 'EDITED', 'EDITED', 'REJECTED'])
            created = now - timedelta(days=rng.randint(0, 20), hours=rng.randint(0, 12))
            tin, tout = rng.randint(400, 1400), rng.randint(120, 600)
            cur.execute("""SET NOCOUNT ON;
                           INSERT INTO dbo.ai_suggestion (task, record_table, record_key, provider, model,
                             on_this_computer, prompt_version, tokens_in, tokens_out, cost_inr, confidence,
                             suggestion, outcome, final_value, decided_by, decided_at, created_by, created_at)
                           VALUES (?, ?, ?, 'Gemini', 'gemini-flash-latest', 0, 'demo', ?, ?, ?, ?, ?, ?, NULL,
                                   ?, ?, ?, ?); SELECT SCOPE_IDENTITY();""",
                        task, table, 'demo', tin, tout, round((tin * 0.000025 + tout * 0.0002) * 86, 4),
                        round(conf + rng.uniform(-0.25, 0.12), 3) if conf else None,
                        json.dumps({'demo': True, 'text': 'Sample suggestion'}), outcome, user_code,
                        created + timedelta(minutes=3), user_code, created)
            while cur.description is None:
                cur.nextset()
            ids['ai_suggestion'].append(int(cur.fetchone()[0]))

        before = cur.execute('SELECT ISNULL(MAX(alert_id), 0) FROM dbo.alert').fetchone()[0]
        ids['alert_after'] = int(before)
        cur.execute("INSERT INTO dbo.app_setting (setting_key, setting_value, description) VALUES (?, ?, ?)",
                    KEY, json.dumps(ids), 'Rows added by `python -m app.cli demo-data load` (removed by remove)')

    # Alerts from the office's own rules over the new complaints (spikes, overdue)
    from app.services.alert_job import run_alert_rules
    alerts = run_alert_rules() or {}
    ids['alert_to'] = query_one('SELECT ISNULL(MAX(alert_id), 0) AS n FROM dbo.alert')['n']
    with transaction() as cur:
        cur.execute('UPDATE dbo.app_setting SET setting_value = ? WHERE setting_key = ?', json.dumps(ids), KEY)
    return {'complaints': len(ids['complaint']), 'events': len(ids['event']),
            'workDone': len(ids['work_record']), 'schemeWork': len(ids['scheme_work']),
            'aiSuggestions': len(ids['ai_suggestion']), 'alertsRaised': alerts.get('raised', 0)}


def remove() -> dict:
    ids = loaded()
    if not ids:
        return {}

    def where(table_ids: list) -> str:
        return ', '.join(str(int(i)) for i in table_ids) or 'NULL'

    counts = {}
    with transaction() as cur:
        c = where(ids['complaint'])
        # Alerts on the demo complaints, and the ones the demo run raised (spikes in the demo villages)
        counts['alerts'] = cur.execute(f'DELETE FROM dbo.alert WHERE complaint_id IN ({c}) '
                                       'OR (alert_id > ? AND alert_id <= ?)',
                                       ids.get('alert_after', 0), ids.get('alert_to', 0)).rowcount
        for table in ('notification',):
            if cur.execute('SELECT OBJECT_ID(?)', f'dbo.{table}').fetchone()[0] and cur.execute(
                    "SELECT COL_LENGTH(?, 'complaint_id')", f'dbo.{table}').fetchone()[0]:
                cur.execute(f'DELETE FROM dbo.{table} WHERE complaint_id IN ({c})')
        cur.execute(f'DELETE FROM dbo.complaint_event WHERE complaint_id IN ({c})')
        cur.execute(f'DELETE FROM dbo.complaint_attachment WHERE complaint_id IN ({c})')
        counts['complaints'] = cur.execute(f'DELETE FROM dbo.complaint WHERE complaint_id IN ({c})').rowcount
        counts['events'] = cur.execute(f"DELETE FROM dbo.event WHERE event_id IN ({where(ids['event'])})").rowcount
        counts['workDone'] = cur.execute(
            f"DELETE FROM dbo.work_record WHERE work_id IN ({where(ids['work_record'])})").rowcount
        counts['schemeWork'] = cur.execute(
            f"DELETE FROM dbo.scheme_work WHERE scheme_work_id IN ({where(ids.get('scheme_work', ids.get('work_group', [])))})").rowcount
        counts['aiSuggestions'] = cur.execute(
            f"DELETE FROM dbo.ai_suggestion WHERE suggestion_id IN ({where(ids['ai_suggestion'])})").rowcount
        cur.execute('DELETE FROM dbo.app_setting WHERE setting_key = ?', KEY)
    return counts
