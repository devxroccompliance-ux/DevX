"""Runs on GitHub after each filings.json update: opens an issue (GitHub then e-mails the owner) listing every NEW compliance-related BSE filing."""
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, ".")
import fetch_filings as F  # noqa: E402

OWNER = os.environ.get("NOTIFY_USER", "devxroccompliance-ux")


def load(rev):
    try:
        return json.loads(subprocess.check_output(["git", "show", rev + ":filings.json"], text=True))
    except Exception:
        return None


def items(j):
    out = {}
    for it in j.get("filings", []):
        lab = F.label_for(it, False)
        if lab:
            out["n:" + it["id"]] = (lab, it)
    for it in j.get("debt", []):
        lab = F.label_for(it, True)
        if lab:
            out["d:" + it["id"]] = (lab, it)
    for name, rows in (("Shareholding Pattern", j.get("shp", [])), ("Integrated Governance Report", j.get("igov", []))):
        for r in rows:
            out["q:%s:%s:%s" % (name, r.get("qtr"), r.get("date"))] = (
                "%s - quarter %s" % (name, r.get("qtr")),
                {"date": r.get("date", ""), "time": r.get("time", ""), "headline": "", "file": ""})
    return out


def main():
    if os.environ.get("TEST_ALERT") == "1":
        with open("issue_body.md", "w", encoding="utf-8") as f:
            f.write("@%s\n\nTest alert. If this reached your e-mail, alerts work. From now on you get a mail like this whenever a new BSE filing date is updated on the dashboard (BSE submission date and time, headline, PDF link)." % OWNER)
        subprocess.check_call(["gh", "issue", "create", "--title", "DevX Compliance: test e-mail alert (from GitHub)", "--body-file", "issue_body.md"])
        return
    new, old = load("HEAD"), load("HEAD~1")
    if not new or not old:
        print("Nothing to compare.")
        return
    a, b = items(new), items(old)
    cutoff = (date.today() - timedelta(days=4)).isoformat()      # never announce old history
    fresh = [(k, lab, it) for k, (lab, it) in a.items() if k not in b and (it.get("date") or "") >= cutoff]
    if not fresh:
        print("No new filings.")
        return
    now = datetime.utcnow() + timedelta(hours=5, minutes=30)  # noqa
    lines = ["@%s" % OWNER, "",
             "Dashboard sync found %d new BSE filing(s) at %s IST. The dashboard fills these dates by itself within a few minutes." % (len(fresh), now.strftime("%d-%m-%Y %H:%M")), ""]
    for k, lab, it in sorted(fresh, key=lambda x: (x[2].get("date", ""), x[2].get("time", ""))):
        d = it.get("date", "")
        when = ("%s-%s-%s" % (d[8:10], d[5:7], d[:4]) if len(d) == 10 else d) + " " + it.get("time", "")
        lines.append("- **%s**" % lab)
        lines.append("  - Submitted on BSE: %s" % when.strip())
        if it.get("headline"):
            lines.append("  - BSE headline: %s" % it["headline"])
        if F.pdf_link(it):
            lines.append("  - PDF: %s" % F.pdf_link(it))
    lines += ["", "Check the PDF if a date looks wrong. A date typed in the dashboard is never overwritten."]
    title = "DevX Compliance: %d new filing(s) updated" % len(fresh)
    with open("issue_body.md", "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    subprocess.check_call(["gh", "issue", "create", "--title", title, "--body-file", "issue_body.md"])


if __name__ == "__main__":
    main()
