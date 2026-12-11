import ipaddress as ip, json, sys
N=ip.ip_network
# vlan: id, name, purpose, subnet, gw/vip, addressing, carried, switch
V=[]
def v(i,name,purpose,sub,gw,addr,carried,sw,dhcp=None):
    V.append(dict(id=i,name=name,purpose=purpose,sub=sub,gw=gw,addr=addr,carried=carried,sw=sw,dhcp=dhcp))
for k in range(5):
    x=11+k
    v(str(x),"WAN-ISP%d"%(k+1),"ISP %d modem LAN (router mode, assumed)"%(k+1),"192.168.%d.0/24"%x,"192.168.%d.2 (CARP VIP)"%x,"Static. Modem .1, VIP .2, MAIN .3, BACKUP .4, .5-.20 reserved","Direct cables: modem LAN1 to MAIN LAN%d, modem LAN2 to BACKUP LAN%d"%(k+1,k+1),"Not on the switches (not tagged)")
v("21","TR-MT","Transit: edge to MikroTik BNG","10.21.0.0/29","10.21.0.1 (CARP VIP)","Static. MAIN .2, BACKUP .3, MikroTik .4, .5-.6 reserved (2nd MikroTik)","pfSense lagg0, MikroTik bond-up","Access on SW-A/B port 1; tagged on 25-26 and ISL")
v("41","TR-HOME","Transit: edge to home pfSense","10.41.0.0/29","10.41.0.1 (CARP VIP)","Static. MAIN .2, BACKUP .3, home pfSense .4, .5-.6 reserved","pfSense lagg0, home pfSense lagg","Access on SW-A/B port 2; tagged on 25-26 and ISL")
v("51","TR-LAB1","Transit: edge to ER7206 WAN1","10.51.0.0/29","10.51.0.1 (CARP VIP)","Static. MAIN .2, BACKUP .3, ER7206 .4","pfSense lagg0, ER7206 WAN1","Access on SW-A port 3; tagged on 25-26 and ISL")
v("52","TR-LAB2","Transit: edge to ER7206 WAN2 (verify)","10.52.0.0/29","10.52.0.1 (CARP VIP)","Static. MAIN .2, BACKUP .3, ER7206 .4","pfSense lagg0, ER7206 WAN2","Access on SW-B port 3; tagged on 25-26 and ISL")
v("60","SERVICES","Hosted apps on Proxmox (ISP panel, GenieACS, RADIUS, monitoring, cloudflared, Home Assistant, Omada controller)","10.60.0.0/24","10.60.0.1 (CARP VIP)","Static only. .2-.3 edge, .31-.42 containers, .50 Home Assistant VM, .51 Omada controller, .52-.99 your other apps, .200-.254 reserved","pfSense lagg0, Proxmox bond0 (tagged)","Tagged on SW-A/B port 4 (Proxmox), 25-26 and ISL")
v("99","MGMT","Device management plane only: switches, pfSense, Proxmox host, OOB laptop","10.99.0.0/24","10.99.0.1 (CARP VIP)","Static. MAIN .2, BACKUP .3, Proxmox .10/.11, SW-A .21, SW-B .22, admin hosts .100-.109","pfSense lagg0, switches, Proxmox host, OOB ports","Access on port 5 and 8 (OOB); tagged on port 4, 25-26 and ISL",dhcp=None)
v("none","SYNC","pfSense pfsync and config sync (direct cables)","10.100.0.0/29","n/a","Static. MAIN .1, BACKUP .2","LAN6-7 on both pfSense, two cables","Not on the switches")
v("20","PPPoE","PPPoE subscribers (CGNAT, per-session /32)","100.64.0.0/17","100.64.0.1 (MikroTik, local address)","Pool 100.64.0.2-100.64.127.254 from RADIUS or MikroTik pool","MikroTik, OLT, ONUs","Not on the switches; tagged on bond-olt and OLT GE1-2",dhcp=("100.64.0.2","100.64.127.254"))
v("30","IPoE","IPoE subscribers (CGNAT)","100.64.128.0/18","100.64.128.1 (MikroTik)","DHCP 100.64.128.10-100.64.191.254","MikroTik, OLT, ONUs","Not on the switches; tagged on bond-olt and OLT GE1-2",dhcp=("100.64.128.10","100.64.191.254"))
v("22","OLT-MGMT","WK-OLT-8PE management (out-of-band port, own cable)","10.22.0.0/29","10.22.0.1 (MikroTik ether5)","Static. MikroTik .1, OLT .2, .3-.6 reserved","MikroTik ether5 to OLT MGMT port","Untagged on that one cable. Not on the switches")
v("23","ONU-MGMT","ONU / CPE TR-069 management (to GenieACS only)","10.23.0.0/20","10.23.0.1 (MikroTik)","DHCP 10.23.0.10-10.23.15.250. .2-.9 reserved","OLT PON to ONU, bond-olt tagged to MikroTik","Tagged on bond-olt and OLT GE1-2. Not on the switches",dhcp=("10.23.0.10","10.23.15.250"))
v("24","SUBTEST-MGMT","Management of the TL-SG105E-SUB subscriber test bench switch","10.24.0.0/29","10.24.0.1 (MikroTik vlan24 on ether6)","Static. MikroTik .1, TL-SG105E-SUB .2, .3-.6 reserved","MikroTik ether6 (tagged), TL-SG105E-SUB P1","Tagged on MikroTik ether6 and SG105E-SUB P1 only. Not on the core switches")
v("40","HOME","Home LAN, Wi-Fi clients, PCs","10.40.0.0/24","10.40.0.1 (home pfSense)","DHCP 10.40.0.100-10.40.0.250. Static .10-.99","Home pfSense LAN3, TL-SG2210MP","Tagged on SG2210MP P1; access on PC ports",dhcp=("10.40.0.100","10.40.0.250"))
v("42","CCTV","Cameras and NVR","10.42.0.0/24","10.42.0.1 (home pfSense)","DHCP 10.42.0.100-10.42.0.250 (cameras). Static .2-.99","Home pfSense LAN4, Hikvision DS-3E1326P","Untagged, all ports PVID 42 on Hikvision",dhcp=("10.42.0.100","10.42.0.250"))
v("43","POE-LAN","AP management (EAP225 x2, EAP610, RG-RAP52-OD), TL-SG2210MP management","10.43.0.0/24","10.43.0.1 (home pfSense)","DHCP 10.43.0.100-10.43.0.250 with option 138 = 10.60.0.51 (Omada). Static .2 switch, .11-.14 APs (reservations), .15-.99 reserved","Home pfSense LAN3, TL-SG2210MP","Tagged on SG2210MP P1; untagged (native) on AP ports P2-P5",dhcp=("10.43.0.100","10.43.0.250"))
v("44","IOT","IoT Wi-Fi (2.4 GHz IoT SSID on every AP): plugs, TVs, sensors. Internet yes; reached by Home Assistant and monitoring; reaches only HA 8123/MQTT","10.44.0.0/24","10.44.0.1 (home pfSense)","DHCP 10.44.0.100-10.44.0.250. Static or reservations .2-.99","Home pfSense LAN3, TL-SG2210MP, IoT SSID on all 4 APs","Tagged on SG2210MP P1 and AP ports P2-P5; access on TV/IoT hub ports",dhcp=("10.44.0.100","10.44.0.250"))
v("45","GUEST","Guest Wi-Fi: internet only, client isolation, short leases","10.45.0.0/24","10.45.0.1 (home pfSense)","DHCP 10.45.0.100-10.45.0.250 (2 h lease). No static","Home pfSense LAN3, TL-SG2210MP","Tagged on SG2210MP P1; tagged on AP ports (Guest SSID)",dhcp=("10.45.0.100","10.45.0.250"))
v("46","AUTOMATION","Automation / OT: ESP32 Deye inverter reader and other wired controllers behind the unmanaged TL-SG1008P. No internet. Reached by Home Assistant and monitoring only","10.46.0.0/24","10.46.0.1 (home pfSense)","DHCP 10.46.0.100-10.46.0.250. Static or reservations .2-.99 (.10 ESP32 Deye reader, .11-.19 future ESP32 nodes)","Home pfSense LAN3, TL-SG2210MP P7, TL-SG1008P (all ports)","Tagged on SG2210MP P1; access (untagged only, PVID 46) on SG2210MP P7 to the TL-SG1008P",dhcp=("10.46.0.100","10.46.0.250"))
v("50","LAB","Lab hosts","10.50.0.0/24","10.50.0.1 (ER7206)","DHCP 10.50.0.100-10.50.0.250. Static .2-.99 (.2 TL-SG2008P, .3 TL-SG105E-LAB)","ER7206 P3, TL-SG2008P, TL-SG105E-LAB","Untagged (PVID 50) on every lab port; native on the P7/P8 trunks",dhcp=("10.50.0.100","10.50.0.250"))
v("55","LAB-TEST","Lab VLAN for VLAN-aware test gear (tagged port on the TL-SG105E-LAB). Same access rights as Lab","10.55.0.0/24","10.55.0.1 (ER7206)","DHCP 10.55.0.100-10.55.0.250. Static .2-.99","ER7206 P3 (tagged), TL-SG2008P P7-P8, TL-SG105E-LAB P1 and P5","Tagged on SG2008P P7 and P8 and SG105E-LAB P1 and P5; never untagged",dhcp=("10.55.0.100","10.55.0.250"))
# devices: name, iface, ip, vlanid, note
D=[]
def d(dev,ifc,ipa,vid,note=""):
    D.append(dict(dev=dev,ifc=ifc,ip=ipa,vlan=vid,note=note))
for k in range(5):
    x=11+k; s="192.168.%d."%x
    d("ISP%d modem"%(k+1),"LAN (LAN1 to MAIN, LAN2 to BACKUP)",s+"1",str(x),"Modem DHCP server OFF on LAN, or pool .100-.200")
    d("pfSense MAIN","LAN%d (ISP%d)"%(k+1,k+1),s+"3",str(x))
    d("pfSense BACKUP","LAN%d (ISP%d)"%(k+1,k+1),s+"4",str(x))
    d("CARP VIP","ISP%d"%(k+1),s+"2",str(x),"VHID %d"%x)
d("pfSense MAIN","SYNC (lagg1 LAN6+7)","10.100.0.1","none")
d("pfSense BACKUP","SYNC (lagg1 LAN6+7)","10.100.0.2","none")
for vid,nm,dn in (("21","TR_MT","MikroTik"),("41","TR_HOME","home pfSense"),("51","TR_LAB1","ER7206 WAN1"),("52","TR_LAB2","ER7206 WAN2")):
    pre="10.%s.0."%vid
    d("pfSense MAIN",nm+" (lagg0.%s)"%vid,pre+"2",vid)
    d("pfSense BACKUP",nm+" (lagg0.%s)"%vid,pre+"3",vid)
    d("CARP VIP",nm,pre+"1",vid,"VHID %s"%vid)
    d(dn,"uplink (bond-up / lagg / WAN)",pre+"4",vid,"RouterOS API and management address" if vid=="21" else "")
for vid,nm in (("60","SERVICES"),("99","MGMT")):
    pre="10.%s.0."%vid
    d("pfSense MAIN",nm+" (lagg0.%s)"%vid,pre+"2",vid)
    d("pfSense BACKUP",nm+" (lagg0.%s)"%vid,pre+"3",vid)
    d("CARP VIP",nm,pre+"1",vid,"VHID %s"%vid)
d("Proxmox host pve-mon","vmbr0.99","10.99.0.10","99","GUI https://10.99.0.10:8006")
d("Proxmox host pve-mon","nic3 (backup GUI)","10.99.0.11","99","No gateway")
d("TL-SG3428X SW-A","mgmt","10.99.0.21","99")
d("TL-SG3428X SW-B","mgmt","10.99.0.22","99")
d("OOB admin laptop","port 5","10.99.0.100","99","Range .100-.109 reserved for admin hosts")
d("MikroTik BNG","ether5 (OLT mgmt)","10.22.0.1","22")
d("MikroTik BNG","vlan23 on bond-olt","10.23.0.1","23")
d("MikroTik BNG","PPPoE local address","100.64.0.1","20","Virtual, no interface")
d("MikroTik BNG","vlan30 on bond-olt","100.64.128.1","30")
d("WK-OLT-8PE EPON OLT","out-of-band port","10.22.0.2","22","Set manually on first login (factory IP is used only for that step)")
d("Home pfSense","lagg (uplink)","10.41.0.4","41") if False else None
d("Home pfSense","LAN3 (VLAN 40)","10.40.0.1","40")
d("Home pfSense","LAN4 (CCTV)","10.42.0.1","42")
d("Home pfSense","LAN3 (VLAN 43)","10.43.0.1","43")
d("Home pfSense","LAN3 (VLAN 44)","10.44.0.1","44")
d("Home pfSense","LAN3 (VLAN 45)","10.45.0.1","45")
d("TL-SG2210MP","mgmt","10.43.0.2","43")
for i,(n,pt) in enumerate((("AP-1 TP-Link EAP225","SG2210MP P2"),("AP-2 TP-Link EAP225","SG2210MP P3"),("AP-3 TP-Link EAP610","SG2210MP P4"),("AP-4 Ruijie RG-RAP52-OD","SG2210MP P5"))):
    d(n,"PoE LAN, "+pt,"10.43.0.%d"%(11+i),"43","DHCP reservation on home pfSense" + ("; adopted by Omada" if "TP-Link" in n else "; standalone web UI (eWeb)"))
d("Home pfSense","LAN3 (VLAN 46)","10.46.0.1","46")
d("ESP32 Deye reader (ESPHome)","Ethernet via TL-SG1008P","10.46.0.10","46","DHCP reservation, or manual_ip in ESPHome")
d("TL-SG105E-LAB","mgmt (untagged 50)","10.50.0.3","50","Easy Smart: no management VLAN, answers on any VLAN it carries")
d("ER7206","LAN VLAN 55","10.55.0.1","55","verify the ER7206 VLAN interface menu")
d("MikroTik BNG","vlan24 on ether6","10.24.0.1","24")
d("TL-SG105E-SUB","mgmt (VLAN 24 tagged on P1, verify)","10.24.0.2","24","Easy Smart: no management VLAN, see the guide")
d("Hikvision DS-3E1326P","mgmt","10.42.0.2","42","Set static, DHCP client is on by default")
d("NVR","LAN","10.42.0.10","42","On Hikvision G2 (gigabit)")
d("ER7206","LAN (P3)","10.50.0.1","50")
d("TL-SG2008P","mgmt","10.50.0.2","50")
CT=[("101","cloudflared-1",31),("102","librenms",32),("103","grafana-loki",33),("104","ntopng",34),("105","influxdb",35),("106","freeradius",36),("107","smokeping",37),("108","uptime-kuma",38),("109","oxidized",39),("110","isp-panel",40),("111","genieacs",41),("112","cloudflared-2 (optional, other host)",42)]
VMS=[("120","home-assistant (HAOS VM)",50),("113","omada-controller (LXC)",51)]
for i,n,o in CT: d("CT %s %s"%(i,n),"eth0 tag 60","10.60.0.%d"%o,"60")
d("VM 120 home-assistant (HAOS)","net0 vmbr0 tag 60","10.60.0.50","60","Static, set in HA Settings > System > Network")
d("CT 113 omada-controller","eth0 tag 60","10.60.0.51","60","Omada Software Controller, web https://10.60.0.51:8043")
json.dump(dict(V=V,D=D,CT=CT,VMS=VMS),open("ipplan.json","w"),indent=1)
# ---- checks
errs=[]
subs={}
for x in V:
    n=N(x["sub"])
    for k,o in subs.items():
        if n.overlaps(o): errs.append("overlap %s %s"%(x["id"],k))
    subs[x["id"]+"/"+x["name"]]=n
vm={x["id"]:N(x["sub"]) for x in V if True}
# vlan ids unique except 'none'
ids=[x["id"] for x in V]
if len(ids)!=len(set(ids)): errs.append("dup vlan id")
seen={}
for x in D:
    a=ip.ip_address(x["ip"]); n=vm[x["vlan"]]
    if a not in n: errs.append("not in subnet %s %s"%(x["ip"],n))
    if a==n.network_address or (n.prefixlen<31 and a==n.broadcast_address): errs.append("net/bcast %s"%x["ip"])
    if x["ip"] in seen: errs.append("dup ip %s %s / %s"%(x["ip"],seen[x["ip"]],x["dev"]))
    seen[x["ip"]]=x["dev"]+" "+x["ifc"]
for x in V:
    if x["dhcp"]:
        n=vm[x["id"]]; lo,hi=map(ip.ip_address,x["dhcp"])
        if lo not in n or hi not in n or lo>hi: errs.append("dhcp range "+x["id"])
        for k,s in seen.items():
            a=ip.ip_address(k)
            if a in n and lo<=a<=hi: errs.append("static in dhcp %s %s"%(k,s))
# 100.64 within cgnat
cg=N("100.64.0.0/10")
for x in V:
    if x["sub"].startswith("100.64") and not N(x["sub"]).subnet_of(cg): errs.append("cgnat "+x["id"])
# routed: edge static routes cover every downstream subnet
edge_routes={"100.64.0.0/17":"10.21.0.4","100.64.128.0/18":"10.21.0.4","10.22.0.0/29":"10.21.0.4","10.23.0.0/20":"10.21.0.4","10.40.0.0/24":"10.41.0.4","10.42.0.0/24":"10.41.0.4","10.43.0.0/24":"10.41.0.4","10.44.0.0/24":"10.41.0.4","10.45.0.0/24":"10.41.0.4","10.46.0.0/24":"10.41.0.4","10.50.0.0/24":"10.51.0.4","10.55.0.0/24":"10.51.0.4","10.24.0.0/29":"10.21.0.4"}
connected={x["id"] for x in V if x["id"] in ("11","12","13","14","15","21","41","51","52","60","99","none")}
for x in V:
    if x["id"] in connected: continue
    if x["sub"] not in edge_routes: errs.append("no edge route "+x["id"]+" "+x["sub"])
for r,nh in edge_routes.items():
    if not any(ip.ip_address(nh) in N(vm[c]) for c in connected if c in vm): errs.append("nexthop not connected "+nh)
print("VLANs",len(V),"device IPs",len(D))
print("ERRORS:",errs if errs else "none")
sys.exit(1 if errs else 0)
