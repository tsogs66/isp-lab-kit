#!/usr/bin/env python3
"""Write a fake pfSense config (JSON) for the mock harness: python3 make-initial-config.py out.json"""
import json, sys
ifs = {"wan": "ISP1", "lan": "SETUP"}
for i, n in enumerate(["ISP2", "ISP3", "ISP4", "ISP5", "SYNC", "OPT6", "TR_MT", "TR_HOME", "TR_LAB1", "TR_LAB2", "Services", "mgmt"], 1):
    ifs["opt%d" % i] = n
cfg = {
    "interfaces": {k: {"descr": v, "enable": ""} for k, v in ifs.items()},
    "gateways": {"gateway_group": [{"name": g} for g in ("GW_SUBS", "GW_HOME", "GW_LAB")],
                 "gateway_item": [{"name": "ISP%d_GW" % i} for i in range(1, 6)]},
    "aliases": {"alias": [
        {"name": "PRIVATE_NETS", "type": "network", "address": "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.000", "descr": "typo", "detail": "|||||"},
        {"name": "MY_OWN", "type": "host", "address": "1.2.3.4", "descr": "not mine", "detail": ""},
    ]},
    "filter": {"rule": [
        {"id": "", "tracker": "1000000001", "type": "pass", "interface": "wan", "ipprotocol": "inet", "descr": "ISP1 keep me"},
        {"id": "", "tracker": "1000000002", "type": "pass", "interface": "lan", "ipprotocol": "inet", "descr": "SETUP keep me"},
        {"id": "", "tracker": "1000000003", "type": "pass", "interface": "lan", "ipprotocol": "inet", "descr": "[KIT stray on SETUP - must not be touched]"},
        {"id": "", "tracker": "1000000004", "type": "pass", "interface": "opt5", "ipprotocol": "inet", "descr": "pfsync + XMLRPC"},
        {"id": "", "tracker": "1000000005", "type": "pass", "interface": "opt12", "ipprotocol": "inet", "descr": "Admin hosts to everything"},
        {"id": "", "tracker": "1000000006", "type": "pass", "interface": "opt12", "ipprotocol": "udp", "descr": "DNS and time"},
        {"id": "", "tracker": "1000000007", "type": "block", "interface": "opt12", "ipprotocol": "inet", "descr": "MGMT gets nothing else"},
        {"id": "", "tracker": "1000000008", "type": "pass", "interface": "opt12", "ipprotocol": "inet", "descr": "my own MGMT rule"},
        {"id": "", "tracker": "1000000009", "type": "pass", "interface": "opt11", "ipprotocol": "inet", "descr": "DNS and time"},
        {"id": "", "tracker": "1000000010", "type": "pass", "interface": "opt7", "ipprotocol": "inet", "descr": "hand rule on TR_MT"},
    ]},
}
json.dump(cfg, open(sys.argv[1], "w"), indent=1)
