"""Short chat messages next to the e-mails. Every channel is optional and FREE; settings live only on this PC
in chat_config.json (never uploaded):
  {"telegram": {"token": "123:ABC", "chat_ids": ["111", "-100222"]},
   "teams":    {"webhook": "https://....logic.azure.com/..."},
   "whatsapp": [{"phone": "917041482004", "apikey": "123456"}]}      (whatsapp = CallMeBot, free)"""
import json
import os
import urllib.parse
import urllib.request

CFG = "chat_config.json"
LINK = "https://devxroccompliance-ux.github.io/DevX/"


def _cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _post(url, data, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def send(text):
    """send the text on every channel that is set up; returns list of 'channel: ok / error'"""
    cfg, out = _cfg(), []
    t = cfg.get("telegram") or {}
    for cid in t.get("chat_ids", []):
        for i in range(0, len(text), 3800):
            try:
                _post("https://api.telegram.org/bot%s/sendMessage" % t["token"],
                      urllib.parse.urlencode({"chat_id": cid, "text": text[i:i + 3800], "disable_web_page_preview": "true"}).encode())
                out.append("telegram %s: ok" % cid)
            except Exception as exc:
                out.append("telegram %s: %s" % (cid, exc))
    tm = cfg.get("teams") or {}
    if tm.get("webhook"):
        card = {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
            "body": [{"type": "TextBlock", "text": text.replace("\n", "\n\n"), "wrap": True}]}}]}
        try:
            _post(tm["webhook"], json.dumps(card).encode(), {"Content-Type": "application/json"})
            out.append("teams: ok")
        except Exception as exc:
            out.append("teams: %s" % exc)
    for w in cfg.get("whatsapp", []):
        try:
            _post("https://api.callmebot.com/whatsapp.php?" + urllib.parse.urlencode(
                {"phone": w["phone"], "text": text[:1500], "apikey": w["apikey"]}), None)
            out.append("whatsapp %s: ok" % w["phone"])
        except Exception as exc:
            out.append("whatsapp %s: %s" % (w.get("phone"), exc))
    return out


def update_text(rows):
    """rows = (label, period, submitted, pdf link)"""
    lines = ["Dev Accelerator Limited - Compliance Update", "", "Submitted on BSE and updated in the Compliance Calendar:"]
    for lab, per, when, link in rows:
        lines.append("")
        lines.append("* %s (%s)" % (lab.replace("Debt: ", "Debt - "), per))
        lines.append("  Submitted: %s" % when)
        if link:
            lines.append("  PDF: %s" % link)
    lines += ["", "Calendar: " + LINK]
    return "\n".join(lines)


def reminder_text(eq, db, today_txt):
    """eq / db = lists of (name, period, due 'dd-mm-yyyy', days)"""
    def part(title, rows):
        if not rows:
            return []
        out = ["", title]
        for name, per, due, days in rows:
            st = "OVERDUE by %d day(s)" % -days if days < 0 else "due today" if days == 0 else "due in %d day(s)" % days
            out.append("* %s - %s - %s (%s)" % (name, per, due, st))
        return out
    lines = ["Dev Accelerator Limited - Compliances Reminder", "Pending as on %s. Please arrange within the dates shown." % today_txt]
    lines += part("EQUITY", eq) + part("DEBT", db)
    lines += ["", "Calendar: " + LINK]
    return "\n".join(lines)
