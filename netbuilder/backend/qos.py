"""QoS tab: current QoS state read from the kit, optimizer hints (rules with a why), and the bufferbloat grade.
Read-only. The plans live in netbuilder/scenarios/qos-*.yaml.
"""
import os
import re
import statistics

# Waveform-style bufferbloat grades by added latency under load (ms). APPROXIMATE: Waveform's method differs.
GRADES = [(5, "A+"), (30, "A"), (60, "B"), (200, "C"), (400, "D")]


def grade(added_ms):
    """Added latency under load (ms) -> A+ <5, A <30, B <60, C <200, D <400, F otherwise."""
    if added_ms is None:
        return "?"
    a = max(0.0, float(added_ms))
    for limit, g in GRADES:
        if a < limit:
            return g
    return "F"


def added_latency(idle_ms, loaded_ms):
    """Median loaded RTT minus median idle RTT, plus the p95 view. Lost samples are simply absent."""
    idle = [float(x) for x in idle_ms if x is not None]
    load = [float(x) for x in loaded_ms if x is not None]
    if not idle or not load:
        return None
    base = statistics.median(idle)
    med = statistics.median(load)
    s = sorted(load)
    p95 = s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]
    return dict(idle_median=round(base, 2), loaded_median=round(med, 2), loaded_p95=round(p95, 2),
                added_median=round(med - base, 2), added_p95=round(p95 - base, 2), grade=grade(med - base), grade_p95=grade(p95 - base))


def parse_ping(text):
    return [float(m.group(1)) for m in re.finditer(r"time[=<]([\d.]+)\s*ms", text or "")]


def parse_rate(s):
    """'20M/50M' -> (up_mbit, down_mbit) from the subscriber's view (MikroTik rx/tx = upload/download)."""
    m = re.match(r"^\s*([\d.]+)([kKmMgG]?)/([\d.]+)([kKmMgG]?)", s or "")
    if not m:
        return None
    f = {"k": 0.001, "m": 1.0, "g": 1000.0}
    conv = lambda v, u: float(v) * f[u.lower()] if u else float(v) / 1e6
    return conv(m.group(1), m.group(2)), conv(m.group(3), m.group(4))


def kit_state(model):
    """Facts about QoS that the kit configures today (read from the kit files)."""
    c = model.c
    kd = model.kit_dir

    def rd(rel):
        p = os.path.join(kd, rel)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    auth = rd("configs/freeradius/authorize.tpl")
    rsc = rd("configs/mikrotik/bng-lab.rsc.tpl")
    isp = rd("configs/isp-sim/setup-isp.sh")
    vy = rd("configs/vyos/lab-router.vbash.tpl")
    pfmd = rd("configs/pfsense/01-edge-MAIN-steps.md") + rd("configs/pfsense/03-home-steps.md")
    m = re.search(r"ISP_SHAPE_MBIT=\(([^)]*)\)", rd("lab.conf"))
    mbit = [int(x) for x in re.findall(r"\d+", m.group(1) if m else "100 60 40 20 20")]
    rates = re.findall(r'Mikrotik-Rate-Limit\s*=\s*"([^"]+)"', auth)
    tbf = re.search(r"tbf rate \S+ burst (\S+) latency (\S+)", isp)
    return dict(
        isp_mbit=mbit[:5], isp_shape=c.get("ISP_SHAPE", "0") == "1",
        isp_qdisc=("tbf burst %s latency %s on eth1 (toward pfSense = download)" % (tbf.group(1), tbf.group(2))) if tbf else None,
        isp_netem="netem" in isp,
        pf_limiters=bool(re.search(r"(?i)limiter|fq.?codel|dummynet", pfmd)),
        pf_shaper=bool(re.search(r"(?i)traffic shaper|altq", pfmd)),
        gw_groups=re.findall(r"\*\*(GW_[A-Z]+)\*\*: ([^\n]+)", pfmd),
        mt_queues=bool(re.search(r"(?m)^/queue", rsc)),
        mt_profile_rate=bool(re.search(r"/ppp profile add[^\n]*rate-limit=", rsc)),
        mt_profile=(re.search(r"/ppp profile add name=(\S+)", rsc).group(1) if re.search(r"/ppp profile add name=(\S+)", rsc) else None),
        radius_rates=rates, radius_burst=any(len(r.split()) > 1 for r in rates),
        sub_count=int(c.get("BNG_PPPOE_SESSIONS", "200")) + 1, ipoe_count=int(c.get("BNG_IPOE_SESSIONS", "100")),
        vyos_qos=bool(re.search(r"(?m)^set (qos|traffic-policy)", vy)),
        dscp=bool(re.search(r"(?i)dscp|diffserv", pfmd + rsc + vy)),
        zone_fair_share=False, libreqos=False, librenms="librenms" in model.services)


def state_rows(f):
    R = []

    def add(dev, item, exists, detail, src):
        R.append(dict(device=dev, item=item, exists=bool(exists), detail=detail, source=src))
    add("edge pfSense", "Gateway groups (failover / load share)", f["gw_groups"], "; ".join("%s: %s" % g for g in f["gw_groups"]) or "none", "configs/pfsense/01-edge-MAIN-steps.md step 17")
    add("edge pfSense", "Limiters (dummynet + FQ-CoDel)", f["pf_limiters"], "none: the queue under load is the ISP modem's buffer", "01-edge-MAIN-steps.md")
    add("edge pfSense", "Traffic shaper (ALTQ) / DSCP marking", f["pf_shaper"] or f["dscp"], "none", "01-edge-MAIN-steps.md")
    add("home pfSense", "Limiters / shaper", False, "none (home VLANs share GW_HOME with SERVICES)", "03-home-steps.md")
    add("MikroTik BNG", "PPP profile %s rate-limit" % (f["mt_profile"] or ""), f["mt_profile_rate"], "no rate-limit: sessions without a RADIUS rate (localtest@lab) are unlimited", "configs/mikrotik/bng-lab.rsc.tpl")
    add("MikroTik BNG", "Queues (simple / queue tree / CAKE)", f["mt_queues"], "only the dynamic simple queues RADIUS creates per session (FIFO inside)", "bng-lab.rsc.tpl")
    add("FreeRADIUS", "Mikrotik-Rate-Limit reply", f["radius_rates"], ", ".join(f["radius_rates"]) + (" with burst" if f["radius_burst"] else " (up/down, no burst)"), "configs/freeradius/authorize.tpl")
    add("ISP simulators", "tc shaping per ISP", f["isp_shape"], "ISP_SHAPE=%d; rates %s Mbit; %s" % (1 if f["isp_shape"] else 0, "/".join(map(str, f["isp_mbit"])), f["isp_qdisc"] or "no qdisc"), "configs/isp-sim/setup-isp.sh, lab.conf")
    add("ISP simulators", "netem loss / delay injection", f["isp_netem"], "isp-ctl loss N | latency MS | clear", "setup-isp.sh")
    add("VyOS", "QoS / traffic-policy", f["vyos_qos"], "none", "configs/vyos/lab-router.vbash.tpl")
    if f.get("libreqos_inline"):
        lq_detail = "inline on TR_MT (MikroTik ether1 is on labqos). Bypass: bash ./scripts/all-in-one.sh libreqos off"
    elif f.get("libreqos"):
        lq_detail = "VM 9034 exists and the direct link is in place. Insert: bash ./scripts/all-in-one.sh libreqos"
    else:
        lq_detail = "not installed. bash ./scripts/all-in-one.sh libreqos"
    if f.get("librenms"):
        ln_detail = "CT 9632 is installed (10.60.0.32). Reconcile: bash ./scripts/all-in-one.sh librenms"
    else:
        ln_detail = "not installed. bash ./scripts/all-in-one.sh librenms"
    add("LibreQoS", "Per-subscriber CAKE (inline bridge VM 9034)", f.get("libreqos") or f.get("libreqos_inline"), lq_detail, "scripts/09-libreqos.sh")
    add("LibreNMS", "Monitoring + alerts (CT 9632)", f.get("librenms"), ln_detail, "scripts/08-librenms.sh")
    return R


def hints(f):
    """Optimizer hints: list of dict(id, level, text, why). Pure function of the facts (unit-tested)."""
    H = []

    def h(i, lvl, t, w):
        H.append(dict(id=i, level=lvl, text=t, why=w))
    if not f.get("pf_limiters") and not f.get("libreqos"):
        for n, mb in enumerate(f.get("isp_mbit", []), 1):
            h("no_wan_shaper_isp%d" % n, "high", "No shaper on WAN ISP%d (%s Mbit): expect bufferbloat" % (n, mb),
              "When the link is full, packets wait in the modem's big buffer and latency jumps by hundreds of ms. Shaping at 90-95%% (about %d Mbit) moves the queue into pfSense, where FQ-CoDel keeps it short." % int(mb * 0.92))
    cap = sum(f.get("isp_mbit", [])[:3])  # GW_SUBS = ISP1-3
    if f.get("radius_rates") and cap:
        dn = max((parse_rate(r) or (0, 0))[1] for r in f["radius_rates"])
        total = dn * (f.get("sub_count", 0) + f.get("ipoe_count", 0))
        ratio = total / cap
        lvl = "high" if ratio > 50 else "warn" if ratio > 20 else "info"
        h("oversubscription", lvl, "Subscriber plans sum to %d Mbit down vs %d Mbit on GW_SUBS (ISP1-3): %.0f:1 oversubscription" % (total, cap, ratio),
          "Some contention is normal (residential 20:1 to 50:1). Above that, or without per-subscriber fair queuing, the busiest users take the uplink at peak. Per-subscriber CAKE (LibreQoS) shares it fairly.")
    if not f.get("zone_fair_share"):
        h("no_zone_fair_share", "warn", "No fair share between zones (home, lab, services, guest)",
          "GW_HOME carries home and SERVICES together: one big download starves the panel and RADIUS traffic. Weighted limiters with a guaranteed minimum per zone keep each usable.")
    if f.get("radius_rates") and not f.get("radius_burst"):
        h("no_burst", "info", "RADIUS rate limits have no burst (%s)" % ", ".join(f["radius_rates"]),
          "A short burst (e.g. 25M/60M for 8 s) makes pages load faster without raising the sustained plan.")
    if not f.get("mt_profile_rate"):
        h("profile_no_rate", "warn", "PPP profile %s has no rate-limit fallback" % (f.get("mt_profile") or "?"),
          "If RADIUS leaves the attribute out (or the local fallback user logs in) the session is unlimited.")
    if not f.get("isp_shape"):
        h("isp_sim_unshaped", "warn", "The ISP simulators are not rate-limited (ISP_SHAPE=0): lab tests cannot show bufferbloat",
          "Without a bottleneck the queue never fills. Set ISP_SHAPE=1 and rerun 05-configure-base.sh isp to model the real line speeds.")
    elif f.get("isp_qdisc") and "latency 50ms" in f["isp_qdisc"]:
        h("isp_sim_buffer", "info", "The ISP sims shape with tbf latency 50ms: a deliberately bloated 'modem' buffer",
          "Good for testing: your shaper has to keep the added latency under 5 ms (A+) in spite of it.")
    if not f.get("dscp"):
        h("no_dscp", "info", "No DSCP priority classes (voice/DNS/ICMP, video/games, bulk)",
          "With CAKE diffserv4 or priority queues, latency-sensitive packets skip the bulk queue under load.")
    return H


def grade_table():
    return [dict(grade=g, below_ms=lim) for lim, g in GRADES] + [dict(grade="F", below_ms=None)]
