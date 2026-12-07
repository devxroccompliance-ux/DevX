"""BSE / NSE / SEBI circulars for listed companies -> circulars.json (read by the dashboard for the 'new' badges).
Runs on the PC (these sites block cloud servers). Each source is independent: if one fails its old list is kept."""
import html as H
import json
import re
import time
from datetime import date, datetime, timedelta

import requests

OUT = "circulars.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
MON = {m: i + 1 for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
KEEP_DAYS = 120


def clean(s):
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def fetch_bse(session):
    today = date.today()
    url = ("https://api.bseindia.com/BseIndiaAPI/api/getDataAdvance_New/w?strTxtNoticeNo=&strTxtDate=%s&strTxtTodate=%s"
           "&strScripcode=&strDep=&strSegment=&subject=&category=Circulars%%20Listed%%20Companies&containgtext=") % (
        (today - timedelta(days=KEEP_DAYS)).isoformat(), today.isoformat())
    r = session.get(url, headers=dict(UA, Referer="https://www.bseindia.com/", Origin="https://www.bseindia.com", Accept="application/json"), timeout=40)
    r.raise_for_status()
    out = []
    for x in r.json().get("Table", []):
        d = str(x.get("Notice_Date", ""))[:10]
        t = clean(x.get("Subject", ""))
        if not (d and t):
            continue
        link = x.get("FileName") or "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=%s" % x.get("Notice_No")
        out.append({"id": "bse-%s" % x.get("Notice_No"), "date": d, "title": t, "url": link})
    return out


def fetch_nse(session):
    out = []
    session.get("https://www.nseindia.com/", headers=dict(UA, Accept="text/html"), timeout=30)
    for kind in ("equity", "debt"):
        url = "https://www.nseindia.com/companies-listing/circular-for-listed-companies-%s-market" % kind
        r = session.get(url, headers=dict(UA, Accept="text/html,application/xhtml+xml,*/*"), timeout=40)
        r.raise_for_status()
        h = r.text
        start = h.find("Circulars issued to listed companies")
        if start < 0:
            raise ValueError("NSE page layout not recognised")
        body = h[start:h.find("</table>", start)]
        for row in re.split(r"<tr[\s>]", body, flags=re.I)[1:]:
            cells = re.findall(r"<td[^>]*>([\s\S]*?)</td>", row, flags=re.I)
            if len(cells) < 2:
                continue
            title = clean(cells[0])
            m = re.search(r"(\d{2})/(\d{2})/(\d{4})", cells[1])
            if not (title and m):
                continue
            a = re.search(r'href\s*=\s*["\']?\s*([^"\'\s>]+)', cells[1], flags=re.I)
            d = "%s-%s-%s" % (m.group(3), m.group(2), m.group(1))
            out.append({"id": "nse-%s-%s-%s" % (kind, d, title[:60]), "date": d, "title": title,
                        "url": ("https:" if a and a.group(1).startswith("//") else "") + (re.sub(r"([^:])//+", r"\1/", a.group(1)) if a else url)})
    if not out:
        raise ValueError("no NSE circulars found")
    return out


def fetch_sebi(session):
    out = []
    for ssid, typ in ((7, "Circular"), (6, "Master Circular"), (3, "Regulation")):
        try:
            r = session.get("https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=1&ssid=%d&smid=0" % ssid,
                            headers=dict(UA, Accept="text/html,*/*"), timeout=40)
            r.raise_for_status()
        except Exception:
            continue
        for m in re.finditer(r"<tr[^>]*>\s*<td[^>]*>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</td>\s*<td[^>]*>([\s\S]*?)</td>", r.text):
            a = re.search(r"<a[^>]*href=([\"'])(.*?)\1[^>]*>([\s\S]*?)</a>", m.group(2))
            if not a:
                continue
            mon, dd, yy = m.group(1).replace(",", "").split(" ")
            link = a.group(2) if a.group(2).startswith("http") else "https://www.sebi.gov.in" + a.group(2)
            out.append({"id": "sebi-" + a.group(2), "date": "%s-%02d-%02d" % (yy, MON[mon], int(dd)), "title": "%s: %s" % (typ, clean(a.group(3))), "url": link})
    if not out:
        raise ValueError("no SEBI items found")
    return out


def run(force=False):
    try:
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    try:
        age = (datetime.now() - datetime.strptime(prev.get("updated_at", ""), "%Y-%m-%d %H:%M")).total_seconds() / 60
    except ValueError:
        age = 10 ** 6
    if not force and age < 30:
        return
    session = requests.Session()
    out, errors, cutoff = {}, [], (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    for key, fn in (("bse", fetch_bse), ("nse", fetch_nse), ("sebi", fetch_sebi)):
        try:
            items = [i for i in fn(session) if i["date"] >= cutoff]
            seen, uniq = set(), []
            for i in sorted(items, key=lambda x: x["date"], reverse=True):
                if i["id"] not in seen:
                    seen.add(i["id"])
                    uniq.append(i)
            out[key] = uniq[:300]
            print("Circulars %s: %d" % (key, len(uniq)))
        except Exception as exc:
            out[key] = prev.get(key, [])
            errors.append("%s: %s" % (key, exc))
        time.sleep(1)
    for e in errors:
        print("Circulars skipped - " + e)
    same = all(prev.get(k) == out[k] for k in out)
    if same and age < 240:
        return
    out["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    try:   # auto_update.bat only uploads filings.json, so this file is uploaded here
        import subprocess
        subprocess.run(["git", "add", OUT], timeout=60)
        if subprocess.run(["git", "diff", "--cached", "--quiet", "--", OUT], timeout=60).returncode != 0:
            subprocess.run(["git", "commit", "-m", "Update circulars.json", "--", OUT], timeout=60)
            subprocess.run(["git", "push"], timeout=120)
    except Exception as exc:
        print("Circulars not uploaded: %s" % exc)
