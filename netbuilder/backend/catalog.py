"""Device model catalog + topology (Network Builder phase 0).

Catalog = every device model the dashboard knows:
  catalog/netbox/*.yaml   curated subset of the NetBox devicetype-library (CC0-1.0), made by tools/catalog-import.py
  catalog/custom/*.yaml   our own models (generic 1U firewall, mini PCs, generic L2 switches, kit-only gear)
  catalog/corrections.yaml fixes checked against vendor datasheets (NetBox has no "combo" port type, missing ports...)
Topology = which model each lab device is drawn as, and how its VM NICs map to the model's front-panel ports:
  topology/kit-default.yaml   shipped with the kit
  $NB_STATE_DIR/topology.yaml what the user changed in the Catalog tab (model per device, port overrides)
Nothing here talks to Proxmox. Assigning a model only changes how the device is drawn and checked.
"""
import copy
import glob
import os
import re
import threading
import time

import yaml

try:
    _Loader = yaml.CSafeLoader
except AttributeError:  # pragma: no cover
    _Loader = yaml.SafeLoader

CLASSES = ["switch", "router", "firewall", "olt", "onu", "ap", "server", "device"]
MEDIA = ["rj45", "combo", "sfp", "sfp+", "sfp28", "qsfp", "pon", "fiber", "other"]
CAGES = ("sfp", "sfp+", "sfp28", "qsfp", "pon", "fiber")
BRAND = {"MikroTik": "#1b1b1b", "Netgate": "#1d4e3a", "TP-Link": "#1f3b2d", "Generic": "#1c2a3a", "Ubiquiti": "#2b3440",
         "Cisco": "#123a5a", "Juniper": "#24323f", "HPE": "#2f3a35", "Hikvision": "#3a2424", "Huawei": "#3a1f1f",
         "ZTE": "#1f2f4a", "V-Solution": "#28324a", "Wolck": "#28324a", "Deciso": "#3a2a14", "OPNsense": "#3a2a14"}

_PON = {"epon": "EPON", "10g-epon": "10G-EPON", "gpon": "GPON", "xg-pon": "XG-PON", "xgs-pon": "XGS-PON", "bpon": "BPON",
        "ng-pon2": "NG-PON2", "25g-pon": "25G-PON", "50g-pon": "50G-PON"}


# Mar-Eng's order for the Catalog tab: MikroTik, TP-Link, generic, then the rest alphabetically
VENDOR_ORDER = ["MikroTik", "TP-Link", "Generic"]


def vendor_rank(v):
    return VENDOR_ORDER.index(v) if v in VENDOR_ORDER else len(VENDOR_ORDER)


def slugify(s):
    s = str(s).lower().replace("+", "-plus").replace("&", "-and-")
    return re.sub(r"[^a-z0-9_]+", "-", s).strip("-")


def _speed_txt(v):
    v = v.lower()
    if v.endswith("t"):
        return v[:-1].upper() + "T"
    return (v[:-1] if v.endswith("g") else v).upper() + ("G" if v.endswith("g") else "M") if v[-1] in "gm" else v.upper()


def media_of(t):
    """NetBox interface type -> (media, speed text). One table for importer, app and tests."""
    t = (t or "other").lower()
    if t in _PON:
        return "pon", _PON[t]
    m = re.match(r"^([\d.]+)(g|t)?base-(.+)$", t)
    if not m:
        if t.startswith("cisco-stack") or t.startswith("juniper-vcp") or t.startswith("extreme-") or t.startswith("hpe-"):
            return "internal", "stacking"
        return "other", t
    num, unit, rest = m.group(1), m.group(2) or "", m.group(3)
    sp = ("%s%s" % (num, {"g": "G", "t": "T"}.get(unit, "M"))) if unit else ("%sM" % num)
    if num == "1000" and not unit:
        sp = "1G"
    if rest in ("t", "tx", "t1"):
        return "rj45", sp + " RJ45"
    if rest.startswith("x-"):
        ff = rest[2:]
        if ff == "sfp":
            return "sfp", sp + " SFP"
        if ff == "sfpp":
            return "sfp+", sp + " SFP+"
        if ff in ("sfp28", "sfp56", "sfp112", "sfpdd", "dsfp"):
            return "sfp28", sp + " " + ff.upper()
        if ff.startswith("qsfp") or ff.startswith("osfp") or ff.startswith("cfp") or ff in ("cdfp", "cxp", "cpak"):
            return "qsfp", sp + " " + ff.upper().replace("QSFPP", "QSFP+")
        return "sfp", sp + " " + ff.upper()
    if rest in ("cr", "cu", "cx", "cx4") or rest.startswith("cr") or rest.startswith("k"):
        return "other", sp + " " + rest.upper()
    return "fiber", sp + " " + rest.upper() + " (fixed optic)"


def speed_of(media, speed):
    """'10G SFP+' -> 10000 (Mbit/s), for cable speed checks."""
    m = re.match(r"^([\d.]+)\s*([MGT])", speed or "")
    if not m:
        return None
    return float(m.group(1)) * {"M": 1, "G": 1000, "T": 1000000}[m.group(2)]


def _yaml_load(path):
    with open(path, encoding="utf-8") as f:
        return yaml.load(f, Loader=_Loader) or {}


def _expand(name):
    """'LAN{1..10}' -> ['LAN1', ..., 'LAN10'] (custom models write port ranges this way)."""
    m = re.search(r"\{(\d+)\.\.(\d+)\}", name)
    if not m:
        return [name]
    a, b = int(m.group(1)), int(m.group(2))
    return [name[:m.start()] + str(i) + name[m.end():] for i in range(a, b + 1)]


def norm_port(p):
    """Catalog port dict -> {name, label, media, speed, poe, mgmt, type}. Accepts NetBox 'type' or explicit media/speed."""
    out = []
    for nm in _expand(str(p["name"])):
        q = dict(name=nm)
        if p.get("type"):
            q["type"] = p["type"]
            q["media"], q["speed"] = media_of(p["type"])
        if p.get("media"):
            q["media"] = p["media"]
        if p.get("speed"):
            q["speed"] = p["speed"]
        q.setdefault("media", "other")
        q.setdefault("speed", "")
        lbl = p.get("label")
        if lbl and "{" in str(p["name"]) and "{" in str(lbl):
            lbl = _expand(str(lbl))[_expand(str(p["name"])).index(nm)]
        if lbl:
            q["label"] = str(lbl)
        for k in ("poe", "mgmt", "note"):
            if p.get(k):
                q[k] = p[k]
        out.append(q)
    return out


def summarize(ports):
    """[ports] -> '1x 2.5G RJ45, 7x 1G RJ45, 1x 10G SFP+' (in front-panel order of first appearance)."""
    order, cnt = [], {}
    for p in ports:
        k = p.get("speed") or p.get("media")
        if k not in cnt:
            order.append(k)
            cnt[k] = 0
        cnt[k] += 1
    return ", ".join("%dx %s" % (cnt[k], k) for k in order)


class Catalog:
    def __init__(self, nb_dir, cache_dir=None):
        self.dir = os.path.join(nb_dir, "catalog")
        self.cache = os.path.join(cache_dir, "catalog-cache.json") if cache_dir else None
        self.models, self.vendor_priority, self.meta = {}, {}, {}
        self.load()

    def _files(self):
        fs = sorted(glob.glob(os.path.join(self.dir, "netbox", "*.yaml")) + glob.glob(os.path.join(self.dir, "custom", "*.yaml")) +
                    [os.path.join(self.dir, "corrections.yaml")])
        return [[os.path.relpath(f, self.dir), int(os.path.getmtime(f)), os.path.getsize(f)] for f in fs if os.path.exists(f)]

    def load(self):
        """Parse the YAML files once; later starts read a JSON cache in the state dir (PyYAML without libyaml is slow)."""
        import json
        t0 = time.time()
        sig = self._files()
        if self.cache and os.path.exists(self.cache):
            try:
                c = json.load(open(self.cache))
                if c.get("sig") == sig and c.get("v") == 2:
                    self.models, self.vendor_priority, self.corrections, self.meta = c["models"], c["prio"], c["corr"], c["meta"]
                    self.meta["load_seconds"] = round(time.time() - t0, 2)
                    self.meta["cached"] = True
                    return
            except Exception:
                pass
        self._parse()
        if self.cache:
            try:
                tmp = self.cache + ".tmp"
                json.dump(dict(v=2, sig=sig, models=self.models, prio=self.vendor_priority, corr=self.corrections, meta=self.meta), open(tmp, "w"))
                os.replace(tmp, self.cache)
            except Exception:
                pass
        self.meta["load_seconds"] = round(time.time() - t0, 2)

    def _parse(self):
        models = {}
        prio = {}
        for fn in sorted(glob.glob(os.path.join(self.dir, "netbox", "*.yaml"))):
            d = _yaml_load(fn)
            v = d.get("vendor") or os.path.basename(fn)
            prio[v] = d.get("priority", 2)
            for m in d.get("models") or []:
                m = dict(m)
                m["source"] = "netbox"
                m["source_ref"] = dict(library=d.get("url", ""), file=m.get("file", ""), commit=d.get("commit", ""),
                                       license=d.get("license", "CC0-1.0"), imported=d.get("imported", ""))
                models[m["id"]] = m
        for fn in sorted(glob.glob(os.path.join(self.dir, "custom", "*.yaml"))):
            d = _yaml_load(fn)
            for m in (d.get("models") or [d]):
                m = dict(m)
                m.setdefault("source", "custom")
                m["source_ref"] = dict(file="catalog/custom/" + os.path.basename(fn), license="kit (own data)")
                models[m["id"]] = m
                prio.setdefault(m.get("vendor", "Generic"), 1 if m.get("vendor") == "Generic" else 2)
        for mid, m in models.items():
            m["ports"] = [q for p in (m.get("ports") or []) for q in norm_port(p)]
            m["corrections"] = []
        corr_file = os.path.join(self.dir, "corrections.yaml")
        self.corrections = _yaml_load(corr_file).get("corrections", {}) if os.path.exists(corr_file) else {}
        for mid, c in self.corrections.items():
            if mid in models:
                apply_correction(models[mid], c)
        for m in models.values():
            m["summary"] = summarize([p for p in m["ports"] if not p.get("mgmt")]) + (
                (" + %dx mgmt" % sum(1 for p in m["ports"] if p.get("mgmt"))) if any(p.get("mgmt") for p in m["ports"]) else "")
            m.setdefault("cls", "device")
        self.models, self.vendor_priority = models, prio
        imp = os.path.join(self.dir, "netbox", "_import.json")
        try:
            import json
            self.meta = json.load(open(imp))
        except Exception:
            self.meta = {}

    def get(self, mid):
        return self.models.get(mid)

    def vendors(self):
        cnt = {}
        for m in self.models.values():
            cnt[m["vendor"]] = cnt.get(m["vendor"], 0) + 1
        return sorted(({"vendor": v, "count": n, "priority": self.vendor_priority.get(v, 2)} for v, n in cnt.items()),
                      key=lambda x: (x["priority"], vendor_rank(x["vendor"]), x["vendor"].lower()))

    def search(self, q="", cls="", vendor="", media="", source="", limit=60, offset=0):
        q = (q or "").lower().strip()
        terms = q.split()
        out = []
        for m in self.models.values():
            if cls and m.get("cls") != cls:
                continue
            if vendor and m["vendor"] != vendor:
                continue
            if source == "corrected":
                if not m.get("corrections"):
                    continue
            elif source and m.get("source") != source:
                continue
            if media and not any(p["media"] == media for p in m["ports"]):
                continue
            hay = ("%s %s %s %s %s" % (m["vendor"], m["model"], m.get("part_number", ""), m["id"], m.get("cls", ""))).lower()
            if terms and not all(t in hay for t in terms):
                continue
            out.append(m)

        def rank(m):
            exact = 0 if q and (q == m["model"].lower() or q == m["id"]) else 1
            return (exact, self.vendor_priority.get(m["vendor"], 2), vendor_rank(m["vendor"]), m["vendor"].lower(), m["model"].lower())
        out.sort(key=rank)
        return len(out), [card(m) for m in out[offset:offset + limit]]

    def conflicts(self):
        """Every model whose catalog data was corrected against a datasheet."""
        return [dict(id=m["id"], vendor=m["vendor"], model=m["model"], corrections=m["corrections"])
                for m in self.models.values() if m["corrections"]]


def apply_correction(m, c):
    why = c.get("why", "datasheet correction")
    if c.get("cls"):
        m["cls"] = c["cls"]
    for k in ("ref", "ref_url", "brand", "ears", "layout", "resources", "emulation"):
        if c.get(k) is not None:
            m[k] = c[k]
    byname = {p["name"]: p for p in m["ports"]}
    for nm, ch in (c.get("ports") or {}).items():
        p = byname.get(nm)
        if not p:
            m["corrections"].append(dict(level="warn", text="correction for missing port %s skipped" % nm))
            continue
        b_media, b_speed, b_label = p["media"], p.get("speed", ""), p.get("label", "")
        p.update({k: v for k, v in ch.items()})
        if p["media"] != b_media or p.get("speed", "") != b_speed:
            p["corrected"] = True
            m["corrections"].append(dict(level="info", port=nm, text="%s (%s): NetBox says %s, now %s. %s" % (
                p.get("label") or nm, nm, b_speed or b_media, p.get("speed") or p["media"], why), url=c.get("url", "")))
        elif p.get("label", "") != b_label:
            p["relabelled"] = True
    for ap_ in c.get("add") or []:
        for q in norm_port(ap_):
            q["corrected"] = True
            m["ports"].append(q)
            m["corrections"].append(dict(level="info", port=q["name"], text="added missing port %s (%s). %s" % (q.get("label", q["name"]), q["speed"], why),
                                         url=c.get("url", "")))
    for nm in c.get("remove") or []:
        m["ports"] = [p for p in m["ports"] if p["name"] != nm]
        m["corrections"].append(dict(level="info", port=nm, text="removed port %s. %s" % (nm, why), url=c.get("url", "")))


def card(m):
    return dict(id=m["id"], vendor=m["vendor"], model=m["model"], cls=m.get("cls", "device"), source=m.get("source"),
                summary=m.get("summary", ""), ports=len(m["ports"]), corrected=bool(m["corrections"]),
                media=sorted({p["media"] for p in m["ports"]}, key=lambda x: MEDIA.index(x) if x in MEDIA else 99),
                part_number=m.get("part_number", ""))


# ----------------------------------------------------------------------------- faceplate layout
def auto_rows(ports, per_row=16):
    copper = [p for p in ports if p["media"] in ("rj45", "combo", "other") and not p.get("mgmt")]
    cages = [p for p in ports if p["media"] in CAGES and not p.get("mgmt")]
    mgmt = [p for p in ports if p.get("mgmt")]
    rows = []
    for grp in (copper + mgmt, cages):
        for i in range(0, len(grp), per_row):
            rows.append(grp[i:i + per_row])
    if rows and len(rows) == 2 and len(rows[0]) + len(rows[1]) <= 10 and len(rows[1]) <= 2:
        rows = [rows[0] + rows[1]]
    return [r for r in rows if r]


def layout_rows(model, ports):
    lay = model.get("layout") or {}
    byname = {p["name"]: p for p in ports}
    if lay.get("rows"):
        rows, used = [], set()
        for r in lay["rows"]:
            names = [n for x in r for n in _expand(str(x))]
            row = [byname[n] for n in names if n in byname]
            used.update(p["name"] for p in row)
            if row:
                rows.append(row)
        rest = [p for p in ports if p["name"] not in used]
        if rest:
            rows += auto_rows(rest)
        return rows
    return auto_rows(ports)


# ----------------------------------------------------------------------------- topology
class Topology:
    """Model + NIC-to-port mapping per lab device. Kit defaults overlaid with the user's changes."""

    def __init__(self, nb_dir, state_dir, catalog):
        self.kit_file = os.path.join(nb_dir, "topology", "kit-default.yaml")
        self.user_file = os.path.join(state_dir, "topology.yaml")
        self.cat = catalog
        self.lock = threading.Lock()
        self.kit = (_yaml_load(self.kit_file).get("devices") or {}) if os.path.exists(self.kit_file) else {}
        self.kit = {str(k): v for k, v in self.kit.items()}

    def user(self):
        """Catalog overrides from topology.yaml. A missing, empty, or unreadable file means "no overrides".
        An older or hand-edited file whose devices value is not a map must not take down the topology page."""
        if not os.path.exists(self.user_file):
            return {}
        try:
            raw = _yaml_load(self.user_file)
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        d = raw.get("devices") or {}
        if not isinstance(d, dict):
            return {}
        return {str(k): v for k, v in d.items() if isinstance(v, dict)}

    def save_user(self, devs):
        tmp = self.user_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("# Network Builder topology: your model choices and port overrides (Catalog tab). No Proxmox changes.\n")
            yaml.safe_dump(dict(version=1, devices=devs), f, sort_keys=False, allow_unicode=True)
        os.replace(tmp, self.user_file)

    def entry(self, dev):
        dev = str(dev)
        k = copy.deepcopy(self.kit.get(dev) or {})
        u = self.user().get(dev)
        src = "kit" if k else ""
        if u:
            src = "user"
            if u.get("model") and u["model"] != k.get("model"):
                k = dict(kit_spec=k.get("kit_spec"), kit_ports=k.get("ports"), kit_model=k.get("model"))
            for key, v in u.items():
                k[key] = v
        k["_source"] = src
        return k

    # ---- guests (routers, firewalls, servers): faceplate with VM NIC mapping
    def model_with_overrides(self, e):
        m = self.cat.get(e.get("model", ""))
        if not m:
            return None, []
        m = copy.deepcopy(m)
        notes = []
        ov = e.get("overrides") or {}
        byname = {p["name"]: p for p in m["ports"]}
        for nm, ch in ov.items():
            if nm in byname:
                p = byname[nm]
                before = p.get("speed") or p["media"]
                for k in ("media", "speed", "label", "poe"):
                    if ch.get(k) not in (None, ""):
                        p[k] = ch[k]
                p["overridden"] = True
                notes.append(dict(level="info", text="override %s: %s -> %s" % (p.get("label") or nm, before, p.get("speed") or p["media"])))
        for ap_ in e.get("add_ports") or []:
            for q in norm_port(ap_):
                q["overridden"] = True
                q["added"] = True
                m["ports"].append(q)
                notes.append(dict(level="info", text="override: added port %s (%s)" % (q.get("label") or q["name"], q["speed"] or q["media"])))
        rm = set(e.get("remove_ports") or [])
        if rm:
            m["ports"] = [p for p in m["ports"] if p["name"] not in rm]
            notes.append(dict(level="info", text="override: removed %s" % ", ".join(sorted(rm))))
        return m, notes

    def automap(self, e, model, nics):
        """Map VM NICs to the new model's ports. Keeps the kit's role badge per NIC and prefers the same media."""
        kit_ports = e.get("kit_ports") or {}
        kit_m = self.cat.get(e.get("kit_model", "")) or {}
        kit_media = {p["name"]: p["media"] for p in kit_m.get("ports", [])}
        by_nic = {}
        for pn, v in kit_ports.items():
            if v.get("nic") is not None:
                by_nic[int(v["nic"])] = dict(badge=v.get("badge", ""), media=kit_media.get(pn, ""))
        free = [p for p in model["ports"] if not p.get("mgmt")] + [p for p in model["ports"] if p.get("mgmt")]
        out = {}
        for idx in sorted(n["idx"] for n in nics):
            want = by_nic.get(idx, {}).get("media")
            pick = next((p for p in free if want and p["media"] == want), None) or (free[0] if free else None)
            if not pick:
                break
            free.remove(pick)
            out[pick["name"]] = dict(nic=idx, badge=by_nic.get(idx, {}).get("badge", ""))
        return out

    def faceplate(self, vmid, nics, peers=None):
        """Faceplate for a lab guest, or None when no model is assigned. nics = [{idx, key, ...}];
        peers = {nic idx: (media, speed, 'SW-A P25')} of the switch port each cable ends on (for cable checks)."""
        e = self.entry(vmid)
        if not e.get("model"):
            return None
        model, notes = self.model_with_overrides(e)
        conflicts = list(notes)
        if not model:
            return dict(missing_model=e["model"], conflicts=[dict(level="error", text="model %s is not in the catalog" % e["model"])])
        mapping = e.get("ports")
        if not isinstance(mapping, dict):
            mapping = self.automap(e, model, nics)
            if e.get("kit_model"):
                conflicts.append(dict(level="info", text="NICs auto-mapped to the new model's ports (role badges kept)"))
        byname = {p["name"]: p for p in model["ports"]}
        nic_ids = {n["idx"] for n in nics}
        mapped = {}
        for pn, v in mapping.items():
            if not isinstance(v, dict):
                continue
            if pn not in byname:
                conflicts.append(dict(level="error", text="mapping uses port %s, which the model %s does not have" % (pn, model["model"])))
                continue
            if v.get("nic") is not None:
                mapped[pn] = v
        rows = []
        for row in layout_rows(model, model["ports"]):
            rr = []
            for p in row:
                v = mapped.get(p["name"], {})
                nic = v.get("nic")
                try:
                    nic_i = None if nic is None else int(nic)
                except (TypeError, ValueError):
                    nic_i = None
                    nic = None
                if nic is not None and nic_i not in nic_ids:
                    conflicts.append(dict(level="warn", text="port %s is mapped to net%s, but the VM has no net%s" % (p.get("label") or p["name"], nic, nic)))
                    nic = None
                rr.append(dict(port=p.get("label") or p["name"], name=p["name"], nic=None if nic is None else nic_i, badge=v.get("badge", ""),
                               media=p["media"], speed=p.get("speed", ""), poe=p.get("poe", ""), note=v.get("note", "") or p.get("note", ""),
                               corrected=bool(p.get("corrected")), overridden=bool(p.get("overridden")), mgmt=bool(p.get("mgmt"))))
            rows.append(rr)
        used = set()
        for v in mapped.values():
            if isinstance(v, dict) and v.get("nic") is not None:
                try:
                    used.add(int(v["nic"]))
                except (TypeError, ValueError):
                    pass
        lab_only = sorted(nic_ids - used)
        if lab_only:
            kp = e.get("ports") if isinstance(e.get("ports"), dict) else {}
            badge = {}
            for v in kp.values():
                if isinstance(v, dict) and v.get("nic") is not None:
                    try:
                        badge[int(v["nic"])] = v.get("badge", "")
                    except (TypeError, ValueError):
                        pass
            rows.append([dict(port="net%d*" % i, name="net%d" % i, nic=i, badge=badge.get(i, ""), media="lab", speed="lab-only VM NIC",
                              note="This VM NIC has no port on the %s front panel (lab-only)." % model["model"], corrected=False, overridden=False, mgmt=False)
                         for i in lab_only])
            conflicts.append(dict(level="warn", text="%d VM NIC(s) have no front-panel port on %s: %s (drawn in a dashed lab-only strip)" % (
                len(lab_only), model["model"], ", ".join("net%d" % i for i in lab_only))))
        for c in model["corrections"]:
            conflicts.append(dict(c, level="info", text="catalog corrected: " + c["text"]))
        conflicts += self.spec_conflicts(e, rows)
        if peers:
            conflicts += cable_conflicts(rows, peers)
        return dict(model="%s %s" % (model["vendor"], model["model"]) if model["vendor"] != "Generic" else model["model"],
                    model_id=model["id"], vendor=model["vendor"], cls=model.get("cls"), source=model.get("source"), source_ref=model.get("source_ref"),
                    brand=model.get("brand") or BRAND.get(model["vendor"], "#26364d"), ears=bool(model.get("ears")),
                    ref=model.get("ref", ""), refUrl=model.get("ref_url", ""), rows=rows, conflicts=conflicts, topo_source=e["_source"],
                    overrides=dict(overrides=e.get("overrides") or {}, add_ports=e.get("add_ports") or [], remove_ports=e.get("remove_ports") or []))

    def spec_conflicts(self, e, rows):
        """Compare what the kit assumed (kit_spec, from the vendor datasheet) with the catalog model."""
        spec = e.get("kit_spec") or {}
        if not spec or e.get("kit_model") is not None:
            return []
        out = []
        by_label = {p["port"]: p for r in rows for p in r}
        for lbl, med in spec.items():
            p = by_label.get(lbl)
            if not p:
                out.append(dict(level="warn", text="kit drawing has port %s, the catalog model has no such port" % lbl))
            elif p["media"] != med:
                out.append(dict(level="warn", text="port %s: kit drawing says %s, catalog says %s (%s)" % (lbl, med, p["media"], p["speed"])))
        return out

    # ---- bridges (switches): per-port connector data
    def bridge_ports(self, bridge, port_names, legacy=None):
        """-> (info, {bridge port: {media, speed, poe, model_port, label}}, conflicts). legacy(name) -> (media, speed) kit spec."""
        e = self.entry(bridge)
        if not e.get("model"):
            return None, {}, []
        model, notes = self.model_with_overrides(e)
        if not model:
            return None, {}, [dict(level="error", text="model %s is not in the catalog" % e["model"])]
        data = [p for p in model["ports"] if not p.get("mgmt")]
        byname = {p["name"]: p for p in model["ports"]}
        bylabel = {p.get("label"): p for p in model["ports"] if p.get("label")}
        out, conflicts = {}, list(notes)
        for bp in port_names:
            p = byname.get(bp) or bylabel.get(bp)
            if not p:
                m = re.match(r"^[A-Za-z]*(\d+)$", bp)
                if m and 1 <= int(m.group(1)) <= len(data):
                    p = data[int(m.group(1)) - 1]
            if not p:
                continue
            out[bp] = dict(media=p["media"], speed=p.get("speed", ""), poe=p.get("poe", ""), model_port=p["name"], label=p.get("label", ""),
                           corrected=bool(p.get("corrected")), overridden=bool(p.get("overridden")))
            if legacy and e.get("kit_model") is None and not p.get("overridden"):
                lm, ls = legacy(bp)
                if lm not in ("virtual", "internal") and lm != p["media"]:
                    conflicts.append(dict(level="warn", text="%s %s: kit drawing says %s, catalog says %s" % (bridge, bp, ls, p.get("speed") or p["media"])))
        for c in model["corrections"]:
            conflicts.append(dict(c, level="info", text="catalog corrected: " + c["text"]))
        info = dict(model_id=model["id"], model="%s %s" % (model["vendor"], model["model"]) if model["vendor"] != "Generic" else model["model"],
                    vendor=model["vendor"], source=model.get("source"), ports_in_model=len(model["ports"]), topo_source=e["_source"])
        return info, out, conflicts

    # ---- changes from the Catalog tab (stored in $NB_STATE_DIR/topology.yaml)
    def assign(self, dev, model_id):
        if not self.cat.get(model_id):
            raise ValueError("unknown model %s" % model_id)
        with self.lock:
            u = self.user()
            k = self.kit.get(str(dev)) or {}
            if k.get("model") == model_id:
                u.pop(str(dev), None)          # back to the kit default
            else:
                u[str(dev)] = dict(model=model_id)
            self.save_user(u)

    def override(self, dev, port=None, change=None, add=None, remove=None, clear=None):
        with self.lock:
            u = self.user()
            e = u.get(str(dev))
            if e is None:
                k = self.kit.get(str(dev)) or {}
                if not k.get("model"):
                    raise ValueError("assign a model first")
                e = dict(model=k["model"])
                if k.get("ports"):
                    e["ports"] = k["ports"]
                if k.get("kit_spec"):
                    e["kit_spec"] = k["kit_spec"]
            if port and change:
                ok = {k2: v for k2, v in change.items() if k2 in ("media", "speed", "label", "poe") and v not in (None, "")}
                if "media" in ok and ok["media"] not in MEDIA:
                    raise ValueError("media must be one of %s" % ", ".join(MEDIA))
                e.setdefault("overrides", {})[port] = ok
            if add:
                if add.get("media") not in MEDIA or not re.match(r"^[A-Za-z0-9/+_. -]{1,24}$", str(add.get("name", ""))):
                    raise ValueError("new port needs a name (1-24 chars) and a media type")
                e.setdefault("add_ports", []).append(dict(name=str(add["name"]), media=add["media"], speed=str(add.get("speed", "")), label=str(add.get("label") or add["name"])))
            if remove:
                e.setdefault("remove_ports", [])
                if remove not in e["remove_ports"]:
                    e["remove_ports"].append(remove)
                e["add_ports"] = [p for p in e.get("add_ports") or [] if p["name"] != remove]
            if clear:
                for key in ("overrides", "add_ports", "remove_ports"):
                    e.pop(key, None)
            u[str(dev)] = e
            self.save_user(u)

    def reset(self, dev):
        with self.lock:
            u = self.user()
            u.pop(str(dev), None)
            self.save_user(u)


def cable_conflicts(rows, peers):
    """Faceplate port vs the switch port its cable ends on: copper into a cage, or a speed step-down."""
    out = []
    for r in rows:
        for p in r:
            if p["nic"] is None or p["media"] == "lab" or p["nic"] not in peers:
                continue
            pm, ps, where = peers[p["nic"]]
            if pm in ("virtual", "internal", "", None):
                continue
            a_cage, b_cage = p["media"] in CAGES, pm in CAGES
            if p["media"] == "combo" or pm == "combo":
                pass
            elif a_cage != b_cage:
                out.append(dict(level="warn", text="cable on %s (%s) ends on %s (%s): needs a copper SFP module or a media converter" % (
                    p["port"], p["speed"] or p["media"], where, ps)))
                continue
            sa, sb = speed_of(p["media"], p["speed"]), speed_of(pm, ps)
            if sa and sb and sa != sb:
                out.append(dict(level="info", text="cable on %s (%s) ends on %s (%s): the link runs at %s" % (
                    p["port"], p["speed"], where, ps, ("%gG" % (min(sa, sb) / 1000)) if min(sa, sb) >= 1000 else "%dM" % min(sa, sb))))
    return out
