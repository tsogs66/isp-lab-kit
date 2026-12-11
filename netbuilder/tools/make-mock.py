#!/usr/bin/env python3
"""Rebuild netbuilder/mock/ = sample 'qm list', 'pct list', 'qm config', 'pct config' output of a finished lab.

VM NICs come straight from the kit (scripts/lib/common.sh vm_nics + mac_for), CT NICs mirror 04-create-cts.sh.
Two NON-lab guests (VM 100, CT 101 on vmbr0) are added on purpose: the app must hide them and refuse to touch them.
Run: python3 netbuilder/tools/make-mock.py
"""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
NB = os.path.dirname(HERE); KIT = os.path.dirname(NB)
sys.path.insert(0, os.path.join(NB, "backend"))
from labmodel import LabModel, mac_for  # noqa: E402

M = LabModel(KIT)
c = M.c
OUT = os.path.join(NB, "mock")
for d in ("qemu", "lxc"):
    os.makedirs(os.path.join(OUT, d), exist_ok=True)

def kit_vm_nics(vmid):
    sh = 'STATE_DIR=/tmp/nb-mock-state; . "%s/scripts/lib/common.sh" >/dev/null 2>&1; vm_nics %s' % (KIT, vmid)
    out = subprocess.run(["bash", "-c", sh], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "LAB_CONF": os.path.join(KIT, "lab.conf")}).stdout
    rows = []
    for line in out.splitlines():
        idx, br, extra = (line.split("|") + ["", ""])[:3]
        rows.append((int(idx), br, extra))
    return rows

vm_spec = {9021: ("lab-pf-main", 2, 2048, "scsi0: local-lvm:vm-9021-disk-0,size=16G", "other"),
           9022: ("lab-pf-backup", 2, 2048, "scsi0: local-lvm:vm-9022-disk-0,size=16G", "other"),
           9031: ("lab-mt-bng", 2, 1024, "virtio0: local-lvm:vm-9031-disk-0,size=1G", "l26"),
           9033: ("lab-subsim", 2, 2048, "scsi0: local-lvm:vm-9033-disk-0,size=12G", "l26"),
           9041: ("lab-pf-home", 1, 1536, "scsi0: local-lvm:vm-9041-disk-0,size=12G", "other"),
           9051: ("lab-vyos-er7206", 1, 1024, "scsi0: local-lvm:vm-9051-disk-0,size=10G", "l26")}
status = {}
qm_list = ["      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID       "]
for vmid, (name, cores, mem, disk, ost) in vm_spec.items():
    lines = ["boot: order=%s" % disk.split(":")[0], "cores: %d" % cores, "cpu: host", "memory: %d" % mem, "name: %s" % name]
    for idx, br, extra in kit_vm_nics(vmid):
        v = "virtio=%s,bridge=%s,firewall=0" % (mac_for(vmid, idx), br)
        if extra:
            v += "," + extra
        lines.append("net%d: %s" % (idx, v))
    lines += ["numa: 0", "onboot: 0", "ostype: %s" % ost, disk, "serial0: socket", "tags: isp-lab", "vmgenid: 00000000-0000-4000-8000-0000000%05d" % vmid]
    open(os.path.join(OUT, "qemu", "%d.conf" % vmid), "w").write("\n".join(sorted(lines)) + "\n")
    qm_list.append("      %d %-20s running    %-10d %-12s %d" % (vmid, name, mem, disk.split("size=")[1].rstrip("G") + ".00", 100000 + vmid))
    status[str(vmid)] = dict(cpu=0.03 + (vmid % 7) / 100, mem=int(mem * 1048576 * 0.55), uptime=91234)
# lab-wifi5soft: a lab guest whose only NIC is the host bridge vmbr1. Topology and Cabling must draw it
# as a read-only external node and must not throw.
w = 9650
open(os.path.join(OUT, "qemu", "%d.conf" % w), "w").write("\n".join(sorted([
    "cores: 1", "cpu: host", "memory: 512", "name: lab-wifi5soft",
    "net0: virtio=%s,bridge=vmbr1,firewall=0" % mac_for(w, 0),
    "numa: 0", "onboot: 0", "ostype: l26", "tags: isp-lab",
])) + "\n")
qm_list.append("      %d %-20s running    %-10d %-12s %d" % (w, "lab-wifi5soft", 512, "8.00", 100000 + w))
status[str(w)] = dict(cpu=0.02, mem=int(512 * 1048576 * 0.4), uptime=91234)
# a production VM that must stay invisible
open(os.path.join(OUT, "qemu", "100.conf"), "w").write("cores: 4\nmemory: 8192\nname: nextcloud\nnet0: virtio=BC:24:11:00:01:00,bridge=vmbr0,tag=60\nostype: l26\n")
qm_list.append("       100 nextcloud            running    8192       64.00        4242")
open(os.path.join(OUT, "qm-list.txt"), "w").write("\n".join(qm_list) + "\n")

pct_list = ["VMID       Status     Lock         Name                "]
for g in M.guests:
    if g["kind"] != "ct":
        continue
    lines = ["arch: amd64", "cores: %d" % g["cores"], "features: nesting=1", "hostname: %s" % g["name"], "memory: %d" % g["mem"],
             "onboot: 0", "ostype: debian", "rootfs: local-lvm:vm-%d-disk-0,size=2G" % g["vmid"], "swap: 256", "tags: isp-lab", "unprivileged: 1"]
    for n in g["nics"]:
        ipv = n["addrs"][0]["ip"] if n["addrs"] else ""
        ip = "dhcp" if n["dhcp"] == "client" else ipv
        gw = n["gw"].split(" ")[0]
        v = "name=%s,bridge=%s,firewall=0" % (n["ct_name"], n["bridge"])
        if gw and ip != "dhcp":
            v += ",gw=%s" % gw
        v += ",hwaddr=%s,ip=%s" % (n["mac"], ip)
        if n["tag"]:
            v += ",tag=%s" % n["tag"]
        v += ",type=veth"
        lines.append("net%d: %s" % (n["idx"], v))
    if g["nics"][0]["dns"]:
        lines.append("nameserver: %s" % g["nics"][0]["dns"].split(" ")[0])
    if g["name"] == "lab-iot":
        # sample drift: someone moved the IoT client to VLAN 45 by hand, so the UI shows a planned/live mismatch
        lines = [l.replace(",tag=44,", ",tag=45,") for l in lines]
    open(os.path.join(OUT, "lxc", "%d.conf" % g["vmid"]), "w").write("\n".join(sorted(lines)) + "\n")
    st = "running"
    if g["name"] == "lab-cloudflared":
        st = "stopped"   # sample: one service stopped, so the dashboard shows red
    pct_list.append("%-10d %-10s %-12s %s" % (g["vmid"], st, "", g["name"]))
    status[str(g["vmid"])] = dict(cpu=0.004 + (g["vmid"] % 5) / 400, mem=int(g["mem"] * 1048576 * 0.35), uptime=0 if st != "running" else 90876)
open(os.path.join(OUT, "lxc", "101.conf"), "w").write("hostname: cloudflared-1\nmemory: 512\nnet0: name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:01:01,ip=10.60.0.31/24,gw=10.60.0.1,tag=60,type=veth\n")
pct_list.append("101        running                 cloudflared-1")
open(os.path.join(OUT, "pct-list.txt"), "w").write("\n".join(pct_list) + "\n")
json.dump(status, open(os.path.join(OUT, "status.json"), "w"), indent=1)

# canned health-check output (shapes copied from the real runs of 9-10 Dec 2026)
chk = os.path.join(OUT, "checks"); os.makedirs(chk, exist_ok=True)
open(os.path.join(chk, "failover_check.txt"), "w").write("""[ ok] probe home works
[ ok] probe lab works
[ ok] probe svc works
[ ok] probe sub works (ppp0 100.64.127.254)
[ ok] probe web works
[ ok] MikroTik reachable, 201 PPPoE sessions
  egress now: home=ISP4 lab=ISP5
""")
open(os.path.join(chk, "panel_paths.txt"), "w").write("PASS 1  panel -> MikroTik API 10.21.0.4:8728\nPASS 1b panel -> MikroTik API-SSL 10.21.0.4:8729\nPASS 2  panel -> OLT 10.22.0.2:80\nPASS 8  panel -> GenieACS NBI 10.60.0.41:7557\nPASS 8b panel -> RADIUS 10.60.0.36:1812\nPASS 10 panel -> internet (ICMP via GW_HOME)\nPASS 17 panel -> PayMongo 443\nPASS MGMT panel -> 10.99.0.2:443 blocked (S7 disabled)\npanel paths: 8 passed, 0 failed\n")
open(os.path.join(chk, "mt_ppp.txt"), "w").write("201\n")
open(os.path.join(chk, "bng_count.txt"), "w").write("200\n")
open(os.path.join(chk, "acs_devices.txt"), "w").write("5\n")
print("mock written to", OUT)
