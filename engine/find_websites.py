"""Find company websites for companies in jobhunt.db that have none (28 Nov 2026).
Modes:
  guess  : try name-based domains (.co.uk/.com, joined/hyphenated) and VERIFY the page belongs to the company
           (company number, postcode, or >=2 distinctive name words on the page). Free, no API.
  brave  : Brave Search API (key in ~/.jobhunt/brave_key) for companies still without a site; monthly quota aware.
Usage:
  python3 engine/find_websites.py guess [tier=B,C] [region=North West] [limit=N]
  python3 engine/find_websites.py brave [tier=B] [region=North West] [limit=N]
Writes companies.website + web_source ('guess'/'brave'); records attempts in companies.notes ('web_tried:<mode>:<date>').
"""
import sqlite3, sys, os, re, json, html, socket, datetime, urllib.request, urllib.parse, concurrent.futures as cf

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DB = os.path.join(ROOT, 'data', 'jobhunt.db')
TODAY = datetime.date.today().isoformat()
socket.setdefaulttimeout(6)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/130 Safari/537.36", "Accept-Language": "en-GB,en;q=0.9"}
STOP = {'limited', 'ltd', 'plc', 'llp', 'uk', 'the', 'and', 'co', 'company', 'group', 'holdings', 'international', 'services', 'of', 'gb', 'europe', 'british'}
GENERIC = {'engineering', 'design', 'solutions', 'systems', 'technology', 'technologies', 'products', 'manufacturing', 'industries', 'precision', 'developments', 'development'}
PARKED = re.compile(r'domain (is )?for sale|buy this domain|parked|godaddy|sedo|this domain may be|hugedomains|namecheap|coming soon', re.I)

def args():
    a = dict(x.split('=', 1) for x in sys.argv[2:] if '=' in x)
    return a.get('tier', 'B,C').split(','), a.get('region'), int(a.get('limit', '0') or 0)

def words(name):
    n = re.sub(r'\(.*?\)', ' ', (name or '').lower()).replace('&', ' and ')
    return [w for w in re.findall(r'[a-z0-9]+', n) if w not in STOP]

def candidates(name):
    w = words(name)
    if not w: return []
    joined = ''.join(w); hyph = '-'.join(w)
    short = ''.join(x for x in w if x not in GENERIC) or joined
    c = []
    for base in dict.fromkeys([joined, hyph, short]):
        if 3 <= len(base) <= 40:
            c += [base + '.co.uk', base + '.com']
    return c[:6]

def get(url):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=7)
    return r.geturl(), r.read(600000).decode('utf8', 'ignore')

def verify(page, name, postcode, ch):
    t = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', page))).lower()
    if PARKED.search(t[:3000]) and len(t) < 8000: return False
    if ch and re.search(r'\b0*' + re.escape(ch.lstrip('0')) + r'\b', t): return True
    if postcode and postcode.replace(' ', '').lower() in t.replace(' ', ''): return True
    w = [x for x in words(name) if x not in GENERIC and len(x) > 2]
    if not w: w = words(name)
    hits = sum(1 for x in set(w) if x in t)
    return hits >= min(2, len(set(w))) and hits > 0

def resolves(d):
    try: socket.getaddrinfo(d, 443); return True
    except Exception:
        try: socket.getaddrinfo('www.' + d, 443); return True
        except Exception: return False

def try_guess(row):
    ch, name, postcode = row
    for d in candidates(name):
        if not resolves(d): continue
        for pre in ('https://www.', 'https://'):
            try:
                final, page = get(pre + d)
                if verify(page, name, postcode, ch): return ch, final.split('#')[0]
                break  # domain answered but didn't verify; don't try the bare variant
            except Exception:
                continue
    return ch, None

def run_guess():
    tiers, region, limit = args()
    c = sqlite3.connect(DB, timeout=300, isolation_level=None)
    q = f"SELECT ch_no,name,postcode FROM companies WHERE tier IN ({','.join('?'*len(tiers))}) AND website IS NULL AND (notes IS NULL OR notes NOT LIKE '%web_tried:guess%')"
    p = list(tiers)
    if region: q += ' AND region=?'; p.append(region)
    q += " ORDER BY (region='North West') DESC, tier"
    if limit: q += f' LIMIT {limit}'
    rows = c.execute(q, p).fetchall(); found = 0
    print('to try', len(rows), flush=True)
    with cf.ThreadPoolExecutor(64) as ex:
        for i, (ch, site) in enumerate(ex.map(try_guess, rows)):
            if site:
                found += 1
                c.execute("UPDATE companies SET website=?, web_source='guess', updated=? WHERE ch_no=?", (site, TODAY, ch))
            c.execute("UPDATE companies SET notes=COALESCE(notes,'')||' web_tried:guess:'||? WHERE ch_no=?", (TODAY, ch))
            if i % 200 == 0: c.commit(); print(i, 'found', found, flush=True)
    c.commit(); print('done tried', len(rows), 'found', found)

def run_brave():
    tiers, region, limit = args()
    keyf = os.path.expanduser('~/.jobhunt/brave_key')
    if not os.path.exists(keyf): print('NO KEY: save it to ~/.jobhunt/brave_key'); return
    key = open(keyf).read().strip()
    c = sqlite3.connect(DB, timeout=300, isolation_level=None)
    q = f"SELECT ch_no,name,postcode,town FROM companies WHERE tier IN ({','.join('?'*len(tiers))}) AND website IS NULL AND notes LIKE '%web_tried:guess%' AND notes NOT LIKE '%web_tried:brave%'"
    p = list(tiers)
    if region: q += ' AND region=?'; p.append(region)
    q += " ORDER BY (region='North West') DESC, CASE tier WHEN 'B' THEN 0 WHEN 'A' THEN 1 ELSE 2 END LIMIT ?"; p.append(limit or 500)
    rows = c.execute(q, p).fetchall(); found = 0
    BAD = re.compile(r'companieshouse|company-information|endole|companycheck|opencorporates|bizdb|linkedin|facebook|yell\.|192\.com|cylex|checkcompany|find-and-update|duedil|thegazette|indeed|glassdoor|bloomberg|dnb\.com|zoominfo', re.I)
    import time
    for ch, name, postcode, town in rows:
        qs = urllib.parse.urlencode({'q': f'"{name}" {town or ""}', 'count': 5, 'country': 'gb'})
        try:
            r = urllib.request.urlopen(urllib.request.Request('https://api.search.brave.com/res/v1/web/search?' + qs,
                    headers={'Accept': 'application/json', 'X-Subscription-Token': key}), timeout=15)
            res = json.load(r).get('web', {}).get('results', [])
        except Exception as e:
            print('brave error', e); break
        site = None
        for x in res:
            u = x.get('url', '')
            if BAD.search(u): continue
            try:
                final, page = get(u)
                if verify(page, name, postcode, ch): site = urllib.parse.urljoin(final, '/'); break
            except Exception: continue
        if site:
            found += 1; c.execute("UPDATE companies SET website=?, web_source='brave', updated=? WHERE ch_no=?", (site, TODAY, ch))
        c.execute("UPDATE companies SET notes=COALESCE(notes,'')||' web_tried:brave:'||? WHERE ch_no=?", (TODAY, ch)); c.commit()
        time.sleep(1.1)  # free tier: 1 request/second
    print('brave tried', len(rows), 'found', found)

if __name__ == '__main__':
    {'guess': run_guess, 'brave': run_brave}[sys.argv[1]]()
