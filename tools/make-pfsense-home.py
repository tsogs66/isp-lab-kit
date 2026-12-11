#!/usr/bin/env python3
"""Build the HOME pfSense (VM 9041) config: an exported home config.xml + DHCP, aliases and rules from
03-home-steps.md (configs/pfsense/home-aliases.txt, home-rules.csv), text-inserted so everything else stays
byte-identical (rrddata dropped unless --keep-rrddata).

  python3 tools/make-pfsense-home.py home-config.xml [--outdir DIR] [--keep-rrddata]
  -> DIR/pf-home-with-rules.xml
Restore: Diagnostics > Backup & Restore > Restore (area All), then reboot.
"""
import argparse, csv, datetime, os, re, runpy, sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
PF = os.path.join(os.path.dirname(HERE), "configs", "pfsense")
L = runpy.run_path(os.path.join(HERE, "make-pfsense-config.py"), run_name="kit_lib")
block, span = L["block"], L["span"]

RE_IP = r"\d{1,3}(?:\.\d{1,3}){3}"
DHCP_IFACES = ["TRUSTED", "POE_LAN", "IOT", "GUEST", "AUTOMATION", "CCTV"]   # .100-.250 each
DHCP_LEASE = {"GUEST": "7200"}


def die(m):
    sys.exit("make-pfsense-home: " + m)


def ip2int(s):
    o = [int(x) for x in s.split(".")]
    return (o[0] << 24) | (o[1] << 16) | (o[2] << 8) | o[3]


def int2ip(n):
    return ".".join(str((n >> s) & 255) for s in (24, 16, 8, 0))


def read_aliases():
    out = []
    for line in open(os.path.join(PF, "home-aliases.txt"), encoding="utf-8"):
        line = line.rstrip("\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\w+)\s+\((Host|Network)\)\s+(.*)$", line)
        if not m:
            die("bad alias line: " + line)
        name, typ, rest = m.group(1), m.group(2).lower(), re.sub(r"\([^)]*\)", "", m.group(3))
        entries = []
        for t in rest.split():
            r = re.fullmatch(r"(%s)-(%s)" % (RE_IP, RE_IP), t)
            if typ == "host" and r:                       # the GUI expands ranges into single IPs
                a, b = ip2int(r.group(1)), ip2int(r.group(2))
                entries += [int2ip(x) for x in range(a, b + 1)]
            elif typ == "network" and re.fullmatch(RE_IP, t):
                entries.append(t + "/32")
            elif re.fullmatch(RE_IP + r"(/\d\d?)?", t):
                entries.append(t)
            else:
                die("bad entry %s in %s" % (t, name))
        out.append({"name": name, "type": typ, "entries": entries, "descr": name})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--keep-rrddata", action="store_true")
    a = ap.parse_args()
    text = open(a.config, encoding="utf-8", newline="").read()
    if "\r" in text:
        die("config has CR characters")
    ET.fromstring(text)
    notes = []
    if not a.keep_rrddata:
        s = span(text, "rrddata")
        if s:
            notes.append("dropped <rrddata> (%d bytes)" % (s[1] - s[0]))
            text = text[:s[0]] + text[s[1]:]
    root = ET.fromstring(text)
    ifkey, ifip = {}, {}
    for ifc in root.find("interfaces"):
        d = (ifc.findtext("descr") or ifc.tag).strip().lower()
        ifkey[d] = ifc.tag
        ifip[ifc.tag] = (ifc.findtext("ipaddr"), ifc.findtext("subnet"))
    rows = list(csv.DictReader(open(os.path.join(PF, "home-rules.csv"), encoding="utf-8")))
    need = {r["interface"] for r in rows} | set(DHCP_IFACES)
    for n in sorted(need):
        if n.lower() not in ifkey:
            die("interface %s not found in the config (has: %s)" % (n, ", ".join(sorted(ifkey))))
    if ifkey["wan"] != "wan" or root.findtext("interfaces/wan/if") != "lagg0":
        die("expected WAN = lagg0")

    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    t0 = int(now.timestamp())
    stamp = "Entry added " + now.strftime("%a, %d %b %Y %H:%M:%S %z")
    user = "admin@ISP lab kit offline generator"

    # ---------------- aliases (+ helper port aliases for multi-port rules)
    aliases = read_aliases()
    aliases.append({"name": "DNS_NTP", "type": "port", "entries": ["53", "123"], "descr": "DNS_NTP"})
    known = {x["name"]: x["type"] for x in aliases}

    def ports(rid, p):
        items = [x.strip() for x in p.split(",") if x.strip()]
        if sorted(items) == ["123", "53"]:
            return "DNS_NTP"
        if len(items) == 1:
            return items[0]
        name = re.sub(r"[^A-Za-z0-9]", "", rid).upper() + "_PORTS"
        known[name] = "port"
        aliases.append({"name": name, "type": "port", "entries": [x.replace("-", ":") for x in items],
                        "descr": "helper for rule " + rid})
        return name

    def addr(tok):
        tok = tok.strip()
        if tok == "any":
            return {"any": ""}
        if tok == "(self)":
            return {"network": "(self)"}
        m = re.fullmatch(r"(\w+) net", tok)
        if m:
            return {"network": ifkey[m.group(1).lower()]}
        if tok in known or re.fullmatch(RE_IP + r"(/\d\d?)?", tok):
            return {"address": tok}
        die("unknown address token " + tok)

    rules_xml = ""
    counts = {}
    tr = t0
    used = {e.findtext("tracker") for e in root.findall("filter/rule")}
    for r in rows:
        rid, act, proto = r["id"], r["action"], r["proto"].upper()
        rule = {"id": "", "tracker": "", "type": "block" if act.startswith("block") else "pass",
                "interface": ifkey[r["interface"].lower()], "ipprotocol": "inet"}
        while str(tr) in used:
            tr += 1
        used.add(str(tr))
        rule["tracker"] = str(tr)
        tr += 1
        if proto == "ICMP":
            rule["protocol"], rule["icmptype"] = "icmp", "echoreq"
        elif proto in ("TCP", "UDP", "TCP/UDP"):
            rule["protocol"] = proto.lower()
        elif proto != "ANY":
            die(rid + ": proto " + proto)
        rule["source"] = addr(r["source"])
        dst = addr(r["destination"])
        if r["ports"].strip().lower() not in ("any", "", "echo"):
            if "protocol" not in rule or rule["protocol"] == "icmp":
                die(rid + ": ports without tcp/udp")
            dst["port"] = ports(rid, r["ports"])
        rule["destination"] = dst
        if rule["type"] == "pass":
            rule["statetype"] = "keep state"
        if act == "block+log":
            rule["log"] = ""
        if act == "pass (disabled)":
            rule["disabled"] = ""
        rule["descr"] = ("[KIT %s] %s" % (rid, r["note"]))[:100].rstrip()
        rev = {"time": str(t0), "username": user}
        rule["created"], rule["updated"] = dict(rev), dict(rev)
        rules_xml += block("rule", rule, 2)
        counts[r["interface"]] = counts.get(r["interface"], 0) + 1

    for al in aliases:
        if not re.fullmatch(r"[A-Za-z0-9_]{1,31}", al["name"]):
            die("bad alias name " + al["name"])
    alias_xml = "".join(block("alias", {"name": al["name"], "type": al["type"], "address": " ".join(al["entries"]),
                                        "descr": al["descr"], "detail": "||".join([stamp] * len(al["entries"]))}, 2)
                        for al in aliases)
    for r in rows:   # every alias used must exist
        for tok in (r["source"], r["destination"]):
            if re.fullmatch(r"[A-Z][A-Z0-9_]+", tok) and tok not in known:
                die("rule %s uses undefined alias %s" % (r["id"], tok))

    # ---------------- apply to the text
    s = span(text, "aliases")
    if not s:
        die("no <aliases>")
    cur = text[s[0]:s[1]]
    if cur.strip() != "<aliases></aliases>":
        ex = ET.fromstring(cur)
        mine = {x["name"] for x in aliases}
        keep = "".join(ET.tostring(e, encoding="unicode") for e in [])      # (existing aliases are re-dumped below)
        notes.append("aliases section was not empty: existing non-kit aliases are kept, kit ones replaced")
        for m in re.finditer(r"^\t\t<alias>\n.*?^\t\t</alias>\n", cur, re.S | re.M):
            if ET.fromstring(m.group(0)).findtext("name") not in mine:
                alias_xml = m.group(0) + alias_xml
    text = text[:s[0]] + "\t<aliases>\n" + alias_xml + "\t</aliases>\n" + text[s[1]:]
    notes.append("aliases: %d added (%d named in the doc + %d helper port aliases)" % (len(aliases), len(read_aliases()), len(aliases) - len(read_aliases())))

    s = span(text, "filter")
    fb = text[s[0]:s[1]]
    targets = {ifkey[x.lower()] for x in {r["interface"] for r in rows}}
    for m in re.finditer(r"^\t\t<rule>\n.*?^\t\t</rule>\n", fb, re.S | re.M):
        e = ET.fromstring(m.group(0))
        if e.findtext("interface") in targets and (e.findtext("descr") or "").startswith("[KIT "):
            fb = fb.replace(m.group(0), "", 1)
            notes.append("removed old kit rule: " + e.findtext("descr"))
    i = fb.rindex("\t</filter>\n")
    fb = fb[:i] + rules_xml + fb[i:]
    text = text[:s[0]] + fb + text[s[1]:]
    notes.append("rules: %d added after the 2 default LAN rules" % len(rows))

    # DHCP
    s = span(text, "dhcpd")
    db = text[s[0]:s[1]]
    dhcp_xml = ""
    for n in DHCP_IFACES:
        k = ifkey[n.lower()]
        ip, bits = ifip[k]
        if bits != "24" or not ip:
            die("%s has no /24 static IP" % n)
        pre = ip.rsplit(".", 1)[0]
        ent = {"enable": "", "range": {"from": pre + ".100", "to": pre + ".250"}}
        if n in DHCP_LEASE:
            ent["defaultleasetime"] = DHCP_LEASE[n]
        dhcp_xml += block(k, ent, 2)
        db = re.sub(r"^\t\t<%s>\n.*?^\t\t</%s>\n" % (k, k), "", db, flags=re.S | re.M)   # replace if present
    j = db.find("\t\t<dhcpddata>\n")
    if j < 0:
        j = db.rindex("\t</dhcpd>\n")
    db = db[:j] + dhcp_xml + db[j:]
    text = text[:s[0]] + db + text[s[1]:]
    notes.append("DHCP: %d interfaces (.100-.250; GUEST lease 7200 s)" % len(DHCP_IFACES))

    os.makedirs(a.outdir, exist_ok=True)
    out = os.path.join(a.outdir, "pf-home-with-rules.xml")
    open(out, "w", encoding="utf-8", newline="").write(text)
    ET.fromstring(text)
    print("\n".join("- " + n for n in notes))
    print("rules per interface:", counts, "total", sum(counts.values()))
    print("wrote", out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main()
