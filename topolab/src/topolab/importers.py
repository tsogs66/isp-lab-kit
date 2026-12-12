"""Import existing kit data into a topology skeleton."""
from __future__ import annotations

import json


def vlans_from_ipplan(path: str) -> list[dict]:
    """reference/ipplan.json (the kit's VLAN table) -> `vlans:` entries."""
    data = json.load(open(path, encoding="utf-8"))
    out = []
    for v in data.get("V", []):
        try:
            vid = int(v["id"])
        except (KeyError, ValueError):
            continue
        e = {"id": vid, "name": v.get("name") or f"VLAN{vid}"}
        sub = v.get("sub")
        if sub and "/" in sub:
            e["subnet"] = sub.split()[0]
        gw = (v.get("gw") or "").split(" ")[0]
        if gw and gw[0].isdigit():
            e["gateway"] = gw
        if v.get("purpose"):
            e["purpose"] = v["purpose"]
        out.append(e)
    return out
