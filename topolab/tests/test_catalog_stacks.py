from topolab import catalog, stacks
from topolab.addplan import AddSpec, plan_add
from topolab.cli import main

EX = "examples/isp-lab.topology.yaml"


def test_guest_templates_come_from_the_service_catalog():
    t = catalog.get("truenas")
    assert t.guest == "vm" and t.category == "server" and ("smb", 445, "tcp") in t.services
    assert "internet" in t.deny
    assert catalog.get("netbox").guest == "lxc"
    assert "docker-host" in catalog.TEMPLATES
    assert "grafana" not in catalog.TEMPLATES and "pfsense" not in catalog.TEMPLATES   # docker / core are not placed as hosts
    for old in ("pc", "nas", "server", "access-point"):
        assert old in catalog.TEMPLATES and not catalog.get(old).guest


def test_listing_exposes_guest_fields():
    row = next(r for r in catalog.listing() if r["id"] == "pbs")
    assert row["guest"] == "vm" and "vCPU" in row["guest_spec"]


def test_a_catalog_device_can_be_planned(capsys):
    text = open(EX, encoding="utf-8").read()
    import yaml
    doc = yaml.safe_load(text)
    sw = next(n["name"] for n in doc["nodes"] if n.get("role") == "switch" or n.get("kind") == "switch")
    vl = doc["vlans"][0]["id"] if isinstance(doc["vlans"], list) else next(iter(doc["vlans"]))
    plan = plan_add(text, AddSpec.from_dict({"template": "librenms", "name": "nms2", "switch": sw, "vlan": vl}))
    assert plan.new_yaml and "nms2" in plan.new_yaml
