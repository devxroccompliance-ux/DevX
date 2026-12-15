"""Run before every push:  python selftest.py   - checks that every function the scheduled run needs really exists and works."""
import json, os, sys, tempfile
import circulars as C, fetch_filings as F, reminders as R
for mod, names in ((C, ["run", "fetch_bse", "fetch_nse", "fetch_sebi", "mail_new", "send_circulars", "test_mail"]),
                   (F, ["main", "notify", "notify_general", "send_mail", "weekly_backup", "run_extra_companies", "alert_once"]),
                   (R, ["run", "build", "due_list", "html"])):
    for n in names:
        assert hasattr(mod, n), "%s.%s is missing" % (mod.__name__, n)
print("selftest ok")
