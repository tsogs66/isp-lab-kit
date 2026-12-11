#!/usr/bin/env python3
"""Offline alternative to apply-rules.php: edit an exported pfSense config.xml directly.

  python3 tools/make-pfsense-config.py main-config.xml [--outdir DIR] [--keep-rrddata]

Input : a config.xml exported from MAIN (Diagnostics > Backup & Restore, Backup area: All).
Output: DIR/pf-main-with-rules.xml   MAIN + every kit alias (+ helper aliases) + all 46 rules, text-inserted so the
                                     rest of the file stays byte-identical (rrddata dropped unless --keep-rrddata)
        DIR/pf-backup.xml            the same config converted for BACKUP (VM 9022): hostname, .4/.3 addresses,
                                     CARP advskew 100, pfsync peer 10.100.0.1, empty XMLRPC sync, no per-unit state
        DIR/CHANGES.txt              every value that differs between the two files

Restore with Diagnostics > Backup & Restore > Restore (area: All). The data (aliases, rules) comes from the same
source as apply-rules.php (make-pfsense-php.py), so both delivery paths give the same result.
"""
import argparse, datetime, difflib, os, re, runpy, sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
G = runpy.run_path(os.path.join(HERE, "make-pfsense-php.py"), run_name="kit_lib")
ALIASES, RULES, LEGACY = G["all_aliases"], G["rules"], G["LEGACY"]

CDATA = ['aclname', 'auth_pass', 'auth_prompt', 'auth_user', 'certca', 'certname', 'city', 'common_name',
         'descr', 'detail', 'email', 'encryption_password', 'hint', 'ldap_attr',
         'ldap_authcn', 'ldap_basedn', 'ldap_basedomain', 'ldap_bind', 'ldapbinddn',
         'ldapbindpass', 'ldap_extended_query', 'ldap_filter', 'ldap_pam_groupdn', 'ldap_pass', 'ldap_user',
         'login_banner', 'organization', 'password', 'rangedescr', 'state', 'text',
         'username', 'varusersusername', 'varuserspassword']


def die(m):
    sys.exit("make-pfsense-config: " + m)


def hent(s):
    """PHP htmlentities() for ASCII text"""
    if not s.isascii():
        die("non-ASCII value: " + s)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#039;")


def dump(d, indent):
    """port of pfSense dump_xml_config_sub() for dicts of str / dict (no list tags needed here)"""
    out = ""
    pad = "\t" * indent
    for k, v in d.items():
        if isinstance(v, dict):
            if not v:
                out += "%s<%s></%s>\n" % (pad, k, k)
            else:
                out += "%s<%s>\n%s%s</%s>\n" % (pad, k, dump(v, indent + 1), pad, k)
        elif v == "":
            out += "%s<%s></%s>\n" % (pad, k, k)
        elif any(k.startswith(c) for c in CDATA):
            out += "%s<%s><![CDATA[%s]]></%s>\n" % (pad, k, hent(v), k)
        else:
            out += "%s<%s>%s</%s>\n" % (pad, k, hent(v), k)
    return out


def block(tag, d, indent):
    pad = "\t" * indent
    return "%s<%s>\n%s%s</%s>\n" % (pad, tag, dump(d, indent + 1), pad, tag)


def span(text, tag, indent=1):
    """(start, end) of the top-level <tag>...</tag> block including its indentation and trailing newline"""
    pad = "\t" * indent
    m = re.search(r"^%s<%s>\n.*?^%s</%s>\n" % (pad, tag, pad, tag), text, re.S | re.M)
    if not m:
        m2 = re.search(r"^%s<%s></%s>\n" % (pad, tag, tag), text, re.M)
        if m2:
            return m2.start(), m2.end()
        return None
    return m.start(), m.end()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--outdir", default=os.path.dirname(os.path.abspath(sys.argv[0])))
    ap.add_argument("--keep-rrddata", action="store_true")
    a = ap.parse_args()
    text = open(a.config, encoding="utf-8", newline="").read()
    if "\r" in text:
        die("config has CR characters; expected a pfSense-written file")
    ET.fromstring(text)                                  # input must be well-formed
    changes_a = []

    if not a.keep_rrddata:
        s = span(text, "rrddata")
        if s:
            changes_a.append("dropped <rrddata> (%d bytes)" % (s[1] - s[0]))
            text = text[:s[0]] + text[s[1]:]

    root = ET.fromstring(text)
    ifkey = {}
    for ifc in root.find("interfaces"):
        d = (ifc.findtext("descr") or ifc.tag).strip().lower()
        ifkey[d] = ifc.tag
    need = sorted({r["iface"] for r in RULES})
    for n in need:
        if n.lower() not in ifkey:
            die("interface %s not found in the config (descriptions: %s)" % (n, ", ".join(sorted(ifkey))))

    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    t0 = int(now.timestamp())
    stamp = "Entry added " + now.strftime("%a, %d %b %Y %H:%M:%S %z")
    user = "admin@ISP lab kit offline generator"

    # ---------------- aliases: keep identical existing ones byte for byte, replace changed, append new
    s = span(text, "aliases")
    if not s:
        die("no <aliases> section")
    ablock = text[s[0]:s[1]]
    existing = {}
    for m in re.finditer(r"^\t\t<alias>\n.*?^\t\t</alias>\n", ablock, re.S | re.M):
        e = ET.fromstring(m.group(0))
        existing[e.findtext("name")] = (m.group(0), e)
    new_ablock = ablock
    appended = ""
    n_new = n_chg = n_same = 0
    for al in ALIASES:
        addr = " ".join(al["entries"])
        if al["name"] in existing:
            old_txt, old = existing[al["name"]]
            if old.findtext("type") == al["type"] and (old.findtext("address") or "").strip() == addr:
                n_same += 1
                continue
            n_chg += 1
            changes_a.append("alias %s changed: %r -> %r" % (al["name"], old.findtext("address"), addr))
            new_txt = block("alias", {"name": al["name"], "type": al["type"], "address": addr, "descr": al["descr"],
                                      "detail": "||".join([stamp] * len(al["entries"]))}, 2)
            new_ablock = new_ablock.replace(old_txt, new_txt)
        else:
            n_new += 1
            appended += block("alias", {"name": al["name"], "type": al["type"], "address": addr, "descr": al["descr"],
                                        "detail": "||".join([stamp] * len(al["entries"]))}, 2)
    if appended:
        i = new_ablock.rindex("\t</aliases>\n")
        new_ablock = new_ablock[:i] + appended + new_ablock[i:]
    text = text[:s[0]] + new_ablock + text[s[1]:]
    changes_a.append("aliases: %d added, %d replaced, %d already identical (left byte-identical)" % (n_new, n_chg, n_same))

    # ---------------- rules
    s = span(text, "filter")
    if not s:
        die("no <filter> section")
    fblock = text[s[0]:s[1]]
    targets = {ifkey[n.lower()]: n for n in need}
    kept_rules = []
    removed = 0
    used_trackers = set()
    for m in re.finditer(r"^\t\t<rule>\n.*?^\t\t</rule>\n", fblock, re.S | re.M):
        e = ET.fromstring(m.group(0))
        used_trackers.add(e.findtext("tracker"))
        ifk, d = e.findtext("interface"), (e.findtext("descr") or "")
        if ifk in targets and e.find("floating") is None and (d.startswith("[KIT ") or d in LEGACY.get(targets[ifk], [])):
            removed += 1
            changes_a.append("removed old rule on %s: %s" % (targets[ifk], d))
            fblock = fblock.replace(m.group(0), "", 1)
    rules_xml = ""
    tr = t0
    for r in RULES:
        while str(tr) in used_trackers:
            tr += 1
        used_trackers.add(str(tr))
        rule = {"id": "", "tracker": str(tr), "type": r["type"], "interface": ifkey[r["iface"].lower()], "ipprotocol": "inet"}
        if r["proto"]:
            rule["protocol"] = r["proto"]
        if r["icmptype"]:
            rule["icmptype"] = r["icmptype"]
        src = {"any": ""} if r["src"][0] == "any" else {"address": r["src"][1]}
        dst = {"any": ""} if r["dst"][0] == "any" else {"address": r["dst"][1]}
        if r["dport"]:
            dst["port"] = r["dport"]
        rule["source"], rule["destination"] = src, dst
        if r["gw"]:
            rule["gateway"] = r["gw"]
        if r["type"] == "pass":
            rule["statetype"] = "keep state"
        if r["log"]:
            rule["log"] = ""
        if r["disabled"]:
            rule["disabled"] = ""
        rule["descr"] = r["descr"]
        rev = {"time": str(t0), "username": user}
        rule["created"], rule["updated"] = dict(rev), dict(rev)
        rules_xml += block("rule", rule, 2)
        tr += 1
    i = fblock.rindex("\t</filter>\n")
    fblock = fblock[:i] + rules_xml + fblock[i:]
    text = text[:s[0]] + fblock + text[s[1]:]
    changes_a.append("rules: %d added after the existing rules, %d old kit/duplicate rules removed" % (len(RULES), removed))

    os.makedirs(a.outdir, exist_ok=True)
    pa = os.path.join(a.outdir, "pf-main-with-rules.xml")
    open(pa, "w", encoding="utf-8", newline="").write(text)
    ET.fromstring(text)

    # ======================= BACKUP =======================
    b = text
    log = []          # (where, old, new)

    def sub_in(section, pattern, repl, where, count=1, indent=1, must=True):
        nonlocal b
        s = span(b, section, indent)
        if not s:
            die("section %s missing" % section)
        blk = b[s[0]:s[1]]
        new, n = re.subn(pattern, repl, blk, flags=re.S | re.M)
        if must and n != count:
            die("%s: expected %d match(es) of %r, got %d" % (where, count, pattern, n))
        for m in re.finditer(pattern, blk, flags=re.S | re.M):
            log.append((where, m.group(0).strip(), m.expand(repl).strip() if isinstance(repl, str) else "?"))
        b = b[:s[0]] + new + b[s[1]:]

    sub_in("system", r"<hostname>pf-main</hostname>", "<hostname>pf-backup</hostname>", "system/hostname")

    # interfaces: ISPn .3 -> .4 ; SETUP .2 -> .3 ; SYNC -> 10.100.0.2 ; VLAN ifaces .2 -> .3
    s = span(b, "interfaces")
    iblk = b[s[0]:s[1]]
    ifroot = ET.fromstring(iblk)
    newiblk = iblk
    for ifc in ifroot:
        d = (ifc.findtext("descr") or "").strip()
        ip = ifc.findtext("ipaddr")
        if not ip:
            continue
        o = ip.split(".")
        if re.fullmatch(r"ISP[1-5]", d):
            assert o[3] == "3", (d, ip)
            new = ".".join(o[:3] + ["4"])
        elif d == "SETUP":
            assert ip == "172.31.254.2", ip
            new = "172.31.254.3"
        elif d == "SYNC":
            assert ip == "10.100.0.1", ip
            new = "10.100.0.2"
        elif d in ("TR_MT", "TR_HOME", "TR_LAB1", "TR_LAB2", "SERVICES", "MGMT"):
            assert o[3] == "2", (d, ip)
            new = ".".join(o[:3] + ["3"])
        else:
            die("interface %s has an IP (%s) I do not know how to convert" % (d, ip))
        m = re.search(r"(<%s>\n.*?<ipaddr>)%s(</ipaddr>)" % (ifc.tag, re.escape(ip)), newiblk, re.S)
        newiblk = newiblk[:m.start()] + m.group(1) + new + m.group(2) + newiblk[m.end():]
        log.append(("interfaces/%s (%s) ipaddr" % (ifc.tag, d), ip, new))
    b = b[:s[0]] + newiblk + b[s[1]:]

    # CARP VIPs: advskew 0 -> 100
    s = span(b, "virtualip")
    vblk = b[s[0]:s[1]]
    vroot = ET.fromstring(vblk)
    n = 0
    for v in vroot:
        if v.findtext("mode") == "carp":
            if v.findtext("advskew") != "0":
                die("VIP %s has advskew %s, expected 0" % (v.findtext("subnet"), v.findtext("advskew")))
            n += 1
            log.append(("virtualip/%s vhid %s advskew" % (v.findtext("subnet"), v.findtext("vhid")), "0", "100"))
    vblk2, k = re.subn(r"<advskew>0</advskew>", "<advskew>100</advskew>", vblk)
    assert k == n, (k, n)
    b = b[:s[0]] + vblk2 + b[s[1]:]

    # hasync
    s = span(b, "hasync")
    hroot = ET.fromstring(b[s[0]:s[1]])
    h = {c.tag: (c.text or "") for c in hroot}
    newh = {"pfsyncenabled": "on", "pfhostid": h.get("pfhostid", ""), "pfsyncpeerip": "10.100.0.1",
            "pfsyncinterface": ifkey["sync"], "synchronizetoip": "", "username": "", "password": ""}
    for k2 in sorted(set(h) | set(newh)):
        old, new = h.get(k2), newh.get(k2)
        if old != new:
            log.append(("hasync/" + k2, "(absent)" if old is None else repr(old), "(removed)" if new is None else repr(new)))
    b = b[:s[0]] + block("hasync", newh, 1) + b[s[1]:]

    # per-unit state that came from MAIN
    for sec in ("rrddata", "dhcpddata", "dhcpdv6data"):
        for ind in (1, 2):
            s = span(b, sec, ind)
            if s:
                log.append(("<%s> (MAIN's state data, %d bytes)" % (sec, s[1] - s[0]), "present", "dropped"))
                b = b[:s[0]] + b[s[1]:]
    # drop containers left empty (<dhcpd><dhcpddata> was inside <dhcpd>)
    ET.fromstring(b)
    pb = os.path.join(a.outdir, "pf-backup.xml")
    open(pb, "w", encoding="utf-8", newline="").write(b)

    # ---------------- report
    lines = ["pf-main-with-rules.xml (from %s):" % os.path.basename(a.config)] + ["  - " + c for c in changes_a]
    lines += ["", "pf-backup.xml differs from pf-main-with-rules.xml in exactly these values:"]
    for w, o, n in log:
        lines.append("  %-52s %s  ->  %s" % (w, o, n))
    la, lb = open(pa).read().split("\n"), open(pb).read().split("\n")
    nd = sum(1 for l in difflib.unified_diff(la, lb, lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---"))
    lines += ["", "(raw diff has %d changed lines)" % nd]
    open(os.path.join(a.outdir, "CHANGES.txt"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("\nwrote", pa, os.path.getsize(pa), "bytes")
    print("wrote", pb, os.path.getsize(pb), "bytes")


if __name__ == "__main__":
    main()
