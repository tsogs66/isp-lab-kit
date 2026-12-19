"""Small, validated edits of a topology.yaml: add or remove a device or cable, set an interface, set a device field.

The text is edited with ruamel.yaml, so comments and layout are kept. An edit that would make the topology invalid is refused and nothing is changed.
The web UI's Edit dialog and `topolab edit` both call `apply_edit`; it writes nothing itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .addplan import PlanError, _dump, _ensure_list, _flow, _iface, _load, _node
from .checks import validate
from .loader import TopologyError, from_dict

OPS = ("add_node", "remove_node", "add_link", "remove_link", "set_interface", "set_node",
       "add_intent", "remove_intent", "add_acl", "remove_acl", "set_acl_default", "add_vlan", "remove_vlan",
       "rename_node", "set_link", "add_scenario", "remove_scenario", "batch")
LINK_FIELDS = {"role": str, "vlan": int, "description": str, "latency_ms": float, "bandwidth_mbps": float}
_FREE_TEXT = ("description", "comment", "purpose")
INTENT_FIELDS = ("proto", "port", "max_rtt_ms", "min_bandwidth_mbps")
EXPECT_FIELDS = ("intent", "from", "to", "reachable", "max_outage_ms")
ACL_FIELDS = ("src", "dst", "proto", "port", "comment", "log", "in_if", "out_if")
VLAN_FIELDS = ("subnet", "gateway", "purpose")
IFACE_FIELDS = {"addresses": list, "mode": str, "vlan": int, "native": int, "allowed": None, "shutdown": bool, "ospf_cost": int, "ospf_network": str,
                "ospf_priority": int, "mtu": int, "vips": list, "description": str, "lag_mode": str, "lacp_rate": str}
NODE_FIELDS = {"gateway": str, "gateway6": str, "role": str, "description": str, "position": list}


class EditError(ValueError):
    pass


def _tidy(doc, node: str | None, link_ids: list) -> list:
    """Remove what still points at a removed device or cable: intents and scenario expectations that name it, `node:`/`link:` entries of
    scenarios, and its place in HA groups. Returns short descriptions of what went."""
    gone = []
    ints = doc.get("intents") or []
    dead = [i for i in ints if node and node in (i.get("from"), i.get("to"))]
    for i in dead:
        ints.remove(i)
    if dead:
        gone.append(f"{len(dead)} intent(s)")
        if not ints:
            doc.pop("intents", None)
    names = {i.get("name") for i in dead}
    refs = ([f"node:{node}"] if node else []) + [f"link:{x}" for x in link_ids if x]
    nf = ne = 0
    for sc in doc.get("scenarios") or []:
        fail = sc.get("fail") or []
        for x in [x for x in fail if x in refs]:
            fail.remove(x)
            nf += 1
        exp = sc.get("expect") or []
        for e in [e for e in exp if e.get("intent") in names or (node and node in (e.get("from"), e.get("to")))]:
            exp.remove(e)
            ne += 1
    if nf:
        gone.append(f"{nf} failure entr{'y' if nf == 1 else 'ies'} in scenarios")
    if ne:
        gone.append(f"{ne} scenario expectation(s)")
    ng = 0
    for g in (doc.get("ha_groups") or []) if node else []:
        mem = g.get("members") or []
        if node in mem:
            mem.remove(node)
            ng += 1
    if ng:
        gone.append(f"{ng} HA group membership(s)")
    return gone


@dataclass
class EditResult:
    new_yaml: str
    summary: str
    added: list = field(default_factory=list)      # new diagnostics the edit causes: (level, code, message)
    removed: list = field(default_factory=list)    # diagnostics it clears


def _need(op: dict, *keys):
    for k in keys:
        if op.get(k) in (None, ""):
            raise EditError(f"the {op.get('op')} edit needs {k!r}")


def _split(ep: str):
    return (ep.split(":", 1) + [None])[:2] if ":" in ep else (ep, None)


def _free_name(node, prefix="eth"):
    used = {i["name"] for i in node.get("interfaces") or []}
    k = 0
    while f"{prefix}{k}" in used:
        k += 1
    return f"{prefix}{k}"


def _plain(v):
    return list(v) if isinstance(v, (list, tuple)) else v


def _check(doc, original_yaml: str) -> tuple:
    text = _dump(doc)
    try:
        topo = from_dict(_load_dict(text))
    except TopologyError as e:
        raise EditError(f"the edit would make the topology invalid: {e}") from e
    before = {(d.level, d.code, d.message) for d in validate(from_dict(_load_dict(original_yaml)))}
    after = {(d.level, d.code, d.message) for d in validate(topo)}
    return text, sorted(after - before), sorted(before - after)


def _load_dict(text: str) -> dict:
    import yaml
    return yaml.safe_load(text)


def _ensure_iface(node, name, **kw):
    i = _iface(node, name)
    if i is None:
        i = CommentedMap()
        i["name"] = name
        for k, v in kw.items():
            i[k] = v
        ifs = _ensure_list(node, "interfaces")
        ifs.append(_flow(dict(i)))
        i = ifs[-1]
    return i


def _endpoint(doc, ep: str, vlan=None):
    nname, iname = _split(ep)
    node = _node(doc, nname)
    if node is None:
        raise EditError(f"no device called {nname!r}")
    iname = iname or _free_name(node)
    created = _iface(node, iname) is None
    if created:
        kw = {"mode": "access", "vlan": int(vlan or 1)} if node.get("role") in ("switch", "olt") else {}
        _ensure_iface(node, iname, **kw)
    return nname, iname, created


# fields whose bare value is a device name; elsewhere a bare value equal to a device name (a BGP relationship "peer", say) is left alone
_BARE_KEYS = {"from", "to", "members", "servers", "bng", "node", "nodes", "switch", "olt", "router", "host", "gateway_node", "upstream"}


def _ref(v: str, old: str, new: str, key=None) -> str:
    """`old:interface` and the scenario form `node:old` become the new name; a bare `old` only under a field that holds device names."""
    if v == old:
        return new if key in _BARE_KEYS else v
    if v.startswith(old + ":"):
        return new + v[len(old):]
    if v == "node:" + old:
        return "node:" + new
    return v


def _rename(obj, old: str, new: str, key=None) -> int:
    """Rewrite every reference to device `old` in the document: a bare value equal to it, or `old:interface`. Free text and unrelated `name` fields are left alone."""
    n = 0
    if isinstance(obj, dict):
        for k in list(obj.keys()):
            v = obj[k]
            if isinstance(v, str):
                if k in _FREE_TEXT or k == "name":
                    continue
                nv = _ref(v, old, new, k)
                if nv != v:
                    obj[k] = nv
                    n += 1
            else:
                n += _rename(v, old, new, k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, str):
                if key in _FREE_TEXT:
                    continue
                nv = _ref(v, old, new, key)
                if nv != v:
                    obj[i] = nv
                    n += 1
            else:
                n += _rename(v, old, new, key)
    return n


def apply_edit(text: str, op: dict) -> EditResult:
    """Apply one edit (a dict with `op` and its arguments) to the YAML text. Raises EditError with a plain reason when it cannot be done."""
    kind = op.get("op")
    if kind not in OPS:
        raise EditError(f"unknown edit {kind!r}; use one of {', '.join(OPS)}")
    if kind == "batch":
        steps = op.get("ops")
        if not isinstance(steps, list) or not steps or not all(isinstance(s, dict) for s in steps):
            raise EditError("the batch edit needs 'ops': a non-empty list of edits")
        if any(s.get("op") == "batch" for s in steps):
            raise EditError("a batch cannot contain another batch")
        cur, parts = text, []
        for k, s in enumerate(steps, 1):
            try:
                r = apply_edit(cur, s)
            except EditError as e:
                raise EditError(f"step {k} ({s.get('op')}): {e}; nothing was changed") from e
            cur = r.new_yaml
            parts.append(r.summary)
        before = {(d.level, d.code, d.message) for d in validate(from_dict(_load_dict(text)))}
        after = {(d.level, d.code, d.message) for d in validate(from_dict(_load_dict(cur)))}
        return EditResult(cur, f"{len(steps)} edits: " + "; ".join(parts), sorted(after - before), sorted(before - after))
    try:
        doc = _load(text)
    except PlanError as e:
        raise EditError(str(e)) from e
    nodes, links = doc["nodes"], doc.get("links")
    if kind == "add_node":
        _need(op, "name", "role")
        if _node(doc, op["name"]) is not None:
            raise EditError(f"there is already a device called {op['name']!r}")
        n = CommentedMap()
        n["name"], n["role"] = op["name"], op["role"]
        nodes.append(n)
        summary = f"added {op['role']} {op['name']}"
    elif kind == "remove_node":
        _need(op, "node")
        n = _node(doc, op["node"])
        if n is None:
            raise EditError(f"no device called {op['node']!r}")
        nodes.remove(n)
        gone = [l for l in (links or []) if op["node"] in (str(l["a"]).split(":")[0], str(l["b"]).split(":")[0])]
        for l in gone:
            links.remove(l)
        summary = f"removed {op['node']} and {len(gone)} cable(s)"
        if op.get("tidy"):
            t = _tidy(doc, op["node"], [l.get("id") for l in gone])
            summary += " (also removed " + ", ".join(t) + ")" if t else " (nothing else referred to it)"
    elif kind == "add_link":
        _need(op, "a", "b")
        a, ai, ca = _endpoint(doc, op["a"], op.get("vlan"))
        b, bi, cb = _endpoint(doc, op["b"], op.get("vlan"))
        if a == b and ai == bi:
            raise EditError("a cable cannot join an interface to itself")
        links = doc.get("links")
        if links is None:
            doc["links"] = links = CommentedSeq()
        used = {str(l["a"]) for l in links} | {str(l["b"]) for l in links}
        for ep in (f"{a}:{ai}", f"{b}:{bi}"):
            if ep in used:
                raise EditError(f"{ep} already has a cable")
        lk = {"a": f"{a}:{ai}", "b": f"{b}:{bi}"}
        for k in ("id", "role", "vlan", "bandwidth_mbps", "latency_ms"):
            if op.get(k) not in (None, ""):
                lk[k] = op[k]
        links.append(_flow(lk))
        summary = f"cabled {a}:{ai} to {b}:{bi}" + (" (new interfaces: " + ", ".join(x for x, c in ((f'{a}:{ai}', ca), (f'{b}:{bi}', cb)) if c) + ")" if ca or cb else "")
    elif kind == "remove_link":
        if not op.get("id") and not (op.get("a") and op.get("b")):
            raise EditError("the remove_link edit needs 'id', or 'a' and 'b'")
        hit = [l for l in (links or []) if (op.get("id") and l.get("id") == op["id"]) or
               (op.get("a") and {str(l["a"]), str(l["b"])} == {op["a"], op["b"]})]
        if not hit:
            raise EditError("no such cable")
        for l in hit:
            links.remove(l)
        summary = f"removed cable {hit[0].get('id') or str(hit[0]['a']) + ' - ' + str(hit[0]['b'])}"
        if op.get("tidy"):
            t = _tidy(doc, None, [l.get("id") for l in hit])
            summary += " (also removed " + ", ".join(t) + ")" if t else " (nothing else referred to it)"
    elif kind == "set_interface":
        _need(op, "node", "name")
        n = _node(doc, op["node"])
        if n is None:
            raise EditError(f"no device called {op['node']!r}")
        i = _iface(n, op["name"])
        if i is None:
            raise EditError(f"{op['node']} has no interface {op['name']!r}")
        for k, v in (op.get("set") or {}).items():
            if k not in IFACE_FIELDS:
                raise EditError(f"interface field {k!r} cannot be set here; use one of {', '.join(IFACE_FIELDS)}")
            i[k] = _flow(_plain(v)) if isinstance(v, (list, tuple)) else v
        for k in op.get("unset") or []:
            if k not in IFACE_FIELDS:
                raise EditError(f"interface field {k!r} cannot be unset here")
            i.pop(k, None)
        summary = f"updated {op['node']}:{op['name']}"
    elif kind in ("add_intent", "remove_intent"):
        ints = doc.get("intents")
        if kind == "add_intent":
            _need(op, "name", "from", "to")
            if any(i.get("name") == op["name"] for i in ints or []):
                raise EditError(f"there is already an intent called {op['name']!r}")
            it = {"name": op["name"], "from": op["from"], "to": op["to"], "expect": op.get("expect") or "reachable"}
            for k in INTENT_FIELDS:
                if op.get(k) not in (None, ""):
                    it[k] = op[k]
            if ints is None:
                doc["intents"] = ints = CommentedSeq()
            ints.append(_flow(it))
            summary = f"added intent {op['name']}: {op['from']} -> {op['to']} ({it['expect']})"
        else:
            _need(op, "name")
            hit = [i for i in ints or [] if i.get("name") == op["name"]]
            if not hit:
                raise EditError(f"no intent called {op['name']!r}")
            ints.remove(hit[0])
            summary = f"removed intent {op['name']}"
    elif kind in ("add_scenario", "remove_scenario"):
        scs = doc.get("scenarios")
        _need(op, "name")
        if kind == "add_scenario":
            if any(s.get("name") == op["name"] for s in scs or []):
                raise EditError(f"there is already a scenario called {op['name']!r}")
            fail = op.get("fail") or []
            if not isinstance(fail, list) or not all(isinstance(x, str) for x in fail):
                raise EditError("'fail' is a list such as [\"node:fw\", \"link:fw-sw\"]")
            sc = {"name": op["name"]}
            if op.get("description"):
                sc["description"] = op["description"]
            sc["fail"] = list(fail)
            exp = op.get("expect") or []
            if not isinstance(exp, list) or not all(isinstance(x, dict) for x in exp):
                raise EditError("'expect' is a list of {intent: NAME} or {from: A, to: B}, each with optional reachable / max_outage_ms")
            clean = []
            for x in exp:
                bad = [k for k in x if k not in EXPECT_FIELDS]
                if bad:
                    raise EditError(f"an expect entry cannot set {', '.join(bad)} (allowed: {', '.join(EXPECT_FIELDS)})")
                clean.append(dict(x))
            if clean:
                sc["expect"] = clean
            if scs is None:
                doc["scenarios"] = scs = CommentedSeq()
            scs.append(_flow(sc))
            summary = f"added scenario {op['name']} (fails {', '.join(fail) or 'nothing'}, {len(clean)} expectation(s))"
        else:
            hit = [s for s in scs or [] if s.get("name") == op["name"]]
            if not hit:
                raise EditError(f"no scenario called {op['name']!r}")
            scs.remove(hit[0])
            if not scs:
                doc.pop("scenarios", None)
            summary = f"removed scenario {op['name']}"
    elif kind in ("add_acl", "remove_acl", "set_acl_default"):
        _need(op, "node")
        n = _node(doc, op["node"])
        if n is None:
            raise EditError(f"no device called {op['node']!r}")
        if kind == "set_acl_default":
            _need(op, "default")
            n["acl_default"] = op["default"]
            summary = f"{op['node']}: default ACL action is now {op['default']}"
        elif kind == "add_acl":
            _need(op, "action")
            rule = {"action": op["action"]}
            for k in ACL_FIELDS:
                if op.get(k) not in (None, ""):
                    rule[k] = op[k]
            acl = _ensure_list(n, "acl")
            pos = op.get("position")
            if pos is None or int(pos) >= len(acl):
                acl.append(_flow(rule))
            else:
                acl.insert(max(int(pos), 0), _flow(rule))
            summary = f"{op['node']}: added ACL rule {op['action']} {rule.get('src', 'any')} -> {rule.get('dst', 'any')}"
        else:
            acl = n.get("acl") or []
            try:
                idx = int(op["index"])
                if not 0 <= idx < len(acl):
                    raise IndexError
            except (KeyError, TypeError, ValueError, IndexError):
                raise EditError(f"the remove_acl edit needs 'index' between 0 and {len(acl) - 1}") from None
            acl.pop(idx)
            if not acl:
                n.pop("acl", None)
            summary = f"{op['node']}: removed ACL rule {idx}"
    elif kind in ("add_vlan", "remove_vlan"):
        vl = doc.get("vlans")
        if kind == "add_vlan":
            _need(op, "id", "name")
            if any(int(v.get("id")) == int(op["id"]) for v in vl or []):
                raise EditError(f"VLAN {op['id']} already exists")
            v = {"id": int(op["id"]), "name": op["name"]}
            for k in VLAN_FIELDS:
                if op.get(k) not in (None, ""):
                    v[k] = op[k]
            if vl is None:
                doc["vlans"] = vl = CommentedSeq()
            vl.append(_flow(v))
            summary = f"added VLAN {op['id']} {op['name']}"
        else:
            _need(op, "id")
            hit = [v for v in vl or [] if int(v.get("id")) == int(op["id"])]
            if not hit:
                raise EditError(f"no VLAN {op['id']}")
            vl.remove(hit[0])
            summary = f"removed VLAN {op['id']}"
    elif kind == "rename_node":
        _need(op, "node", "to")
        n = _node(doc, op["node"])
        if n is None:
            raise EditError(f"no device called {op['node']!r}")
        if _node(doc, op["to"]) is not None:
            raise EditError(f"there is already a device called {op['to']!r}")
        k = _rename(doc, op["node"], op["to"])
        n["name"] = op["to"]
        summary = f"renamed {op['node']} to {op['to']} ({k} reference(s) updated)"
    elif kind == "set_link":
        if not op.get("id") and not (op.get("a") and op.get("b")):
            raise EditError("the set_link edit needs 'id', or 'a' and 'b'")
        hit = [l for l in (links or []) if (op.get("id") and l.get("id") == op["id"]) or
               (op.get("a") and {str(l["a"]), str(l["b"])} == {op["a"], op["b"]})]
        if not hit:
            raise EditError("no such cable")
        for k, v in (op.get("set") or {}).items():
            if k not in LINK_FIELDS:
                raise EditError(f"cable field {k!r} cannot be set here; use one of {', '.join(LINK_FIELDS)}")
            hit[0][k] = v
        for k in op.get("unset") or []:
            if k not in LINK_FIELDS:
                raise EditError(f"cable field {k!r} cannot be unset here")
            hit[0].pop(k, None)
        summary = f"updated cable {hit[0].get('id') or str(hit[0]['a']) + ' - ' + str(hit[0]['b'])}"
    else:                                   # set_node
        _need(op, "node")
        n = _node(doc, op["node"])
        if n is None:
            raise EditError(f"no device called {op['node']!r}")
        for k, v in (op.get("set") or {}).items():
            if k not in NODE_FIELDS:
                raise EditError(f"device field {k!r} cannot be set here; use one of {', '.join(NODE_FIELDS)}")
            n[k] = _flow(v) if isinstance(v, list) else v
        for k in op.get("unset") or []:
            if k not in NODE_FIELDS:
                raise EditError(f"device field {k!r} cannot be unset here")
            n.pop(k, None)
        summary = f"updated {op['node']}"
    new, added, removed = _check(doc, text)
    return EditResult(new, summary, added, removed)
