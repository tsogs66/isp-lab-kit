#!/usr/bin/env python3
"""Import a curated subset of the NetBox devicetype-library into the Network Builder catalog.

The library is CC0-1.0 (public domain): https://github.com/netbox-community/devicetype-library
This tool runs at KIT BUILD time only. The result (netbuilder/catalog/netbox/*.yaml) ships in the kit, so the
dashboard never needs internet at runtime.

  git clone --depth 1 --filter=blob:none --sparse https://github.com/netbox-community/devicetype-library /tmp/dtl
  (cd /tmp/dtl && git sparse-checkout set device-types/MikroTik device-types/TP-Link ...)
  python3 netbuilder/tools/catalog-import.py --library /tmp/dtl            # uses netbuilder/catalog/import.yaml
  python3 netbuilder/tools/catalog-import.py --library /tmp/dtl --vendor MikroTik --dry-run

Only front-panel data ports are kept (copper, SFP/SFP+/SFP28/QSFP, PON). Console, power and module bays are
counted, not drawn. Wireless radios are counted. Logical interfaces (virtual, lag, bridge) are dropped.
"""
import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(NB, "backend"))
from catalog import media_of, slugify  # noqa: E402  (one mapping table, shared with the app)

LOGICAL = {"virtual", "bridge", "lag", "channel"}


def classify(vendor, model, ports, radios):
    """Device class from vendor + model name + ports. NetBox has no class field, so this is a heuristic;
    custom/corrections.yaml can override any model."""
    m = model.upper()
    pon = sum(1 for p in ports if p["media"] == "pon")
    wired = len(ports)
    if pon >= 2 or re.search(r"\bOLT\b|V1600|C300|C600|MA56|MA58|EA5800", m):
        return "olt"
    if pon == 1 or re.search(r"\bONU\b|\bONT\b|HG8|F6\d\d|ZXHN|OPTIXSTAR", m):
        return "onu"
    if vendor in ("Netgate", "Deciso", "OPNsense", "Fortinet", "Sophos", "WatchGuard", "Palo Alto") or \
            re.search(r"^(SRX|ASA|FPR|EUDEMON|USG\d|FIREPOWER)", m):
        return "firewall"
    if radios and wired <= 3:
        return "ap"
    if re.search(r"^(CCR|RB\d|RB[A-Z]|HAP|L009|E50|E60|CHATEAU|RBD|ATL)", m) and vendor == "MikroTik":
        return "router"
    if vendor == "TP-Link" and re.search(r"^(ER\d|TL-ER|TL-R|ER-)", m):
        return "router"
    if re.search(r"^(ISR|C8[0-9]{3}|C11\d\d|ASR|MX\d|ACX|AR\d|NE\d|ATN|UDM|UXG|UCG|USG|ER-|EDGEROUTER|NCS)", m):
        return "router"
    if vendor in ("Qotom",) or re.search(r"MINI ?PC|APPLIANCE", m):
        return "server"
    if wired >= 5:
        return "switch"
    return "device"


def convert(path, vendor_dir, lib):
    d = yaml.safe_load(open(path, encoding="utf-8")) or {}
    ports, radios, skipped = [], 0, {}
    for i in d.get("interfaces") or []:
        t = i.get("type", "other")
        if t in LOGICAL:
            skipped[t] = skipped.get(t, 0) + 1
            continue
        if t.startswith("ieee802.11") or t in ("other-wireless", "lte", "4g", "5g", "gsm", "cdma", "ieee802.15.1", "ieee802.15.4"):
            radios += 1
            continue
        med, spd = media_of(t)
        if med in ("internal",):
            skipped[t] = skipped.get(t, 0) + 1
            continue
        p = dict(name=str(i["name"]), type=t)
        if i.get("label") not in (None, "", i["name"]):
            p["label"] = str(i["label"])
        if i.get("mgmt_only"):
            p["mgmt"] = True
        if i.get("poe_mode"):
            p["poe"] = i["poe_mode"] + (("/" + i["poe_type"]) if i.get("poe_type") else "")
        p["media"] = med
        ports.append(p)
    vendor = d.get("manufacturer") or vendor_dir
    model = str(d.get("model") or os.path.basename(path).rsplit(".", 1)[0])
    out = dict(id=d.get("slug") or slugify(vendor + "-" + model), vendor=vendor, model=model,
               cls=classify(vendor, model, ports, radios), u_height=d.get("u_height", 0))
    if d.get("part_number") and str(d["part_number"]) != model:
        out["part_number"] = str(d["part_number"])
    out["file"] = os.path.relpath(path, lib).replace(os.sep, "/")
    ports_clean = [{k: v for k, v in p.items() if k != "media"} for p in ports]
    out["ports"] = ports_clean
    if radios:
        out["radios"] = radios
    cons = [c.get("type", "") for c in d.get("console-ports") or []]
    if cons:
        out["console"] = cons
    if d.get("module-bays"):
        out["module_bays"] = len(d["module-bays"])
    if d.get("comments"):
        mm = re.search(r"https?://[^\s)\]]+", str(d["comments"]))
        if mm:
            out["datasheet"] = mm.group(0)
    return out


def select(cfg_vendor, files, lib):
    inc = cfg_vendor.get("include")
    exc = cfg_vendor.get("exclude")
    field = cfg_vendor.get("match", "file")
    for f in files:
        base = os.path.basename(f)
        if field == "model":
            try:
                key = str((yaml.safe_load(open(f, encoding="utf-8")) or {}).get("model", ""))
            except Exception:
                continue
        else:
            key = base
        if inc and not re.search(inc, key):
            continue
        if exc and re.search(exc, key):
            continue
        yield f


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", required=True, help="path of a devicetype-library checkout")
    ap.add_argument("--config", default=os.path.join(NB, "catalog", "import.yaml"))
    ap.add_argument("--out", default=os.path.join(NB, "catalog", "netbox"))
    ap.add_argument("--vendor", action="append", help="only these vendor folders (repeatable)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
    try:
        commit = subprocess.run(["git", "-C", a.library, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        commit = ""
    today = datetime.date.today().isoformat()
    os.makedirs(a.out, exist_ok=True)
    total, summary = 0, []
    for v in cfg["vendors"]:
        vd = v["dir"]
        if a.vendor and vd not in a.vendor:
            continue
        files = sorted(glob.glob(os.path.join(a.library, "device-types", vd, "*.y*ml")))
        if not files:
            print("  [skip] %s: no files in the checkout" % vd)
            continue
        models, errors = [], 0
        for f in select(v, files, a.library):
            try:
                mdl = convert(f, vd, a.library)
            except Exception as e:  # noqa
                errors += 1
                print("  [warn] %s: %s" % (f, e))
                continue
            if len(mdl["ports"]) < cfg.get("min_ports", 1) and mdl["cls"] not in ("ap", "onu"):
                continue
            models.append(mdl)
        total += len(models)
        summary.append((vd, len(files), len(models), errors))
        if a.dry_run:
            continue
        doc = dict(source="netbox-community/devicetype-library", license="CC0-1.0",
                   url="https://github.com/netbox-community/devicetype-library", commit=commit, imported=today,
                   vendor=vd, priority=v.get("priority", 2), models=models)
        fn = os.path.join(a.out, slugify(vd) + ".yaml")
        with open(fn, "w", encoding="utf-8") as fh:
            fh.write("# Generated by netbuilder/tools/catalog-import.py from the NetBox devicetype-library (CC0-1.0).\n")
            fh.write("# Do not edit by hand: put fixes in netbuilder/catalog/corrections.yaml.\n")
            yaml.safe_dump(doc, fh, sort_keys=False, allow_unicode=True, width=200, default_flow_style=None)
    for vd, nf, nm, ne in summary:
        print("  %-12s %5d files -> %4d models%s" % (vd, nf, nm, ("  (%d errors)" % ne) if ne else ""))
    print("total %d models, library commit %s" % (total, commit[:12] or "?"))
    if not a.dry_run:
        json.dump(dict(commit=commit, imported=today, total=total, vendors=[s[0] for s in summary]),
                  open(os.path.join(a.out, "_import.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
