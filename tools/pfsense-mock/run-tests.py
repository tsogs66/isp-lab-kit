#!/usr/bin/env python3
"""Mock-harness tests for configs/pfsense/apply-rules.php.  Needs php-cli (+ php-xml, php-mbstring).
The mock uses pfSense's REAL xmlparse.inc / g_get / config_*_path (fetch with fetch-real.sh, extract-real.py),
so a config that pfSense could not re-parse fails here too.
Run:  python3 run-tests.py [path/to/exported/config.xml]"""
import copy, csv, hashlib, json, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))
PHP = os.path.join(KIT, "configs", "pfsense", "apply-rules.php")
MAIN = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("KIT_MAIN_CONFIG", "/workspace/pf-configs/main-config.xml"))
fails = []
TMP = tempfile.mkdtemp()


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


class Box:
    """one mock pfSense: state file = XML config, .json = parsed snapshot, .calls = log of mock calls"""
    n = 0

    def __init__(self, init_path):
        Box.n += 1
        self.cfg = os.path.join(TMP, "box%d.xml" % Box.n)
        shutil.copy(init_path, self.cfg + ".init")

    def run(self, args, env=None):
        e = dict(os.environ, KIT_PF_INC=HERE, KIT_MOCK_CFG=self.cfg, KIT_MOCK_INIT=self.cfg + ".init")
        e.update(env or {})
        p = subprocess.run(["php", PHP] + args, env=e, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def json(self):
        return json.load(open(self.cfg + ".json"))

    def calls(self):
        return open(self.cfg + ".calls").read() if os.path.exists(self.cfg + ".calls") else ""


def synthetic():
    p = os.path.join(TMP, "syn.json")
    subprocess.check_call([sys.executable, os.path.join(HERE, "make-initial-config.py"), p])
    return p


def rid(r):
    return re.match(r"\[KIT ([^\]]+)\]", r["descr"]).group(1)


rows = list(csv.DictReader(open(os.path.join(KIT, "configs/pfsense/firewall-rules.csv"))))
ifkey = {"SERVICES": "opt11", "TR_MT": "opt7", "TR_HOME": "opt8", "TR_LAB1": "opt9", "TR_LAB2": "opt10", "MGMT": "opt12", "SYNC": "opt5"}


def expected_ids(iface):
    ids = []
    for r in rows:
        if r["interface"] != iface:
            continue
        if r["id"] == "H4":
            ids += ["H4-udp", "H4-tcp"]
        elif r["proto"] == "TCP/ICMP":
            ids += [r["id"] + "-tcp", r["id"] + "-icmp"]
        else:
            ids.append(r["id"])
    return ids


def check_kit_rules(c, label, others_expected):
    rules = c["filter"]["rule"]
    kit = [r for r in rules if r["descr"].startswith("[KIT ") and r["interface"] != "lan"]
    check(len(kit) == 46, "%s: 46 kit rules (got %d)" % (label, len(kit)))
    counts = {}
    for r in kit:
        counts[r["interface"]] = counts.get(r["interface"], 0) + 1
    check({k: counts.get(v) for k, v in ifkey.items()} ==
          {"SERVICES": 19, "TR_MT": 10, "TR_HOME": 9, "TR_LAB1": 2, "TR_LAB2": 2, "MGMT": 3, "SYNC": 1}, "%s: rule counts per interface" % label)
    for name, key in ifkey.items():
        got = [rid(r) for r in kit if r["interface"] == key]
        check(got == expected_ids(name), "%s: order on %s matches CSV (%s)" % (label, name, " ".join(got)))
    svc = [rid(r) for r in kit if r["interface"] == "opt11"]
    check(svc.index("S12") < svc.index("S11") and max(svc.index(i) for i in ("S13", "S13b-tcp", "S14", "S15-icmp")) < svc.index("S10"), "%s: S12<S11, S13-S15 above S10" % label)
    mt = [rid(r) for r in kit if r["interface"] == "opt7"]
    check(mt.index("M10") < mt.index("M8"), "%s: M10 above M8" % label)
    check(svc[svc.index("S12") + 1] == "S11b" and svc.index("S11b") < svc.index("S10"), "%s: S11b right after S12, above S10" % label)
    trk = [r["tracker"] for r in rules]
    check(len(trk) == len(set(trk)), "%s: trackers unique" % label)
    descrs = [(r["interface"], r["descr"]) for r in rules]
    for d in others_expected:
        check(d in descrs, "%s: kept %s" % (label, d))
    by = {rid(r): r for r in kit}
    check(by["S10"]["type"] == "block" and "log" in by["S10"] and "gateway" not in by["S10"], "%s: S10 block+log, no gateway" % label)
    check("disabled" in by["M5"] and by["M5"]["type"] == "pass", "%s: M5 pass+disabled" % label)
    check(by["S12"]["gateway"] == "GW_HOME" and "gateway" not in by["S1"], "%s: gateway mapping" % label)
    check(by["S13"].get("protocol") is None and by["S13"]["destination"] == {"address": "IOT_NET"}, "%s: S13 proto any / dest alias" % label)
    check(by["S13b-icmp"]["protocol"] == "icmp" and by["S13b-icmp"]["icmptype"] == "echoreq" and "port" not in by["S13b-icmp"]["destination"], "%s: S13b-icmp echoreq no port" % label)
    check(by["S13b-tcp"]["destination"] == {"address": "OT_NET", "port": "S13B_PORTS"}, "%s: S13b-tcp port alias" % label)
    check(by["S14"]["protocol"] == "icmp" and by["S14"]["icmptype"] == "echoreq", "%s: S14 icmp echo" % label)
    check(by["H1"]["protocol"] == "udp" and by["H1"]["destination"]["port"] == "DNS_NTP", "%s: H1 -> udp DNS_NTP" % label)
    check(by["H4-udp"]["destination"]["port"] == "29810" and by["H4-tcp"]["destination"]["port"] == "H4_TCP_PORTS", "%s: H4 split" % label)
    check(by["S11"]["destination"] == {"any": "", "port": "S11_PORTS"} and by["S11"]["protocol"] == "tcp/udp", "%s: S11 dest any + port alias" % label)
    check(by["S9"]["destination"] == {"address": "10.60.0.1", "port": "DNS_NTP"}, "%s: S9 uses DNS_NTP" % label)
    b11 = by.get("S11b", {})
    check(b11.get("type") == "pass" and b11.get("protocol") == "icmp" and b11.get("icmptype") == "echoreq"
          and b11.get("source") == {"address": "10.60.0.40"} and b11.get("destination") == {"any": ""}
          and b11.get("gateway") == "GW_HOME" and "disabled" not in b11, "%s: S11b pass icmp echoreq 10.60.0.40 -> any via GW_HOME, enabled" % label)
    check("disabled" in by["S7"] and by["S7"]["type"] == "pass", "%s: S7 pass but disabled by default" % label)
    check(all(r["ipprotocol"] == "inet" and r["interface"] in ifkey.values() for r in kit), "%s: ipprotocol inet" % label)
    check(all("created" in r and "updated" in r for r in kit), "%s: created/updated present" % label)
    # aliases
    al = {a["name"]: a for a in c["aliases"]["alias"]}
    check(al["PRIVATE_NETS"]["address"] == "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10" and al["PRIVATE_NETS"]["type"] == "network", "%s: PRIVATE_NETS ok" % label)
    check(al["MGMT_TARGETS"]["address"] == "10.99.0.0/24 10.21.0.4/32 10.22.0.2/32", "%s: bare IPs /32 in network alias" % label)
    check(al["ADMIN_HOSTS"]["address"] == " ".join("10.99.0.%d" % i for i in range(100, 110)), "%s: host range expanded like the GUI does" % label)
    check(al["DNS_NTP"]["type"] == "port" and al["DNS_NTP"]["address"] == "53 123", "%s: DNS_NTP" % label)
    check(al["H4_TCP_PORTS"]["address"] == "29811:29817 8043 8044", "%s: port range uses colon" % label)
    check(al["H2_SRC"]["type"] == "network" and al["H2_SRC"]["address"] == "HOME_NETS 10.41.0.4/32", "%s: H2_SRC = alias HOME_NETS + 10.41.0.4/32" % label)
    check(al["H3_SRC"]["type"] == "network" and al["H3_SRC"]["address"] == "HOME_NETS 10.41.0.4/32", "%s: H3_SRC = alias HOME_NETS + 10.41.0.4/32" % label)
    check(al["HOME_NETS"]["type"] == "network" and al["HOME_NETS"]["address"] == "10.40.0.0/24 10.42.0.0/24 10.43.0.0/24 10.44.0.0/24 10.45.0.0/24 10.46.0.0/24", "%s: HOME_NETS lists home VLANs 40,42,43,44,45,46 as /24" % label)
    check(all(re.match(r"^[A-Za-z0-9_]{1,31}$", n) for n in al), "%s: alias names valid" % label)
    check(all(len(a["detail"].split("||")) == len(a["address"].split()) for a in al.values() if a["name"] not in ("MY_OWN",)), "%s: detail has one entry per address" % label)
    names = [a["name"] for a in c["aliases"]["alias"]]
    check(names == sorted(names, key=str.lower) and len(names) == len(set(names)), "%s: aliases sorted + unique" % label)
    used = set()
    for r in kit:
        for k in ("source", "destination"):
            v = r[k].get("address")
            if v and re.match(r"^[A-Za-z_]", v):
                used.add(v)
            if "port" in r[k] and re.match(r"^[A-Za-z_]", r[k]["port"]):
                used.add(r[k]["port"])
    check(used <= set(al), "%s: every alias used by a rule exists (%d)" % (label, len(used)))
    return kit


def strip_vol(c):
    c = copy.deepcopy(c)
    for r in c["filter"]["rule"]:
        for k in ("tracker", "created", "updated"):
            r.pop(k, None)
    for a in c["aliases"]["alias"]:
        a.pop("detail", None)
    c.pop("revision", None)
    return c


# -------------------------------------------------------------- 0. static
src = open(PHP).read()
code = "\n".join(l for l in src.split("\n") if not l.strip().startswith(("*", "/*", "//")))
code = re.sub(r"\"[^\"\n]*\"|'[^'\n]*'", "''", code)          # drop string literals
check(not re.search(r"\$g\b", code), "script code never mentions pfSense's global \\$g")
check(not re.search(r"^(?!\s)[ \t]*\$(?!kit_)\w+\s*=", src, re.M), "no file-level variable assignments (all logic in functions)")

# -------------------------------------------------------------- 1. synthetic fixture
b = Box(synthetic())
rc, out, err = b.run([])
check(rc == 0, "dry run exits 0 " + err)
h = sha(b.cfg)
check("write_config" not in b.calls(), "dry run: write_config not called")
check("DRY RUN" in out and "Rules to add: 46" in out and "Validation:" in out, "dry run prints plan + validation OK")
rc, out, err = b.run([])
check(sha(b.cfg) == h, "dry run does not modify the config")
before = b.json()
rc, out, err = b.run(["apply"])
check(rc == 0, "apply exits 0 " + err)
check("CONFIG RESTORED" not in b.calls(), "apply: config NOT rolled back by the (real-xmlparse) mock")
c1 = b.json()
check("write_config: ISP lab kit: aliases + rules" in b.calls() and "filter_configure" in b.calls(), "write_config + filter_configure called")
kit = check_kit_rules(c1, "synthetic", [("wan", "ISP1 keep me"), ("lan", "SETUP keep me"), ("lan", "[KIT stray on SETUP - must not be touched]"),
                                         ("opt12", "my own MGMT rule"), ("opt7", "hand rule on TR_MT"), ("opt11", "DNS and time")])
descrs = [(r["interface"], r["descr"]) for r in c1["filter"]["rule"]]
for i, d in [("opt5", "pfsync + XMLRPC"), ("opt12", "Admin hosts to everything"), ("opt12", "DNS and time"), ("opt12", "MGMT gets nothing else")]:
    check((i, d) not in descrs, "hand-made duplicate removed: %s / %s" % (i, d))
check(out.count("(hand-made duplicate)") == 4, "removal printed (4 hand-made)")
mg = [r["descr"] for r in c1["filter"]["rule"] if r["interface"] == "opt12"]
check(mg[0] == "my own MGMT rule" and mg[1].startswith("[KIT G1]"), "kit rules appended after existing rules")
al = {a["name"]: a for a in c1["aliases"]["alias"]}
check("MY_OWN" in al, "unrelated alias kept")
check("changed existing: PRIVATE_NETS" in out and "100.64.000" in out, "typo'd PRIVATE_NETS reported and fixed")
other_ok = all(before[k] == c1[k] for k in before if k not in ("filter", "aliases", "revision"))
check(other_ok, "every other config section identical after apply")
rc, out2, err2 = b.run(["apply"])
c2 = b.json()
check(rc == 0 and strip_vol(c1) == strip_vol(c2), "second apply -> identical config (no duplicates)")
check("Existing rules removed: 46" in out2, "second run removed the 46 old kit rules first")

# dns
rc, o, e = b.run(["apply"])
check("unbound" not in b.json() and "forwarding: not requested" in o, "no dns: unbound section not created, forwarding not requested")
rc, o, e = b.run(["dns"])
check(rc == 0 and "unbound" not in b.json() and "turn on forwarding mode" in o and "write_config" not in b.calls().split("filter_configure")[-1], "dns dry run: plans forwarding mode, writes nothing")
rc, o, e = b.run(["apply", "dns"])
c3 = b.json()
acl = c3["unbound"]["acls"]
check(rc == 0 and len(acl) == 1 and acl[0]["aclname"] == "LAB_INTERNAL" and acl[0]["aclid"] == "0" and acl[0]["aclaction"] == "allow" and len(acl[0]["row"]) == 2, "dns: ACL created with aclid")
check("forwarding" in c3["unbound"] and c3["unbound"]["forwarding"] == "" and "<forwarding></forwarding>" in open(b.cfg).read(), "dns: forwarding mode on, stored as <forwarding></forwarding>")
check("services_unbound_configure" in b.calls(), "dns: DNS Resolver reloaded")
check("no DNS server in System > General Setup" in o, "dns: warns when System > General Setup has no DNS server (synthetic fixture)")
rc, o, e = b.run(["apply", "dns"])
c4 = b.json()
check(len(c4["unbound"]["acls"]) == 1 and "unchanged" in o, "dns: idempotent")
check(c4["unbound"] == c3["unbound"] and "forwarding mode already on - unchanged" in o, "dns: forwarding idempotent, reports unchanged")

# fallbacks
b2 = Box(synthetic())
rc, o, e = b2.run(["apply"], {"MOCK_NO_PATHFN": "1", "MOCK_NO_REVFN": "1"})
check(rc == 0 and "global $config fallback" in b2.calls() and "CONFIG RESTORED" not in b2.calls(), "fallback to global $config works")
check(strip_vol(b2.json())["filter"] == strip_vol(c1)["filter"], "fallback result equals normal result")

# aborts
b3 = Box(synthetic())
c = json.load(open(b3.cfg + ".init")); c["interfaces"]["opt11"]["descr"] = "SRV"; json.dump(c, open(b3.cfg + ".init", "w"))
b3.run([])
h = sha(b3.cfg)
rc, o, e = b3.run(["apply"])
check(rc != 0 and "interface 'SERVICES' not found" in e and sha(b3.cfg) == h, "missing interface aborts before changing anything")
b4 = Box(synthetic())
c = json.load(open(b4.cfg + ".init")); c["gateways"]["gateway_group"].pop(); json.dump(c, open(b4.cfg + ".init", "w"))
b4.run([]); h = sha(b4.cfg)
rc, o, e = b4.run(["apply"])
check(rc != 0 and "GW_LAB" in e and sha(b4.cfg) == h, "missing gateway group aborts")

# the v1 failure: pfSense's \$g damaged -> must abort cleanly, config untouched, no write_config call
b5 = Box(synthetic())
b5.run([]); h = sha(b5.cfg)
rc, o, e = b5.run(["apply"], {"MOCK_BREAK_G": "1"})
check(rc == 1 and "xml_rootobj" in e and sha(b5.cfg) == h and "write_config" not in b5.calls() and "CONFIG RESTORED" not in b5.calls(), "damaged $g: validation aborts BEFORE write_config, nothing written")
# a value that cannot survive the XML round trip -> abort
b6 = Box(synthetic())
b6.run([]); h = sha(b6.cfg)
rc, o, e = b6.run(["apply"], {"MOCK_CORRUPT_DUMP": "1"})
check(rc == 1 and "validation of the new config failed" in e and sha(b6.cfg) == h and "write_config" not in b6.calls(), "unparseable XML: validation aborts BEFORE write_config")

# -------------------------------------------------------------- 2. the REAL exported MAIN config
if os.path.exists(MAIN):
    print("\n== real MAIN config:", MAIN)
    rb = Box(MAIN)
    rc, out, err = rb.run([])
    check(rc == 0, "real MAIN: dry run exits 0 " + err[:300])
    check("Validation:" in out, "real MAIN: validation OK in dry run")
    print("\n".join(out.splitlines()[:14]))
    real_before = rb.json()
    h = sha(rb.cfg)
    rc, out, err = rb.run(["apply"])
    check(rc == 0, "real MAIN: apply exits 0 " + err[:300])
    check("CONFIG RESTORED" not in rb.calls(), "real MAIN: NOT rolled back (real xmlparse re-parse OK)")
    rc_, out_, err_ = (0, "", "")
    r1 = rb.json()
    kit = check_kit_rules(r1, "real MAIN", [("lan", "Default allow LAN to any rule"), ("lan", "Default allow LAN IPv6 to any rule")])
    check(len(r1["filter"]["rule"]) == 48, "real MAIN: 2 default LAN rules + 46 kit rules = 48")
    check(all(real_before[k] == r1[k] for k in real_before if k not in ("filter", "aliases", "revision")), "real MAIN: all other sections (interfaces, gateways, vips, nat, hasync, unbound, rrddata ...) identical")
    check("same" in out and "create" in out, "real MAIN: plan distinguishes existing (same) from new aliases")
    check(r1["unbound"] == real_before["unbound"], "real MAIN: untouched unbound ACL without dns")
    rc, out2, err2 = rb.run(["apply"])
    r2 = rb.json()
    check(rc == 0 and strip_vol(r1) == strip_vol(r2), "real MAIN: apply twice -> identical, no duplicates")
    rc, out3, err3 = rb.run(["apply", "dns"])
    r3 = rb.json()
    exp_ub = copy.deepcopy(real_before["unbound"]); exp_ub["forwarding"] = ""
    check(rc == 0 and "already present and identical" in out3, "real MAIN: dns part sees the existing LAB_INTERNAL (aclid 0) and leaves it")
    check(r3["unbound"] == exp_ub and "<forwarding></forwarding>" in open(rb.cfg).read(), "real MAIN: dns adds <forwarding></forwarding>, rest of unbound (dnssec, acls, interfaces ...) identical")
    check("no DNS server in System > General Setup" not in out3, "real MAIN: System > General Setup DNS servers present (no warning)")
    sysdns = r3["system"]["dnsserver"]
    sysdns = sysdns if isinstance(sysdns, list) else [sysdns]
    check("1.1.1.1" in sysdns and "9.9.9.9" in sysdns, "real MAIN: System > General DNS servers include 1.1.1.1 and 9.9.9.9 (%s)" % " ".join(sysdns))
    rc, out4, err4 = rb.run(["apply", "dns"])
    check(rc == 0 and "forwarding mode already on - unchanged" in out4 and rb.json()["unbound"] == r3["unbound"], "real MAIN: dns twice -> forwarding unchanged")
else:
    print("\n(skipped real MAIN config tests: %s not found)" % MAIN)

# -------------------------------------------------------------- 3. offline XML tool (make-pfsense-config.py)
if os.path.exists(MAIN):
    print("\n== make-pfsense-config.py")
    out = os.path.join(TMP, "xml")
    p = subprocess.run([sys.executable, os.path.join(KIT, "tools", "make-pfsense-config.py"), MAIN, "--outdir", out], capture_output=True, text=True)
    check(p.returncode == 0, "make-pfsense-config.py runs " + p.stderr[-200:])
    for f in ("pf-main-with-rules.xml", "pf-backup.xml"):
        q = subprocess.run(["php", os.path.join(HERE, "check-xml.php"), os.path.join(out, f)], capture_output=True, text=True)
        check("byte for byte" in q.stdout, "%s: real pfSense parse + dump == file (%s)" % (f, q.stdout.strip()[:80]))
    bt = open(os.path.join(out, "pf-backup.xml")).read()
    check("<hostname>pf-backup</hostname>" in bt and bt.count("<advskew>100</advskew>") == 11 and "<pfsyncpeerip>10.100.0.1</pfsyncpeerip>" in bt and "192.168.11.4" in bt, "pf-backup.xml has the BACKUP values")
    check("rrddata" not in bt and "dhcpddata" not in bt, "pf-backup.xml carries no MAIN state data")
    # tool output == script output (parsed rules + aliases)
    q = subprocess.run(["php", os.path.join(HERE, "check-xml.php"), os.path.join(out, "pf-main-with-rules.xml"), rb.cfg], capture_output=True, text=True)
    check("filter rules equal: YES" in q.stdout and "aliases equal: YES" in q.stdout, "offline XML == what apply-rules.php writes (rules + aliases)")

# -------------------------------------------------------------- 4. HOME config tool (make-pfsense-home.py)
HOME = os.environ.get("KIT_HOME_CONFIG", "/workspace/pf-configs/home-config.xml")
if os.path.exists(HOME):
    print("\n== make-pfsense-home.py")
    out = os.path.join(TMP, "home")
    p = subprocess.run([sys.executable, os.path.join(KIT, "tools", "make-pfsense-home.py"), HOME, "--outdir", out], capture_output=True, text=True)
    check(p.returncode == 0, "make-pfsense-home.py runs " + p.stderr[-200:])
    f = os.path.join(out, "pf-home-with-rules.xml")
    q = subprocess.run(["php", os.path.join(HERE, "check-xml.php"), f], capture_output=True, text=True)
    check("byte for byte" in q.stdout, "pf-home-with-rules.xml: real pfSense parse + dump == file")
    import xml.etree.ElementTree as ET
    hr = ET.parse(f).getroot()
    cnt = {}
    keys = {i.tag: i.findtext("descr") for i in hr.find("interfaces")}
    for x in hr.findall("filter/rule")[2:]:
        cnt[keys[x.findtext("interface")]] = cnt.get(keys[x.findtext("interface")], 0) + 1
    check(cnt == {"TRUSTED": 6, "IOT": 4, "AUTOMATION": 5, "GUEST": 3, "CCTV": 2, "POE_LAN": 6, "WAN": 11}, "home: rule counts per interface %s" % cnt)
    names = {x.findtext("name") for x in hr.findall("aliases/alias")}
    check({"PRIVATE_NETS", "HA_IP", "OMADA_IP", "MON_IPS", "HOME_WATCH", "LAB_NETS", "DNS_NTP"} <= names, "home: doc aliases present")
    check(len([e for e in hr.find("dhcpd") if e.find("enable") is not None]) == 6, "home: DHCP enabled on 6 interfaces")
    check(hr.findtext("sysctl/item/tunable") == "net.link.lagg.failover_rx_all" and hr.findtext("interfaces/lan/ipaddr") == "172.31.254.41", "home: sysctl tunable and SETUP IP untouched")

# -------------------------------------------------------------- 5. kit-sysopts.php (State Killing on Gateway Failure, DNS forwarding)
SYS = os.path.join(KIT, "configs", "pfsense", "kit-sysopts.php")


def sysopts(box, mode):
    e = dict(os.environ, KIT_PF_INC=HERE, KIT_MOCK_CFG=box.cfg, KIT_MOCK_INIT=box.cfg + ".init")
    p = subprocess.run(["php", SYS, mode], env=e, capture_output=True, text=True)
    kv = dict(l.split("=", 1) for l in p.stdout.splitlines() if "=" in l)
    return p.returncode, kv, p.stderr


if os.path.exists(MAIN):
    print("\n== kit-sysopts.php on the real MAIN export")
    sb = Box(MAIN)
    rc, kv, err = sysopts(sb, "check")
    check(rc == 0 and kv["gw_down_kill_states"] == "unset" and kv["rule_S11b"] == "missing", "sysopts check: fresh export has no kill-states setting, no S11b " + err[:200])
    sb.run(["apply", "dns"])
    rc, kv, err = sysopts(sb, "check")
    check(kv["rule_S11b"] == "present" and kv["rule_S7"] == "disabled" and kv["kit_rules"] == "46" and kv["dns_forwarding"] == "on", "sysopts check: after apply-rules apply dns: S11b present, S7 disabled, 46 rules, forwarding on")
    check(kv.get("home_nets_alias") == "ok" and kv.get("h2_src") == "ok" and kv.get("h3_src") == "ok", "sysopts check: after apply-rules: HOME_NETS alias ok, H2_SRC/H3_SRC = HOME_NETS + 10.41.0.4/32 (%s)" % {k: kv.get(k) for k in ("home_nets_alias", "h2_src", "h3_src")})
    # simulate the pre-fix state: H2_SRC / H3_SRC back to the old /22 pair, HOME_NETS removed
    import xml.etree.ElementTree as ET
    t = ET.parse(sb.cfg); root = t.getroot()
    al = root.find("aliases")
    for a in list(al.findall("alias")):
        n = a.findtext("name")
        if n == "HOME_NETS":
            al.remove(a)
        elif n in ("H2_SRC", "H3_SRC"):
            a.find("address").text = "10.40.0.0/22 10.44.0.0/22 10.41.0.4/32"
    t.write(sb.cfg)
    rc, kv, err = sysopts(sb, "check")
    check(kv.get("home_nets_alias") == "missing" and kv.get("h2_src") == "old" and kv.get("h3_src") == "old", "sysopts check: pre-fix /22 state detected (%s)" % {k: kv.get(k) for k in ("home_nets_alias", "h2_src", "h3_src")})
    sb.run(["apply"])
    rc, kv, err = sysopts(sb, "check")
    check(kv.get("home_nets_alias") == "ok" and kv.get("h2_src") == "ok" and kv.get("h3_src") == "ok", "apply-rules apply: fixes the pre-fix /22 state (HOME_NETS created, H2_SRC/H3_SRC updated)")
    sb2 = Box(MAIN)                      # BACKUP-like: rules arrive by sync, nothing else set
    rc, kv, err = sysopts(sb2, "apply")
    check(rc == 0 and kv.get("changed") == "gw_down_kill_states=down,dns_forwarding=on", "sysopts apply: sets both " + err[:200])
    c2 = sb2.json()
    check(c2["system"]["gw_down_kill_states"] == "down", "sysopts apply: <system><gw_down_kill_states>down")
    check("forwarding" in c2["unbound"], "sysopts apply: <unbound><forwarding/>")
    check("CONFIG RESTORED" not in sb2.calls(), "sysopts apply: not rolled back by the real XML re-parse")
    bb = Box(MAIN)
    sysopts(bb, "check")
    base = bb.json()
    check(all(base[k] == c2[k] for k in base if k not in ("system", "unbound", "revision")), "sysopts apply: every other section identical")
    check(all(base["system"][k] == c2["system"][k] for k in base["system"]), "sysopts apply: other <system> keys identical")
    rc, kv, err = sysopts(sb2, "apply")
    check(kv.get("changed") == "none", "sysopts apply: second run changes nothing (idempotent)")
    # S7 enabled by hand -> apply disables it, apply-sys does not touch rules; hand-made S11b still counts as present
    sb3 = Box(MAIN)
    sb3.run(["apply", "dns"])
    x = open(sb3.cfg).read()
    i = x.index("[KIT S7]")
    a = x.rfind("<rule>", 0, i)
    b = x.index("</rule>", i)
    blk = x[a:b]
    check("<disabled></disabled>" in blk, "sysopts fixture: S7 starts disabled")
    blk2 = blk.replace("<disabled></disabled>", "").replace("[KIT S7]", "hand S7")
    x = x[:a] + blk2 + x[b:]
    j = x.index("[KIT S11b]")
    x = x[:j] + "hand S11b" + x[j + len("[KIT S11b]"):]
    open(sb3.cfg, "w").write(x)
    rc, kv, err = sysopts(sb3, "check")
    check(kv["rule_S7"] == "enabled" and kv["rule_S11b"] == "present", "sysopts check: hand-enabled S7 found, hand-made S11b recognised " + str(kv))
    rc, kv, err = sysopts(sb3, "apply-sys")
    check(kv["rule_S7"] == "enabled" and kv["gw_down_kill_states"] == "down", "sysopts apply-sys: sets system options, leaves rules alone")
    rc, kv, err = sysopts(sb3, "apply")
    check(rc == 0 and kv["rule_S7"] == "disabled" and "rule_S7=disabled" in kv.get("changed", ""), "sysopts apply: disables the enabled S7 " + err[:200])
    check("CONFIG RESTORED" not in sb3.calls(), "sysopts apply (S7): not rolled back")
    check(len(sb3.json()["filter"]["rule"]) == 48, "sysopts apply (S7): rule count unchanged (48)")

shutil.rmtree(TMP)
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
