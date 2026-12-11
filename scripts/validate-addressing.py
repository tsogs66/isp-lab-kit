#!/usr/bin/env python3
"""Checks that the lab kit uses exactly the production addressing from reference/ipplan.py.
  1. Re-runs ipplan.py's own checks (overlaps, DHCP ranges, routes).
  2. Every production-range address found in lab.conf / configs / scripts must sit inside a
     planned subnet, use the planned prefix length, and not hit a network/broadcast address.
  3. Named lab values (lab.conf variables) must equal the planned device IPs.
  4. VLAN IDs used on the simulated switches must exist in the plan.
Exit code 0 = all good."""
import ipaddress as ip, json, os, re, subprocess, sys
KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ref = os.path.join(KIT, "reference")
errs, notes = [], []

r = subprocess.run([sys.executable, "ipplan.py"], cwd=ref, capture_output=True, text=True)
print(r.stdout.strip())
if r.returncode != 0: errs.append("ipplan.py self-check failed: " + r.stdout.strip())
plan = json.load(open(os.path.join(ref, "ipplan.json")))
V = {v["id"]: v for v in plan["V"]}
nets = {v["id"]: ip.ip_network(v["sub"]) for v in plan["V"]}
dev = {}
for d in plan["D"]: dev.setdefault(d["ip"], []).append(d["dev"] + " / " + d["ifc"])
LABONLY = [ip.ip_network("172.31.254.0/24"), ip.ip_network("172.31.255.0/24")]
PROD = [ip.ip_network("10.0.0.0/8"), ip.ip_network("100.64.0.0/10")] + [ip.ip_network("192.168.%d.0/24" % x) for x in range(11, 16)]
ALLOWED_AGG = {"10.0.0.0/8", "100.64.0.0/10", "10.44.0.0/23", "10.0.0.1",
               "10.0.0.0", "100.64.0.0"}  # aliases / summaries used in rules; bare 10.0.0.0 / 100.64.0.0 = DNS ACL rows written as ['network', 'mask'] in apply-rules.php.tpl

# ---- 3. lab.conf named values
conf = open(os.path.join(KIT, "lab.conf")).read()
cv = dict(re.findall(r'^\s*([A-Z0-9_]+)="?([0-9./]+)"?', conf, re.M))
cv.update(dict(re.findall(r';\s*([A-Z0-9_]+)="([0-9./]+)"', conf)))
expect = {
 "MT_UPLINK_IP": ("MikroTik", "10.21.0.4"), "TR_MT_VIP": ("CARP VIP TR_MT", "10.21.0.1"),
 "MT_OLT_IP": ("MikroTik ether5", "10.22.0.1"), "OLT_IP": ("WK-OLT-8PE", "10.22.0.2"),
 "MT_ONU_GW": ("MikroTik vlan23", "10.23.0.1"), "MT_IPOE_GW": ("MikroTik vlan30", "100.64.128.1"),
 "MT_PPPOE_LOCAL": ("MikroTik PPPoE local", "100.64.0.1"), "HOME_UPLINK_IP": ("home pfSense uplink", "10.41.0.4"),
 "TR_HOME_VIP": ("CARP VIP TR_HOME", "10.41.0.1"), "LAB_WAN1_IP": ("ER7206 WAN1", "10.51.0.4"),
 "LAB_WAN2_IP": ("ER7206 WAN2", "10.52.0.4"), "LAB_GW1": ("CARP VIP TR_LAB1", "10.51.0.1"),
 "LAB_GW2": ("CARP VIP TR_LAB2", "10.52.0.1"), "LAB_LAN_GW": ("ER7206 LAN", "10.50.0.1"),
 "SVC_GW": ("CARP VIP SERVICES", "10.60.0.1"), "MGMT_GW": ("CARP VIP MGMT", "10.99.0.1"),
 "IP_ADMIN": ("OOB admin laptop", "10.99.0.100"),
}
for ct, name, octet in plan["CT"]:
    key = {"cloudflared-1": "IP_CLOUDFLARED", "librenms": "IP_LIBRENMS", "freeradius": "IP_RADIUS", "smokeping": "IP_SMOKEPING",
           "uptime-kuma": "IP_KUMA", "isp-panel": "IP_PANEL", "genieacs": "IP_GENIEACS"}.get(name)
    if key: expect[key] = ("CT %s %s" % (ct, name), "10.60.0.%d" % octet)
for k, (what, want) in expect.items():
    have = cv.get(k)
    if have is None: errs.append("lab.conf: %s missing" % k)
    elif have != want: errs.append("lab.conf: %s=%s but plan says %s (%s)" % (k, have, want, what))
    elif want not in dev and not want.startswith("100.64.0.1"):
        notes.append("%s=%s ok (not a device row in ipplan, checked against subnet)" % (k, have))
print("lab.conf named values checked:", len(expect))

# ---- 2. scan every text file
pat = re.compile(r'(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(/\d{1,2})?(?![\d.])')
scanned = 0
for root, _, files in os.walk(KIT):
    if "/reference" in root or "/docs" in root or "/.git" in root: continue
    if "/netbuilder" in root: continue   
    for f in files:
        if not re.search(r'\.(sh|conf|tpl|rsc|csv|md|txt|py|json|env)$|Targets$', f) or f == "validate-addressing.py": continue
        p = os.path.join(root, f); rel = os.path.relpath(p, KIT)
        for ln, line in enumerate(open(p, errors="ignore"), 1):
            for a, pre in pat.findall(line):
                try: addr = ip.ip_address(a)
                except ValueError: continue
                scanned += 1
                if any(addr in n for n in LABONLY): continue
                if not any(addr in n for n in PROD): continue
                txt = a + (pre or "")
                if txt in ALLOWED_AGG: continue
                home = [vid for vid, n in nets.items() if addr in n]
                if not home:
                    # summaries such as 100.64.0.0/17 that equal a planned subnet are fine
                    errs.append("%s:%d %s is in a production range but in no planned subnet" % (rel, ln, txt)); continue
                n = nets[home[0]]
                if pre == "/32": pre = ""                       # host route / address-list entry
                if pre:
                    plen = int(pre[1:])
                    if ip.ip_network(txt, strict=False) == n: continue          # the subnet itself
                    if addr == n.network_address and plen < n.prefixlen: continue  # a summary
                    if plen != n.prefixlen and addr != n.network_address:
                        errs.append("%s:%d %s: prefix /%d but VLAN %s is %s" % (rel, ln, txt, plen, home[0], n))
                if addr == n.network_address and not pre and n.prefixlen < 31:
                    continue  # network written without prefix (e.g. routes in tables) is allowed
                if n.prefixlen < 31 and addr == n.broadcast_address:
                    errs.append("%s:%d %s is the broadcast address of %s" % (rel, ln, txt, n))
print("addresses scanned in kit files:", scanned)

# ---- 4. VLANs on the simulated switches / VM NICs
used = set(re.findall(r'tag=(\d+)', open(os.path.join(KIT, "scripts/lib/common.sh")).read() + open(os.path.join(KIT, "scripts/04-create-cts.sh")).read()))
for k in ("TRUNK_PF", "TRUNK_PVE", "TRUNK_HOME"):
    used |= set(re.split(r'[;,]', re.search(k + r'="([^"]+)"', conf).group(1)))
for t in ("20", "23", "30"): used.add(t)   # tagged by the MikroTik / subsim on the PON trunk
for t in ("22", "42", "50"): used.add(t)   # untagged segments: labolt, labcctv, lablan
for vid in sorted(used, key=int):
    if vid not in V: errs.append("VLAN %s is used in the lab but not in the plan" % vid)
print("VLAN IDs used in the lab:", ", ".join(sorted(used, key=int)))

# DHCP ranges in configs match the plan
rsc = open(os.path.join(KIT, "configs/mikrotik/bng-lab.rsc.tpl")).read()
for vid, rng in (("20", "100.64.0.2-100.64.127.254"), ("30", "100.64.128.10-100.64.191.254"), ("23", "10.23.0.10-10.23.15.250")):
    lo, hi = V[vid]["dhcp"]
    if rng != lo + "-" + hi: errs.append("plan DHCP for VLAN %s is %s-%s" % (vid, lo, hi))
    if rng not in rsc: errs.append("MikroTik rsc does not contain pool %s (VLAN %s)" % (rng, vid))
vy = open(os.path.join(KIT, "configs/vyos/lab-router.vbash.tpl")).read()
lo, hi = V["50"]["dhcp"]
if "start '%s'" % lo not in vy or "stop '%s'" % hi not in vy: errs.append("VyOS DHCP range differs from plan VLAN 50")

print()
if errs:
    print("ERRORS (%d):" % len(errs)); [print("  -", e) for e in errs]; sys.exit(1)
print("OK: lab addressing matches ipplan.py")
