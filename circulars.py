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
    import fetch_filings as F
    today = date.today()
    tried = []
    try:
        session.get("https://www.bseindia.com/", headers=F.HEADERS, timeout=30)
    except Exception:
        pass
    for base in ("getDataAdvance_New/w", "GetDataCirToListComp/w"):
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            params = {"strTxtNoticeNo": "", "strTxtDate": (today - timedelta(days=365)).strftime(fmt), "strTxtTodate": today.strftime(fmt),
                      "strScripcode": "", "strDep": "", "strSegment": "", "subject": "", "category": "Circulars Listed Companies", "containgtext": ""}
            try:
                r = F.get(session, "https://api.bseindia.com/BseIndiaAPI/api/" + base, params)
                if r.status_code != 200:
                    tried.append("%s %s: HTTP %s" % (base[:12], fmt, r.status_code))
                    continue
                table = r.json().get("Table") or []
            except Exception as exc:
                tried.append("%s %s: %s" % (base[:12], fmt, str(exc)[:60]))
                continue
            out = []
            for x in table:
                d = str(x.get("Notice_Date", ""))[:10]
                t = clean(x.get("Subject", ""))
                if not re.match(r"\d{4}-\d{2}-\d{2}$", d) or not t:
                    continue
                link = x.get("FileName") or "https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=%s" % x.get("Notice_No")
                out.append({"id": "bse-%s" % x.get("Notice_No"), "date": d, "title": t, "url": link})
            if out:
                return out
            tried.append("%s %s: %d rows %s" % (base[:12], fmt, len(table), json.dumps(table[0])[:140] if table else "-"))
    raise ValueError("BSE returned nothing | " + " | ".join(tried[:6]))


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


MAILED = "circ_mailed.json"
LABEL = {"bse": "BSE", "nse": "NSE", "sebi": "SEBI"}


def _pdf_for(session, src, it):
    """download the circular PDF (SEBI: the page links to it). Returns (filename, bytes) or None"""
    try:
        url = it["url"]
        if src == "sebi" and not url.lower().endswith(".pdf"):
            page = session.get(url, headers=dict(UA, Accept="text/html,*/*"), timeout=40).text
            m = re.search(r"(?:src|href)=[\"']([^\"']*\.pdf)", page, flags=re.I)
            if not m:
                return None
            url = m.group(1)
            if url.startswith("/"):
                url = "https://www.sebi.gov.in" + url
            elif not url.startswith("http"):
                url = "https://www.sebi.gov.in/" + url
            if "file=" in url:      # SEBI's viewer wrapper: the PDF address is inside
                url = re.sub(r".*file=", "", url)
        r = session.get(url, headers=dict(UA, Referer="https://www.bseindia.com/" if src == "bse" else "https://www.nseindia.com/" if src == "nse" else "https://www.sebi.gov.in/"), timeout=60)
        if r.status_code != 200 or not r.content.startswith(b"%PDF") or len(r.content) > 8 * 1024 * 1024:
            return None
        name = "%s_Circular_%s.pdf" % (LABEL[src], re.sub(r"[^A-Za-z0-9_.-]+", "_", it["date"] + "_" + it["title"][:40]))
        return name, r.content, url
    except Exception:
        return None


def mail_new(session, out):
    """e-mail every circular not mailed before, with its PDF attached. First run only notes what exists."""
    import fetch_filings as F
    try:
        with open(MAILED, encoding="utf-8") as f:
            done = set(json.load(f))
    except Exception:
        done = None
    allids = {i["id"] for k in LABEL for i in out.get(k, [])}
    if done is None:
        done = set()
    # only genuinely new circulars (dated today or yesterday) are e-mailed; anything older is silently noted - no back-dated e-mails
    recent = (date.today() - timedelta(days=1)).isoformat()
    old = {i["id"] for k in LABEL for i in out.get(k, []) if i["date"] < recent}
    if old - done:
        done |= old
        with open(MAILED, "w", encoding="utf-8") as f:
            json.dump(sorted(done), f)
    fresh = [(k, i) for k in LABEL for i in out.get(k, []) if i["id"] not in done]
    if not fresh:
        return
    try:
        with open(F.MAIL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return
    try:
        res = send_circulars(session, fresh, cfg)
    except Exception as exc:
        print("Circular e-mail not sent (will retry): %s" % exc)
        return
    done.update(i["id"] for _, i in fresh)
    with open(MAILED, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f)
    print("Circular e-mail sent (%d circulars, %d PDFs)." % res)


def send_circulars(session, fresh, cfg, prefix=""):
    import fetch_filings as F
    atts, rows, total = [], [], 0
    for k, i in sorted(fresh, key=lambda x: x[1]["date"]):
        pdf = _pdf_for(session, k, i) if total < 18 * 1024 * 1024 else None
        if pdf:
            total += len(pdf[1])
            atts.append((pdf[0], pdf[1], "pdf"))
        rows.append((LABEL[k], "%s-%s-%s" % (i["date"][8:10], i["date"][5:7], i["date"][:4]), i["title"], pdf[0] if pdf else "", pdf[2] if pdf else i["url"]))
    th = 'style="text-align:left;padding:8px 10px;background:#0f2a4a;color:#fff;font-size:13px"'
    td = 'style="padding:8px 10px;border-bottom:1px solid #dde3ea;font-size:13px;vertical-align:middle"'
    icon = ('<a href="%s" title="Open PDF" style="text-decoration:none"><span style="display:inline-block;background:#d92d20;color:#ffffff;'
            'font:bold 10px Arial,sans-serif;letter-spacing:.5px;padding:5px 7px;border-radius:3px;border:1px solid #b42318">PDF</span></a>')
    trs = "".join('<tr><td %s><b>%s</b></td><td %s>%s</td><td %s>%s</td><td %s align="center">%s</td></tr>'
                  % (td, a, td, b, td, H.escape(c), td, icon % e) for a, b, c, d, e in rows)
    body = ('<div style="font-family:Segoe UI,Arial,sans-serif;color:#1b2430;max-width:760px"><p style="font-size:14px">Dear Sir / Madam,</p>'
            '<p style="font-size:14px">The following new circular(s) have been published for listed companies.</p>'
            '<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;width:100%%"><tr><th %s>Source</th><th %s>Date</th><th %s>Subject</th><th %s>PDF</th></tr>%s</table>'
            '<p style="font-size:14px;margin-top:22px">Regards,<br>Compliance Team<br>Dev Accelerator Limited</p></div>'
            ) % (th, th, th, th, trs)
    srcs = ", ".join(sorted({r[0] for r in rows}))
    text = "\n".join("%s | %s | %s | %s" % (a, b, c, e) for a, b, c, d, e in rows)
    F.send_mail(cfg, prefix + "Dev Accelerator Limited - New Circular: " + srcs, "New circular(s):\n" + text, body, atts)
    return len(rows), len(atts)


def test_mail(day="2026-12-02"):
    """sample e-mail: the BSE circular(s) of that day (or the latest one) with the PDF attached.
    If BSE cannot be read, the latest NSE / SEBI circular is used so that you still see the e-mail."""
    import fetch_filings as F
    with open(F.MAIL_CFG, encoding="utf-8") as f:
        cfg = json.load(f)
    session = requests.Session()
    src, pick = "bse", []
    try:
        items = fetch_bse(session)
        pick = [i for i in items if i["date"] == day] or sorted(items, key=lambda x: x["date"], reverse=True)[:1]
    except Exception as exc:
        print("BSE circulars could not be read (%s). Using NSE / SEBI for this test." % str(exc)[:200])
    if not pick:
        for src, fn in (("sebi", fetch_sebi), ("nse", fetch_nse)):
            try:
                items = fn(session)
                pick = sorted(items, key=lambda x: x["date"], reverse=True)[:1]
                if pick:
                    break
            except Exception as exc:
                print("%s: %s" % (src, exc))
    if not pick:
        print("No circular could be read.")
        return
    res = send_circulars(session, [(src, i) for i in pick], cfg, "TEST - ")
    print("Test circular e-mail sent: %d circular(s), %d PDF(s) (source %s)." % (res + (src.upper(),)))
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
            last = None
            for attempt in range(3):          # a slow website is normal: try again before calling it a failure
                try:
                    items = [i for i in fn(session) if i["date"] >= cutoff]
                    last = None
                    break
                except Exception as exc:
                    last = exc
                    time.sleep(8 * (attempt + 1))
            if last is not None:
                raise last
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
    try:
        import fetch_filings as F
        F.source_watch({k: [x for x in errors if x.startswith(k + ":")] for k in ("bse", "nse", "sebi")})
    except Exception:
        pass
    out["errors"] = errors
    try:
        mail_new(session, out)
    except Exception as exc:
        print("Circular e-mail skipped: %s" % exc)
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
