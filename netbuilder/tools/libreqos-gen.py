#!/usr/bin/env python3
"""Generate LibreQoS ShapedDevices.csv and network.json from the kit's subscriber list (STUB for part 1).

Source of truth:
  configs/freeradius/authorize.tpl: users sub<N>@lab (^sub[0-9]+@lab$, N = 1..BNG_PPPOE_SESSIONS) and
  PPPOE_TEST_USER (linuxsub1@lab), each with Mikrotik-Rate-Limit "up/down".
IPs: PPPoE addresses are dynamic. Pass --active FILE with the output of
     ssh admin@172.31.254.4 '/ppp active print terse without-paging'
to use the real ones. Without it the addresses are ASSUMED sequential from the pool start (100.64.0.2) and every
row says "assumed IP" (fine for a dry run, not for real shaping; production: give each user a Framed-IP-Address).
Usage: python3 netbuilder/tools/libreqos-gen.py --kit /root/lab --out /tmp/lqos [--active ppp-active.txt]
"""
import argparse, csv, io, ipaddress, json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
from qos import parse_rate  # noqa: E402

HEADER = ["Circuit ID", "Circuit Name", "Device ID", "Device Name", "Parent Node", "MAC", "IPv4", "IPv6",
          "Download Min Mbps", "Upload Min Mbps", "Download Max Mbps", "Upload Max Mbps", "Comment"]


def user_rates(authorize_text):
    """-> {'DEFAULT': (up, down), '@@PPPOE_TEST_USER@@': (up, down), ...} in file order."""
    out, cur = {}, None
    for line in authorize_text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            cur = line.split()[0]
        m = re.search(r'Mikrotik-Rate-Limit\s*=\s*"([^"]+)"', line)
        if m and cur:
            out[cur] = parse_rate(m.group(1))
    return out


def subscribers(conf, authorize_text):
    r = user_rates(authorize_text)
    default = r.get("DEFAULT") or (20.0, 50.0)
    test = next((v for k, v in r.items() if k != "DEFAULT"), default)
    n = int(conf.get("BNG_PPPOE_SESSIONS", "200"))
    subs = [("sub%d@lab" % i, default[0], default[1]) for i in range(1, n + 1)]
    subs.append((conf.get("PPPOE_TEST_USER", "linuxsub1@lab"), test[0], test[1]))
    return subs


def parse_active(text):
    """RouterOS '/ppp active print terse' -> {name: address}"""
    m = {}
    for line in (text or "").splitlines():
        nm, ad = re.search(r'\bname="?([^"\s]+)', line), re.search(r"\baddress=(\d+\.\d+\.\d+\.\d+)", line)
        if nm and ad:
            m[nm.group(1)] = ad.group(1)
    return m


def build(conf, authorize_text, active_text=None, isp_mbit=(100, 60, 40, 20, 20), parent="BNG-MT", min_ratio=0.1, headroom=0.93,
         max_devices=None, down_mbps=None, up_mbps=None):
    subs = subscribers(conf, authorize_text)
    # BNG Blaster can be ~200k sessions. Cap the CSV (the test user stays on the last row).
    if max_devices is not None:
        max_devices = int(max_devices)
        if max_devices < 1:
            subs = []
        elif len(subs) > max_devices:
            test = subs[-1]
            subs = subs[:max(0, max_devices - 1)] + [test]
    act = parse_active(active_text) if active_text else {}
    pool = ipaddress.ip_address("100.64.0.2")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    for i, (u, up, dn) in enumerate(subs):
        ip = act.get(u) or str(pool + i)
        w.writerow([u, u, "dev-" + u.split("@")[0], u, parent, "", ip, "", max(1, round(dn * min_ratio, 2)), max(1, round(up * min_ratio, 2)),
                    round(dn, 2), round(up, 2), "from /ppp active" if u in act else "assumed IP (refresh from /ppp active)"])
    auto = int(sum(isp_mbit[:3]) * headroom)  # GW_SUBS = ISP1-3, shaped at ~93%
    cap_down = int(down_mbps) if down_mbps else auto
    cap_up = int(up_mbps) if up_mbps else cap_down
    network = {parent: {"downloadBandwidthMbps": cap_down, "uploadBandwidthMbps": cap_up, "type": "site",
                        "children": {"OLT-1": {"downloadBandwidthMbps": cap_down, "uploadBandwidthMbps": cap_up, "type": "ap"}}}}
    return buf.getvalue(), network


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit", default=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    ap.add_argument("--out", default="/tmp/lqos")
    ap.add_argument("--active")
    ap.add_argument("--max-devices", type=int, default=None, help="cap circuits (BNG Blaster can be ~200k sessions)")
    ap.add_argument("--down-mbps", type=int, default=None)
    ap.add_argument("--up-mbps", type=int, default=None)
    a = ap.parse_args()
    from labmodel import load_conf
    conf = load_conf(a.kit)
    m = re.search(r"ISP_SHAPE_MBIT=\(([^)]*)\)", open(os.path.join(a.kit, "lab.conf")).read())
    mbit = [int(x) for x in re.findall(r"\d+", m.group(1))] if m else [100, 60, 40, 20, 20]
    cap = a.max_devices
    if cap is None and conf.get("LQOS_MAX_DEVICES"):
        cap = int(conf["LQOS_MAX_DEVICES"])
    down = a.down_mbps or (int(conf["LQOS_DOWN_MBPS"]) if conf.get("LQOS_DOWN_MBPS") else None)
    up = a.up_mbps or (int(conf["LQOS_UP_MBPS"]) if conf.get("LQOS_UP_MBPS") else None)
    csvtext, net = build(conf, open(os.path.join(a.kit, "configs/freeradius/authorize.tpl")).read(),
                         open(a.active).read() if a.active else None, mbit, max_devices=cap, down_mbps=down, up_mbps=up)
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "ShapedDevices.csv"), "w").write(csvtext)
    json.dump(net, open(os.path.join(a.out, "network.json"), "w"), indent=2)
    print("wrote %s/ShapedDevices.csv (%d circuits) and network.json" % (a.out, csvtext.count("\n") - 1))


if __name__ == "__main__":
    main()
