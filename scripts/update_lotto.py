"""Weekly updater for lotto_data.json (runs in GitHub Actions).

Finds the next missing round(s) with the Naver News Search API and appends a draw
only when 2+ articles from different sites report the same 6 numbers + bonus
(the round number must be the nearest 'NNNN회' within 80 chars before the numbers; if two sets both have 2+ sites,
the top one is used only with 3+ sites and at least twice the runner-up, else the run stops).
Keys come from env NAVER_HUB_CLIENT_ID / NAVER_HUB_CLIENT_SECRET (NAVER API HUB, GitHub Secrets),
or NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (developers.naver.com). Keys are never printed.
Test without writing: python scripts/update_lotto.py --test 1254
Exit code 0 = nothing to do or updated, 2 = sources disagree / not found (workflow shows a warning).
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "lotto_data.json"
KST = dt.timezone(dt.timedelta(hours=9))
HUB_API = "https://naverapihub.apigw.ntruss.com/search/v1/news"
DEV_API = "https://openapi.naver.com/v1/search/news.json"
MAX_ROUNDS_PER_RUN = 3


def search(query):
    """[261224] Naver search spec change (2027-01-25: no sort=date, display<=20, start<=181): 3 pages x 20, relevance order."""
    items = []
    for start in (1, 21, 41):
        got = _search_page(query, start)
        items += got
        if len(got) < 20:
            break
    return items


def _search_page(query, start):
    q = urllib.parse.urlencode({"query": query, "display": 20, "start": start, "sort": "sim"})
    hid, hsec = os.environ.get("NAVER_HUB_CLIENT_ID"), os.environ.get("NAVER_HUB_CLIENT_SECRET")
    cid, sec = os.environ.get("NAVER_CLIENT_ID"), os.environ.get("NAVER_CLIENT_SECRET")
    if hid and hsec:
        url, headers = HUB_API + "?" + q, {"X-NCP-APIGW-API-KEY-ID": hid, "X-NCP-APIGW-API-KEY": hsec}
    elif cid and sec:
        url, headers = DEV_API + "?" + q, {"X-Naver-Client-Id": cid, "X-Naver-Client-Secret": sec}
    else:
        sys.exit("no Naver search key in env")
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8")).get("items", [])


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or "")))


NUM = r"([1-9]|[1-3][0-9]|4[0-5])"
SEP = r"\s*[,·ㆍ\s/]\s*"
SIX = re.compile(r"(?<!\d)" + SEP.join([NUM] * 6) + r"(?!\d)")
BONUS = re.compile(r"보너스[^0-9]{0,12}" + NUM + r"(?!\d)")


def extract(text, rnd):
    """Return (main tuple, bonus) found in text that mentions this round, else None."""
    if f"{rnd}회" not in text:
        return None
    for m in SIX.finditer(text):
        before = text[max(0, m.start() - 80):m.start()]
        rounds = re.findall(r"(\d{3,4})회", before)
        if not rounds or rounds[-1] != str(rnd):   # [261223] 번호 바로 앞(80자)에 가장 가까운 회차가 이번 회차일 때만(지난 회차 번호 섞임 방지)
            continue
        nums = [int(x) for x in m.groups()]
        if len(set(nums)) == 6 and nums == sorted(nums):
            b = BONUS.search(text[m.end():m.end() + 80]) or BONUS.search(text)
            if b:
                bonus = int(b.group(1))
                if bonus not in nums:
                    return tuple(nums), bonus
    return None


def site(link):
    return urllib.parse.urlparse(link).netloc.replace("www.", "")


def find_round(rnd):
    votes = defaultdict(set)
    links = defaultdict(list)
    for q in (f"로또 {rnd}회 당첨번호", f"{rnd}회 로또 1등 당첨번호 보너스"):
        for it in search(q):
            text = clean(it.get("title")) + " " + clean(it.get("description"))
            got = extract(text, rnd)
            if got:
                link = it.get("originallink") or it.get("link") or ""
                votes[got].add(site(link))
                links[got].append(link)
    if not votes:
        return None, "not found"
    ranked = sorted(votes.items(), key=lambda kv: len(kv[1]), reverse=True)
    best, sites = ranked[0]
    if len(sites) < 2:
        return None, f"only {len(sites)} site(s)"
    if len(ranked) > 1 and len(ranked[1][1]) >= 2:
        # [261223 CJ "6 진행"] 다수결: 1위가 3곳 이상이고 2위의 2배 이상이면 1위 채택, 아니면 멈춤
        if not (len(sites) >= 3 and len(sites) >= 2 * len(ranked[1][1])):
            return None, f"sources disagree: {ranked[0][0]} ({len(sites)}) vs {ranked[1][0]} ({len(ranked[1][1])})"
        print(f"::notice::round {rnd}: majority {len(sites)} vs {len(ranked[1][1])} sites")
    return (best, sorted(set(links[best]))[:3]), "ok"


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--test":
        rnd = int(sys.argv[2])
        res, why = find_round(rnd)
        print(f"test round {rnd}: {why}", res[0] if res else "", len(res[1]) if res else 0, "links")
        sys.exit(0 if res else 2)
    data = json.loads(DATA.read_text(encoding="utf-8"))
    draws = data["draws"]
    latest = max(draws, key=lambda d: d["round"])
    now = dt.datetime.now(KST)
    added, problem = [], False
    rnd, date = latest["round"], dt.date.fromisoformat(latest["date"])
    for _ in range(MAX_ROUNDS_PER_RUN):
        rnd, date = rnd + 1, date + dt.timedelta(days=7)
        if now < dt.datetime.combine(date, dt.time(21, 0), KST):
            break  # not drawn yet
        res, why = find_round(rnd)
        if not res:
            print(f"::warning::round {rnd}: {why}")
            problem = True
            break
        (main_nums, bonus), srcs = res
        draws.append({"round": rnd, "date": date.isoformat(), "main": list(main_nums), "bonus": bonus, "sources": srcs})
        added.append(rnd)
        print(f"round {rnd}: {list(main_nums)} + {bonus} ({len(srcs)} links)")
    if added:
        draws.sort(key=lambda d: d["round"], reverse=True)
        data["updated"] = now.date().isoformat()
        text = json.dumps(data, ensure_ascii=False, indent=1)
        DATA.write_text(text + "\n", encoding="utf-8")
    else:
        print("no new rounds")
    sys.exit(2 if problem else 0)


if __name__ == "__main__":
    main()
