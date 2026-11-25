"""
Fetch BSE corporate announcements for one company and save them to filings.json.

Run by GitHub Actions on a schedule. Needs only the 'requests' package.
Change SCRIP below (or set the SCRIP environment variable) for another company.
"""
import json
import os
import sys
import time
from datetime import date, timedelta

import requests

SCRIP = os.environ.get("SCRIP", "544513")      # Dev Accelerator Limited
DAYS_BACK = int(os.environ.get("DAYS_BACK", "500"))
OUT = "filings.json"

URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}


def fetch_page(session, page, start, end):
    params = {
        "pageno": page,
        "strCat": "-1",
        "strPrevDate": start.strftime("%Y%m%d"),
        "strScrip": SCRIP,
        "strSearch": "P",
        "strToDate": end.strftime("%Y%m%d"),
        "strType": "C",
        "subcategory": "-1",
    }
    r = session.get(URL, params=params, headers=HEADERS, timeout=30)
    if r.status_code == 403:
        # BSE often blocks plain scripts: retry pretending to be a real Chrome browser
        try:
            from curl_cffi import requests as cr
            r = cr.get(URL, params=params, headers=HEADERS, timeout=30,
                       impersonate="chrome124")
        except ImportError:
            pass
    r.raise_for_status()
    return r.json().get("Table") or []


def main():
    end = date.today()
    start = end - timedelta(days=DAYS_BACK)
    session = requests.Session()
    # visit the site once so the session carries normal cookies
    try:
        session.get("https://www.bseindia.com/", headers=HEADERS, timeout=30)
    except requests.RequestException:
        pass

    rows, page = [], 1
    try:
        while page <= 40:
            chunk = fetch_page(session, page, start, end)
            if not chunk:
                break
            rows.extend(chunk)
            if len(chunk) < 50:
                break
            page += 1
            time.sleep(1)
    except Exception as exc:  # blocked, timeout, bad JSON
        print("BSE could not be read: %s" % exc, file=sys.stderr)
        print("Existing filings.json (if any) was left untouched.", file=sys.stderr)
        sys.exit(1)

    if not rows:
        print("BSE returned no announcements. Nothing written.", file=sys.stderr)
        sys.exit(1)

    # merge with what we already have, so old filings are never lost
    old = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                for item in json.load(f).get("filings", []):
                    old[item["id"]] = item
        except Exception:
            pass

    for r in rows:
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
        if item["date"]:
            old[item["id"]] = item

    filings = sorted(old.values(), key=lambda x: (x["date"], x["time"]))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"scrip": SCRIP, "updated": date.today().isoformat(),
                   "filings": filings}, f, indent=1, ensure_ascii=False)
    print("Saved %d filings for scrip %s" % (len(filings), SCRIP))


if __name__ == "__main__":
    main()
