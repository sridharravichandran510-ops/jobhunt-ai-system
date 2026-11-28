#!/usr/bin/env python3
"""jh — job-hunt command line tool (built 28 Nov 2026).

Runs the repetitive work locally (no Claude usage). Claude then reads the shortlist,
writes packs, handles mail/Notion and verifies with `jh selftest`.

  jh daily [--days 1|3|7]   Reed + LinkedIn search → new adverts → fetch descriptions → screen → shortlist report
  jh weekly                 all-council Reed + regional LinkedIn + websites + careers scan + report
  jh screen                 re-screen stored adverts with engine/jh_rules.json
  jh shortlist [--days N]   rewrite the shortlist report from the DB
  jh report                 coverage report (companies, jobs, board runs, blocked runs)
  jh selftest               check every component and print PASS/FAIL
  jh mark <board> <id> <decision> [reason]   record a decision made by hand (pack/applied/skip)

Database: data/jobhunt.db (see SYSTEM.md). Rules: engine/jh_rules.json. Reports: reports/.
"""
import sqlite3, sys, os, re, json, html, time, datetime, socket, subprocess, urllib.request, urllib.parse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DB = os.path.join(ROOT, 'data', 'jobhunt.db')
RULES = json.load(open(os.path.join(ROOT, 'engine', 'jh_rules.json')))
REPORTS = os.path.join(ROOT, 'reports'); os.makedirs(REPORTS, exist_ok=True)
TODAY = datetime.date.today().isoformat()
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36', 'Accept-Language': 'en-GB,en;q=0.9'}
socket.setdefaulttimeout(25)
I = re.I

def db():
    c = sqlite3.connect(DB, timeout=300, isolation_level=None)
    cols = {r[1] for r in c.execute('PRAGMA table_info(jobs)')}
    for col, typ in (('description', 'TEXT'), ('score', 'INTEGER'), ('fetched', 'TEXT'), ('region_nw', 'INTEGER'), ('agency', 'INTEGER')):
        if col not in cols: c.execute(f'ALTER TABLE jobs ADD COLUMN {col} {typ}')
    return c

def get(url, tries=3, wait=20):
    for a in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read().decode('utf8', 'ignore')
        except urllib.error.HTTPError as e:
            if e.code == 429 and a < tries - 1: time.sleep(wait * (a + 1)); continue
            raise
    return ''

def log_run(c, board, region, query, window, found, blocked):
    c.execute('INSERT INTO board_runs(board,region,query,window_days,found,blocked,date) VALUES(?,?,?,?,?,?,?)', (board, region, query, window, found, blocked, TODAY))

def add_job(c, board, jid, title, company, loc, sal, posted, url):
    cur = c.execute('SELECT decision FROM jobs WHERE board=? AND job_id=?', (board, jid)).fetchone()
    if cur:
        c.execute('UPDATE jobs SET last_seen=? WHERE board=? AND job_id=?', (TODAY, board, jid)); return False
    c.execute('INSERT INTO jobs(board,job_id,title,company,location,salary,posted,url,first_seen,last_seen,decision) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
              (board, jid, title, company, loc, sal, posted, url, TODAY, TODAY, 'new'))
    return True


def md_to_html(md, title):
    import html as H
    out = ['<!doctype html><meta charset="utf-8"><title>%s</title><style>body{font-family:-apple-system,Helvetica,Arial;margin:24px;color:#222}table{border-collapse:collapse;width:100%%;font-size:13px}th,td{border:1px solid #ddd;padding:6px 8px;vertical-align:top}th{background:#263A33;color:#fff;text-align:left}tr:nth-child(even){background:#f6f8f7}h1{color:#263A33}a{color:#0b5cad}</style>' % H.escape(title)]
    in_t = False
    for line in md.split('\n'):
        if line.startswith('|'):
            cells = [x.strip() for x in line.strip('|').split('|')]
            if all(re.fullmatch(r'-+', x) for x in cells if x): continue
            if not in_t: out.append('<table>'); in_t = True; tag = 'th'
            else: tag = 'td'
            out.append('<tr>' + ''.join('<%s>%s</%s>' % (tag, (('<a href="%s" target="_blank">open</a>' % H.escape(x)) if x.startswith('http') else H.escape(x)), tag) for x in cells) + '</tr>')
            continue
        if in_t: out.append('</table>'); in_t = False
        if line.startswith('# '): out.append('<h1>%s</h1>' % H.escape(line[2:]))
        elif line.startswith('## '): out.append('<h2>%s</h2>' % H.escape(line[3:]))
        elif line.startswith('- '): out.append('<li>%s</li>' % H.escape(line[2:]))
        elif line.strip(): out.append('<p>%s</p>' % H.escape(line))
    if in_t: out.append('</table>')
    return '\n'.join(out)

# ---------------- boards ----------------
def walk(o):
    if isinstance(o, dict):
        if 'jobId' in o and 'jobTitle' in o: yield o
        for v in o.values(): yield from walk(v)
    elif isinstance(o, list):
        for v in o: yield from walk(v)

def reed(c, days):
    off = {1: 'today', 3: 'lastthreedays'}.get(days, 'lastweek'); new = tot = 0; blocked = 0
    for kw in RULES['keywords_reed']:
        for pg in (1, 2, 3):
            try:
                h = get(f'https://www.reed.co.uk/jobs/{kw}-jobs?dateCreatedOffSet={off}&pageno={pg}')
            except urllib.error.HTTPError as e:
                if e.code in (403, 429, 503): blocked = 1
                break  # 404 = no results for this keyword, not a block
            except Exception:
                blocked = 1; break
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
            if not m: break
            acc = list(walk(json.loads(m.group(1))))
            for j in acc:
                tot += 1
                jid = str(j['jobId'])
                if add_job(c, 'reed', jid, j.get('jobTitle'), j.get('ouName') or '', f"{j.get('displayLocationName') or j.get('locationName') or ''}, {j.get('countyLocation') or ''}",
                           f"{j.get('salaryFrom')}-{j.get('salaryTo')}", (j.get('dateCreated') or '')[:10], f'https://www.reed.co.uk/jobs/x/{jid}'):
                    new += 1
            time.sleep(1)
            if len(acc) < 20: break
    log_run(c, 'reed', 'UK', f'{len(RULES["keywords_reed"])} keywords', days, tot, blocked)
    print(f'reed: {tot} seen, {new} new{" (BLOCKED)" if blocked else ""}')

def linkedin(c, days):
    tpr = f'r{86400 * days}'; new = tot = 0; blocked = 0
    for loc in ('United Kingdom', 'Greater Manchester, England, United Kingdom'):
        for kw in RULES['keywords_linkedin']:
            q = urllib.parse.urlencode({'keywords': kw, 'location': loc, 'f_TPR': tpr, 'f_E': '1,2', 'start': 0})
            try:
                h = get('https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?' + q, tries=3, wait=30)
            except urllib.error.HTTPError as e:
                if e.code in (403, 429, 503): blocked = 1
                continue
            except Exception:
                blocked = 1; continue
            for card in h.split('<li')[1:]:
                m = re.search(r'jobPosting:(\d+)', card)
                if not m: continue
                g = lambda p: html.unescape(re.sub(r'\s+', ' ', re.sub('<[^>]+>', '', (re.search(p, card, re.S).group(1) if re.search(p, card, re.S) else ''))).strip())
                tot += 1
                jid = m.group(1)
                if add_job(c, 'linkedin', jid, g(r'base-search-card__title[^>]*>(.*?)</h3>'), g(r'base-search-card__subtitle[^>]*>(.*?)</h4>'),
                           g(r'job-search-card__location[^>]*>(.*?)</span>'), '', (re.search(r'datetime="([^"]+)"', card) or [None, ''])[1],
                           f'https://www.linkedin.com/jobs/view/{jid}'):
                    new += 1
            time.sleep(6)
    log_run(c, 'linkedin', 'UK + Greater Manchester', f'{len(RULES["keywords_linkedin"])} keywords', days, tot, blocked)
    print(f'linkedin: {tot} seen, {new} new{" (some requests BLOCKED/rate-limited)" if blocked else ""}')

# ---------------- fetch + screen ----------------
def title_ok(t):
    t = t or ''
    return bool(re.search(RULES['title_must'], t, I)) and not re.search(RULES['title_block'], t, I)

def fetch_desc(board, jid):
    if board == 'reed':
        h = get(f'https://www.reed.co.uk/jobs/x/{jid}')
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
        s = m.group(1) if m else ''
        d = re.search(r'"description":\s*"((?:[^"\\]|\\.){200,})"', s)
        txt = json.loads('"' + d.group(1) + '"') if d else ''
    elif board == 'linkedin':
        h = get(f'https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid}', tries=3, wait=30)
        m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', h, re.S)
        txt = m.group(1) if m else ''
    else:
        return ''
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', txt))).strip()

def score_and_reason(title, company, loc, desc):
    full = f'{title} {desc}'
    for name, rx in RULES['hard_skip'].items():
        m = re.search(rx, desc or '', I)
        if m: return None, f'{name}: "{desc[max(0, m.start()-30):m.end()+30]}"'
    s = 0; hits = []
    for grp, words in RULES['fit_plus'].items():
        n = sum(1 for w in words if re.search(w, full, I))
        if n: s += min(n, 3) * (3 if grp in ('am_3dprint', 'entry') else 2); hits.append(grp)
    nw = bool(re.search(RULES['nw_regex'], loc or '', I))
    agency = bool(re.search(RULES['agency_regex'], company or '', I))
    s += 6 if nw else 0
    s += 3 if not agency else 0
    return s, ','.join(hits) + (',NW' if nw else '') + (',direct' if not agency else ',agency')

def screen(c, refetch=False, limit=400):
    rows = c.execute("SELECT board,job_id,title,company,location,description FROM jobs WHERE decision IN ('new','candidate','auto_skip') AND board IN ('reed','linkedin')").fetchall()
    n_f = n_c = n_s = n_t = 0
    for board, jid, title, company, loc, desc in rows:
        if not title_ok(title):
            c.execute("UPDATE jobs SET decision='title_filtered' WHERE board=? AND job_id=?", (board, jid)); n_t += 1; continue
        if not desc or refetch:
            if n_f >= limit: continue
            try:
                desc = fetch_desc(board, jid); n_f += 1
                c.execute('UPDATE jobs SET description=?, fetched=? WHERE board=? AND job_id=?', (desc, TODAY, board, jid))
                time.sleep(2 if board == 'reed' else 5)
            except Exception as e:
                continue
        if not desc: continue
        sc, why = score_and_reason(title, company, loc, desc)
        nw = 1 if re.search(RULES['nw_regex'], loc or '', I) else 0
        ag = 1 if re.search(RULES['agency_regex'], company or '', I) else 0
        if sc is None:
            c.execute("UPDATE jobs SET decision='auto_skip', reason=?, region_nw=?, agency=? WHERE board=? AND job_id=?", (why[:300], nw, ag, board, jid)); n_s += 1
        else:
            c.execute("UPDATE jobs SET decision='candidate', score=?, reason=?, region_nw=?, agency=? WHERE board=? AND job_id=?", (sc, why, nw, ag, board, jid)); n_c += 1
    print(f'screen: fetched {n_f} descriptions, {n_c} candidates, {n_s} auto-skipped, {n_t} filtered by title')

def shortlist(c, days=3):
    tracked = {r[0].lower() for r in c.execute("SELECT company FROM tracker") if r[0]}
    rows = c.execute("""SELECT board,job_id,title,company,location,score,reason,url,first_seen FROM jobs
                        WHERE decision='candidate' AND first_seen>=date('now',?) ORDER BY region_nw DESC, score DESC""", (f'-{days} day',)).fetchall()
    path = os.path.join(REPORTS, f'shortlist_{TODAY}.md')
    with open(path, 'w') as f:
        f.write(f'# Shortlist {TODAY} (candidates first seen in last {days} days)\n\n')
        f.write('Auto-screened by jh. Claude verifies each before building a pack.\n\n| # | Score | Title | Company | Location | Why | Seen before? | Link |\n|---|---|---|---|---|---|---|---|\n')
        for i, (b, jid, t, co, loc, sc, why, url, fs) in enumerate(rows, 1):
            seen = 'company in tracker' if (co or '').lower() in tracked else ''
            f.write(f'| {i} | {sc} | {t} | {co} | {loc} | {why} | {seen} | {url} |\n')
        sk = c.execute("SELECT reason FROM jobs WHERE decision='auto_skip' AND fetched=?", (TODAY,)).fetchall()
        f.write(f'\n## Auto-skipped today: {len(sk)}\n')
        from collections import Counter
        for k, v in Counter(r[0].split(':')[0] for r in sk).most_common(): f.write(f'- {k}: {v}\n')
    open(path.replace('.md', '.html'), 'w').write(md_to_html(open(path).read(), f'Shortlist {TODAY}'))
    print(f'shortlist: {len(rows)} candidates -> {path}')
    return path


# ---------------- Notion sync ----------------
NOTION_DB = os.environ.get('JH_NOTION_DB', '')  # your Notion database id   # "Shortlist" database in Job Hunt Control Centre

def notion_sync(c, days=3):
    kf = os.path.expanduser('~/.jobhunt/notion_key')
    if not os.path.exists(kf): print('notion: no key yet (~/.jobhunt/notion_key) - skipped'); return
    key = open(kf).read().strip()
    cols = {r[1] for r in c.execute('PRAGMA table_info(jobs)')}
    if 'notion_synced' not in cols: c.execute('ALTER TABLE jobs ADD COLUMN notion_synced TEXT')
    rows = c.execute("""SELECT board,job_id,title,company,location,score,reason,url,first_seen,region_nw,decision FROM jobs
                        WHERE decision IN ('candidate','pack') AND notion_synced IS NULL AND first_seen>=date('now',?) ORDER BY region_nw DESC, score DESC LIMIT 60""", (f'-{days} day',)).fetchall()
    ok = 0
    for b, jid, t, co, loc, sc, why, url, fs, nw, dec in rows:
        body = {'parent': {'database_id': NOTION_DB}, 'properties': {
            'Role': {'title': [{'text': {'content': (t or '')[:200]}}]},
            'Company': {'rich_text': [{'text': {'content': (co or '')[:200]}}]},
            'Location': {'rich_text': [{'text': {'content': (loc or '')[:200]}}]},
            'Score': {'number': sc or 0},
            'Why': {'rich_text': [{'text': {'content': (why or '')[:300]}}]},
            'Board': {'select': {'name': b}},
            'Link': {'url': url},
            'Found': {'date': {'start': fs}},
            'North West': {'checkbox': bool(nw)},
            'Status': {'select': {'name': 'Pack ready' if dec == 'pack' else 'New'}},
            'Job ID': {'rich_text': [{'text': {'content': str(jid)}}]}}}
        req = urllib.request.Request('https://api.notion.com/v1/pages', data=json.dumps(body).encode(), method='POST',
              headers={'Authorization': 'Bearer ' + key, 'Notion-Version': '2022-06-28', 'Content-Type': 'application/json'})
        try:
            urllib.request.urlopen(req, timeout=30); ok += 1
            c.execute('UPDATE jobs SET notion_synced=? WHERE board=? AND job_id=?', (TODAY, b, jid))
        except urllib.error.HTTPError as e:
            print('notion error', e.code, e.read()[:200]); break
        time.sleep(0.4)
    print(f'notion: {ok} shortlist rows sent')

# ---------------- weekly ----------------
def weekly(c):
    d = os.path.join(ROOT, 'data', f'council_sweep_{TODAY}'); os.makedirs(d, exist_ok=True)
    src = os.path.join(ROOT, 'data', 'council_sweep_2026-11-28')
    for f in ('reed_la.py', 'li_reg.py', 'lad2024.json'):
        if not os.path.exists(os.path.join(d, f)): subprocess.run(['cp', os.path.join(src, f), d])
    print('council sweep (Reed 361 areas, LinkedIn 47 regions)...', flush=True)
    subprocess.run([sys.executable, 'reed_la.py', d], cwd=d); subprocess.run([sys.executable, 'li_reg.py', d], cwd=d)
    for f, board in (('reed_la.json', 'reed'), ('li_reg.json', 'linkedin')):
        p = os.path.join(d, f)
        if not os.path.exists(p): continue
        rows = json.load(open(p)); new = 0
        for j in rows:
            if add_job(c, board, str(j['id']), j.get('title'), j.get('company'), j.get('loc'), j.get('sal'), j.get('posted'),
                       f'https://www.reed.co.uk/jobs/x/{j["id"]}' if board == 'reed' else f'https://www.linkedin.com/jobs/view/{j["id"]}'): new += 1
        log_run(c, board, '361 councils' if board == 'reed' else '47 regions', 'council sweep', 7, len(rows), 0)
        print(f'{board}: {len(rows)} seen, {new} new')
    print('websites + careers scan...', flush=True)
    subprocess.run([sys.executable, os.path.join(ROOT, 'engine', 'find_websites.py'), 'guess', 'tier=A,B,C'])
    subprocess.run([sys.executable, os.path.join(ROOT, 'engine', 'find_websites.py'), 'brave', 'tier=A,B,C', 'limit=200'])
    subprocess.run([sys.executable, os.path.join(ROOT, 'engine', 'scan_careers_db.py'), 'tier=A,B,C', 'days=7'])
    with open(os.path.join(REPORTS, f'careers_hits_{TODAY}.txt'), 'w') as f:
        subprocess.run([sys.executable, os.path.join(ROOT, 'engine', 'scan_careers_db.py'), 'hits', 'days=1'], stdout=f)

# ---------------- report / selftest ----------------
def report(c):
    q = lambda s, *a: c.execute(s, a).fetchall()
    out = [f'# Coverage report {TODAY}', '',
           '| Tier | Companies | With website | With careers page | Scanned (ever) | Scanned (7 days) |', '|---|---|---|---|---|---|']
    for t, n, w, cp, s, s7 in q("""SELECT tier,COUNT(*),SUM(website IS NOT NULL),SUM(careers_url IS NOT NULL),SUM(last_scanned LIKE '20%'),
                                   SUM(last_scanned>=date('now','-7 day')) FROM companies WHERE tier IS NOT NULL GROUP BY tier"""):
        out.append(f'| {t} | {n} | {w} | {cp} | {s} | {s7} |')
    out += ['', '| Board | Adverts stored | New today |', '|---|---|---|']
    for b, n, nt in q("SELECT board,COUNT(*),SUM(first_seen=?) FROM jobs GROUP BY board", TODAY): out.append(f'| {b} | {n} | {nt} |')
    out += ['', 'Decisions: ' + ', '.join(f'{d}={n}' for d, n in q("SELECT decision,COUNT(*) FROM jobs GROUP BY decision"))]
    out += ['', '| Board run (7 days) | Runs | Found | Blocked runs |', '|---|---|---|---|']
    for b, r, f_, bl in q("SELECT board,COUNT(*),SUM(found),SUM(blocked) FROM board_runs WHERE date>=date('now','-7 day') GROUP BY board"): out.append(f'| {b} | {r} | {f_} | {bl} |')
    need = q("SELECT DISTINCT board FROM board_runs WHERE blocked=1 AND date>=date('now','-14 day')")
    out += ['', 'BACKFILL NEEDED (blocked in last 14 days): ' + (', '.join(b for (b,) in need) or 'none')]
    txt = '\n'.join(out); open(os.path.join(REPORTS, f'coverage_{TODAY}.md'), 'w').write(txt)
    open(os.path.join(REPORTS, f'coverage_{TODAY}.html'), 'w').write(md_to_html(txt, f'Coverage {TODAY}')); print(txt)

def selftest(c):
    res = []
    def t(name, fn):
        try: ok, info = fn()
        except Exception as e: ok, info = False, str(e)[:120]
        res.append((name, ok, info)); print(('PASS ' if ok else 'FAIL ') + name + ' — ' + str(info))
    t('database', lambda: (True, f"{c.execute('select count(*) from companies').fetchone()[0]} companies, {c.execute('select count(*) from jobs').fetchone()[0]} jobs"))
    t('rules file', lambda: (all(k in RULES for k in ('title_must', 'title_block', 'hard_skip', 'fit_plus')), 'keys ok'))
    t('screen: 2+ yrs skip', lambda: (score_and_reason('Design Engineer', 'X', 'Leeds', 'You will have a minimum of 3 years experience in design.')[0] is None, 'detected'))
    t('screen: licence skip', lambda: (score_and_reason('Technician', 'X', 'Leeds', 'A full UK driving licence is essential.')[0] is None, 'detected'))
    t('title filter blocks junk', lambda: (not any(title_ok(x) for x in ['Executive Assistant','Trainee DevOps Engineer','Fire Alarm Designer','Staff AI Research Engineer','Skilled MET Technician','Interaction Designer']), 'junk blocked'))
    t('title filter keeps fits', lambda: (all(title_ok(x) for x in ['Graduate Design Engineer','CAD Technician','3D Printing Technician','Junior Mechanical Engineer','Prototype Technician','Quality Inspector','Junior Composite Laminator']), 'fits kept'))
    t('screen: wrong field skip', lambda: (score_and_reason('Graduate Mechanical Engineer', 'X', 'Leeds', 'Join our AMP8 water and wastewater delivery team.')[0] is None, 'detected'))
    t('screen: good graduate passes', lambda: ((score_and_reason('Graduate Design Engineer', 'Acme Ltd', 'Bolton', 'Graduate role, full training, SolidWorks CAD, 3D printing prototypes.')[0] or 0) > 10, 'scored'))
    t('reed reachable', lambda: ('__NEXT_DATA__' in get('https://www.reed.co.uk/jobs/cad-technician-jobs?dateCreatedOffSet=today'), 'ok'))
    t('linkedin guest api', lambda: ('jobPosting' in get('https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=engineer&location=United%20Kingdom&f_TPR=r86400', tries=1), 'ok'))
    t('brave key file', lambda: (os.path.exists(os.path.expanduser('~/.jobhunt/brave_key')) and open(os.path.expanduser('~/.jobhunt/brave_key')).read().strip() not in ('', 'YOUR_KEY'), 'present'))
    t('pack builder present', lambda: (os.path.exists(os.path.join(ROOT, 'engine', 'build.js')) and os.path.exists(os.path.expanduser('~/.local/node/bin/node')), 'node + build.js'))
    t('ATS checker present', lambda: (os.path.exists(os.path.join(ROOT, 'engine', 'ats_check.py')), 'ok'))
    t('notion key file', lambda: (os.path.exists(os.path.expanduser('~/.jobhunt/notion_key')), 'present' if os.path.exists(os.path.expanduser('~/.jobhunt/notion_key')) else 'missing - add for auto Notion shortlist'))
    t('notion mirror loaded', lambda: (c.execute('select count(*) from tracker').fetchone()[0] > 0, f"{c.execute('select count(*) from tracker').fetchone()[0]} rows"))
    print(f'\n{sum(1 for r in res if r[1])}/{len(res)} PASS')

def main():
    a = sys.argv[1:] or ['help']; c = db()
    days = int(a[a.index('--days') + 1]) if '--days' in a else 1
    if a[0] == 'daily':
        reed(c, days); linkedin(c, days); screen(c); shortlist(c, max(days, 1)); notion_sync(c, max(days, 1)); report(c)
    elif a[0] == 'weekly': weekly(c); screen(c); shortlist(c, 7); notion_sync(c, 7); report(c)
    elif a[0] == 'notion': notion_sync(c, days)
    elif a[0] == 'screen': screen(c, refetch='--refetch' in a)
    elif a[0] == 'shortlist': shortlist(c, days)
    elif a[0] == 'report': report(c)
    elif a[0] == 'selftest': selftest(c)
    elif a[0] == 'mark':
        c.execute('UPDATE jobs SET decision=?, reason=COALESCE(?,reason) WHERE board=? AND job_id=?', (a[3], a[4] if len(a) > 4 else None, a[1], a[2])); print('marked')
    else: print(__doc__)

if __name__ == '__main__':
    main()
