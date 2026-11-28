"""Scan careers pages for companies in jobhunt.db (28 Nov 2026).
For each company with a website: find the careers link (incl. ATS platforms), read it, extract
entry-level-relevant job titles, store companies.careers_url/last_scanned/last_status/last_titles
and append a row to scans.
Usage:
  python3 engine/scan_careers_db.py [tier=A,B,C] [region=...] [days=7] [limit=N]
  days = rescan companies not scanned in the last N days (default 7)
Then: python3 engine/scan_careers_db.py hits [days=1]   -> list companies whose latest scan has titles
"""
import sqlite3, sys, os, re, html, json, socket, datetime, urllib.request, urllib.parse, concurrent.futures as cf

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DB = os.path.join(ROOT, 'data', 'jobhunt.db')
TODAY = datetime.date.today().isoformat()
socket.setdefaulttimeout(12)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/130 Safari/537.36", "Accept-Language": "en-GB,en;q=0.9"}
LINK = re.compile(r'href=["\']([^"\'#]+)["\'][^>]*>(.{0,80}?)</a', re.I | re.S)
CK = re.compile(r'career|vacanc|jobs\b|/jobs|join[- ]?(us|our|the)|work[- ]?(with|for)[- ]?us|recruit|opportunit|current[- ]?roles', re.I)
ATS = re.compile(r'(teamtailor\.com|workable\.com|lever\.co|greenhouse\.io|recruitee\.com|bamboohr\.com|pinpointhq\.com|myworkdayjobs\.com|smartrecruiters\.com|jobs\.personio|breezy\.hr|applytojob\.com|hirehive|eploy|tal\.net|ciphr|webitrent|peoplehr|jobvite|icims|successfactors|oraclecloud\.com)', re.I)
TITLE = re.compile(r"\b((?:graduate|junior|trainee|entry[- ]level|assistant|apprentice)\s+[A-Za-z/&() -]{0,40}?(?:engineer|technician|designer|inspector|draughts\w*|technologist|operator|programme|scheme)|(?:cad|quality|test|design|manufacturing|process|mechanical|production|prototype|development|applications?|npi|qa|qc|workshop|engineering|r&d|product|3d print\w*|additive manufacturing|metrology|calibration|composite|assembly|laboratory)\s+(?:engineer|technician|designer|inspector|operator|assistant|laminator)s?|3d print(?:ing)? (?:technician|operator)|model maker|cad (?:technician|designer|draughts\w*))\b", re.I)
NOJOBS = re.compile(r'no (current )?vacancies|no (open )?positions|not currently recruiting|no roles|check back', re.I)

def get(u):
    r = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=12)
    return r.geturl(), r.read(1500000).decode('utf8', 'ignore')

def text(h):
    t = re.sub(r'<script.*?</script>|<style.*?</style>|<nav.*?</nav>|<footer.*?</footer>', ' ', h, flags=re.S | re.I)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '\n', t)))

def scan(row):
    ch, site, careers = row
    try:
        if not careers:
            final, h = get(site)
            cand = None
            for u, txt in LINK.findall(h):
                txt = re.sub(r'<[^>]+>', '', txt)
                if ATS.search(u) or CK.search(u) or CK.search(txt):
                    if re.search(r'\.(pdf|jpg|png|docx?)$|mailto:|tel:|facebook|linkedin|twitter|instagram|youtube|/news|/blog', u, re.I): continue
                    cand = urllib.parse.urljoin(final, u)
                    if ATS.search(cand): break
            careers = cand
        if not careers: return ch, None, 'no careers link', []
        final, c = get(careers)
        t = text(c)
        titles = sorted(set(m.group(1).strip() for m in TITLE.finditer(t)))[:20]
        st = 'ok' + (' nojobs-text' if NOJOBS.search(t) else '')
        return ch, final, st, titles
    except Exception as e:
        return ch, careers, 'ERR ' + str(e)[:60], []

def main():
    a = dict(x.split('=', 1) for x in sys.argv[1:] if '=' in x)
    tiers = a.get('tier', 'A,B,C').split(','); region = a.get('region'); days = int(a.get('days', '7')); limit = int(a.get('limit', '0') or 0)
    c = sqlite3.connect(DB, timeout=300, isolation_level=None)
    q = f"""SELECT ch_no, website, careers_url FROM companies WHERE tier IN ({','.join('?'*len(tiers))}) AND website IS NOT NULL
            AND (last_scanned IS NULL OR last_scanned NOT LIKE '20%' OR last_scanned < date('now', ?))"""
    p = list(tiers) + [f'-{days} day']
    if region: q += ' AND region=?'; p.append(region)
    q += " ORDER BY (region='North West') DESC, tier"
    if limit: q += f' LIMIT {limit}'
    rows = c.execute(q, p).fetchall(); n_t = 0
    print('to scan', len(rows), flush=True)
    with cf.ThreadPoolExecutor(24) as ex:
        for i, (ch, cu, st, titles) in enumerate(ex.map(scan, rows)):
            if titles: n_t += 1
            c.execute("UPDATE companies SET careers_url=COALESCE(?,careers_url), last_scanned=?, last_status=?, last_titles=? WHERE ch_no=?",
                      (cu, TODAY, st, '; '.join(titles), ch))
            c.execute("INSERT INTO scans(ch_no,url,date,status,titles) VALUES(?,?,?,?,?)", (ch, cu, TODAY, st, json.dumps(titles)))
            if i % 300 == 0: c.commit(); print(i, 'with titles', n_t, flush=True)
    c.commit(); print('done', len(rows), 'with titles', n_t)

def hits():
    a = dict(x.split('=', 1) for x in sys.argv[2:] if '=' in x); days = int(a.get('days', '1'))
    c = sqlite3.connect(DB, timeout=300, isolation_level=None)
    for r in c.execute("""SELECT tier, region, name, careers_url, last_titles FROM companies
                          WHERE last_titles<>'' AND last_scanned>=date('now',?) ORDER BY (region='North West') DESC, tier, name""", (f'-{days} day',)):
        print(' | '.join(str(x) for x in r))

if __name__ == '__main__':
    hits() if len(sys.argv) > 1 and sys.argv[1] == 'hits' else main()
