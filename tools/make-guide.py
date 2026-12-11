#!/usr/bin/env python3
"""Builds ISP-Lab-Kit-Guide.pdf: the complete guide.
Cover + table of contents + README.md + docs/WINDOWS.md
+ configs/pfsense/01-edge-MAIN-steps.md, 02-edge-BACKUP-steps.md, 03-home-steps.md
+ aliases.txt + firewall-rules.csv (as a table)
+ docs/TEST-CHECKLIST.md + docs/VERIFY.md + docs/topology.svg (full-page, landscape)
+ docs/REAL-INSTALL-NOTES.md + netbuilder/README.md
Needs: pip install markdown weasyprint   (run: python3 tools/make-guide.py)"""
import csv, datetime, html, os, re, markdown, weasyprint
KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def md_text(t, chapter=None):
    t = t.replace("](docs/topology.svg)", "](file://%s/docs/topology.svg)" % KIT)
    t = re.sub(r"^(\s*)- \[ \] ", r"\1- ☐ ", t, flags=re.M)
    out = markdown.markdown(t, extensions=["tables", "fenced_code", "sane_lists"])
    if chapter:  # give the top heading a stable id and a chapter label
        out = re.sub(r"<h1(\s[^>]*)?>", '<h1 id="%s">' % chapter, out, count=1)
    return out

def md(path, chapter=None):
    return md_text(open(os.path.join(KIT, path)).read(), chapter)

def aliases_html():
    rows = []
    for line in open(os.path.join(KIT, "configs/pfsense/aliases.txt")).read().splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            rows.append("<tr class='cmt'><td colspan='3'>%s</td></tr>" % html.escape(s))
            continue
        m = re.match(r"(\S+)\s+(\([^)]*\))\s+(.*)", s)
        if m:
            rows.append("<tr><td class='mono'>%s</td><td>%s</td><td class='mono'>%s</td></tr>" % tuple(html.escape(x) for x in m.groups()))
        else:
            rows.append("<tr><td colspan='3' class='mono'>%s</td></tr>" % html.escape(s))
    return ("<h1 id='ch-aliases'>Aliases for pfSense MAIN (configs/pfsense/aliases.txt)</h1>"
            "<p>Create these under <strong>Firewall &gt; Aliases</strong> on pfSense MAIN. They are copied to BACKUP by XMLRPC sync. "
            "Lines starting with <code>#</code> are comments. The text file <code>configs/pfsense/aliases.txt</code> has the same content.</p>"
            "<table class='alias'><colgroup><col style='width:16%%'><col style='width:11%%'><col style='width:73%%'></colgroup>"
            "<thead><tr><th>Alias</th><th>Type</th><th>Values</th></tr></thead><tbody>%s</tbody></table>" % "".join(rows))

def rules_html():
    rows = list(csv.reader(open(os.path.join(KIT, "configs/pfsense/firewall-rules.csv"), newline="")))
    head, body = rows[0], rows[1:]
    names = {"id": "ID", "interface": "Interface", "action": "Action", "proto": "Proto", "source": "Source",
             "destination": "Destination", "ports": "Ports", "gateway": "Gateway", "note": "Note"}
    th = "".join("<th>%s</th>" % names.get(h, h) for h in head)
    trs = []
    for r in body:
        cells = []
        for i, c in enumerate(r):
            cls = " class='mono'" if i in (0, 4, 5, 6, 7) else ""
            cells.append("<td%s>%s</td>" % (cls, html.escape(c).replace(',', ',<wbr>')))
        tds = "".join(cells)
        trs.append("<tr>%s</tr>" % tds)
    return ("<div class='land rulesland'><h1 id='ch-rules'>Firewall rules for pfSense MAIN (configs/pfsense/firewall-rules.csv)</h1>"
            "<p>Create the rules under <strong>Firewall &gt; Rules</strong>, on the tab of the interface in the <em>Interface</em> column, "
            "<strong>top to bottom in the order below</strong>. They are copied to BACKUP by XMLRPC sync. "
            "A rule with a gateway uses <strong>Advanced &gt; Gateway</strong> (policy routing). "
            "Keep M10 above M8, S12, S11b and S13-S15 above S10, H4-H7 above H2, and H8 above H3, as the notes say.</p>"
            "<table class='rules'><colgroup><col style='width:5%%'><col style='width:9%%'><col style='width:9%%'><col style='width:7%%'>"
            "<col style='width:15%%'><col style='width:15%%'><col style='width:12%%'><col style='width:7%%'><col style='width:23%%'></colgroup>"
            "<thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (th, "".join(trs)))

def topology_html():
    return ("<div class='land'><h1 id='ch-topology' class='topo-title'>Lab topology (docs/topology.svg)</h1>"
            "<img class='topo' src='file://%s/docs/topology.svg' alt='Lab topology'></div>" % KIT)

CHAPTERS = [
    ("ch-main", "1", "Main guide (README): lab map, build steps 0-15, lab vs production, troubleshooting"),
    ("ch-windows", "2", "Run the lab on Windows"),
    ("ch-pfmain", "3", "pfSense MAIN (VM 9021): step list"),
    ("ch-pfbackup", "4", "pfSense BACKUP (VM 9022): step list"),
    ("ch-pfhome", "5", "Home pfSense (VM 9041): step list"),
    ("ch-aliases", "6", "Aliases for pfSense MAIN"),
    ("ch-rules", "7", "Firewall rules table"),
    ("ch-checklist", "8", "Lab test checklist"),
    ("ch-verify", "9", "Items to verify"),
    ("ch-topology", "10", "Lab topology diagram"),
    ("ch-notes", "11", "Real install notes (8-9 Dec 2026)"),
    ("ch-netbuilder", "12", "Network Builder web app: login, catalog, terminal, command center"),
]

def toc_html():
    items = "".join("<li><a href='#%s'><span class='num'>%s.</span> %s</a></li>" % (i, n, html.escape(t)) for i, n, t in CHAPTERS)
    return ("<div class='toc'><h1 id='contents'>Contents</h1><ol class='chapters'>%s</ol>"
            "<h2>How to use this guide</h2><ul>"
            "<li><strong>First time?</strong> Read chapter 1 sections 1-4, then do the build steps 0-15 in order. "
            "If your Proxmox runs inside Windows, read chapter 2 first.</li>"
            "<li><strong>pfSense by hand (step 7):</strong> chapters 3 and 4 are the full click-by-click lists; "
            "chapters 6 and 7 have the aliases and rules to copy. Chapter 5 is for the home pfSense (step 9).</li>"
            "<li><strong>Something went wrong?</strong> Look in chapter 1 section 9 (Troubleshooting) and in "
            "<strong>chapter 11</strong>, which lists every problem from the real build with its fix.</li>"
            "<li><strong>Testing:</strong> chapter 8 is the checklist. Chapter 9 lists what still needs checking.</li>"
            "</ul></div>" % items)

css = """
@page { size: A4; margin: 14mm 14mm 14mm 14mm;
  @bottom-right { content: "ISP Lab Kit · page " counter(page) " of " counter(pages); font-size: 8pt; color: #777; } }
@page land { size: A4 landscape; margin: 12mm 12mm 14mm 12mm;
  @bottom-right { content: "ISP Lab Kit · page " counter(page) " of " counter(pages); font-size: 8pt; color: #777; } }
.land { page: land; page-break-before: always; }
.land h1 { page-break-before: avoid; }
.topo-title { font-size: 15pt; margin: 0 0 4px; }
img.topo { width: 100%; max-height: 172mm; object-fit: contain; border: 1px solid #ccd; }
body { font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 9.6pt; line-height: 1.42; color: #1b1b1b; }
h1 { font-size: 19pt; color: #1f3d8a; border-bottom: 2px solid #1f3d8a; padding-bottom: 4px; page-break-before: always; }
h1.first { page-break-before: avoid; }
h2 { font-size: 13.5pt; color: #1f3d8a; margin-top: 18px; border-bottom: 1px solid #c9d4ee; }
h3 { font-size: 11pt; color: #233; margin-top: 14px; }
h2, h3, h4 { break-after: avoid; page-break-after: avoid; }
p, li, pre { orphans: 2; widows: 2; }
h2 + p, h3 + p, p + pre { break-before: avoid; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 12px; font-size: 8.3pt; page-break-inside: auto; }
th { background: #e8eefb; text-align: left; } th, td { border: 1px solid #c3cbe0; padding: 3px 5px; vertical-align: top;
  overflow-wrap: break-word; }
thead { display: table-header-group; }
tr { page-break-inside: avoid; }
table.rules { font-size: 7.6pt; table-layout: fixed; }
table.alias td.mono { font-size: 7.8pt; }
tr.cmt td { background: #f3f4f7; font-style: italic; color: #444; }
.rulesland h1 { page-break-before: avoid; }
table.rules td, table.rules th { padding: 2px 3px; }
td.mono { font-family: 'DejaVu Sans Mono', monospace; font-size: 6.8pt; }
code { font-family: 'DejaVu Sans Mono', monospace; font-size: 8.2pt; background: #f3f4f7; padding: 0 2px;
  overflow-wrap: anywhere; word-break: break-word; }
pre { background: #f3f4f7; border: 1px solid #dde; padding: 7px 9px; font-size: 7.9pt; white-space: pre-wrap;
  overflow-wrap: anywhere; page-break-inside: avoid; }
pre code { background: none; }
blockquote { border-left: 4px solid #e0a800; background: #fff8e1; margin: 8px 0; padding: 6px 10px; }
blockquote pre { background: #fffdf5; }
img { width: 100%; border: 1px solid #ccd; }
li { margin: 2px 0; }
.cover { text-align: center; padding-top: 60mm; }
.cover h1 { border: none; font-size: 30pt; page-break-before: avoid; }
.cover p { font-size: 12pt; color: #444; }
.toc { page-break-before: always; }
.toc h1 { page-break-before: avoid; }
ol.chapters { list-style: none; padding-left: 0; margin-top: 10px; }
ol.chapters li { margin: 0; padding: 5px 0; border-bottom: 1px dotted #c9d4ee; font-size: 11pt; }
ol.chapters a { color: #1b1b1b; text-decoration: none; display: block; }
ol.chapters a::after { content: leader('.') target-counter(attr(href), page); color: #555; }
ol.chapters .num { display: inline-block; width: 9mm; color: #1f3d8a; font-weight: bold; }
"""
cover = """<div class='cover'><h1 class='first'>ISP Lab Kit</h1>
<p>The complete guide<br>Simulation lab for the redundant ISP network<br>5 ISPs · pfSense CARP pair · 2 x TL-SG3428X · MikroTik BNG · OLT · home · lab · Proxmox services</p>
<p>Plain Proxmox VMs and LXC containers · same VLANs, IPs and firewall rules as production</p>
<p style='margin-top:30mm;font-size:10pt'>Prepared for Mar-Eng Upaw · %s<br>Contents: main guide and step-by-step (steps 0-15), Run on Windows,
pfSense MAIN / BACKUP / home step lists, aliases, firewall rules, test checklist, verify items, lab topology,
real install notes (laptop build, 8-9 Dec 2026)</p></div>""" % datetime.date.today().strftime("%d %B %Y")

parts = [cover, toc_html(),
         md("README.md", "ch-main"),
         md("docs/WINDOWS.md", "ch-windows"),
         md("configs/pfsense/01-edge-MAIN-steps.md", "ch-pfmain"),
         md("configs/pfsense/02-edge-BACKUP-steps.md", "ch-pfbackup"),
         md("configs/pfsense/03-home-steps.md", "ch-pfhome"),
         aliases_html(), rules_html(),
         md("docs/TEST-CHECKLIST.md", "ch-checklist"),
         md("docs/VERIFY.md", "ch-verify"),
         topology_html(),
         md("docs/REAL-INSTALL-NOTES.md", "ch-notes"),
         md("netbuilder/README.md", "ch-netbuilder")]
html_doc = "<html><head><meta charset='utf-8'><style>%s</style></head><body>%s</body></html>" % (css, "".join(parts))
out = os.path.join(KIT, "ISP-Lab-Kit-Guide.pdf")
weasyprint.HTML(string=html_doc, base_url=KIT).write_pdf(out)
print("wrote", out)
