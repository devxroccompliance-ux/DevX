"""Daily reminder e-mail: compliances that are due soon or overdue and not yet filed on BSE.
Runs from fetch_filings.py after each sync; sends at most one mail a day, after 09:30 (PC time = IST).
Needs mail_config.json (made by setup_email.bat). Covers items whose filing BSE shows reliably."""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

import fetch_filings as F

STATE = "reminded.json"
SEND_AFTER = (9, 30)
AHEAD_DAYS = 7        # remind this many days before the due date
STALE_DAYS = 45       # stop nagging this long after the due date
FIRST_QUARTER_END = date(2026, 6, 30)
QNAMES = {3: "March", 6: "June", 9: "September", 12: "December"}


def d(s):
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def quarter_ends(today):
    out = []
    for y in range(2026, today.year + 2):
        for m, dd in ((3, 31), (6, 30), (9, 30), (12, 31)):
            e = date(y, m, dd)
            if FIRST_QUARTER_END <= e <= today + timedelta(days=1):
                out.append(e)
    return out


def equity_filed(filings, shp, igov, qe):
    """date each equity item was filed for the quarter ending qe (None = not yet)"""
    res = {}
    named_re = re.compile(r"(june|september|december|march)\s*\d{0,2}\s*,?\s*(\d{4})")
    mon = {"june": 6, "september": 9, "december": 12, "march": 3}
    for f in sorted(filings, key=lambda x: (x["date"], x["time"])):
        t = d(f["date"])
        if not t:
            continue
        dd = (t - qe).days
        sub = (f.get("subcategory") or "").lower()
        head = (f.get("headline") or "").lower()
        cat = (f.get("category") or "").lower()
        allt = sub + " " + head
        key = None
        if "closure of trading window" in sub or "trading window" in head:
            key = "twc"
            if not -14 <= dd <= 5:
                continue
        elif re.search(r"74\s*\(5\)", allt):
            key = "dp74"
            if not 1 <= dd <= 90:
                continue
        elif cat == "result" or "financial results" in sub:
            key = "ifin"
            if not 1 <= dd <= 90:
                continue
        if not key:
            continue
        named = [(mon[m.group(1)], int(m.group(2))) for m in named_re.finditer(head)]
        if named and (qe.month, qe.year) not in named:
            continue
        if key not in res:
            res[key] = t
    label = (QNAMES[qe.month] + " " + str(qe.year)).lower()
    for name, rows in (("shp", shp), ("igov", igov)):
        c = [d(r["date"]) for r in rows if str(r.get("qtr", "")).strip().lower() == label and d(r.get("date", ""))]
        if c:
            res[name] = min(c)
    return res


def debt_filed_q(rows, qe):
    res = {}
    for f in sorted(rows, key=lambda x: (x["date"], x["time"])):
        t = d(f["date"])
        if not t:
            continue
        dd = (t - qe).days
        sub = (f.get("subcategory") or "").lower()
        allt = sub + " " + (f.get("headline") or "").lower()
        if re.search(r"52\s*\(\s*7\s*\)", allt):
            key = "dq527"
        elif re.search(r"reg\.?\s*54\b", sub) or re.search(r"asset cover|security cover", allt):
            key = "dq54"
        elif re.search(r"reg\.?\s*50\b", sub):
            key = "dq50"
        elif re.search(r"reg\.?\s*52\b", sub):
            key = "dq52"
        else:
            continue
        lo = -5 if key == "dq50" else 1
        if lo <= dd <= 75 and key not in res:
            res[key] = t
    return res


def debt_filed_m(rows):
    """{('debt60','2026-11'): date, ...}"""
    res = {}
    for f in sorted(rows, key=lambda x: (x["date"], x["time"])):
        t = d(f["date"])
        if not t:
            continue
        allt = ((f.get("subcategory") or "") + " " + (f.get("headline") or "")).lower()
        r60 = re.search(r"reg(?:ulation|\.)?\s*\(?\s*60\b", allt)
        r57 = re.search(r"reg(?:ulation|\.)?\s*\(?\s*57\b", allt)
        key = None
        if r57 and not r60:
            key = "debt57"
        elif r60 and not r57:
            key = "debt60"
        elif not r57 and not r60:
            if "record date" in allt:
                key = "debt60"
            elif re.search(r"payment of interest|interest payment|intimation of payment|redemption", allt):
                key = "debt57"
        if key and (key, f["date"][:7]) not in res:
            res[(key, f["date"][:7])] = t
    return res


def eom(y, m):
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))


def build(j, today):
    """list of dicts: name, period, due, filed(date|None)"""
    items = []
    filings, shp, igov = j.get("filings", []), j.get("shp", []), j.get("igov", [])
    for qe in quarter_ends(today):
        per = "Quarter ended %s %d" % (QNAMES[qe.month], qe.year)
        stat = qe + timedelta(days=60 if qe.month == 3 else 45)
        fd = equity_filed(filings, shp, igov, qe)
        for key, name, due in (
                ("twc", "Closure of Trading Window", date(qe.year, qe.month, 29)),
                ("shp", "Regulation 31(1)(b) - Shareholding Pattern", qe + timedelta(days=21)),
                ("igov", "Integrated Filing - Governance (Reg 27(2))", qe + timedelta(days=30)),
                ("dp74", "Regulation 74(5) SEBI (DP) Regulations certificate", qe + timedelta(days=15)),
                ("ifin", "Integrated Filing - Financial Results (Reg 33)", stat)):
            it = {"name": name, "period": per, "due": due, "filed": fd.get(key)}
            if key == "twc":
                it["start"] = date(qe.year, qe.month, 23)      # same as the dashboard: from the 23rd of the quarter-end month (7 days before quarter end)
            items.append(it)
    cfg = F.DEBT_INST
    for ins in cfg:
        rows = [x for x in j.get("debt", []) if str(x.get("scrip")) == str(ins["scrip"])]
        first = ins.get("from") or (min(x["date"][:7] for x in rows) if rows else "2026-08")
        tag = " (%s)" % ins["isin"] if len(cfg) > 1 else ""
        fm = debt_filed_m(rows)
        y, m = int(first[:4]), int(first[5:7])
        while date(y, m, 1) <= today + timedelta(days=AHEAD_DAYS):
            mid = "%04d-%02d" % (y, m)
            items.append({"name": "Regulation 60 - Intimation of Record Date" + tag, "period": "%s %d" % (F.MONTHS[m - 1], y),
                          "due": date(y, m, 9), "filed": fm.get(("debt60", mid))})
            items.append({"name": "Regulation 57 - Intimation of Payment of Interest" + tag, "period": "%s %d" % (F.MONTHS[m - 1], y),
                          "due": min(date(y, m, 28), eom(y, m)) if m == 2 else date(y, m, 30) if eom(y, m).day >= 30 else eom(y, m), "filed": fm.get(("debt57", mid))})
            m += 1
            if m > 12:
                y, m = y + 1, 1
        # a series that was listed later starts with the quarter that ends the month before its first month (from 2027-01 -> Dec 2026 quarter)
        fy_, fm_ = int(first[:4]), int(first[5:7])
        series_start = eom(fy_ - (fm_ == 1), 12 if fm_ == 1 else fm_ - 1)
        for qe in quarter_ends(today):
            if qe < date(2026, 9, 30) or (first > "2026-08" and qe < series_start):
                continue
            stat = qe + timedelta(days=60 if qe.month == 3 else 45)
            fq = debt_filed_q(rows, qe)
            per = "Quarter ended %s %d" % (QNAMES[qe.month], qe.year)
            for key, name in (("dq50", "Regulation 50 - Prior Intimation of Board Meeting"), ("dq52", "Regulation 52(1) - Financial Results"),
                              ("dq54", "Regulation 54 - Asset Cover Details"), ("dq527", "Regulation 52(7) - Utilization of issue proceeds")):
                items.append({"name": name + tag, "period": per, "due": stat, "filed": fq.get(key)})
    items.extend(manual_items(today))
    return items


def manual_items(today):
    """items the team enters by hand in the dashboard (NSDL, Reconciliation of share capital, and any Reg 60/57 date typed there).
    Read from the shared register; if it cannot be read nothing is guessed - no false 'overdue'."""
    st = F.shared_state()
    if not st:
        print("Reminders: shared register not readable - manual items (NSDL, Reconciliation) skipped this time.")
        return []
    data = ((st.get("data") or {}).get(st.get("active") or "devx")) or (st.get("data") or {}).get("devx") or {}
    subs = data.get("subs") or {}
    out = []
    insts = data.get("instruments") or [{"id": "i1", "isin": "INE0VOV07051", "from": "2026-08", "to": "2029-08", "day57": 30}]
    for ins in insts:
        y, m = int(ins["from"][:4]), int(ins["from"][5:7])
        tag = " (%s)" % ins["isin"] if len(insts) > 1 else ""
        while date(y, m, 1) <= today + timedelta(days=AHEAD_DAYS):
            mid = "%04d-%02d" % (y, m)
            if mid > ins.get("to", "9999-99"):
                break
            day = min(int(ins.get("day57") or 30), eom(y, m).day)
            sid = "debt-%s-nsdl-%s" % (ins["id"], mid)
            out.append({"name": "NSDL - Updation of Interest Payment" + tag, "period": "%s %d" % (F.MONTHS[m - 1], y),
                        "due": date(y, m, day), "filed": d(subs.get(sid) or "")})
            m += 1
            if m > 12:
                y, m = y + 1, 1
    for qe in quarter_ends(today):
        fy = "%d-%02d" % (qe.year if qe.month > 3 else qe.year - 1, (qe.year if qe.month > 3 else qe.year - 1) % 100 + 1)
        qn = {6: 1, 9: 2, 12: 3, 3: 4}[qe.month]
        sid = "%s-q%d-recon" % (fy, qn)
        out.append({"name": "Regulation 76 (DP) - Reconciliation of Share Capital Audit Report", "period": "Quarter ended %s %d" % (QNAMES[qe.month], qe.year),
                    "due": qe + timedelta(days=30), "filed": d(subs.get(sid) or "")})
    return out


def due_list(items, today):
    out = []
    for it in items:
        if it["filed"]:
            continue
        days = (it["due"] - today).days
        early = it.get("start") is not None and today >= it["start"]
        if -STALE_DAYS <= days and (days <= AHEAD_DAYS or early):
            it = dict(it, days=days)
            out.append(it)
    return sorted(out, key=lambda x: x["due"])


def stream_of(r):
    return "Debt" if r["name"].startswith(("Regulation 60", "Regulation 57", "Regulation 50", "Regulation 52", "Regulation 54", "NSDL")) else "Equity"


def recent_filed(j, today, days=7):
    """filings captured from BSE in the last few days: (stream, label, period, date, pdf link)"""
    out = []
    for lst, debt in ((j.get("filings", []), False), (j.get("debt", []), True)):
        for it in lst:
            dt = d(it.get("date", ""))
            if not dt or not 0 <= (today - dt).days <= days:
                continue
            lab = F.label_for(it, debt)
            if lab:
                out.append(("Debt" if debt else "Equity", lab, F.period_for(lab, it["date"]), dt.strftime("%d-%m-%Y"), F.pdf_link(it)))
    return sorted(out, key=lambda x: (x[0], x[3]))


def recent_html(recent):
    if not recent:
        return ""
    th = 'style="text-align:left;padding:8px 10px;background:#e8f0e8;color:#1b2430;font-size:13px"'
    td = 'style="padding:8px 10px;border-bottom:1px solid #dde3ea;font-size:13px;vertical-align:top"'
    trs = ""
    for st, lab, per, dt, link in recent:
        a = ('<a href="%s" style="color:#1a56db;font-weight:600">Open PDF</a>' % link) if link else "-"
        trs += "<tr><td %s>%s</td><td %s>%s</td><td %s>%s</td><td %s><b>%s</b></td><td %s>%s</td></tr>" % (td, st, td, lab, td, per, td, dt, td, a)
    return ('<div style="margin:22px 0 6px;font-size:15px;font-weight:700;color:#116329">Recently filed on BSE (last 7 days)</div>'
            '<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;width:100%%"><tr><th %s>Stream</th><th %s>Compliance</th><th %s>Period</th><th %s>Submitted</th><th %s>Document</th></tr>%s</table>'
            ) % (th, th, th, th, th, trs)


def html(rows, now, recent=None):
    t = datetime.strptime(now[:10], "%d-%m-%Y")
    today_txt = "%d %s %d" % (t.day, F.MONTHS_FULL[t.month - 1], t.year)
    th = 'style="text-align:left;padding:8px 10px;background:#0f2a4a;color:#fff;font-size:13px"'
    td = 'style="padding:8px 10px;border-bottom:1px solid #dde3ea;font-size:13px;vertical-align:top"'
    def block(title, colour, part):
        if not part:
            return ""
        trs = ""
        for r in part:
            trs += row_html(r, td)
        return ('<div style="margin:18px 0 6px;font-size:15px;font-weight:700;color:%s">%s <span style="font-weight:400;color:#7a8696;font-size:13px">(%d)</span></div>'
                '<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;width:100%%"><tr><th %s>Compliance</th><th %s>Period</th><th %s>Due date</th><th %s>Status</th></tr>%s</table>'
                ) % (colour, title, len(part), th, th, th, th, trs)
    eq = [r for r in rows if stream_of(r) == "Equity"]
    db = [r for r in rows if stream_of(r) == "Debt"]
    tables = block("Equity compliances", "#0f2a4a", eq) + block("Debt compliances", "#7a3b00", db)
    return ('<div style="font-family:Segoe UI,Arial,sans-serif;color:#1b2430;max-width:760px">'
            '<p style="font-size:14px">Dear Sir / Madam,</p>'
            '<p style="font-size:14px">The following filings for <b>Dev Accelerator Limited</b> are pending as on ' + today_txt + '. Please arrange them within the dates shown.</p>'
            + tables + recent_html(recent) +
            '<p style="font-size:14px;margin-top:22px">Regards,<br>Compliance Team<br>Dev Accelerator Limited</p></div>'
            )


def row_html(r, td):
    if r["days"] < 0:
        st = '<span style="color:#b42318;font-weight:700">Overdue by %d day(s)</span>' % -r["days"]
    elif r["days"] == 0:
        st = '<span style="color:#b54708;font-weight:700">Due today</span>'
    else:
        st = '<span style="color:#b54708;font-weight:700">Due in %d day(s)</span>' % r["days"]
    return "<tr><td %s>%s</td><td %s>%s</td><td %s><b>%s</b></td><td %s>%s</td></tr>" % (
        td, r["name"], td, r["period"], td, r["due"].strftime("%d-%m-%Y"), td, st)


def run(force=False):
    if not os.path.exists(F.MAIL_CFG) or not os.path.exists(F.OUT):
        return
    now = datetime.now()
    if not force:
        if (now.hour, now.minute) < SEND_AFTER:
            return
        try:
            with open(STATE, encoding="utf-8") as f:
                if json.load(f).get("last") == now.date().isoformat():
                    return
        except Exception:
            pass
    with open(F.OUT, encoding="utf-8") as f:
        j = json.load(f)
    rows = due_list(build(j, now.date()), now.date())
    recent = recent_filed(j, now.date())
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"last": now.date().isoformat()}, f)
    sample = False
    if not rows and force:
        sample = True
        rows = [{"name": "SAMPLE - Closure of Trading Window", "period": "Quarter ended December 2026", "due": date(2026, 12, 29), "days": 7},
                {"name": "SAMPLE - Integrated Filing - Financial Results (Reg 33)", "period": "Quarter ended December 2026", "due": date(2027, 2, 14), "days": 70},
                {"name": "Regulation 57 - SAMPLE Intimation of Payment of Interest", "period": "December 2026", "due": date(2026, 12, 30), "days": -2},
                {"name": "Regulation 52(1) - SAMPLE Financial Results", "period": "Quarter ended December 2026", "due": date(2027, 2, 14), "days": 5}]
    if not rows:
        print("Reminders: nothing due or overdue.")
        return
    with open(F.MAIL_CFG, encoding="utf-8") as f:
        cfg = json.load(f)
    over = sum(1 for r in rows if r["days"] < 0)
    ne = sum(1 for r in rows if stream_of(r) == "Equity")
    subject = "Dev Accelerator Limited - Compliances Reminder"
    text = "\n".join("[%s] %s | %s | due %s" % (stream_of(r), r["name"], r["period"], r["due"].strftime("%d-%m-%Y")) for r in sorted(rows, key=stream_of))
    try:
        F.send_mail(cfg, subject, "Compliances not yet filed on BSE:\n" + text, html(rows, now.strftime("%d-%m-%Y %H:%M"), recent))
        print("Reminder e-mail sent (%d items)." % len(rows))
        try:
            import chat_notify
            fmt = lambda part: [(r["name"], r["period"], r["due"].strftime("%d-%m-%Y"), r["days"]) for r in part]
            t = now
            for line in chat_notify.send(chat_notify.reminder_text(
                    fmt([r for r in rows if stream_of(r) == "Equity"]), fmt([r for r in rows if stream_of(r) == "Debt"]),
                    "%d %s %d" % (t.day, F.MONTHS_FULL[t.month - 1], t.year))):
                print("Chat " + line)
        except Exception as exc:
            print("Chat message skipped: %s" % exc, file=sys.stderr)
    except Exception as exc:
        os.remove(STATE)
        print("Reminder not sent: %s" % exc, file=sys.stderr)


if __name__ == "__main__":
    run(force="--now" in sys.argv)
