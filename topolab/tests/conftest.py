import pytest

from topolab.loader import from_dict
from topolab.net import Net


def sw(name, ports, stp=True, prio=32768, svis=None):
    return {"name": name, "role": "switch", "stp": {"enabled": stp, "priority": prio},
            "interfaces": ports, "svis": svis or []}


def trunk(name, allowed="all", native=None, **kw):
    d = {"name": name, "mode": "trunk", "allowed": allowed}
    if native:
        d["native"] = native
    d.update(kw)
    return d


def build(nodes, links, **extra):
    return Net(from_dict({"nodes": nodes, "links": links, **extra}))


@pytest.fixture
def triangle():
    """3 switches in a ring, VLAN 10 everywhere, A has the best bridge priority."""
    def mk(stp):
        nodes = [sw(n, [trunk("p1", [10]), trunk("p2", [10])], stp=stp, prio=p)
                 for n, p in (("A", 4096), ("B", 8192), ("C", 32768))]
        links = [{"id": "AB", "a": "A:p1", "b": "B:p1"},
                 {"id": "BC", "a": "B:p2", "b": "C:p1"},
                 {"id": "CA", "a": "C:p2", "b": "A:p2"}]
        return build(nodes, links)
    return mk
