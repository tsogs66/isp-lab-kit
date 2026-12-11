#!/usr/bin/env python3
"""Draws docs/topology.svg (lab topology). Re-run after changing the layout."""
import os
W, H = 1500, 1060
out = []
def box(x, y, w, h, title, sub="", fill="#eef4ff", stroke="#3461c1", fs=15, dash=False):
    d = ' stroke-dasharray="6 4"' if dash else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2"{d}/>')
    out.append(f'<text x="{x+w/2}" y="{y+22}" text-anchor="middle" font-size="{fs}" font-weight="700" fill="#111">{title}</text>')
    for i, s in enumerate(sub.split("\n") if sub else []):
        out.append(f'<text x="{x+w/2}" y="{y+42+i*16}" text-anchor="middle" font-size="12" fill="#333">{s}</text>')
def line(x1, y1, x2, y2, color="#555", w=2, dash=False, label="", lx=None, ly=None):
    d = ' stroke-dasharray="5 4"' if dash else ""
    out.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{w}"{d}/>')
    if label:
        lx = lx if lx is not None else (x1+x2)/2 + 4; ly = ly if ly is not None else (y1+y2)/2
        out.append(f'<text x="{lx}" y="{ly}" font-size="11" fill="{color}">{label}</text>')
def text(x, y, s, fs=12, col="#333", anchor="start", bold=False):
    out.append(f'<text x="{x}" y="{y}" font-size="{fs}" fill="{col}" text-anchor="{anchor}"{" font-weight=\"700\"" if bold else ""}>{s}</text>')

# Internet / host NAT
box(600, 15, 300, 52, "Real internet", "via Proxmox host NAT (labinet 172.31.255.1)", "#f5f5f5", "#888")
# ISP sims
for i in range(5):
    x = 150 + i*250
    box(x, 105, 200, 62, f"lab-isp{i+1} (CT {9011+i})", f"192.168.{11+i}.1 · monitor {['1.1.1.1','8.8.8.8','9.9.9.9','1.0.0.1','8.8.4.4'][i]}", "#fff7e6", "#c78a00")
    line(750, 67, x+100, 105, "#999")
# edge pair
box(330, 245, 330, 80, "pf-main (VM 9021)", "pfSense CE · CARP MASTER · lagg0 FAILOVER\nISP1-5 .3 · VIPs .1 / .2", "#e8f7ee", "#1f8a4c")
box(840, 245, 330, 80, "pf-backup (VM 9022)", "pfSense CE · CARP BACKUP (skew 100)\nISP1-5 .4", "#e8f7ee", "#1f8a4c")
for i in range(5):
    x = 250 + i*250
    line(x, 167, 495, 245, "#c78a00", 1.5); line(x, 167, 1005, 245, "#c78a00", 1.5)
text(20, 200, "labisp1-5 = ISP modem", 11, "#c78a00")
text(20, 214, "LAN1 -> MAIN, LAN2 -> BACKUP", 11, "#c78a00")
line(660, 270, 840, 270, "#1f8a4c", 3, label="", )
line(660, 290, 840, 290, "#1f8a4c", 3)
text(750, 310, "SYNC lagg1 10.100.0.0/29", 11, "#1f8a4c", "middle")
# switches
box(280, 400, 380, 70, "SW-A = OVS labswa", "TL-SG3428X · P25/P26 trunk 21,41,51,52,60,99", "#eef4ff", "#3461c1")
box(840, 400, 380, 70, "SW-B = OVS labswb", "TL-SG3428X · mirror of SW-A", "#eef4ff", "#3461c1")
line(660, 425, 840, 425, "#3461c1", 4); line(660, 445, 840, 445, "#3461c1", 4)
text(750, 418, "ISL: LACP bond of 2 veth (C17/C18)", 11, "#3461c1", "middle")
line(450, 325, 420, 400, "#1f8a4c", 2, label="SFP1 (vtnet7)", lx=330, ly=372)
line(560, 325, 900, 400, "#1f8a4c", 2, dash=True, label="SFP2 (vtnet8)", lx=640, ly=352)
line(950, 325, 560, 400, "#1f8a4c", 2, dash=True)
line(1060, 325, 1060, 400, "#1f8a4c", 2, dash=True)
text(1070, 372, "BACKUP SFP1/SFP2", 11, "#1f8a4c")
# downstream
box(40, 560, 260, 82, "mt-bng (VM 9031)", "MikroTik CHR · bond-up ether1/2\n10.21.0.4 · PPPoE/IPoE · RADIUS", "#fdecef", "#c0392b")
box(360, 560, 250, 82, "pf-home (VM 9041)", "home pfSense · lagg LAN1/2\n10.41.0.4 · VLAN 40-45", "#e8f7ee", "#1f8a4c")
box(670, 560, 250, 82, "vyos-er7206 (VM 9051)", "VyOS = ER7206\nWAN1 10.51.0.4 · WAN2 10.52.0.4", "#f1ecfb", "#6c3fc1")
box(980, 560, 300, 82, "labsvc = Proxmox vmbr0", "OVS active-backup bond\nnic0 SW-A P4 / nic1 SW-B P4", "#eef4ff", "#3461c1")
for (sx, dx, lab) in ((380, 130, "P1 VLAN21"), (420, 450, "P2 VLAN41"), (460, 760, "P3 VLAN51"), (520, 1080, "P4 trunk")):
    line(sx, 470, dx, 560, "#3461c1", 2, label=lab, lx=(sx+dx)/2-30, ly=520)
for (sx, dx) in ((900, 210), (950, 520), (1000, 830), (1060, 1180)):
    line(sx, 470, dx, 560, "#3461c1", 1.5, dash=True)
text(1110, 520, "SW-B side (standby)", 11, "#3461c1")
box(1290, 400, 190, 62, "lab-admin (CT 9799)", "OOB laptop 10.99.0.100\nSW-B P5 VLAN 99", "#f5f5f5", "#666", 13)
line(1220, 430, 1290, 430, "#666")
# leaves
box(20, 720, 150, 96, "labpon", "OLT+PON stand-in\nplain trunk\n20 / 30 / 23 tagged", "#fff", "#c0392b", 14)
box(180, 720, 130, 96, "labolt", "lab-olt CT 9032\n10.22.0.2/29\n(stub, no EPON)", "#fff", "#c0392b", 14)
line(110, 642, 95, 720, "#c0392b", 2, label="ether3/4 bond-olt", lx=10, ly=690)
line(230, 642, 245, 720, "#c0392b", 2, label="ether5", lx=245, ly=690)
box(20, 860, 290, 100, "lab-subsim (VM 9033)", "BNG Blaster: N x PPPoE (20), N x IPoE (30)\nLinux pppd subscriber (ppp0)\ngenieacs-sim x5 HG8145X6-10 (23)", "#fdecef", "#c0392b", 14)
line(95, 816, 120, 860, "#c0392b", 2)
box(350, 720, 140, 96, "labhome", "TL-SG2210MP\nVLAN-aware\n40, 43, 44, 45", "#fff", "#1f8a4c", 14)
box(500, 720, 120, 96, "labcctv", "DS-3E1326P\nVLAN 42\nuntagged", "#fff", "#1f8a4c", 14)
line(440, 642, 420, 720, "#1f8a4c", 2); line(540, 642, 560, 720, "#1f8a4c", 2)
box(340, 860, 160, 100, "clients", "home-pc 9740 (40)\niot 9744 (44)\nguest 9745 (45)\not 9746 (46)", "#fff", "#1f8a4c", 14)
box(510, 860, 110, 100, "camera", "CT 9742\n(42)", "#fff", "#1f8a4c", 14)
line(420, 816, 420, 860, "#1f8a4c"); line(560, 816, 560, 860, "#1f8a4c")
box(690, 720, 200, 96, "lablan", "TL-SG2008P\nVLAN 50 untagged", "#fff", "#6c3fc1", 14)
line(795, 642, 790, 720, "#6c3fc1", 2)
box(690, 860, 200, 100, "lab-lab-pc (CT 9750)", "10.50.0.x DHCP\nlab reaches every network", "#fff", "#6c3fc1", 14)
line(790, 816, 790, 860, "#6c3fc1")
box(930, 720, 550, 240, "Services on VLAN 60 (unprivileged LXC)", "", "#f7fbff", "#3461c1", 15)
svcs = [("freeradius 9636", "10.60.0.36 · 1812/1813, CoA 3799"), ("genieacs 9641", "10.60.0.41 · 7547 / 7557 / 7567 / UI 3000"),
        ("isp-panel 9640", "10.60.0.40 · placeholder :80 :9080"), ("smokeping 9637", "10.60.0.37 · 5 monitor IPs"),
        ("uptime-kuma 9638", "10.60.0.38 · :3001 (Docker)"), ("cloudflared 9631", "10.60.0.31 · quick tunnel (test only)")]
for i, (a, b) in enumerate(svcs):
    x = 945 + (i % 2)*270; y = 755 + (i//2)*65
    box(x, y, 255, 55, a, b, "#fff", "#3461c1", 13)
line(1130, 642, 1130, 720, "#3461c1", 2)
# legend + jump
out.append('<rect x="20" y="985" width="1460" height="62" rx="8" fill="#fafafa" stroke="#ccc"/>')
text(35, 1008, "Legend: solid = active path · dashed = standby path · every lab bridge is isolated (no host IP) except labinet (ISP upstream NAT) and labjump.", 12)
text(35, 1030, "labjump 172.31.254.0/24 (host-only setup/OOB net): pf-main .2, pf-backup .3, mt-bng ether6 .4, subsim .33, pf-home .41, vyos .51, admin .100. LAB ONLY: does not exist in production.", 12)
svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="DejaVu Sans, Arial, sans-serif"><rect width="100%" height="100%" fill="white"/>' + "".join(out) + "</svg>"
dst = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "topology.svg")
open(dst, "w").write(svg); print("wrote", dst)
