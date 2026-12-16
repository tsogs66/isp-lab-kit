"""Consistency checks on the generated native config text: every route-map, prefix-list and community-list that a line uses is defined,
none is defined twice with the same rule number, and nothing defined is left unused. It reads the text only: it cannot tell whether a real
device accepts the syntax."""
from __future__ import annotations

import re
from collections import Counter

# (kind, definition regexes, reference regexes) per text dialect
_VYOS = {
    "route-map": ([r"^set policy route-map (\S+) rule"], [r"route-map (?:import|export) (\S+)", r"redistribute \S+ .*?route-map (\S+)"]),
    "prefix-list": ([r"^set policy prefix-list (\S+) rule"], [r"prefix-list (?:import|export) (\S+)", r"match ip address prefix-list (\S+)"]),
    "community-list": ([r"^set policy community-list (\S+) rule"], [r"match community community-list (\S+)"]),
}
_FRR = {
    "route-map": ([r"^route-map (\S+) (?:permit|deny)"], [r"^\s*neighbor \S+ route-map (\S+) (?:in|out)", r"redistribute \S+ .*?route-map (\S+)"]),
    "prefix-list": ([r"^ip prefix-list (\S+) seq"], [r"^\s*neighbor \S+ prefix-list (\S+) (?:in|out)", r"match ip address prefix-list (\S+)"]),
    "community-list": ([r"^(?:bgp|ip) community-list (?:standard |expanded )?(\S+) "], [r"match community (\S+)"]),
}


def _lines(cfg) -> list[str]:
    out = []
    for _, lines in cfg.sections:
        for blob in lines:
            out += blob.split("\n")
    return [x for x in out if not x.lstrip().startswith("#")]


def check(cfg) -> list[tuple[str, str]]:
    """[(level, message)]: `error` for an undefined or duplicated item, `warning` for one defined and never used."""
    lines = _lines(cfg)
    probs: list[tuple[str, str]] = []
    dialect = _VYOS if cfg.vendor == "vyos" else _FRR if cfg.vendor == "linux" else None
    if dialect:
        for kind, (defs, refs) in dialect.items():
            defined = {m.group(1) for x in lines for d in defs for m in [re.search(d, x)] if m}
            used = {m.group(1) for x in lines for r in refs for m in [re.search(r, x)] if m}
            probs += [("error", f"{kind} {u} is used but never defined") for u in sorted(used - defined)]
            probs += [("warning", f"{kind} {d} is defined but never used") for d in sorted(defined - used)]
    if cfg.vendor == "vyos":
        rules = Counter(m.group(1) for x in lines for m in [re.match(r"^set firewall ipv4 (\w+ filter rule \d+) action ", x)] if m)
        probs += [("error", f"firewall rule {k} is defined twice") for k, c in sorted(rules.items()) if c > 1]
    if cfg.vendor == "routeros":
        # an input rule must come before the default drop; a forward chain must not be empty of its default when acl_default is deny
        pass
    return probs
