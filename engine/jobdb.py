"""Local job-hunt database (SQLite) — the single source of truth for coverage.
Created 28 Nov 2026 at his request ("find best way to record and redo everything properly").

File: job-hunt/data/jobhunt.db   (local only; never uploaded)

Tables
  companies   one row per UK company in scope (Companies House number = key)
              tier: A = larger (50+ / group), B = small (10–50), C = key micro (design/R&D/AM/testing/machining)
              website, careers_url, how found, last_scanned, last_status, last_titles
  scans       history of every careers-page scan (company, date, status, titles)
  jobs        every job advert ever seen on any board (board+id key): title, company, location,
              posted, url, first_seen, last_seen, decision (new/skip/pack/applied/dup), reason
  board_runs  every board search run: board, region, query, window_days, found, blocked, date
  apps        applications (mirror of Notion #, company, role, stage, date)

Commands
  python3 engine/jobdb.py init                      create tables
  python3 engine/jobdb.py import-ch <csv.zip>        load/refresh companies from Companies House filtered CSV
  python3 engine/jobdb.py import-master <xlsx>       merge websites/careers/scan results from uk_companies_master.xlsx
  python3 engine/jobdb.py import-seen <seen_jobs.json>
  python3 engine/jobdb.py import-jobs <board> <file.json>   (list or dict of adverts)
  python3 engine/jobdb.py run <board> <region> <query> <window> <found> <blocked0/1>
  python3 engine/jobdb.py report                     coverage report
"""
import sqlite3, sys, os, json, csv, io, zipfile, datetime, re

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DB = os.path.join(ROOT, 'data', 'jobhunt.db')
TODAY = datetime.date.today().isoformat()

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies(
  ch_no TEXT PRIMARY KEY, name TEXT, grp TEXT, category TEXT, sic TEXT, other_sic TEXT,
  town TEXT, postcode TEXT, region TEXT, incorporated TEXT, accounts_type TEXT,
  size TEXT, tier TEXT, website TEXT, careers_url TEXT, web_source TEXT,
  last_scanned TEXT, last_status TEXT, last_titles TEXT, sponsor TEXT, notes TEXT,
  added TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS ix_c_tier ON companies(tier);
CREATE INDEX IF NOT EXISTS ix_c_region ON companies(region);
CREATE INDEX IF NOT EXISTS ix_c_name ON companies(name);
CREATE TABLE IF NOT EXISTS scans(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ch_no TEXT, url TEXT, date TEXT, status TEXT, titles TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  board TEXT, job_id TEXT, title TEXT, company TEXT, location TEXT, salary TEXT, posted TEXT,
  url TEXT, first_seen TEXT, last_seen TEXT, decision TEXT DEFAULT 'new', reason TEXT,
  PRIMARY KEY(board, job_id));
CREATE INDEX IF NOT EXISTS ix_j_dec ON jobs(decision);
CREATE TABLE IF NOT EXISTS board_runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, board TEXT, region TEXT, query TEXT, window_days INTEGER,
  found INTEGER, blocked INTEGER, date TEXT);
CREATE TABLE IF NOT EXISTS apps(
  app_no INTEGER PRIMARY KEY, company TEXT, role TEXT, stage TEXT, date_sent TEXT, source TEXT,
  notion_url TEXT, board TEXT, job_id TEXT);
"""

# Size from Companies House accounts type (same mapping as the 1 Nov big-data build)
def size_of(acc):
    a = (acc or '').lower()
    if 'dormant' in a: return 'dormant'
    if a in ('', 'no accounts filed', 'accounts type not available'): return 'new'
    if 'micro' in a: return 'micro'
    if a.startswith('small'): return 'small'
    if 'total exemption' in a or 'unaudited abridged' in a or 'audit exemption' in a: return 'small_or_micro'
    if 'group' in a: return 'larger_group'
    if 'full' in a or 'medium' in a or 'audited abridged' in a: return 'larger'
    return 'unknown'

# Tier C = micro/small-or-micro firms in SIC codes that match his profile (design, R&D, AM/prototyping, testing, machining)
KEY_SIC = re.compile(r'^(74100|72190|71121|71122|71129|71200|25620|25990|22290|32500|28990|28490|29320|30300|33200|32990|26511|27900|28290)')

ENG_GROUPS = ('Engineering & manufacturing', 'Design, R&D & testing')

def tier_of(size, sic):
    if size in ('larger', 'larger_group'): return 'A'
    if size == 'small': return 'B'
    if size in ('micro', 'small_or_micro') and KEY_SIC.match(sic or ''): return 'C'
    return None

def con():
    c = sqlite3.connect(DB); c.executescript(SCHEMA); return c

def import_ch(path):
    c = con(); n = 0; kept = 0
    z = zipfile.ZipFile(path); name = [x for x in z.namelist() if x.endswith('.csv')][0]
    with z.open(name) as f:
        r = csv.DictReader(io.TextIOWrapper(f, encoding='utf8', errors='ignore'))
        rows = []
        for row in r:
            n += 1
            if row.get('Group') not in ENG_GROUPS: continue
            size = size_of(row.get('Accounts type'))
            sic = (row.get('Main activity (SIC)') or '')[:5]
            t = tier_of(size, sic)
            if not t: continue
            kept += 1
            rows.append((row['Company number'], row['Company name'], row['Group'], row['Category'], row['Main activity (SIC)'],
                         row.get('Other activities'), row['Town'], row['Postcode'], row['Region'], row['Incorporated'],
                         row['Accounts type'], size, t, TODAY, TODAY))
            if len(rows) >= 5000:
                _upsert(c, rows); rows = []
        _upsert(c, rows)
    c.commit(); print(f'read {n} rows; in scope (tiers A/B/C) {kept}')

def _upsert(c, rows):
    c.executemany("""INSERT INTO companies(ch_no,name,grp,category,sic,other_sic,town,postcode,region,incorporated,accounts_type,size,tier,added,updated)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(ch_no) DO UPDATE SET name=excluded.name, sic=excluded.sic, town=excluded.town, postcode=excluded.postcode,
        region=excluded.region, accounts_type=excluded.accounts_type, size=excluded.size, tier=excluded.tier, updated=excluded.updated""", rows)

def import_master(path):
    import openpyxl
    c = con(); wb = openpyxl.load_workbook(path, read_only=True); upd = 0; nomatch = 0
    for sheet in ('NW targets scan', 'UK targets scan'):
        ws = wb[sheet]; it = ws.iter_rows(values_only=True); hdr = list(next(it))
        ix = {h: i for i, h in enumerate(hdr) if h}
        scan_cols = [h for h in hdr if h and str(h).startswith('Scan ') and 'status' in str(h)]
        last_scan = scan_cols[-1] if scan_cols else None
        for r in it:
            ch = r[ix['Companies House no.']] if 'Companies House no.' in ix else None
            if not ch: continue
            web = r[ix.get('Website (auto-found)')] if 'Website (auto-found)' in ix else None
            car = r[ix.get('Careers page')] if 'Careers page' in ix else None
            sc = r[ix[last_scan]] if last_scan else None
            cur = c.execute('SELECT 1 FROM companies WHERE ch_no=?', (str(ch),)).fetchone()
            if not cur:
                nomatch += 1
                c.execute("INSERT INTO companies(ch_no,name,region,tier,added,updated) VALUES(?,?,?,?,?,?)",
                          (str(ch), r[ix['Company']], r[ix['Region']] if 'Region' in ix else 'North West', 'A', TODAY, TODAY))
            c.execute("""UPDATE companies SET website=COALESCE(?,website), careers_url=COALESCE(?,careers_url),
                         web_source=COALESCE(web_source,'master_xlsx'), last_status=COALESCE(?,last_status),
                         last_scanned=CASE WHEN ? IS NOT NULL THEN ? ELSE last_scanned END WHERE ch_no=?""",
                      (web or None, car or None, (str(sc)[:300] if sc else None), sc, last_scan, str(ch)))
            upd += 1
    c.commit(); print(f'merged {upd} master rows ({nomatch} not in CH extract, added as tier A)')

def import_seen(path):
    c = con(); d = json.load(open(path)); n = 0
    for board, ids in d.items():
        for i, dt in ids.items():
            c.execute("INSERT OR IGNORE INTO jobs(board,job_id,first_seen,last_seen,decision) VALUES(?,?,?,?, 'seen_legacy')", (board, i, dt, dt)); n += 1
    c.commit(); print(f'imported {n} legacy seen ids')

def import_jobs(board, path):
    c = con(); d = json.load(open(path)); rows = d.values() if isinstance(d, dict) else d; new = 0
    for j in rows:
        jid = str(j.get('id') or j.get('jobId') or j.get('jobkey'))
        cur = c.execute('SELECT 1 FROM jobs WHERE board=? AND job_id=?', (board, jid)).fetchone()
        if cur:
            c.execute('UPDATE jobs SET last_seen=?, title=COALESCE(title,?), company=COALESCE(company,?) WHERE board=? AND job_id=?',
                      (TODAY, j.get('title') or j.get('t'), j.get('company') or j.get('c'), board, jid))
        else:
            new += 1
            c.execute('INSERT INTO jobs(board,job_id,title,company,location,salary,posted,url,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (board, jid, j.get('title') or j.get('t'), j.get('company') or j.get('c'), j.get('loc') or j.get('l'),
                       j.get('sal'), j.get('posted') or j.get('d'), j.get('url'), TODAY, TODAY))
    c.commit(); print(f'{board}: {len(list(rows)) if not isinstance(rows,list) else len(rows)} adverts, {new} new')

def log_run(board, region, query, window, found, blocked):
    c = con(); c.execute('INSERT INTO board_runs(board,region,query,window_days,found,blocked,date) VALUES(?,?,?,?,?,?,?)',
                         (board, region, query, int(window), int(found), int(blocked), TODAY)); c.commit()

def report():
    c = con(); q = lambda s, *a: c.execute(s, a).fetchall()
    print('COMPANIES by tier:', q("SELECT tier,COUNT(*),SUM(website IS NOT NULL),SUM(careers_url IS NOT NULL),SUM(last_scanned IS NOT NULL) FROM companies GROUP BY tier"))
    print('  (tier, total, with website, with careers page, ever scanned)')
    print('JOBS by board:', q("SELECT board,COUNT(*),SUM(first_seen=?) FROM jobs GROUP BY board", TODAY))
    print('JOB decisions:', q("SELECT decision,COUNT(*) FROM jobs GROUP BY decision"))
    print('BOARD RUNS today:', q("SELECT board,COUNT(*),SUM(found),SUM(blocked) FROM board_runs WHERE date=? GROUP BY board", TODAY))
    print('BLOCKED runs last 14 days:', q("SELECT board,date,region,query FROM board_runs WHERE blocked=1 AND date>=date('now','-14 day')"))

if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or a[0] == 'init': con(); print('db ready', DB)
    elif a[0] == 'import-ch': import_ch(a[1])
    elif a[0] == 'import-master': import_master(a[1])
    elif a[0] == 'import-seen': import_seen(a[1])
    elif a[0] == 'import-jobs': import_jobs(a[1], a[2])
    elif a[0] == 'run': log_run(*a[1:7])
    elif a[0] == 'report': report()
