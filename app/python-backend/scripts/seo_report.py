import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from collections import Counter, defaultdict
from app.db.mongodb import database as d


def find_first(o, keys):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in keys and isinstance(v, (str, int, float)):
                return v
        for v in o.values():
            r = find_first(v, keys)
            if r is not None:
                return r
    elif isinstance(o, list):
        for v in o[:5]:
            r = find_first(v, keys)
            if r is not None:
                return r
    return None


rows = []
for doc in d["description_proposals"].find({}, {"_id": 0}):
    s = (doc.get("seo_metadata") or {}).get("seo_score")
    if not isinstance(s, dict):
        continue
    b = (s.get("before") or {}).get("score")
    a = (s.get("after") or {}).get("score")
    if b is None or a is None:
        continue
    mx = (s.get("after") or {}).get("max") or 100
    kr = doc.get("keyword_research") or {}
    status = kr.get("research_status") or find_first(doc, {"research_status"}) or "unknown"
    applied = doc.get("approval_status") == "approved" or doc.get("lifecycle_status") == "verified"
    title = str(find_first(doc, {"product_title", "title"}) or "")[:45]
    rows.append((title, b, a, mx, status, applied))


def stats(items):
    n = len(items)
    if not n:
        return "none"
    ab = sum(r[1] for r in items) / n
    aa = sum(r[2] for r in items) / n
    up = sum(1 for r in items if r[2] > r[1])
    same = sum(1 for r in items if r[2] == r[1])
    down = n - up - same
    return f"n={n} avg before={ab:.1f} after={aa:.1f} gain={aa-ab:+.1f} improved={up} same={same} worse={down}"


print("SEO proposals with a before/after score:", len(rows))
print("ALL:", stats(rows))
print("APPLIED/approved:", stats([r for r in rows if r[5]]))
print("\nBy research status:")
by = defaultdict(list)
for r in rows:
    by[r[4]].append(r)
for k, v in sorted(by.items(), key=lambda x: -len(x[1])):
    print(" ", k, "->", stats(v))

print("\nKeyword research cache:")
c = Counter()
trend = Counter()
for doc in d["keyword_research_cache"].find({}, {"_id": 0, "payload": 1}):
    p = doc.get("payload") or {}
    c[p.get("research_status")] += 1
    for k in p.get("keyword_ideas") or []:
        trend[(k.get("trend_type"), bool(k.get("is_rising")))] += 1
print(" runs by status:", dict(c))
print(" keyword ideas by (trend_type, rising):", dict(trend))

print("\nLast 10 SEO proposals (title | before->after /max | research | applied):")
for r in rows[-10:]:
    print(f"  {r[0]} | {r[1]}->{r[2]} /{r[3]} | {r[4]} | {r[5]}")
