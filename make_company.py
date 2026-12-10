"""Builds a separate dashboard for another company from index.html:  python make_company.py 526367
Output: co/<scrip>/index.html  (own storage key, own BSE data file, none of DevX's dates, no shared register)."""
import re
import sys

scrip = sys.argv[1]
s = open("index.html", encoding="utf-8").read()


def sub(pattern, repl, flags=0):
    global s
    s, n = re.subn(pattern, lambda m: repl, s, count=1, flags=flags)
    assert n == 1, pattern


sub(r"<title>[^<]*</title>", "<title>Compliance Calendar — BSE %s</title>" % scrip)
sub(r"var STORE = '[^']*';", "var STORE = 'compliance-calendar-%s';" % scrip)
sub(r"var OLD_STORE = '[^']*';", "var OLD_STORE = 'compliance-calendar-%s-old';" % scrip)
sub(r"var DEVX = \{[^}]*\};", "var DEVX = { id: 'devx', name: 'BSE %s', nse: '', bse: '%s', cin: '' };" % (scrip, scrip))
sub(r"var JUNE_2026 = \{.*?\n  \};", "var JUNE_2026 = {};", re.S)
s = s.replace("D().bm = { '2026-27-q1': '2026-08-12' };", "D().bm = {};").replace("D().call = { '2026-27-q1': '2026-08-13' };", "D().call = {};")
s = s.replace("d0.bm = { '2026-27-q1': '2026-08-12' };", "d0.bm = {};").replace("d0.call = { '2026-27-q1': '2026-08-13' };", "d0.call = {};")
sub(r"var DEFAULT_RECIPIENTS = \[[^\]]*\];", "var DEFAULT_RECIPIENTS = [];")
sub(r"var DEFAULT_WEBAPP = '[^']*';", "var DEFAULT_WEBAPP = '';")
sub(r"\n      /\* Reconciliation of share capital \(Reg 76 DP\).*?\n      \}\);\n", "\n", re.S)
sub(r"      if \(!co \|\| String\(co\.bse\) !== String\(j\.scrip\)\) return;",
    "      var cn = String(j.company || '').replace(/[\\s\\-$]+$/, '');\n"
    "      if (cn && DEVX.name !== cn) { DEVX.name = cn; document.title = 'Compliance Calendar — ' + cn; ensureDevx(); save(); render(); }\n"
    "      if (!co || String(co.bse) !== String(j.scrip)) return;")
# some companies' board-meeting headlines are cut before the words "financial results": also accept standalone / consolidated / audited
old = "/financial|results/.test(head)) return 'reg29';"
assert s.count(old) == 1
s = s.replace(old, "/financial|results|standalone|consolidated|audited/.test(head)) return 'reg29';")
open("co/%s/index.html" % scrip, "w", encoding="utf-8").write(s)
print("built co/%s/index.html" % scrip)
