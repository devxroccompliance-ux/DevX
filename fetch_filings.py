"""
Fetch BSE corporate announcements for one company and save them to filings.json.

Run by GitHub Actions on a schedule. Needs only the 'requests' package.
Change SCRIP below (or set the SCRIP environment variable) for another company.
"""
import json
import os
import sys
import time
from datetime import date, datetime, timedelta

import requests

SCRIP = os.environ.get("SCRIP", "544513")      # Dev Accelerator Limited
DAYS_BACK = int(os.environ.get("DAYS_BACK", "500"))      # first run / new debt scrip: read this far back
QUICK_DAYS = int(os.environ.get("QUICK_DAYS", "40"))     # normal run (every 10 minutes): only the latest days
HEARTBEAT_MIN = 14                                      # rewrite the file at least this often so the dashboard time keeps moving
OUT = "filings.json"
CONFIG = "config.json"   # {"debt": [{"isin": "INE...", "scrip": "978033"}, ...]}  one line per debt ISIN


def load_debt_inst():
    """Debt ISINs from config.json (each debt ISIN has its own scrip code on BSE). Optional: from, to (YYYY-MM)."""
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        return [{k: str(v).strip() for k, v in x.items()} for x in cfg.get("debt", []) if x.get("isin") and x.get("scrip")]
    except Exception:
        return [{"isin": "INE0VOV07051", "scrip": "978033"}]


DEBT_INST = load_debt_inst()
DEBT_MAP = {x["isin"]: x["scrip"] for x in DEBT_INST}
DEBT_SCRIPS = sorted(set(DEBT_MAP.values()))

URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
    "sec-fetch-site": "same-site",
    "sec-fetch-mode": "cors",
    "sec-fetch-dest": "empty",
}


URLS = [
    "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w",
    "https://api.bseindia.com/BseIndiaAPI/api/AnnGetData/w",
]
CHUNK_DAYS = 30


def get(session, url, params):
    r = session.get(url, params=params, headers=HEADERS, timeout=30)
    if r.status_code == 403:
        # BSE often blocks plain scripts: retry pretending to be a real Chrome browser
        try:
            from curl_cffi import requests as cr
            r = cr.get(url, params=params, headers=HEADERS, timeout=30,
                       impersonate="chrome124")
        except ImportError:
            pass
    return r


def fetch_page(session, page, start, end, scrip=None):
    params = {
        "pageno": page,
        "strCat": "-1",
        "strPrevDate": start.strftime("%Y%m%d"),
        "strScrip": scrip or SCRIP,
        "strSearch": "P",
        "strToDate": end.strftime("%Y%m%d"),
        "strType": "C",
        "subcategory": "-1",
    }
    last = None
    for url in URLS:
        r = get(session, url, params)
        if r.status_code == 200:
            try:
                j = r.json()
            except ValueError:
                last = "not JSON: " + r.text[:120]
                continue
            if isinstance(j, dict):
                return j.get("Table") or []
            # BSE sometimes answers with a bare text/JSON string when there is nothing more
            last = "no table, BSE said: " + str(j)[:120]
            continue
        last = "HTTP %s from %s : %s" % (r.status_code, url.split("/")[-2], r.text[:120])
    raise RuntimeError(last)


QLISTS = {
    "shp": "https://api.bseindia.com/BseIndiaAPI/api/SHPQNewFormat/w",
    "igov": "https://api.bseindia.com/BseIndiaAPI/api/Integratedfiledata/w",
}


def fetch_quarter_list(session, name):
    """Shareholding pattern / integrated governance filings: one row per quarter."""
    r = get(session, QLISTS[name], {"scripcode": SCRIP})
    r.raise_for_status()
    out = []
    for row in (r.json().get("Table") or []):
        stamp = str(row.get("filing_date_time") or "")
        if stamp:
            out.append({"qtr": str(row.get("qtr") or "").strip(),
                        "date": stamp[:10], "time": stamp[11:19],
                        "status": str(row.get("status") or "")})
    return out



def fetch_rows(session, scrip, start, end, errors):
    rows, hi = [], end
    while hi >= start:
        lo = max(start, hi - timedelta(days=CHUNK_DAYS - 1))
        page = 1
        try:
            while page <= 40:
                chunk = fetch_page(session, page, lo, hi, scrip)
                if not chunk:
                    break
                rows.extend(chunk)
                if len(chunk) < 50:
                    break
                page += 1
                time.sleep(1)
        except Exception as exc:  # blocked, timeout, bad request
            if page > 1 and "no table" in str(exc):
                pass          # ran past the last page of this period: fine
            else:
                errors.append("%s %s..%s page %d: %s" % (scrip, lo, hi, page, exc))
        hi = lo - timedelta(days=1)
        time.sleep(0.5)
    return rows


def to_item(r, scrip=None):
    stamp = str(r.get("NEWS_DT") or r.get("DissemDT") or r.get("DT_TM") or "")
    item = {
        "id": str(r.get("NEWSID") or stamp + (r.get("HEADLINE") or "")[:20]),
        "date": stamp[:10],
        "time": stamp[11:19],
        "headline": (r.get("HEADLINE") or r.get("NEWSSUB") or "").strip(),
        "category": (r.get("CATEGORYNAME") or "").strip(),
        "subcategory": (r.get("SUBCATNAME") or "").strip(),
        "file": r.get("ATTACHMENTNAME") or "",
    }
    if scrip:
        item["scrip"] = scrip
    return item


def main():
    end = date.today()
    full = os.environ.get("FULL") == "1"
    prev = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                prev = json.load(f)
        except Exception:
            prev = {}
    start = end - timedelta(days=DAYS_BACK if (full or not prev.get("filings")) else QUICK_DAYS)
    session = requests.Session()
    # visit the site once so the session carries normal cookies
    try:
        session.get("https://www.bseindia.com/", headers=HEADERS, timeout=30)
    except requests.RequestException:
        pass

    errors = []
    rows = fetch_rows(session, SCRIP, start, end, errors)
    debt_new, debt_ok = [], {}
    for ds in DEBT_SCRIPS:
        errs = []
        have = any(str(x.get("scrip")) == str(ds) for x in (prev.get("debt") or []))
        dstart = start if (have and not full) else end - timedelta(days=DAYS_BACK)   # a new ISIN's scrip is read in full once
        got = fetch_rows(session, ds, dstart, end, errs)
        debt_ok[ds] = bool(got) or not errs
        for r in got:
            debt_new.append(to_item(r, ds))

    if errors:
        print("Some periods failed (first 3 shown):", file=sys.stderr)
        for e in errors[:3]:
            print("  " + e, file=sys.stderr)
    if not rows and (errors or not prev.get("filings")):
        print("BSE gave no announcements. Nothing written.", file=sys.stderr)
        print("Existing filings.json (if any) was left untouched.", file=sys.stderr)
        sys.exit(1)

    # merge with what we already have, so old filings are never lost
    old = {}
    old_lists = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                prev = json.load(f)
            for item in prev.get("filings", []):
                old[item["id"]] = item
            for name in QLISTS:
                old_lists[name] = prev.get(name) or []
        except Exception:
            pass

    lists = {}
    for name in QLISTS:
        try:
            lists[name] = fetch_quarter_list(session, name) or old_lists.get(name, [])
            print("Read %d %s rows" % (len(lists[name]), name))
        except Exception as exc:
            print("Could not read %s list: %s (old data kept)" % (name, exc), file=sys.stderr)
            lists[name] = old_lists.get(name, [])

    for r in rows:
        item = to_item(r)
        if item["date"]:
            old[item["id"]] = item

    # debt scrips: merge with old debt list (keep old rows if a fetch failed)
    old_debt = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                for it in (json.load(f).get("debt") or []):
                    old_debt[it["id"]] = it
        except Exception:
            pass
    for it in debt_new:
        if it["date"]:
            old_debt[it["id"]] = it
    debt = sorted(old_debt.values(), key=lambda x: (x["date"], x["time"]))
    print("Debt announcements: %d (scrips %s)" % (len(debt), ",".join(DEBT_SCRIPS)))

    filings = sorted(old.values(), key=lambda x: (x["date"], x["time"]))
    payload = {"scrip": SCRIP, "filings": filings, "debt": debt, "debt_scrips": DEBT_SCRIPS, "debt_map": DEBT_MAP, "debt_inst": DEBT_INST,
               "shp": lists["shp"], "igov": lists["igov"]}
    same = all(prev.get(k) == payload[k] for k in payload)
    try:
        age_min = (datetime.now() - datetime.strptime(prev.get("updated_at", ""), "%Y-%m-%d %H:%M")).total_seconds() / 60
    except ValueError:
        age_min = 10 ** 6
    if same and age_min < HEARTBEAT_MIN:
        print("No new filings (file left as it is).")
        return
    out = {"scrip": SCRIP, "updated": date.today().isoformat(),
           "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    out.update({k: v for k, v in payload.items() if k != "scrip"})
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print("Saved %d filings for scrip %s" % (len(filings), SCRIP))


if __name__ == "__main__":
    main()
