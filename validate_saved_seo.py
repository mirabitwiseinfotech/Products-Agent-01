import os, sys, re

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, 'app', 'python-backend')
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)
from app.db.mongodb import proposal_collection

RANGES = {'standard': (2, 3), 'trending': (4, 5)}

def cf(x):
    return re.sub(r'\s+', ' ', str(x or '')).strip().casefold()

def names(items):
    out = []
    for it in items or []:
        out.append(it.get('keyword') if isinstance(it, dict) else it)
    return [cf(x) for x in out if x]

def check(doc):
    fails, warns = [], []
    kr = doc.get('keyword_research') if isinstance(doc.get('keyword_research'), dict) else {}
    sm = doc.get('seo_metadata') if isinstance(doc.get('seo_metadata'), dict) else {}
    m_kr, m_sm = kr.get('seo_mode'), sm.get('seo_mode')
    if m_kr not in RANGES:
        fails.append('keyword_research.seo_mode missing or invalid: %r' % (m_kr,))
    if m_sm not in RANGES:
        fails.append('seo_metadata.seo_mode missing or invalid: %r' % (m_sm,))
    if m_kr in RANGES and m_sm in RANGES and m_kr != m_sm:
        fails.append('mode mismatch: keyword_research=%s seo_metadata=%s' % (m_kr, m_sm))
    mode = m_kr if m_kr in RANGES else m_sm
    primary = cf(kr.get('primary_keyword'))
    sup = [cf(k) for k in (kr.get('supporting_keywords') or [])]
    if not primary:
        fails.append('no primary keyword saved')
    if primary and primary in sup:
        fails.append('primary keyword is also in supporting keywords')
    if len(set(sup)) != len(sup):
        fails.append('duplicate supporting keywords')
    if kr.get('supporting_keyword_count') is not None and kr['supporting_keyword_count'] != len(sup):
        fails.append('saved supporting_keyword_count does not match the saved list')
    if mode in RANGES:
        lo, hi = RANGES[mode]
        if len(sup) > hi:
            fails.append('%d supporting keywords, max for %s is %d' % (len(sup), mode, hi))
        if len(sup) < lo:
            msg = '%d supporting keywords, min for %s is %d' % (len(sup), mode, lo)
            (warns if kr.get('supporting_keyword_shortfall') else fails).append(msg + (' (flagged as shortfall)' if kr.get('supporting_keyword_shortfall') else ''))
    researched = set(names(kr.get('selected_keywords_with_evidence')) + names(kr.get('commercial_supporting_keywords'))
                     + names(kr.get('informational_keywords')) + names(kr.get('long_tail_keywords')))
    if not researched:
        warns.append('no researched keyword list saved, origin of keywords not verifiable')
    else:
        stray = [k for k in ([primary] + sup) if k and k not in researched]
        if stray:
            fails.append('keywords not in the researched set: %s' % stray)
    if mode == 'trending' and kr.get('is_cached'):
        fails.append('trending proposal used cached research')
    return mode, len(sup), fails, warns

def main():
    args = sys.argv[1:]
    n = int(args[args.index('--n') + 1]) if '--n' in args else 5
    if '--id' in args:
        pid = args[args.index('--id') + 1]
        ors = [{'proposal_id': pid}]
        try:
            from bson import ObjectId
            ors.append({'_id': ObjectId(pid)})
        except Exception:
            pass
        query = {'$or': ors}
    else:
        query = {'keyword_research.primary_keyword': {'$exists': True}}
    docs = list(proposal_collection.find(query).sort('_id', -1).limit(n))
    if not docs:
        print('No matching proposals found.')
        return 1
    bad = 0
    for d in docs:
        mode, count, fails, warns = check(d)
        status = 'FAIL' if fails else 'PASS'
        bad += 1 if fails else 0
        print('%s | %s | %s | mode=%s | supporting=%s' % (status, d.get('proposal_id') or d.get('_id'), d.get('product_title') or '', mode, count))
        for f in fails:
            print('    FAIL: ' + f)
        for w in warns:
            print('    warn: ' + w)
    return 1 if bad else 0

sys.exit(main())
