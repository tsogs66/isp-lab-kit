#!/usr/bin/env python3
"""Generate configs/pfsense/apply-rules.php from firewall-rules.csv + aliases.txt.

Usage: python3 tools/make-pfsense-php.py
All data is embedded in the PHP file, so it is self-contained on pfSense.
Interpretation rules (see the notes at the top of the generated file):
  * TCP/ICMP rows split into <id>-tcp (with ports) and <id>-icmp (echoreq, no ports)
  * H1 "53,123 UDP" -> UDP to DNS_NTP;  H4 "UDP 29810; TCP 29811-29817,8043,8044" -> H4-udp + H4-tcp
  * multi-value source/destination/port cells become helper aliases <ID>_SRC / <ID>_DST / <ID>_PORTS
"""
import csv, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
PF = os.path.join(KIT, "configs", "pfsense")
CSV = os.path.join(PF, "firewall-rules.csv")
ALI = os.path.join(PF, "aliases.txt")
OUT = os.path.join(PF, "apply-rules.php")
TEMPLATE = os.path.join(HERE, "apply-rules.php.tpl")

IP = r"\d{1,3}(?:\.\d{1,3}){3}"
re_ip = re.compile("^%s$" % IP)
re_cidr = re.compile(r"^(%s)/(\d{1,2})$" % IP)
re_range = re.compile(r"^(%s)-(%s)$" % (IP, IP))
re_name = re.compile(r"^[A-Za-z0-9_]{1,31}$")


def die(msg):
    sys.exit("make-pfsense-php: " + msg)


def ip2int(s):
    o = [int(x) for x in s.split(".")]
    return (o[0] << 24) | (o[1] << 16) | (o[2] << 8) | o[3]


def int2ip(n):
    return ".".join(str((n >> s) & 255) for s in (24, 16, 8, 0))


def check_ip(s):
    if not all(0 <= int(o) <= 255 for o in s.split(".")):
        die("bad IP " + s)


# ---------------------------------------------------------------- aliases
aliases = []          # dicts: name,type,entries,descr
atype = {}            # name -> host|network|port
for line in open(ALI, encoding="utf-8"):
    line = line.rstrip("\n")
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    m = re.match(r"^(\w+)\s+\((Host|Network|Port)\)\s+(.*)$", line)
    if not m:
        die("cannot parse aliases.txt line: " + line)
    name, typ, rest = m.group(1), m.group(2).lower(), m.group(3)
    comment = ""
    cm = re.search(r"\(([^)]*)\)\s*$", rest)
    if cm:
        comment = cm.group(1).strip()
    rest = re.sub(r"\([^)]*\)", "", rest)          # strip inline comments
    toks = rest.split()
    out = []
    for t in toks:
        if typ == "network":
            if re_ip.match(t):
                check_ip(t)
                t += "/32"
            elif re_cidr.match(t):
                check_ip(re_cidr.match(t).group(1))
                if int(re_cidr.match(t).group(2)) > 32:
                    die("bad mask " + t)
            else:
                die("bad network entry %s in %s" % (t, name))
        else:
            if re_ip.match(t):
                check_ip(t)
            elif re_range.match(t):
                lo, hi = re_range.match(t).groups()
                check_ip(lo)
                check_ip(hi)
                # pfSense's GUI expands host-alias ranges into single IPs; do the same
                a, b = ip2int(lo), ip2int(hi)
                if not (a <= b and b - a < 256):
                    die("bad range %s in %s" % (t, name))
                out.extend(int2ip(x) for x in range(a, b + 1))
                continue
            elif re.match(r"^[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$", t):
                pass  # FQDN
            else:
                die("bad host entry %s in %s" % (t, name))
        out.append(t)
    # descr = alias name, like the GUI-made aliases on MAIN (the (comment) from aliases.txt is dropped)
    aliases.append({"name": name, "type": typ, "entries": out, "descr": name})
    atype[name] = typ

aliases.append({"name": "DNS_NTP", "type": "port", "entries": ["53", "123"],
                "descr": "DNS_NTP"})
atype["DNS_NTP"] = "port"
DNS_NTP_SET = {"53", "123"}


def token_kind(t):
    """host | network for a src/dst token (IP, CIDR, range or alias name)."""
    if t in atype:
        if atype[t] == "port":
            die("port alias used as address: " + t)
        return atype[t]
    if re_ip.match(t):
        check_ip(t)
        return "host"
    if re_range.match(t):
        return "host"
    m = re_cidr.match(t)
    if m:
        check_ip(m.group(1))
        return "host" if m.group(2) == "32" else "network"
    die("unknown address token (not an IP, CIDR or defined alias): " + t)


helpers = []


def mk_helper(name, toks, rid, what):
    if not re_name.match(name):
        die("bad helper alias name " + name)
    kinds = [token_kind(t) for t in toks]
    typ = "network" if "network" in kinds else "host"
    entries = []
    for t, k in zip(toks, kinds):
        if typ == "network":
            if k == "host" and t in atype:
                die("%s: host alias %s inside network helper %s" % (rid, t, name))
            if re_range.match(t):
                die("%s: range %s inside network helper" % (rid, t))
            if re_ip.match(t):
                t += "/32"
        entries.append(t)
    h = {"name": name, "type": typ, "entries": entries,
         "descr": "ISP lab kit helper for rule %s (%s)" % (rid, what)}
    helpers.append(h)
    atype[name] = typ
    return name


def addr(cell, base, role):
    """-> ('any'|'address', value). Multi-value -> helper alias."""
    cell = cell.strip()
    if cell.lower() == "any" or cell == "":
        return ("any", "")
    toks = [t.strip() for t in cell.split(",") if t.strip()]
    if len(toks) == 1:
        token_kind(toks[0])
        return ("address", toks[0])
    name = "%s_%s" % (base.upper(), role)
    mk_helper(name, toks, base, "source" if role == "SRC" else "destination")
    return ("address", name)


def port_alias(name, items, rid):
    if not re_name.match(name):
        die("bad helper alias name " + name)
    entries = [p.replace("-", ":") for p in items]
    for p in entries:
        if not re.match(r"^\d{1,5}(:\d{1,5})?$", p):
            die("%s: bad port %s" % (rid, p))
    helpers.append({"name": name, "type": "port", "entries": entries,
                    "descr": "ISP lab kit helper for rule %s (ports)" % rid})
    atype[name] = "port"
    return name


def ports(items, name, rid):
    """list of port tokens -> value usable in rule destination port."""
    items = [p.strip() for p in items if p.strip()]
    if set(items) == DNS_NTP_SET and len(items) == 2:
        return "DNS_NTP"
    if len(items) == 1:
        p = items[0].replace(":", "-")
        if not re.match(r"^\d{1,5}(-\d{1,5})?$", p):
            die("%s: bad port %s" % (rid, p))
        return p
    return port_alias(name, items, rid)


# ---------------------------------------------------------------- rules
rules = []
notes = []
rows = list(csv.DictReader(open(CSV, encoding="utf-8")))
for row in rows:
    rid = row["id"].strip()
    base = re.sub(r"[^A-Za-z0-9]", "", rid)
    act = row["action"].strip().lower()
    typ, log, dis = "pass", False, False
    if act == "pass":
        pass
    elif act == "block+log":
        typ, log = "block", True
    elif act == "pass (disabled)":
        dis = True
    else:
        die("%s: unknown action %s" % (rid, act))
    proto = row["proto"].strip().upper()
    praw = row["ports"].strip()
    gw = row["gateway"].strip()
    gw = "" if gw.lower() in ("", "default") else gw
    src = addr(row["source"], base, "SRC")
    dst = addr(row["destination"], base, "DST")
    descr = "[KIT %s] %s" % (rid, row["note"].strip())
    if len(descr) > 100:
        descr = descr[:97].rstrip() + "..."
    common = dict(iface=row["interface"].strip(), type=typ, log=log, disabled=dis,
                  src=src, dst=dst, gw=gw)

    def add(rule_id, proto_, dport, icmptype="", d=descr):
        if d == descr and rule_id != rid:
            d = descr.replace("[KIT %s]" % rid, "[KIT %s]" % rule_id, 1)
        r = dict(common)
        r.update(id=rule_id, proto=proto_, icmptype=icmptype, dport=dport, descr=d)
        rules.append(r)

    if rid == "H1":
        m = re.match(r"^([\d,]+)\s+UDP$", praw)
        if not m:
            die("H1 ports unexpected: " + praw)
        add(rid, "udp", ports(m.group(1).split(","), "H1_PORTS", rid))
        notes.append("H1: proto 'any' but ports '%s' -> one UDP rule to DNS_NTP" % praw)
    elif rid == "H4":
        m = re.match(r"^UDP\s+(\d+);\s*TCP\s+([\d,\-]+)$", praw)
        if not m:
            die("H4 ports unexpected: " + praw)
        add("H4-udp", "udp", ports([m.group(1)], "H4_UDP_PORTS", rid))
        add("H4-tcp", "tcp", ports(m.group(2).split(","), "H4_TCP_PORTS", rid))
        notes.append("H4: split into H4-udp (29810) and H4-tcp (alias H4_TCP_PORTS = 29811:29817 8043 8044)")
    elif proto == "TCP/ICMP":
        add(rid + "-tcp", "tcp", ports(praw.split(","), base.upper() + "_PORTS", rid))
        add(rid + "-icmp", "icmp", "", "echoreq")
        notes.append("%s: TCP/ICMP split into %s-tcp (ports) and %s-icmp (echoreq)" % (rid, rid, rid))
    elif proto in ("TCP", "UDP", "TCP/UDP"):
        add(rid, proto.lower(), ports(praw.split(","), base.upper() + "_PORTS", rid))
    elif proto == "ICMP":
        if praw.lower() not in ("echo", "any", ""):
            die("%s: ICMP ports %s" % (rid, praw))
        add(rid, "icmp", "", "echoreq" if praw.lower() == "echo" else "")
    elif proto == "ANY":
        if praw.lower() not in ("any", ""):
            die("%s: proto any but ports %s" % (rid, praw))
        add(rid, "", "")
    else:
        die("%s: unknown proto %s" % (rid, proto))

all_aliases = aliases + helpers
names = [a["name"] for a in all_aliases]
if len(names) != len(set(names)):
    die("duplicate alias names")
for a in all_aliases:
    if not re_name.match(a["name"]):
        die("bad alias name " + a["name"])
ids = [r["id"] for r in rules]
if len(ids) != len(set(ids)):
    die("duplicate rule ids")
for r in rules:
    for k in ("src", "dst"):
        if r[k][0] == "address" and r[k][1] in atype and atype[r[k][1]] == "port":
            die("port alias as address in " + r["id"])
    if r["dport"] and r["dport"] in atype and atype[r["dport"]] != "port":
        die("non-port alias as port in " + r["id"])

LEGACY = {
    "SYNC": ["pfsync + XMLRPC"],
    "MGMT": ["Admin hosts to everything", "Admin hosts (lab-admin 10.99.0.100) to everything",
             "DNS and time", "MGMT gets nothing else", "Devices on MGMT get nothing else"],
}

# ---------------------------------------------------------------- PHP literal
def q(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def lit(v, ind=0):
    pad = "    " * (ind + 1)
    end = "    " * ind
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return q(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        if all(isinstance(x, str) for x in v):
            return "[" + ", ".join(q(x) for x in v) + "]"
        return "[\n" + "".join(pad + lit(x, ind + 1) + ",\n" for x in v) + end + "]"
    if isinstance(v, dict):
        return "[\n" + "".join(pad + q(k) + " => " + lit(x, ind + 1) + ",\n" for k, x in v.items()) + end + "]"
    raise TypeError(type(v))


rules_php = []
for r in rules:
    rules_php.append({
        "id": r["id"], "iface": r["iface"], "type": r["type"], "log": r["log"],
        "disabled": r["disabled"], "proto": r["proto"], "icmptype": r["icmptype"],
        "src": list(r["src"]), "dst": list(r["dst"]), "dport": r["dport"],
        "gw": r["gw"], "descr": r["descr"],
    })

if __name__ == "__main__":   # (make-pfsense-config.py imports the data above with runpy)
    tpl = open(TEMPLATE, encoding="utf-8").read()
    php = (tpl.replace("__ALIASES__", lit(all_aliases))
              .replace("__RULES__", lit(rules_php))
              .replace("__LEGACY__", lit(LEGACY))
              .replace("__NOTES__", lit(notes))
              .replace("__SUMMARY__", "%d kit aliases + %d helper aliases, %d rules (from %d CSV rows)"
                       % (len(aliases), len(helpers), len(rules), len(rows))))
    open(OUT, "w", encoding="utf-8", newline="\n").write(php)
    print("wrote", OUT)
    print("%d aliases (%d from aliases.txt incl. DNS_NTP, %d helpers), %d rules from %d CSV rows"
          % (len(all_aliases), len(aliases), len(helpers), len(rules), len(rows)))
    for n in notes:
        print(" -", n)
    for h in helpers:
        print("   helper %-16s %-8s %s" % (h["name"], h["type"], " ".join(h["entries"])))
