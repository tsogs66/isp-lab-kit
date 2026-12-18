"""topolab command line."""
from __future__ import annotations

import argparse
import json
import sys

import yaml

from . import __version__
from .checks import validate
from .export import dump_containerlab, to_mermaid
from .importers import from_cml, from_containerlab, from_netbox, vlans_from_ipplan
from .loader import TopologyError, from_dict, load
from .model import json_schema
from .net import Net
from .reach import blast, run_scenarios
from . import runtime, proxmox
from .stp import run_stp


def _load(args):
    try:
        return Net(load(args.file))
    except TopologyError as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(2)


def cmd_validate(a) -> int:
    net = _load(a)
    ignore = set(a.ignore or [])
    diags = [d for d in validate(net.t) if d.code not in ignore]
    if a.json:
        print(json.dumps([d.as_dict() for d in diags], indent=2))
    else:
        shown = [d for d in diags if d.level != "info" or a.verbose]
        if a.group:
            area = lambda d: d.code.split("-")[0]
            for g in sorted({area(d) for d in shown}):
                part = [d for d in shown if area(d) == g]
                print(f"== {g} ({len(part)})")
                for d in part:
                    print("  " + str(d))
        else:
            for d in shown:
                print(d)
        e = sum(d.level == "error" for d in diags)
        w = sum(d.level == "warning" for d in diags)
        print(f"{len(net.nodes)} nodes, {len(net.links)} links: {e} error(s), {w} warning(s)"
              + ("" if a.verbose else f", {sum(d.level == 'info' for d in diags)} info (use -v)")
              + (f", ignoring {', '.join(sorted(ignore))}" if ignore else ""))
    bad = {"error"} | ({"warning"} if a.strict else set())
    return 1 if any(d.level in bad for d in diags) else 0


def cmd_checks(a) -> int:
    from .checkcatalog import catalog, markdown
    if a.markdown:
        print(markdown(), end="")
        return 0
    rows = [r for r in catalog() if not a.prefix or r["code"].startswith(a.prefix.upper())]
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        print(f"{r['code']:26} {'/'.join(r['levels']):14} {r['message']}")
    print(f"{len(rows)} checks")
    return 0


def cmd_blast(a) -> int:
    net = _load(a)
    rep = blast(net, depth=a.depth)
    if a.json:
        print(json.dumps({"baseline_ok": rep.baseline_ok,
                          "impacts": [{"failed": i.failed, "lost": i.lost} for i in rep.impacts if i.lost]}, indent=2))
        return 1 if rep.spofs else 0
    print(f"{len(rep.intents)} intents, {len(rep.baseline_ok)} hold in the baseline")
    broken = [i for i in rep.impacts if i.lost]
    if not broken:
        print(f"no failure of depth <= {a.depth} breaks an intent: fully redundant")
        return 0
    for i in broken[: a.top]:
        print(f"  {' + '.join(i.failed):45} breaks {i.size}: {', '.join(i.lost[:4])}{' ...' if i.size > 4 else ''}")
    s = rep.spofs
    print(f"\nsingle points of failure: {len(s)}" + (": " + ", ".join(x.failed[0] for x in s[:8]) if s else ""))
    return 1 if s else 0


def cmd_stp(a) -> int:
    net = _load(a)
    r = run_stp(net)
    if not r.roots:
        print("no STP-enabled bridges")
        return 0
    if len(r.instances) > 1:
        from .checks import _vlan_range
        for inst in r.instances:
            print(f"VLANs {_vlan_range(inst.vlans)}: root {', '.join(inst.roots)}")
            for ids, node, port in inst.blocked:
                print(f"  blocked: {node}:{port} (link {','.join(ids)})")
    else:
        for root in r.roots.values():
            print(f"root bridge: {root}")
        for ids, node, port in r.blocked:
            print(f"  blocked: {node}:{port} (link {','.join(ids)})")
    for v, m in r.partitioned:
        print(f"  WARNING vlan {v}: {m}")
    return 0


def _state(net, a):
    nodes = [x for x in (a.fail_node or [])]
    for x in nodes:
        if x not in net.nodes:
            print(f"error: no node {x!r}", file=sys.stderr)
            raise SystemExit(2)
    links = list(a.fail_link or [])
    known = {li.id for li in net.links}
    for x in links:
        if x not in known:
            print(f"error: no link {x!r} (ids: {', '.join(sorted(known)[:6])}...)", file=sys.stderr)
            raise SystemExit(2)
    return net.state(failed_nodes=nodes, failed_links=links)


def cmd_routes(a) -> int:
    from .routing import Router
    net = _load(a)
    rt = Router(_state(net, a))
    names = [a.node] if a.node else sorted(n for n in rt.rib if rt.rib[n] and net.forwards(n))
    if a.node and a.node not in net.nodes:
        print(f"error: no node {a.node!r}", file=sys.stderr)
        return 2
    pref = None
    if a.prefix:
        import ipaddress
        try:
            pref = ipaddress.ip_network(a.prefix, strict=False)
        except ValueError:
            print(f"error: {a.prefix!r} is not a prefix", file=sys.stderr)
            return 2
    out = {}
    for n in names:
        rows = rt.table(n)
        if a.protocol:
            rows = [r for r in rows if r["protocol"] == a.protocol]
        if pref is not None:
            import ipaddress as _ip
            rows = [r for r in rows if _ip.ip_network(r["prefix"]).version == pref.version
                    and (_ip.ip_network(r["prefix"]).subnet_of(pref) or pref.subnet_of(_ip.ip_network(r["prefix"])))]
        out[n] = {"routes": rows, "bgp": rt.bgp_summary(n)}
    if a.json:
        print(json.dumps(out, indent=2))
        return 0
    for n, d in out.items():
        print(f"{n}:")
        if not d["routes"]:
            print("  (no routes: node is down or has no live L3 interface)")
        for r in d["routes"]:
            if r["protocol"] == "connected":
                tail = f"is directly connected, {r['interface']}"
            else:
                tail = f"[{r['distance']}/{r['metric']}] " + ("is a discard (blackhole) route" if r["via"] == "discard" else f"via {r['via']}") + ("" if r["usable"] else "  (next hop unreachable)")
            print(f"  {r['code']:<4} {r['prefix']:<20} {tail}")
        b = d["bgp"]
        if b:
            print(f"  BGP AS {b['asn']}")
            for p in b["peers"]:
                print(f"    neighbor {p['peer']:<16} remote AS {p['remote_as']:<6} {p['state']}")
            for pfx, v in sorted(b["prefixes"].items()):
                print(f"    {pfx:<20} path {' '.join(map(str, v['as_path'])) or 'local'}" + (f"  communities {' '.join(v['communities'])}" if v.get("communities") else ""))
        print()
    return 0


def _explain(rt, path, dst_ip) -> list[str]:
    """One line per hop: the route that node used for dst_ip."""
    out = []
    for hop in path[:-1]:
        found, why, _ = rt.lookup(hop, dst_ip)
        if found is None:
            out.append(f"{hop}: {why}")
            continue
        r = found[0]
        if r.src == "connected":
            out.append(f"{hop}: {r.net} connected: delivers directly")
        else:
            tag = {"external": " E2", "external1": " E1", "inter": " IA"}.get(r.kind, "")
            out.append(f"{hop}: {r.net} {r.src}{tag} [{r.distance}/{r.metric}] via {r.via} -> {found[2]}")
    return out


def cmd_trace(a) -> int:
    from .routing import Router
    net = _load(a)
    for x in (a.src, a.dst):
        if x not in net.nodes:
            print(f"error: no node {x!r}", file=sys.stderr)
            return 2
    st = _state(net, a)
    rt = Router(st)
    v = rt.probe(a.src, a.dst, a.proto, a.port)
    from . import pathmetrics
    def metrics(path):
        return pathmetrics.measure(net, path, st.failed_links, st.failed_nodes)
    if a.flows:
        sp = rt.spread(a.src, a.dst, a.proto, a.port, a.flows)
        if a.json:
            print(json.dumps(sp, indent=2))
        else:
            print(f"{sp['flows']} flows {a.src} -> {a.dst}: {len(sp['paths'])} path{'s' if len(sp['paths']) != 1 else ''} used" + (f", {sp['failed']} failed" if sp["failed"] else ""))
            for k, n in sorted(sp["paths"].items(), key=lambda kv: -kv[1]):
                print(f"  {n:>4}  {k}")
        return 0 if sp["paths"] and not sp["failed"] else 1
    if a.all:
        ps = rt.paths(a.src, a.dst)
        if a.json:
            print(json.dumps({"ok": v.ok, "paths": ps, "reason": v.reason, "metrics": [metrics(p) for p in ps]}, indent=2))
        elif not ps:
            print(f"FAIL  {a.src} -> {a.dst}: {v.reason or 'no path'}")
        else:
            print(f"{len(ps)} path{'s' if len(ps) != 1 else ''} {a.src} -> {a.dst}" + ("" if v.ok else f"  (but the probe fails: {v.reason})"))
            for p in ps:
                m = metrics(p)
                print("  " + " > ".join(p) + f"   [{m['one_way_ms']:g} ms" + (f", {m['bottleneck_mbps']:g} Mbit/s" if m["bottleneck_mbps"] is not None else "") + "]")
        return 0 if v.ok else 1
    if a.json:
        print(json.dumps({"ok": v.ok, "path": v.path, "dst_ip": v.dst_ip, "reason": v.reason, "fail": v.fail,
                          "metrics": metrics(v.path) if v.ok else None}, indent=2))
    elif v.ok:
        print(f"OK  {a.src} -> {a.dst} ({v.dst_ip}): " + " > ".join(v.path))
        print("  " + pathmetrics.render(metrics(v.path)).replace("\n", "\n  "))
        if a.explain:
            for h in _explain(rt, v.path, v.dst_ip):
                print("  " + h)
    else:
        print(f"FAIL  {a.src} -> {a.dst}: {v.reason}")
    return 0 if v.ok else 1


def cmd_report(a) -> int:
    from .report import build, section_names, to_html
    net = _load(a)
    if a.list_sections:
        print("\n".join(section_names(net)))
        return 0
    only = [s.strip() for s in a.section.split(",")] if a.section else None
    if only:
        known = {x.lower() for x in section_names(net)}
        bad = [s for s in only if s.lower() not in known]
        if bad:
            print(f"error: no section {bad[0]!r} (see --list-sections)", file=sys.stderr)
            return 2
    text = build(net, only, toc=not a.no_toc)
    if a.format == "html":
        text = to_html(text)
    if a.output:
        open(a.output, "w", encoding="utf-8").write(text)
        print(f"wrote {a.output}")
    else:
        print(text, end="")
    return 0


def cmd_diff(a) -> int:
    from .diffing import diff, render
    old, new = _load(argparse.Namespace(file=a.old)), _load(argparse.Namespace(file=a.new))
    d = diff(old, new)
    print(json.dumps(d, indent=2) if a.json else render(d))
    return 1 if d["regressions"] else 0


def cmd_scenario(a) -> int:
    net = _load(a)
    res = run_scenarios(net, a.name)
    if not res:
        print("no scenarios defined" if not a.name else f"no scenario named {a.name!r}")
        return 2
    for r in res:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.name}")
        for desc, ok in r.checks:
            print(f"        {'ok  ' if ok else 'FAIL'} {desc}")
    return 0 if all(r.passed for r in res) else 1


def cmd_run(a) -> int:
    net = _load(a)
    runner = runtime.DryRunner() if a.dry_run else runtime.Runner()
    clab_file = a.clab_file or "topolab.clab.yml"
    if a.deploy:
        text, notes = dump_containerlab(net)
        open(clab_file, "w", encoding="utf-8").write(text)
        for n in notes:
            print(f"# note: {n}", file=sys.stderr)
        print(f"deploying {clab_file} ...")
        if not runtime.deploy(runner, clab_file):
            print("containerlab deploy failed", file=sys.stderr)
            return 2
    res = runtime.run_scenarios(net, runner, a.name, settle=a.settle)
    if not res:
        print("no scenarios to run")
        return 2
    print()
    if a.dry_run:
        print("DRY RUN: no command was executed, so the 'lab' column below is not real.\n")
    for r in res:
        tag = "MATCH   " if not r.diff else "MISMATCH"
        print(f"{tag} {r.scenario:20} {r.description:28} expected={'up' if r.expected else 'down':4} "
              f"model={'up' if r.predicted else 'down':4} lab={'n/a' if r.observed is None else ('up' if r.observed else 'down')}")
    bad = [r for r in res if r.diff]
    print(f"\n{len(res) - len(bad)}/{len(res)} checks: model and lab agree"
          + ("" if not bad else "; mismatches = design bug, model limit or lab limit (see runtime.py docstring)"))
    if a.destroy and a.deploy:
        runtime.destroy(runner, clab_file)
    return 0 if not any(not r.lab_ok for r in res) and not bad else 1


def _pve(a):
    pve = proxmox.PveSettings.load(a.pve) if a.pve else proxmox.PveSettings()
    if a.ssh:
        pve.ssh = a.ssh
    if a.dry_run:
        runner = runtime.DryRunner()
    else:
        runner = proxmox.SshRunner(pve.ssh) if pve.ssh else runtime.Runner()
    return pve, runner


def cmd_adopt(a) -> int:
    from . import adopt
    if not a.file or not a.map:
        print("error: adopt-* needs a topology file and --map FILE", file=sys.stderr)
        return 2
    _, runner = _pve(a)
    net = _load(a)
    try:
        am = adopt.AdoptMap.load(a.map)
    except Exception as e:
        print(f"error: bad map: {e}", file=sys.stderr)
        return 2
    problems = adopt.check_static(net, am)
    if a.action == "adopt-check":
        if not a.dry_run:
            problems += adopt.check_live(runner, am)
        for p in problems:
            print(f"PROBLEM: {p}")
        ok, skipped = adopt.runnable_scenarios(net, am)
        print(f"{len(am.nodes)} nodes mapped; scenarios runnable: {', '.join(ok) or 'none'}")
        for n, why in skipped:
            print(f"  skipped {n}: {why}")
        print("OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    if problems:
        for p in problems:
            print(f"PROBLEM: {p}", file=sys.stderr)
        return 2
    if a.action == "adopt-status":
        for name, what, st in adopt.status(runner, am):
            print(f"{name:12} {what:14} {st}")
        return 0
    # adopt-run
    if not a.dry_run:
        live = adopt.check_live(runner, am)
        if live:
            for p in live:
                print(f"PROBLEM: {p}", file=sys.stderr)
            print("refusing to run against a lab that does not match the map (run adopt-check)", file=sys.stderr)
            return 2
    ok, skipped = adopt.runnable_scenarios(net, am)
    for n, why in skipped:
        print(f"skipped scenario {n}: {why}")
    if a.name:
        ok = [n for n in ok if n == a.name]
    if not ok:
        print("no runnable scenarios")
        return 2
    net.t.scenarios = [s for s in net.t.scenarios if s.name in ok]
    try:
        res = runtime.run_scenarios(net, runner, None, settle=a.settle, lab=adopt.AdoptLab(net, am))
    except adopt.AdoptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return _print_outcomes(res, a.dry_run)


def cmd_provision(a) -> int:
    from . import adopt, provision
    a.new = a.name
    if not (a.file and a.new and a.map):
        print("error: provision needs OLD NEW --map FILE", file=sys.stderr)
        return 2
    _, runner = _pve(a)
    old = Net(load(a.file))
    new = Net(load(a.new))
    am = adopt.AdoptMap.load(a.map)
    tpl = a.ct_template
    if not tpl and a.apply and not a.dry_run:
        rc, out = runner.run(["cat", "/var/lib/isp-lab/ct-template"])
        tpl = out.strip() if rc == 0 else None
        if not tpl:
            print("error: cannot read /var/lib/isp-lab/ct-template (run 02-download-images.sh) or pass --ct-template", file=sys.stderr)
            return 2
    taken = set()
    pv = provision.build(old, new, am, vmid_base=a.vmid_base, storage=a.storage, ct_template=tpl or "<CT_TEMPLATE>", taken=taken)
    for p in pv.problems:
        print(f"PROBLEM: {p}")
    if pv.problems:
        return 1
    if a.apply and not a.dry_run:
        live = adopt.check_live(runner, am)
        if live:
            for p in live:
                print(f"PROBLEM: {p}", file=sys.stderr)
            print("refusing to provision into a lab that does not match the map", file=sys.stderr)
            return 2
    try:
        for line in provision.apply(runner, pv, am, do=a.apply):
            print(line)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for m in pv.manual:
        print(f"MANUAL: {m}")
    if not a.apply:
        print("\n(plan only: add --apply to execute)")
    return 0


def cmd_proxmox(a) -> int:
    if a.action == "provision":
        return cmd_provision(a)
    if a.action.startswith("adopt-"):
        return cmd_adopt(a)
    pve, runner = _pve(a)
    try:
        if a.action == "prepare":
            for s in proxmox.prepare_steps(pve):
                print(f"[prepare] {s.desc}")
                rc, out = runner.run(s.cmd)
                if rc != 0 and s.critical:
                    print(f"failed: {out[-400:]}", file=sys.stderr)
                    return 2
            print(f"base template CT {pve.template_vmid} ready")
            return 0
        if not a.file:
            print('error: this action needs a topology file', file=sys.stderr)
            return 2
        net = _load(a)
        plan = proxmox.build_plan(net, pve)
        if a.action == "plan":
            print(proxmox.format_plan(plan))
            return 1 if plan.problems else 0
        if a.action == "up":
            for n in plan.notes:
                print(f"note: {n}")
            warns = proxmox.up(runner, plan, pve, dry_run=a.dry_run)
            for w in warns:
                print(f"warning: {w}", file=sys.stderr)
            print(f"lab '{plan.lab}' is up: {len(plan.guests)} guests (VMID {pve.vmid_base}..{pve.vmid_base + len(plan.guests) - 1})")
            return 0
        if a.action == "down":
            done = proxmox.down(runner, plan, pve)
            print(f"removed {len(done)} guests, {len(plan.bridges)} bridges")
            return 0
        if a.action == "run":
            res = runtime.run_scenarios(net, runner, a.name, settle=a.settle, lab=proxmox.ProxmoxLab(net, plan))
            return _print_outcomes(res, a.dry_run)
    except proxmox.DeployError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


def _print_outcomes(res, dry) -> int:
    if not res:
        print("no scenarios to run")
        return 2
    print()
    if dry:
        print("DRY RUN: no command was executed, so the 'lab' column below is not real.\n")
    for r in res:
        tag = "MATCH   " if not r.diff else "MISMATCH"
        lab = "n/a" if r.observed is None else ("up" if r.observed else "down")
        print(f"{tag} {r.scenario:20} {r.description:28} expected={'up' if r.expected else 'down':4} "
              f"model={'up' if r.predicted else 'down':4} lab={lab}")
    bad = [r for r in res if r.diff]
    print(f"\n{len(res) - len(bad)}/{len(res)} checks: model and lab agree"
          + ("" if not bad else "; mismatches = design bug, model limit or lab limit"))
    return 0 if not bad and all(r.lab_ok for r in res) else 1


def cmd_serve(a) -> int:
    from .server import serve
    pre = open(a.file, encoding="utf-8").read() if a.file else None
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        print("warning: the UI has no login; binding to a non-local address exposes it to your network", file=sys.stderr)
    serve(a.host, a.port, pre)
    return 0


def cmd_config(a) -> int:
    from . import nativecfg
    net = _load(a)
    ifmap = {}
    for kv in a.ifmap or []:
        if "=" not in kv:
            print(f"error: --ifmap wants topology=device, got {kv!r}", file=sys.stderr)
            return 2
        k, v = kv.split("=", 1)
        ifmap[k] = v
    try:
        cfgs = [nativecfg.generate(net.t, n, a.vendor, ifmap) for n in a.node] if a.node else nativecfg.generate_all(net.t, a.vendor)
    except (KeyError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not cfgs:
        print("no router/firewall/bng nodes in this topology (use --node NAME for others)", file=sys.stderr)
        return 1
    if a.check:
        from . import cfgcheck
        bad = 0
        for c in cfgs:
            probs = cfgcheck.check(c)
            bad += sum(1 for lv, _ in probs if lv == "error")
            print(f"{c.node} ({c.vendor}): " + ("consistent" if not probs else f"{len(probs)} finding(s)"))
            for lv, m in probs:
                print(f"  {lv}: {m}")
        return 1 if bad else 0
    if a.output:
        import os
        os.makedirs(a.output, exist_ok=True)
        for c in cfgs:
            path = os.path.join(a.output, f"{c.node}.{c.vendor}.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(c.text())
            print(f"wrote {path}")
    else:
        for c in cfgs:
            print(c.text())
    return 0


def cmd_convergence(a) -> int:
    from . import convergence
    net = _load(a)
    st = _state(net, a)                     # validates the --fail-* names
    res = convergence.estimate(net, st.failed_nodes, st.failed_links, carrier=not a.no_carrier)
    if a.json:
        print(json.dumps([o.as_dict() for o in res], indent=2))
    else:
        print("failover estimate" + (f" with {', '.join(sorted(st.failed_nodes) + sorted(st.failed_links))} down" if st.failed_nodes or st.failed_links else " (nothing failed)"))
        print(convergence.render(res, carrier=not a.no_carrier))
        for l in convergence.lag_impacts(net, st.failed_nodes, st.failed_links, carrier=not a.no_carrier):
            cap = f", {l['mbit_before']} -> {l['mbit_after'] or 0} Mbit/s" if l["mbit_before"] else ""
            det = "never noticed" if l["detect_ms"] is None else f"noticed in {l['detect_ms'] / 1000:g} s ({l['mechanism']})"
            print(f"  LAG {l['node']}:{l['lag']} ({l['mode']}): {l['up']}/{l['members']} members up{cap}; {det}; {l['outage']}")
    return 1 if any(o.affected and not o.recovered for o in res) else 0


def cmd_firewall(a) -> int:
    from . import firewall
    net = _load(a)
    names = a.node or [n.name for n in net.t.nodes if n.zones]
    for nm in names:
        if nm not in net.nodes:
            print(f"unknown node {nm!r}", file=sys.stderr)
            return 2
    if not names:
        print("no node has `zones:` (see docs/SCHEMA.md)", file=sys.stderr)
        return 2
    ms = [firewall.matrix(net, nm) for nm in names]
    if a.json:
        print(json.dumps(ms, indent=2))
    else:
        print("\n\n".join(firewall.render(m) for m in ms))
    return 0


def cmd_access(a) -> int:
    from . import access
    net = _load(a)
    if net.t.access is None:
        print("no `access:` section in this file (see docs/SCHEMA.md)", file=sys.stderr)
        return 2
    p = access.plan(net)
    lim = access.limits(net) if a.limits else None
    diags = [d for d in validate(net.t) if d.where.startswith("access") or d.code.startswith(("ACCESS-", "CGNAT-", "QINQ-", "DHCP82-")) or d.where in (v["node"] for v in p.vlans)]
    if a.json:
        print(json.dumps({**p.as_dict(), **({"limits": lim} if lim else {}), "diagnostics": [{"level": d.level, "code": d.code, "message": d.message, "where": d.where} for d in diags]}, indent=2))
    else:
        print(access.render(p, net))
        for d in diags:
            print(f"  {d.level.upper():7} {d.code}: {d.message}")
        if lim:
            print("  limits: " + (f"{lim['max_subscribers']} subscribers ({lim['headroom_pct']:g}% above the plan) before {', '.join(lim['first_limit'])}"
                                  if lim["max_subscribers"] else lim["note"] + (": " + ", ".join(lim["first_limit"]) if lim["first_limit"] else "")))
        if a.config:
            print("\n".join(["", "RouterOS starting point:"] + ["  " + x for x in p.config]))
    return 1 if any(d.level == "error" for d in diags) else 0


def cmd_config_diff(a) -> int:
    import difflib
    from . import nativecfg
    old, new = _load(argparse.Namespace(file=a.old)), _load(argparse.Namespace(file=a.new))

    def gen(net):
        names = a.node or [n.name for n in net.t.nodes if n.role in nativecfg.CONFIG_ROLES]
        out = {}
        for n in names:
            if n in net.nodes:
                try:
                    out[n] = nativecfg.generate(net.t, n, a.vendor).text().splitlines()
                except (KeyError, ValueError) as e:
                    print(f"error: {e}", file=sys.stderr)
                    raise SystemExit(2)
        return out
    o, n = gen(old), gen(new)
    changed = 0
    for name in sorted(set(o) | set(n)):
        if name not in o:
            print(f"+++ {name}: new device config ({len(n[name])} lines)")
            changed += 1
        elif name not in n:
            print(f"--- {name}: no longer generated")
            changed += 1
        else:
            d = list(difflib.unified_diff(o[name], n[name], f"{name} (old)", f"{name} (new)", lineterm="", n=1))
            if d:
                changed += 1
                print("\n".join(d))
    if not changed:
        print("no change in any generated config")
    return 1 if changed else 0


def cmd_export(a) -> int:
    net = _load(a)
    from .monitor import FORMATS as MON
    if a.format in MON:
        from .monitor import render as mrender
        text = mrender(net.t, a.format)
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
        else:
            print(text, end="")
        return 0
    if a.format in ("hosts", "zone", "unbound", "dnsmasq"):
        from .names import render
        text = render(net.t, a.format, a.domain)
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
        else:
            print(text, end="")
        return 0
    if a.format in ("drawio", "dot", "eve"):
        from .exporters import to_dot, to_drawio, to_eve
        text = {"drawio": to_drawio, "dot": to_dot, "eve": to_eve}[a.format](net.t)
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
        else:
            print(text, end="")
        return 0
    if a.format in ("cml", "netbox") or a.format.startswith("csv-"):
        from .exporters import netbox_json, to_cml, to_csv
        text = to_cml(net.t) if a.format == "cml" else netbox_json(net.t) if a.format == "netbox" else to_csv(net.t, a.format)
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
        else:
            print(text, end="")
        return 0
    if a.format == "containerlab":
        text, notes = dump_containerlab(net)
        for n in notes:
            print(f"# note: {n}", file=sys.stderr)
    else:
        text = to_mermaid(net)
    if a.output:
        open(a.output, "w", encoding="utf-8").write(text + ("" if text.endswith("\n") else "\n"))
    else:
        print(text)
    return 0


def cmd_edit(a) -> int:
    from .edit import EditError, apply_edit
    try:
        op = json.loads(a.op)
        if isinstance(op, list):                      # several edits at once: all or nothing
            op = {"op": "batch", "ops": op}
        if not isinstance(op, dict):
            raise ValueError("the edit must be a JSON object or a list of them")
        text = open(a.file, encoding="utf-8").read()
        r = apply_edit(text, op)
    except (OSError, ValueError, EditError) as e:
        print(f"edit failed: {e}", file=sys.stderr)
        return 2
    print(f"{r.summary}", file=sys.stderr)
    for lv, code, msg in r.added:
        print(f"  new   {lv.upper():7} {code}: {msg}", file=sys.stderr)
    for lv, code, msg in r.removed:
        print(f"  fixed {lv.upper():7} {code}: {msg}", file=sys.stderr)
    if a.write:
        open(a.file, "w", encoding="utf-8").write(r.new_yaml)
        print(f"written: {a.file}", file=sys.stderr)
    else:
        print(r.new_yaml, end="")
    return 0


def cmd_new(a) -> int:
    from . import templates
    if not a.template:
        for t in templates.TEMPLATES.values():
            print(f"{t.name:12} {t.summary}  (size = {t.size_label}, {t.size_min} to {t.size_max}, default {t.size_default})")
        return 0
    try:
        text = templates.build(a.template, a.size)
    except templates.TemplateError as e:
        print(f"new failed: {e}", file=sys.stderr)
        return 2
    if a.output:
        open(a.output, "w", encoding="utf-8").write(text)
        print(f"written: {a.output}", file=sys.stderr)
    else:
        print(text, end="")
    return 0


def cmd_fix(a) -> int:
    from .edit import EditError, apply_edit
    from .fix import combine, suggest_fixes
    try:
        text = open(a.file, encoding="utf-8").read()
        fx = suggest_fixes(text)
    except (OSError, EditError) as e:
        print(f"fix failed: {e}", file=sys.stderr)
        return 2
    if not fx:
        print("no fixes to suggest (only some problems have one: see `topolab fix --help`)", file=sys.stderr)
        return 0
    for k, f in enumerate(fx, 1):
        print(f"{k}. [{f.code}] {f.title}")
    if not a.apply:
        print(f"apply with: topolab fix {a.file} --apply 1 [-w]  (a number, a list like 1,3, or all)", file=sys.stderr)
        return 0
    try:
        picks = list(range(len(fx))) if a.apply == "all" else [int(x) - 1 for x in a.apply.split(",")]
        if any(not 0 <= p < len(fx) for p in picks):
            raise ValueError
    except ValueError:
        print(f"--apply takes a number from 1 to {len(fx)}, a list like 1,3, or all", file=sys.stderr)
        return 2
    try:
        r = apply_edit(text, combine([fx[p].op for p in picks]))
    except EditError as e:
        print(f"fix failed: {e}", file=sys.stderr)
        return 2
    print(r.summary, file=sys.stderr)
    for lv, code, msg in r.removed:
        print(f"  fixed {lv.upper():7} {code}: {msg}", file=sys.stderr)
    for lv, code, msg in r.added:
        print(f"  new   {lv.upper():7} {code}: {msg}", file=sys.stderr)
    if a.write:
        open(a.file, "w", encoding="utf-8").write(r.new_yaml)
        print(f"written: {a.file}", file=sys.stderr)
    else:
        print(r.new_yaml, end="")
    return 0


def cmd_catalog(a) -> int:
    from .catalog import TEMPLATES
    for t in TEMPLATES.values():
        print(f"{t.id:15} {t.label:28} attach={t.attach:6} addressing={t.addressing:7}" + (f" proxmox-{t.guest}" if t.guest else ""))
    return 0


def cmd_add(a) -> int:
    from .addplan import AddSpec, PlanError, plan_add
    text = open(a.file, encoding="utf-8").read()
    d = {"template": a.template, "name": a.name, "switch": a.switch, "port": a.port, "vlan": a.vlan,
         "vlans": [int(x) for x in a.vlans.split(",")] if a.vlans else [], "ip": a.ip, "reach": a.reach, "deny": a.deny}
    try:
        plan = plan_add(text, AddSpec.from_dict(d))
    except (PlanError, TopologyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(plan.as_dict()["markdown"])
    if a.apply:
        out = a.output or a.file
        open(out, "w", encoding="utf-8").write(plan.new_yaml)
        print(f"\nwritten: {out}")
    return 0 if plan.ok else 1


def cmd_stack(a) -> int:
    from . import stacks
    act = a.action
    if act == "list":
        for cid, title in stacks.CATEGORIES.items():
            rows = stacks.listing(category=cid, kind=a.kind)
            if a.category and a.category != cid or not rows:
                continue
            print(f"\n{title}")
            for s in rows:
                print(f"  {s.id:18} {s.kind:6} {s.cores}c {s.ram_mb:>5}MB {s.disk_gb:>4}GB  {s.label}: {s.purpose}")
        return 0
    if act == "show":
        try:
            s = stacks.get(a.name)
        except KeyError as e:
            print(f"error: {e.args[0]}", file=sys.stderr)
            return 2
        if a.json:
            print(json.dumps(s.as_dict(), indent=2))
            return 0
        print(f"{s.label} ({s.id})\n  {s.purpose}\n  runs as: {s.kind}   {s.cores} core(s), {s.ram_mb} MB RAM, {s.disk_gb} GB disk\n  image/OS: {s.image or '-'}")
        print("  ports: " + (", ".join(f"{n} {p}/{pr}" for n, p, pr in s.ports) or "-"))
        print(f"  usual VLAN: {s.vlan}")
        if s.notes:
            print(f"  note: {s.notes}")
        return 0
    if act == "design":
        from . import design, stackplan
        try:
            ids = stackplan.resolve([a.name] if a.name else None, a.services, a.add, a.remove)
            text, notes = design.build(ids)
        except KeyError as e:
            print(f"error: {e.args[0]}", file=sys.stderr)
            return 2
        for n in notes:
            print(f"# note: {n}", file=sys.stderr)
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
            print(f"written: {a.output}")
        else:
            print(text, end="")
        return 0
    if act == "script":
        from . import pvescript, stackplan
        try:
            ids = stackplan.resolve([a.name] if a.name else None, a.services, a.add, a.remove)
            text = pvescript.build(ids, a.storage, a.bridge, a.template)
        except KeyError as e:
            print(f"error: {e.args[0]}", file=sys.stderr)
            return 2
        if a.output:
            open(a.output, "w", encoding="utf-8").write(text)
            print(f"written: {a.output}")
        else:
            print(text, end="")
        return 0
    if act in ("profiles", "labs", "plan", "compose", "build"):
        from . import stackplan
        if act in ("profiles", "labs"):
            for k, (title, desc, ids) in stackplan.PROFILES.items():
                gpu = " [needs GPU]" if any(stacks.SERVICES[i].gpu for i in ids) else ""
                print(f"{k:10} {title}: {desc} ({len(ids)} services){gpu}")
            return 0
        if act == "build":
            try:
                ids = stackplan.resolve([a.name] if a.name else None, a.services, a.add, a.remove)
                pl = stackplan.plan(ids, a.cores, a.ram_gb, a.disk_gb)
            except KeyError as e:
                print(f"error: {e.args[0]}", file=sys.stderr)
                return 2
            if a.json:
                print(json.dumps({"services": ids, **pl.as_dict()}, indent=2))
                return 0
            names = [x for x in (a.name or "ultimate").split(",") if x in stackplan.HARDWARE]
            print(f"# Bill of materials: {len(ids)} services")
            print(stackplan.bill_of_materials(ids))
            for n in names:
                print(f"Hardware, {stackplan.PROFILES[n][0]}: {stackplan.HARDWARE[n]}")
            print()
            print(stackplan.to_markdown(pl, {"ram_gb": a.ram_gb, "disk_gb": a.disk_gb}), end="")
            return 0 if all(v for k, v in pl.fits.items() if k in ("cpu", "ram", "disk")) else 1
        try:
            ids = stackplan.resolve([a.name] if a.name else None, a.services, a.add, a.remove)
            if act == "compose":
                print(stackplan.compose(ids), end="")
                return 0
            pl = stackplan.plan(ids, a.cores, a.ram_gb, a.disk_gb)
        except KeyError as e:
            print(f"error: {e.args[0]}", file=sys.stderr)
            return 2
        if a.json:
            print(json.dumps(pl.as_dict(), indent=2))
        else:
            print(stackplan.to_markdown(pl, {"ram_gb": a.ram_gb, "disk_gb": a.disk_gb}), end="")
        return 0 if all(v for k, v in pl.fits.items() if k in ("cpu", "ram", "disk")) else 1
    if act == "toolbox":
        if a.script:
            print(stacks.toolbox_script(), end="")
            return 0
        for grp, rows in stacks.TOOLS.items():
            print(f"\n{grp}")
            for pkg, what in rows:
                print(f"  {pkg:22} {what}")
        return 0
    return 2


def cmd_blueprint(a) -> int:
    from . import blueprint, stackplan
    try:
        ids = stackplan.resolve([a.profile], a.services, a.add, a.remove)
        out = blueprint.host_script(ids, a.ram_gb, a.cores) if a.script else blueprint.build(ids, a.ram_gb, a.cores, a.disk_gb)
    except KeyError as e:
        print(f"error: {e.args[0]}", file=sys.stderr)
        return 2
    if a.output:
        open(a.output, "w", encoding="utf-8").write(out)
        print(f"written: {a.output}")
    else:
        print(out, end="")
    return 0


def cmd_schema(a) -> int:
    text = json.dumps(json_schema(), indent=2) + "\n"
    if a.output:
        open(a.output, "w", encoding="utf-8").write(text)
    else:
        print(text, end="")
    return 0


def cmd_import_lab(a) -> int:
    """import-clab / import-cml / import-netbox: write a topology.yaml skeleton and say what could not be mapped."""
    import json as _json
    try:
        if a.cmd == "import-clab":
            res = from_containerlab(open(a.path).read())
        elif a.cmd == "import-cml":
            res = from_cml(open(a.path).read())
        elif a.cmd == "import-eve":
            from .importers import from_eve
            res = from_eve(open(a.path, encoding="utf-8").read())
        elif a.cmd == "import-drawio":
            from .importers import from_drawio
            res = from_drawio(open(a.path, encoding="utf-8").read())
        else:
            def load_json(p):
                return _json.load(open(p)) if p else None
            if a.bundle:
                b = load_json(a.bundle)
                res = from_netbox(b.get("devices"), b.get("interfaces"), b.get("cables"), b.get("ip_addresses"), b.get("vlans"))
            elif a.devices and a.interfaces and a.cables:
                res = from_netbox(load_json(a.devices), load_json(a.interfaces), load_json(a.cables), load_json(a.ip_addresses), load_json(a.vlans))
            else:
                print("import-netbox needs --bundle, or --devices, --interfaces and --cables", file=sys.stderr)
                return 2
    except (OSError, ValueError, KeyError) as e:
        print(f"import failed: {e}", file=sys.stderr)
        return 2
    text = res.yaml()
    if a.output:
        open(a.output, "w").write(text)
    else:
        print(text)
    for n in res.notes:
        print(f"note: {n}", file=sys.stderr)
    try:
        topo = from_dict(res.topology)
    except TopologyError as e:
        print(f"the imported skeleton does not load as a topology: {e}", file=sys.stderr)
        return 1
    if a.check:
        ds = validate(topo)
        for d in ds:
            print(f"{d.level.upper():5} {d.code}: {d.message}", file=sys.stderr)
        return 1 if any(d.level == "error" for d in ds) else 0
    return 0


def cmd_import_ipplan(a) -> int:
    print(yaml.safe_dump({"vlans": vlans_from_ipplan(a.path)}, sort_keys=False))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="topolab", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("validate", help="check the design (L2/L3/HA/STP/intents)")
    s.add_argument("file")
    s.add_argument("-v", "--verbose", action="store_true", help="also show info findings")
    s.add_argument("--strict", action="store_true", help="warnings fail too")
    s.add_argument("--json", action="store_true")
    s.add_argument("--ignore", action="append", metavar="CODE", help="do not report (or fail on) this check code; repeatable. For a permanent, documented exception use `suppress:` in the file")
    s.add_argument("--group", action="store_true", help="group the findings by area (L2, L3, BGP, ACL, ...)")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("checks", help="list every check code with its severity and message")
    s.add_argument("--prefix", help="only codes starting with this, e.g. BGP")
    s.add_argument("--json", action="store_true")
    s.add_argument("--markdown", action="store_true", help="the full catalog as a Markdown table (this is docs/CHECKS.md)")
    s.set_defaults(fn=cmd_checks)

    s = sub.add_parser("blast", help="what breaks when X fails (exit 1 if a single point of failure exists)")
    s.add_argument("file")
    s.add_argument("--depth", type=int, default=1, help="1 = single failures, 2 = also pairs")
    s.add_argument("--top", type=int, default=15)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_blast)

    s = sub.add_parser("routes", help="routing table of each router, like `show ip route`, plus BGP sessions (optionally with failures)")
    s.add_argument("file")
    s.add_argument("--node", help="one node only")
    s.add_argument("--protocol", choices=["connected", "static", "ospf", "bgp"], help="only routes learned this way")
    s.add_argument("--prefix", metavar="CIDR", help="only routes that contain, or are inside, this prefix")
    s.add_argument("--fail-node", action="append", help="treat this node as down (repeatable)")
    s.add_argument("--fail-link", action="append", help="treat this link id as down (repeatable)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_routes)

    s = sub.add_parser("trace", help="hop-by-hop path from one node to another (exit 1 if unreachable)")
    s.add_argument("file")
    s.add_argument("src")
    s.add_argument("dst")
    s.add_argument("--proto", choices=["tcp", "udp", "icmp"])
    s.add_argument("--port", type=int)
    s.add_argument("--all", action="store_true", help="list every equal-cost path (ECMP), not just the first")
    s.add_argument("--explain", action="store_true", help="show, for each hop, the route it used to forward (protocol, distance, metric, next hop)")
    s.add_argument("--flows", type=int, metavar="N", help="send N distinct flows, each hashed over the equal-cost paths, and count the path each takes")
    s.add_argument("--fail-node", action="append")
    s.add_argument("--fail-link", action="append")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_trace)

    s = sub.add_parser("report", help="one Markdown design report: devices, VLANs, cables, address plan, routing, intents, single points of failure, problems")
    s.add_argument("file")
    s.add_argument("-o", "--output")
    s.add_argument("--format", choices=["md", "html"], default="md", help="Markdown (default) or one self-contained HTML page")
    s.add_argument("--section", metavar="NAMES", help="comma-separated section headings to keep (see --list-sections)")
    s.add_argument("--list-sections", action="store_true", help="print the section headings and exit")
    s.add_argument("--no-toc", action="store_true", help="leave out the contents list")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("diff", help="compare two topology files: links, routes, intents, diagnostics, single points of failure (exit 1 on a regression)")
    s.add_argument("old")
    s.add_argument("new")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("stp", help="root bridge and blocked ports")
    s.add_argument("file")
    s.set_defaults(fn=cmd_stp)

    s = sub.add_parser("scenario", help="run scenarios against the model")
    s.add_argument("file")
    s.add_argument("name", nargs="?")
    s.set_defaults(fn=cmd_scenario)

    s = sub.add_parser("run", help="run scenarios against a live containerlab lab and diff against the model")
    s.add_argument("file")
    s.add_argument("name", nargs="?")
    s.add_argument("--deploy", action="store_true", help="export + containerlab deploy first")
    s.add_argument("--destroy", action="store_true", help="destroy the lab afterwards (with --deploy)")
    s.add_argument("--clab-file")
    s.add_argument("--settle", type=float, default=5.0, help="seconds to wait after each failure/restore")
    s.add_argument("--dry-run", action="store_true", help="print the commands instead of running them")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("proxmox", help="deploy/run the topology on Proxmox VE (LXC + one bridge per cable)")
    s.add_argument("action", choices=["plan", "prepare", "up", "down", "run", "adopt-check", "adopt-status", "adopt-run", "provision"])
    s.add_argument("--apply", action="store_true", help="provision: execute (default: print the plan)")
    s.add_argument("--vmid-base", type=int, default=9760, help="provision: first VMID to try for new containers")
    s.add_argument("--storage", default="local-lvm")
    s.add_argument("--ct-template", help="provision: LXC template volume (default: read from /var/lib/isp-lab/ct-template)")
    s.add_argument("--map", help="adopt-*: map of topology nodes to the already-built ISP Lab Kit guests (examples/isp-lab.adopt.yaml)")
    s.add_argument("file", nargs="?")
    s.add_argument("name", nargs="?", help="scenario name (run); for provision: the NEW topology file")
    s.add_argument("--pve", help="proxmox settings YAML (see docs/PROXMOX.md)")
    s.add_argument("--ssh", help="run on the Proxmox host over ssh, e.g. root@192.168.100.2")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--settle", type=float, default=5.0)
    s.set_defaults(fn=cmd_proxmox)

    s = sub.add_parser("serve", help="local web UI: editor, diagram, problems, blast radius, click-to-fail")
    s.add_argument("file", nargs="?", help="topology file to open (default: built-in example)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("export", help="containerlab | mermaid | drawio | dot | eve | cml | netbox | csv-* | hosts | zone | unbound | dnsmasq | prometheus | smokeping | oxidized | librenms | ansible")
    s.add_argument("file")
    s.add_argument("format", choices=["containerlab", "mermaid", "drawio", "dot", "eve", "cml", "netbox", "csv-ip", "csv-vlans", "csv-cables", "csv-inventory", "hosts", "zone", "unbound", "dnsmasq", "prometheus", "alerts", "smokeping", "oxidized", "librenms", "ansible"], help="hosts/zone/unbound/dnsmasq: name records; prometheus/alerts/smokeping/oxidized/librenms/ansible: config for the monitoring and automation tools")
    s.add_argument("--domain", default="lab.test", help="hosts/zone/unbound/dnsmasq: DNS domain")
    s.add_argument("-o", "--output")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("config", help="native router/firewall/switch config per node: VyOS, RouterOS, pfSense checklist, Linux, Open vSwitch, Cisco-style (text only, not applied)")
    s.add_argument("file")
    s.add_argument("--node", action="append", help="node name (repeatable); default: every router, firewall, bng and switch")
    s.add_argument("--vendor", choices=["vyos", "routeros", "pfsense", "linux", "ovs", "cisco"], help="override the vendor taken from the node's kind/model")
    s.add_argument("--ifmap", action="append", metavar="TOPO=DEVICE", help="force a device name for a topology port (repeatable), e.g. lan1=eth3")
    s.add_argument("-o", "--output", metavar="DIR", help="write one file per node instead of printing")
    s.add_argument("--check", action="store_true", help="check the generated text for undefined or duplicated route-maps, prefix-lists and firewall rules (exit 1 on an error)")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("firewall", help="zone matrix: what each zone of a node may send to each other zone (from `zones`, `zone_policy`, `zone_default`)")
    s.add_argument("file")
    s.add_argument("--node", action="append", help="node name (repeatable); default: every node that has zones")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_firewall)

    s = sub.add_parser("access", help="ISP access plan: subscriber profiles, BNG sessions, uplink oversubscription, CGNAT sizing, QinQ VLAN plan, DHCP option 82 (from the file's `access:` section)")
    s.add_argument("file")
    s.add_argument("--json", action="store_true")
    s.add_argument("--config", action="store_true", help="also print a RouterOS starting point (PPP profiles, PPPoE server, QinQ interfaces, IPv6 pool, RADIUS)")
    s.add_argument("--limits", action="store_true", help="find how many subscribers the plan can take before the first access error, and which limit is hit")
    s.set_defaults(fn=cmd_access)

    s = sub.add_parser("convergence", help="estimate how long each intent is down after a failure, from the timers in the topology (carrier, BFD, OSPF dead, BGP hold, VRRP/CARP)")
    s.add_argument("file")
    s.add_argument("--fail-node", action="append", help="node that fails (repeatable)")
    s.add_argument("--fail-link", action="append", help="link id that fails (repeatable)")
    s.add_argument("--no-carrier", action="store_true", help="assume link-down is not detected (virtual bridges, media converters): protocol timers decide")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_convergence)

    s = sub.add_parser("config-diff", help="what changes in the generated device configs between two topology files (exit 1 if any differ)")
    s.add_argument("old")
    s.add_argument("new")
    s.add_argument("--node", action="append", help="only these nodes (repeatable)")
    s.add_argument("--vendor", choices=["vyos", "routeros", "pfsense", "linux", "ovs", "cisco"])
    s.set_defaults(fn=cmd_config_diff)

    s = sub.add_parser("catalog", help="list device templates for `add`")
    s.set_defaults(fn=cmd_catalog)

    s = sub.add_parser("add", help="plan adding a device: where it plugs in, setup steps, route/ACL prediction (dry run unless --apply)")
    s.add_argument("file")
    s.add_argument("--template", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--switch", required=True)
    s.add_argument("--port")
    s.add_argument("--vlan", type=int, help="network (VLAN id) for access devices")
    s.add_argument("--vlans", help="comma list for trunk devices (first = management)")
    s.add_argument("--ip", default="auto")
    s.add_argument("--reach", action="append", default=[], help="target it must reach: node, internet, vlan:ID, optionally node:tcp/443 (repeatable)")
    s.add_argument("--deny", action="append", default=[], help="target it must NOT reach (repeatable)")
    s.add_argument("--apply", action="store_true", help="write the new topology")
    s.add_argument("-o", "--output", help="with --apply: write here instead of overwriting FILE")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("stack", help="catalog of services for a Proxmox lab and a builder for lab types (home, media, AI, dev, cyber, network, voice...): list, build, plan, compose, design")
    s.add_argument("action", choices=["list", "show", "toolbox", "profiles", "labs", "plan", "compose", "design", "build", "script"])
    s.add_argument("name", nargs="?", help="show: service id; plan/compose/design/build: lab or profile name(s), comma separated to combine (default ultimate)")
    s.add_argument("--add", action="append", default=[], help="add service ids (comma list, repeatable)")
    s.add_argument("--remove", action="append", default=[], help="remove service ids (comma list, repeatable)")
    s.add_argument("--services", help="plan/compose: comma list of service ids instead of a profile")
    s.add_argument("--cores", type=int, default=0, help="plan: host CPU threads")
    s.add_argument("--ram-gb", type=float, default=0, help="plan: host RAM")
    s.add_argument("--disk-gb", type=float, default=0, help="plan: host disk")
    s.add_argument("--category")
    s.add_argument("--kind", choices=["lxc", "vm", "docker"])
    s.add_argument("--json", action="store_true")
    s.add_argument("-o", "--output", help="design/script: write the file here")
    s.add_argument("--storage", default="local-lvm", help="script: Proxmox storage for guest disks")
    s.add_argument("--bridge", default="vmbr0", help="script: VLAN-aware bridge")
    s.add_argument("--template", default="local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst", help="script: LXC template volume")
    s.add_argument("--script", action="store_true", help="toolbox: print an install script instead of the table")
    s.set_defaults(fn=cmd_stack)

    s = sub.add_parser("blueprint", help="written plan for the Proxmox host: storage, network, guests, NAS, backup, remote access, hardening (text only)")
    s.add_argument("profile", nargs="?", default="ultimate", help="profile name (see `stack profiles`)")
    s.add_argument("--services", help="comma list of service ids instead of a profile")
    s.add_argument("--add", action="append", default=[], help="add service ids (comma list, repeatable)")
    s.add_argument("--remove", action="append", default=[], help="remove service ids (comma list, repeatable)")
    s.add_argument("--cores", type=int, default=16, help="host CPU threads")
    s.add_argument("--ram-gb", type=float, default=64)
    s.add_argument("--disk-gb", type=float, default=4000)
    s.add_argument("--script", action="store_true", help="print host-prep shell commands instead of the document (never run by topolab)")
    s.add_argument("-o", "--output")
    s.set_defaults(fn=cmd_blueprint)

    s = sub.add_parser("edit", help="apply one validated edit to a topology.yaml (comments kept): add/remove a device or cable, set an interface or device field")
    s.add_argument("file")
    s.add_argument("--op", required=True, help='JSON, e.g. \'{"op":"add_link","a":"pc:eth0","b":"sw"}\'; ops: add_node remove_node rename_node add_link remove_link set_link set_interface set_node add_intent remove_intent add_acl remove_acl set_acl_default add_vlan remove_vlan; a JSON list applies several, all or nothing')
    s.add_argument("-w", "--write", action="store_true", help="write the result back to the file (default: print it)")
    s.set_defaults(fn=cmd_edit)

    s = sub.add_parser("new", help="start a topology from a template (small-office, dual-wan, campus, leaf-spine); no name lists them")
    s.add_argument("template", nargs="?")
    s.add_argument("--size", type=int, help="how many hosts, access switches or leaves (see the list for each template's meaning and range)")
    s.add_argument("-o", "--output", help="write the file instead of printing it")
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("fix", help="suggest fixes for the problems that have one (undefined VLANs, MTU and bandwidth mismatches, LAG mode and LACP rate mismatches, shadowed ACL rules, ACL port without protocol, duplicate intents); --apply picks them")
    s.add_argument("file")
    s.add_argument("--apply", help="which suggestions to apply: a number, a list like 1,3, or all")
    s.add_argument("-w", "--write", action="store_true", help="write the result back to the file (default: print it)")
    s.set_defaults(fn=cmd_fix)

    s = sub.add_parser("schema", help="write the JSON Schema for topology.yaml")
    s.add_argument("-o", "--output")
    s.set_defaults(fn=cmd_schema)

    for cmd, h in (("import-clab", "Containerlab .clab.yml -> topology.yaml skeleton"), ("import-cml", "CML 2 lab YAML -> topology.yaml skeleton"),
                  ("import-eve", "EVE-NG lab (.unl XML) -> topology.yaml skeleton"), ("import-drawio", "draw.io diagram -> topology.yaml skeleton")):
        s = sub.add_parser(cmd, help=h)
        s.add_argument("path")
        s.add_argument("-o", "--output")
        s.add_argument("--check", action="store_true", help="run validate on the result")
        s.set_defaults(fn=cmd_import_lab)
    s = sub.add_parser("import-netbox", help="NetBox REST API dumps (JSON) -> topology.yaml skeleton")
    s.add_argument("--bundle", help="one JSON file with devices, interfaces, cables, ip_addresses, vlans (what `export netbox` writes)")
    s.add_argument("--devices")
    s.add_argument("--interfaces")
    s.add_argument("--cables")
    s.add_argument("--ip-addresses")
    s.add_argument("--vlans")
    s.add_argument("-o", "--output")
    s.add_argument("--check", action="store_true", help="run validate on the result")
    s.set_defaults(fn=cmd_import_lab)

    s = sub.add_parser("import-ipplan", help="reference/ipplan.json -> vlans: block")
    s.add_argument("path")
    s.set_defaults(fn=cmd_import_ipplan)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
