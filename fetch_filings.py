"""
Fetch BSE corporate announcements for one company and save them to filings.json.

Run by GitHub Actions on a schedule. Needs only the 'requests' package.
Change SCRIP below (or set the SCRIP environment variable) for another company.
"""
import html as html_mod
import json
import os
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from datetime import date, datetime, timedelta

try:
    import requests
except ImportError:      # the PC's Python lost its 'requests' package (e.g. after a Python update): install it by itself, once
    import subprocess
    print("Installing the missing 'requests' package ...")
    subprocess.call([sys.executable, "-m", "pip", "install", "--user", "--quiet", "requests"])
    import requests

SCRIP = os.environ.get("SCRIP", "544513")      # Dev Accelerator Limited
DAYS_BACK = int(os.environ.get("DAYS_BACK", "500"))      # first run / new debt scrip: read this far back
QUICK_DAYS = int(os.environ.get("QUICK_DAYS", "40"))     # normal run (every 10 minutes): only the latest days
HEARTBEAT_MIN = 14                                      # rewrite the file at least this often so the dashboard time keeps moving
OUT = os.environ.get("OUT", "filings.json")
SECONDARY = os.environ.get("SECONDARY") == "1"   # another company run by the main one: no e-mails, no reminders, no backup
CONFIG = os.environ.get("CONFIG", "config.json")   # {"debt": [{"isin": "INE...", "scrip": "978033"}, ...]}  one line per debt ISIN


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


# ---------------------------------------------------------------- e-mail alerts
MAIL_CFG = "mail_config.json"      # lives only on this PC (never uploaded): {"from": "...", "to": "...", "app_password": "..."}
NOTIFIED = "notified.json"         # ids already mailed (local file)

LABELS = [   # (regex on subcategory + headline, compliance name shown in the mail)
    (r"52\s*\(\s*7\s*\)", "Debt: Regulation 52(7) - Utilization of issue proceeds"),
    (r"reg\.?\s*54\b|asset cover|security cover", "Debt: Regulation 54 - Asset Cover Details"),
    (r"reg\.?\s*50\b", "Debt: Regulation 50 - Prior Intimation of Board Meeting"),
    (r"reg\.?\s*52\b", "Debt: Regulation 52(1) - Financial Results"),
    (r"half yearly report", "Debt: ISIN Details (Half Yearly Report)"),
    (r"reg(?:ulation|\.)?\s*\(?\s*60\b|record date", "Debt: Regulation 60 - Intimation of Record Date"),
    (r"reg(?:ulation|\.)?\s*\(?\s*57\b|payment of interest", "Debt: Regulation 57 - Intimation of Payment of Interest"),
]
EQ_LABELS = [
    (r"earnings call transcript|transcript", "Reg 30 - Earnings Call Transcript"),
    (r"analyst / investor meet.*(audio|recording)|(audio|recording).*analyst / investor meet", "Reg 30 - Outcome of Earnings Call (Audio)"),
    (r"analyst / investor meet.*schedule", "Reg 30 - Earnings Call intimation"),
    (r"investor presentation|earnings presentation", "Reg 30 - Investor Presentation"),
    (r"newspaper.*(result|financial statement)", "Reg 47 - Newspaper publication of results"),
    (r"monitoring agency", "Reg 32 - Monitoring Agency Report"),
    (r"closure of trading window|trading window", "PIT - Closure of Trading Window"),
    (r"74\s*\(5\)", "Reg 74(5) DP certificate"),
    (r"financial results", "Reg 33 - Financial Results"),
]


def label_for(it, debt):
    text = ((it.get("subcategory") or "") + " " + (it.get("headline") or "")).lower()
    for rx, name in (LABELS if debt else EQ_LABELS):
        if re.search(rx, text):
            return name
    return None


def pdf_link(it):
    if not it.get("file"):
        return ""
    try:
        age = (date.today() - datetime.strptime(it["date"], "%Y-%m-%d").date()).days
    except ValueError:
        age = 999
    return "https://www.bseindia.com/xml-data/corpfiling/%s/%s" % ("AttachLive" if age <= 2 else "AttachHis", it["file"])


MONTHS_FULL = ["January","February","March","April","May","June","July","August","September","October","November","December"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def period_for(lab, d):
    """Which month / quarter / half-year a filing belongs to, from its BSE date."""
    try:
        dt = datetime.strptime(d, "%Y-%m-%d").date()
    except ValueError:
        return ""
    if "Regulation 57" in lab or "Regulation 60" in lab:
        return "%s %d" % (MONTHS[dt.month - 1], dt.year)
    ends = [date(dt.year - 1, 12, 31), date(dt.year, 3, 31), date(dt.year, 6, 30), date(dt.year, 9, 30), date(dt.year, 12, 31)]
    if "Trading Window" in lab:
        # the window is closed BEFORE the quarter ends (filed 24th-29th of the quarter-end month): the nearest quarter end is the one it belongs to
        qe = min(ends + [date(dt.year + 1, 3, 31)], key=lambda e: abs((e - dt).days))
        return "Quarter ended %s %d" % (MONTHS[qe.month - 1], qe.year)
    qe = max(e for e in ends if e < dt) if "Half Yearly" not in lab else max(e for e in ends if e < dt and e.month in (3, 9))
    if "Half Yearly" in lab:
        return "Half year ended %s %d" % (MONTHS[qe.month - 1], qe.year)
    return "Quarter ended %s %d" % (MONTHS[qe.month - 1], qe.year)


def mail_html(rows, synced):
    th = "style=\"text-align:left;padding:8px 10px;background:#0f2a4a;color:#fff;font-size:13px\""
    td = "style=\"padding:8px 10px;border-bottom:1px solid #dde3ea;font-size:13px;vertical-align:top\""
    trs = ""
    for lab, per, when, link in rows:
        a = ("<a href=\"%s\" style=\"color:#1a56db;font-weight:600\">Open PDF</a>" % link) if link else "-"
        trs += "<tr><td %s>%s</td><td %s>%s</td><td %s><b>%s</b></td><td %s>%s</td></tr>" % (td, lab, td, per, td, when, td, a)
    return ("<div style=\"font-family:Segoe UI,Arial,sans-serif;color:#1b2430;max-width:760px\">"
            "<p style=\"font-size:14px\">Dear Sir / Madam,</p>"
            "<p style=\"font-size:14px\">The following filing(s) of <b>Dev Accelerator Limited</b> have been submitted on BSE, and the "
            "Compliance Calendar has been updated accordingly.</p>"
            "<table cellspacing=\"0\" cellpadding=\"0\" style=\"border-collapse:collapse;width:100%%\">"
            "<tr><th %s>Compliance</th><th %s>Period</th><th %s>Submitted on BSE</th><th %s>Document</th></tr>%s</table>"
            "<p style=\"font-size:13px\"><a href=\"https://devxroccompliance-ux.github.io/DevX/\" style=\"color:#1a56db\">Open the Compliance Calendar</a></p>"
            "<p style=\"font-size:14px;margin-top:22px\">Regards,<br>Compliance Team<br>Dev Accelerator Limited</p></div>"
            ) % (th, th, th, th, trs)


WEBAPP = "https://script.google.com/macros/s/AKfycbyTl48PgbtaqrHeyq3JteuTYF6IyacrFXnXIPT9AXEOSBH9WUHDEFzfclDVqo6c9lwS/exec"


def _token(cid="devx"):
    h = 0
    for ch in cid + "|reminders|v1":
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
        if h >= 0x80000000:
            h -= 0x100000000
    n, digs, out = abs(h), "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while n:
        n, r = divmod(n, 36)
        out = digs[r] + out
    return "t" + (out or "0")


def shared_state():
    """the whole shared register (everything the team entered in the dashboard), or None"""
    try:
        import urllib.request
        with urllib.request.urlopen(WEBAPP + "?token=" + _token(), timeout=30) as r:
            j = json.loads(r.read().decode("utf-8"))
        return j.get("state") or None
    except Exception:
        return None


def shared_recipients():
    """e-mail addresses added in the dashboard (Email reminders box), read from the shared register"""
    lst = (shared_state() or {}).get("remRecipients") or []
    return [x.strip() for x in lst if isinstance(x, str) and "@" in x]


BACKUP_STATE = "backup_state.json"


def weekly_backup(force=False):
    """Once a week (Monday onwards, after 09:30): save the shared register as backups/register-YYYY-MM-DD.json
    on this PC, keep the last 12, and e-mail the file to the recipients. The dashboard's Restore button reads it."""
    now = datetime.now()
    week = "%d-W%02d" % now.isocalendar()[:2]
    try:
        with open(BACKUP_STATE, encoding="utf-8") as f:
            last = json.load(f).get("week")
    except Exception:
        last = None
    if not force and (last == week or (now.hour, now.minute) < (9, 30)):
        return
    st = shared_state()
    if not st or not st.get("data"):
        print("Backup skipped: shared register not reachable or empty.")
        return
    os.makedirs("backups", exist_ok=True)
    name = "register-%s.json" % now.strftime("%Y-%m-%d")
    path = os.path.join("backups", name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    for old in sorted(x for x in os.listdir("backups") if x.startswith("register-"))[:-12]:
        os.remove(os.path.join("backups", old))
    with open(BACKUP_STATE, "w", encoding="utf-8") as f:
        json.dump({"week": week}, f)
    if os.path.exists(MAIL_CFG):
        try:
            with open(MAIL_CFG, encoding="utf-8") as f:
                cfg = json.load(f)
            body = ("Dear Sir / Madam,\n\nPlease find attached the weekly backup of the Dev Accelerator Limited Compliance Calendar "
                    "(all dates entered by the team) as on " + "%d %s %d" % (now.day, MONTHS_FULL[now.month - 1], now.year) + ". To restore: open the dashboard, press Restore and choose this file.\n\n"
                    "Regards,\nCompliance Team\nDev Accelerator Limited")
            send_mail(cfg, "Dev Accelerator Limited - Compliance Calendar Weekly Backup", body, None,
                      [(name, json.dumps(st, ensure_ascii=False, indent=1).encode("utf-8"))])
            print("Weekly backup saved and e-mailed: %s" % path)
            return
        except Exception as exc:
            print("Backup e-mail not sent: %s" % exc, file=sys.stderr)
    print("Weekly backup saved: %s" % path)


def send_mail(cfg, subject, body, html=None, attachments=None):
    msg = EmailMessage()
    msg["From"] = cfg["from"]
    to = [x.strip() for x in (cfg.get("to") or cfg["from"]).split(",") if x.strip()]
    for x in shared_recipients():
        if x.lower() not in [y.lower() for y in to]:
            to.append(x)
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for att in (attachments or []):
        fname, data = att[0], att[1]
        msg.add_attachment(data, maintype="application", subtype=(att[2] if len(att) > 2 else "json"), filename=fname)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(cfg["from"], cfg["app_password"].replace(" ", ""))
        s.send_message(msg)


ANNOUNCED = "announced.json"
ALERTS = "alerts.json"


def source_watch(errs, hours=3):
    """errs = {source: [error, ...]}. A single slow/failed read is normal (the websites time out now and then) and is retried at the next run;
    the owner is e-mailed only when a source has been failing for `hours` hours in a row."""
    try:
        with open(ALERTS, encoding="utf-8") as fh:
            st = json.load(fh)
    except Exception:
        st = {}
    now = datetime.now()
    for src, lst in errs.items():
        key = "since-" + src
        if not lst:
            st.pop(key, None)
            continue
        first = st.get(key)
        try:
            first_dt = datetime.strptime(first, "%Y-%m-%d %H:%M")
        except Exception:
            first_dt = now
            st[key] = now.strftime("%Y-%m-%d %H:%M")
        if (now - first_dt).total_seconds() >= hours * 3600:
            with open(ALERTS, "w", encoding="utf-8") as fh:
                json.dump(st, fh)
            alert_once("circ-" + src, "Dev Accelerator Limited - Circular check problem: %s" % src.upper(),
                       "The automatic check of %s circulars has not worked since %s (more than %d hours):\n\n%s\n\nPlease look at the %s circulars page yourself until this is fixed."
                       % (src.upper(), first_dt.strftime("%d-%m-%Y %H:%M"), hours, lst[0][:300], src.upper()))
    with open(ALERTS, "w", encoding="utf-8") as fh:
        json.dump(st, fh)


def alert_once(key, subject, text):
    """tell the owner by e-mail when something stops working - at most once a day per problem"""
    try:
        with open(ALERTS, encoding="utf-8") as fh:
            st = json.load(fh)
    except Exception:
        st = {}
    today = datetime.now().strftime("%Y-%m-%d")
    if st.get(key) == today:
        return
    with open(MAIL_CFG, encoding="utf-8") as fh:
        cfg = json.load(fh)
    send_mail(cfg, subject, text)
    st[key] = today
    with open(ALERTS, "w", encoding="utf-8") as fh:
        json.dump(st, fh)


def _fetch_pdf(session, it):
    """download the announcement PDF from BSE (tries both BSE folders); returns bytes or None"""
    if not it.get("file"):
        return None
    for folder in ("AttachLive", "AttachHis"):
        try:
            r = get(session, "https://www.bseindia.com/xml-data/corpfiling/%s/%s" % (folder, it["file"]), None)
            if r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) < 8 * 1024 * 1024:
                return r.content
        except Exception:
            continue
    return None


def notify_general(cfg, filings, debt, test=False):
    """E-mail every new BSE announcement that is NOT one of the regular compliances (those have their own update e-mail)."""
    items = [("n:" + it["id"], it) for it in filings if not label_for(it, False)] + \
            [("d:" + it["id"], it) for it in debt if not label_for(it, True)]
    done = None
    if test:     # sample: the newest announcement (equity or debt), sent with "TEST - " in front of the subject
        fresh = sorted(items, key=lambda x: (x[1].get("date", ""), x[1].get("time", "")))[-1:]
        done = set()
    elif os.path.exists(ANNOUNCED):
        try:
            with open(ANNOUNCED, encoding="utf-8") as f:
                done = set(json.load(f))
        except Exception:
            done = None
    if done is None:
        with open(ANNOUNCED, "w", encoding="utf-8") as f:
            json.dump(sorted(k for k, _ in items), f)
        print("Announcement e-mails are on. Existing announcements noted; only new ones will be mailed.")
        return
    if not test:
        fresh = sorted([(k, it) for k, it in items if k not in done], key=lambda x: (x[1].get("date", ""), x[1].get("time", "")))
    # the same document is often filed under both the equity and the debt scrip: mail it once
    sig = lambda it: it.get("file") or (it.get("date"), it.get("time"), it.get("headline"))
    seen, uniq = set(), []
    for k, it in fresh:
        s = sig(it)
        if s in seen:
            continue
        seen.add(s)
        uniq.append((k, it))
    dupes = [k for k, _ in fresh if k not in {x[0] for x in uniq}]
    fresh_all = list(fresh)
    fresh = uniq
    if not fresh:
        return
    session = requests.Session()
    atts, rows, total = [], [], 0
    for k, it in fresh:
        d = it.get("date", "")
        when = ("%s-%s-%s" % (d[8:10], d[5:7], d[:4]) if len(d) == 10 else d) + (" " + it["time"][:5] if it.get("time") else "")
        cat = " - ".join(x for x in (it.get("category"), it.get("subcategory")) if x)
        data = _fetch_pdf(session, it) if total < 18 * 1024 * 1024 else None
        if data:
            total += len(data)
            nm = re.sub(r"[^A-Za-z0-9_.-]+", "_", "%s_%s" % (d, (it.get("headline") or it.get("subcategory") or "Announcement")[:40])) + ".pdf"
            atts.append((nm, data, "pdf"))
        rows.append((cat, it.get("headline") or it.get("subcategory") or "-", when.strip(), pdf_link(it)))
    th = 'style="text-align:left;padding:8px 10px;background:#0f2a4a;color:#fff;font-size:13px"'
    td = 'style="padding:8px 10px;border-bottom:1px solid #dde3ea;font-size:13px;vertical-align:middle"'
    icon = ('<a href="%s" title="Open PDF" style="text-decoration:none"><span style="display:inline-block;background:#d92d20;color:#ffffff;'
            'font:bold 10px Arial,sans-serif;letter-spacing:.5px;padding:5px 7px;border-radius:3px;border:1px solid #b42318">PDF</span></a>')
    trs = "".join('<tr><td %s>%s</td><td %s>%s</td><td %s><b>%s</b></td><td %s align="center">%s</td></tr>'
                  % (td, html_mod.escape(a), td, html_mod.escape(b), td, c, td, (icon % e) if e else "-") for a, b, c, e in rows)
    body = ('<div style="font-family:Segoe UI,Arial,sans-serif;color:#1b2430;max-width:760px"><p style="font-size:14px">Dear Sir / Madam,</p>'
            '<p style="font-size:14px">The following announcement(s) of <b>Dev Accelerator Limited</b> have been uploaded on BSE.</p>'
            '<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;width:100%%"><tr><th %s>Category</th><th %s>Subject</th>'
            '<th %s>Uploaded on BSE</th><th %s>PDF</th></tr>%s</table>'
            '<p style="font-size:14px;margin-top:22px">Regards,<br>Compliance Team<br>Dev Accelerator Limited</p></div>') % (th, th, th, th, trs)
    text = "\n".join("%s | %s | %s | %s" % r for r in rows)
    try:
        send_mail(cfg, ("TEST - " if test else "") + "Dev Accelerator Limited - BSE Announcement Update", "New BSE announcement(s):\n" + text, body, atts)
    except Exception as exc:
        print("Announcement e-mail not sent (will retry next run): %s" % exc, file=sys.stderr)
        return
    if not test:
        done.update(k for k, _ in fresh_all)
        with open(ANNOUNCED, "w", encoding="utf-8") as f:
            json.dump(sorted(done), f)
    print("Announcement e-mail sent (%d announcement(s), %d PDF(s))." % (len(rows), len(atts)))


def notify(filings, debt, shp, igov):
    """Mail every new compliance-related BSE filing once. Needs mail_config.json (made by setup_email.bat)."""
    if SECONDARY:
        return
    if not os.path.exists(MAIL_CFG):
        return
    try:
        with open(MAIL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as exc:
        print("mail_config.json unreadable: %s" % exc, file=sys.stderr)
        return
    try:
        notify_general(cfg, filings, debt)
    except Exception as exc:
        print("Announcement e-mail skipped: %s" % exc, file=sys.stderr)
    items = []
    for it in filings:
        lab = label_for(it, False)
        if lab:
            items.append(("n:" + it["id"], lab, it))
    for it in debt:
        lab = label_for(it, True)
        if lab:
            items.append(("d:" + it["id"], lab, it))
    for name, rows in (("Shareholding Pattern", shp), ("Integrated Governance Report", igov)):
        for r in rows:
            items.append(("q:%s:%s:%s" % (name, r.get("qtr"), r.get("date")), "%s - quarter %s" % (name, r.get("qtr")),
                          {"date": r.get("date", ""), "time": r.get("time", ""), "headline": "", "file": ""}))
    done = None
    if os.path.exists(NOTIFIED):
        try:
            with open(NOTIFIED, encoding="utf-8") as f:
                done = set(json.load(f))
        except Exception:
            done = None
    if done is None:      # first time: remember what exists, mail only what comes later
        with open(NOTIFIED, "w", encoding="utf-8") as f:
            json.dump(sorted(k for k, _, _ in items), f)
        print("E-mail alerts are on. Existing filings noted; only new ones will be mailed.")
        return
    fresh = [(k, lab, it) for k, lab, it in items if k not in done]
    if not fresh:
        return
    now = datetime.now().strftime("%d-%m-%Y %H:%M")
    rows, lines = [], ["Dear Anjan,", "", "The following compliance dates were captured from BSE and updated on the dashboard (%s IST):" % now, ""]
    for k, lab, it in sorted(fresh, key=lambda x: (x[2].get("date", ""), x[2].get("time", ""))):
        d = it.get("date", "")
        when = ("%s-%s-%s" % (d[8:10], d[5:7], d[:4]) if len(d) == 10 else d) + (" " + it["time"][:5] if it.get("time") else "")
        per = period_for(lab, d)
        rows.append((lab, per, when.strip(), pdf_link(it)))
        lines.append("%s | %s | Submitted on BSE: %s | %s" % (lab, per, when.strip(), pdf_link(it) or "-"))
    subject = ("Dev Accelerator Limited - Compliance Update: %s submitted on %s" % (rows[0][0].replace("Debt: ", ""), rows[0][2].split(" ")[0])
               if len(rows) == 1 else "Dev Accelerator Limited - Compliance Update: %d filings submitted" % len(rows))
    try:
        send_mail(cfg, subject, "\n".join(lines), mail_html(rows, now))
    except Exception as exc:
        print("E-mail not sent (will retry next run): %s" % exc, file=sys.stderr)
        return
    try:
        import chat_notify
        for line in chat_notify.send(chat_notify.update_text(rows)):
            print("Chat " + line)
    except Exception as exc:
        print("Chat message skipped: %s" % exc, file=sys.stderr)
    done.update(k for k, _, _ in fresh)
    with open(NOTIFIED, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f)
    print("E-mailed %d new filing(s)." % len(fresh))


def main():
    if "--test-announcement" in sys.argv:
        with open("filings.json", encoding="utf-8") as f:
            j = json.load(f)
        with open(MAIL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        notify_general(cfg, j.get("filings", []), j.get("debt", []), test=True)
        return
    if "--test-circular-mail" in sys.argv:
        import circulars
        circulars.test_mail()
        return
    if "--test-circulars" in sys.argv:
        return
    if "--test-chat" in sys.argv:
        import chat_notify
        res = chat_notify.send("Dev Accelerator Limited - TEST message\n\nChat reminders are working. Calendar: " + chat_notify.LINK)
        print("\n".join(res) if res else "No chat channel set up yet (run setup_chat.bat).")
        return
    if "--test-reminder" in sys.argv:
        return
    if "--test-mail" in sys.argv:
        with open(MAIL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        now = datetime.now().strftime("%d-%m-%Y %H:%M")
        rows = [("Debt: Regulation 60 - Intimation of Record Date (SAMPLE)", "December 2026", "07-12-2026 18:00", "https://www.bseindia.com/xml-data/corpfiling/AttachHis/88110edf-f475-4e3f-b8b0-08dbecfeb695.pdf")]
        send_mail(cfg, "DevX Compliance Update: TEST e-mail (sample)", "Test e-mail. Real alerts look like this one.", mail_html(rows, now))
        print("Test e-mail sent to %s" % (cfg.get("to") or cfg["from"]))
        return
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
    company = next((str(r.get("SLONGNAME")).strip() for r in rows if r.get("SLONGNAME")), prev.get("company", ""))
    payload = {"scrip": SCRIP, "company": company, "filings": filings, "debt": debt, "debt_scrips": DEBT_SCRIPS, "debt_map": DEBT_MAP, "debt_inst": DEBT_INST,
               "shp": lists["shp"], "igov": lists["igov"]}
    same = all(prev.get(k) == payload[k] for k in payload)
    try:
        age_min = (datetime.now() - datetime.strptime(prev.get("updated_at", ""), "%Y-%m-%d %H:%M")).total_seconds() / 60
    except ValueError:
        age_min = 10 ** 6
    if same and age_min < HEARTBEAT_MIN:
        print("No new filings (file left as it is).")
        notify(filings, debt, lists["shp"], lists["igov"])
        return
    out = {"scrip": SCRIP, "updated": date.today().isoformat(),
           "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    out.update({k: v for k, v in payload.items() if k != "scrip"})
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print("Saved %d filings for scrip %s" % (len(filings), SCRIP))
    notify(filings, debt, lists["shp"], lists["igov"])


def run_extra_companies():
    """Other companies listed in companies.json ([{"scrip": "526367"}]): each one is fetched into co/<scrip>/filings.json
    (completely separate from the main dashboard) and pushed to GitHub."""
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "companies.json"), encoding="utf-8") as f:
            extra = [str(x["scrip"]).strip() for x in json.load(f) if x.get("scrip")]
    except Exception:
        return
    for sc in extra:
        folder = os.path.join("co", sc)
        os.makedirs(os.path.join(here, folder), exist_ok=True)
        cfgp = os.path.join(here, folder, "config.json")
        if not os.path.exists(cfgp):
            with open(cfgp, "w", encoding="utf-8") as f:
                f.write('{"debt": []}')
        env = dict(os.environ, SCRIP=sc, OUT=os.path.join(folder, "filings.json"), CONFIG=os.path.join(folder, "config.json"), SECONDARY="1")
        try:
            r = subprocess.run([sys.executable, os.path.join(here, "fetch_filings.py")], cwd=here, env=env, timeout=1500)
            if r.returncode != 0:
                print("Company %s: BSE fetch failed" % sc, file=sys.stderr)
                continue
            subprocess.run(["git", "add", os.path.join(folder, "filings.json")], cwd=here)
            if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=here).returncode != 0:
                subprocess.run(["git", "commit", "-m", "Update filings for %s" % sc], cwd=here)
                subprocess.run(["git", "push"], cwd=here)
        except Exception as exc:
            print("Company %s skipped: %s" % (sc, exc), file=sys.stderr)


if __name__ == "__main__":
    main()
    if SECONDARY:
        sys.exit(0)
    try:
        import reminders
        reminders.run(force="--test-reminder" in sys.argv)
    except Exception as exc:      # reminders must never break the sync
        print("Reminders skipped: %s" % exc, file=sys.stderr)
    try:
        import circulars
        circulars.run(force="--test-circulars" in sys.argv)
    except Exception as exc:
        print("Circulars skipped: %s" % exc, file=sys.stderr)
        try:
            alert_once("circ-crash", "Dev Accelerator Limited - Circular check stopped", "The automatic circular check failed with this error:\n\n%s" % exc)
        except Exception:
            pass
    try:
        weekly_backup(force="--test-backup" in sys.argv)
    except Exception as exc:
        print("Backup skipped: %s" % exc, file=sys.stderr)
    try:
        if not any(a.startswith("--test") for a in sys.argv):
            run_extra_companies()
    except Exception as exc:
        print("Extra companies skipped: %s" % exc, file=sys.stderr)
