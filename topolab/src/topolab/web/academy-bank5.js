/* topolab academy: "read the output" exercises. Real-world device and OS output (generic, vendor-neutral wording) with
   freshly randomised values; the learner interprets it like a technician reading a terminal. */
'use strict';
{
const mac=()=>Array.from({length:3},()=>rnd(65536).toString(16).padStart(4,'0')).join('.');
const gi=(a,b)=>`Gi${a}/0/${b}`;
const pre=t=>`<pre>${t}</pre>`;
const YN=['Yes','No'];

/* ---- tier 1: interface counters ---- */
ex(1,()=>{
  const n=1+rnd(24),port=gi(1,n),V=[
    {a:'Duplex mismatch',s:`${port} is up, line protocol is up\n  Half-duplex, 100Mb/s\n  ${rnd(30)} input errors, ${rnd(30)} CRC\n  ${300+rnd(900)} late collision, ${rnd(20)} deferred`,
     w:'Late collisions on a half-duplex port mean the far end is sending as if it were full duplex: the two ends disagree about duplex. Fix: set both ends to auto-negotiate (or both to the same fixed speed and duplex).'},
    {a:'Bad cable, connector or interference',s:`${port} is up, line protocol is up\n  Full-duplex, 1000Mb/s\n  ${8000+rnd(90000)} input errors, ${8000+rnd(90000)} CRC, 0 frame, 0 overrun\n  0 late collision`,
     w:'Many CRC errors on a full-duplex link means frames are being corrupted on the wire: replace the patch cable, check the connector, look for interference or a damaged run.'},
    {a:'The port is administratively shut down',s:`${port} is administratively down, line protocol is down\n  Full-duplex, 1000Mb/s\n  0 input errors, 0 CRC`,
     w:'"administratively down" means someone ran shutdown on the port; it is a configuration state, not a cable fault. Enable it with no shutdown.'},
    {a:'No fault: the counters are clean',s:`${port} is up, line protocol is up\n  Full-duplex, 1000Mb/s\n  ${rnd(3)} input errors, 0 CRC, 0 frame, 0 overrun\n  0 late collision`,
     w:'Link up, full duplex at the expected speed and almost no errors: nothing to fix here, so look further up the stack.'}];
  const v=pick(V);
  return{title:'Read the interface counters',html:`A user complains the connection is slow. You run <code>show interfaces ${port}</code>:${pre(v.s)}`,
    f:[{l:'Most likely cause',a:v.a,o:V.map(x=>x.a)}],why:v.w}});

/* ---- tier 2: MAC address table ---- */
ex(2,()=>{
  const ports=shuf([2,3,5,8,12,14]).slice(0,4).map(n=>gi(1,n)),vl=pick([10,20,30]),rows=ports.map(p=>({m:mac(),v:vl,p})),unknown=rnd(3)==0,target=unknown?mac():pick(rows).m;
  const ans=unknown?'Flooded to every other port in the VLAN':rows.find(r=>r.m==target).p;
  const opts=unknown?[...ports,'Flooded to every other port in the VLAN']:[...ports,'Flooded to every other port in the VLAN'];
  return{title:'Read the MAC address table',html:`<code>show mac address-table vlan ${vl}</code>${pre('Vlan   Mac Address       Type      Ports\n'+rows.map(r=>`${String(r.v).padEnd(7)}${r.m}   DYNAMIC   ${r.p}`).join('\n'))}A frame arrives in VLAN ${vl} addressed to <b>${target}</b>. What does the switch do with it?`,
    f:[{l:'The switch sends it',a:ans,o:opts}],why:unknown?'The destination MAC is not in the table (unknown unicast), so the switch floods the frame out of every other port in that VLAN until the host answers and is learned.':`The table maps that MAC to ${ans}, so the frame is forwarded only out of that port.`}});

/* ---- tier 2: trunk output ---- */
ex(2,()=>{
  const nat=pick([1,1,1,99]),a=10*(1+rnd(3)),b=a+10+10*rnd(3),r0=40+rnd(10),r1=r0+2+rnd(4),allowed=`${a},${b},${r0}-${r1}`,v=pick([a,b,r0+1,a+5,b+3,r1+10]);
  const yes=v==a||v==b||(v>=r0&&v<=r1);
  return{title:'Read the trunk output',html:`<code>show interfaces trunk</code>${pre('Port    Mode   Encapsulation  Status     Native vlan\nGi1/0/24  on     802.1q         trunking   '+nat+'\n\nPort    Vlans allowed on trunk\nGi1/0/24  '+allowed)}`,
    f:[{l:`Is VLAN ${v} carried on this trunk?`,a:yes?'Yes':'No',o:YN},{l:'Native (untagged) VLAN',a:String(nat),num:true}],why:`The allowed list is ${allowed}, so VLAN ${v} is ${yes?'':'not '}carried. The native VLAN is the one sent untagged: ${nat}. A mismatch of native VLAN or allowed list between the two ends is a classic cause of "works on one switch, not the other".`}});

/* ---- tier 3: ping output ---- */
ex(3,()=>{
  const init=pick([64,128,255]),hops=2+rnd(12),ttl=init-hops,sent=4,lost=pick([0,1,2,3]),dst=`10.${rnd(250)}.${rnd(250)}.${1+rnd(250)}`;
  const lines=[];const losti=new Set(shuf([0,1,2,3]).slice(0,lost));
  for(let i=0;i<sent;i++)lines.push(losti.has(i)?'Request timed out.':`Reply from ${dst}: bytes=32 time=${2+rnd(40)}ms TTL=${ttl}`);
  const pct=Math.round(100*lost/sent);
  return{title:'Read the ping output',html:`${pre('C:\\> ping '+dst+'\n\n'+lines.join('\n')+'\n\nPackets: Sent = '+sent+', Received = '+(sent-lost)+', Lost = '+lost)}`,
    f:[{l:'Packet loss (%)',a:String(pct),num:true},{l:'Initial TTL of the sender (64, 128 or 255)',a:String(init),o:['64','128','255']},{l:'Routers on the path (initial TTL − received TTL)',a:String(hops),num:true}],
    why:`${lost} of ${sent} lost = ${pct}%. Common initial TTLs are 64 (Linux/macOS), 128 (Windows) and 255 (routers and many network devices); the nearest value above ${ttl} is ${init}, so the packet crossed ${init} − ${ttl} = ${hops} routers.`}});

/* ---- tier 3: host IP configuration ---- */
ex(3,()=>{
  const x=1+rnd(200),y=10+rnd(200),V=[
    {a:'The gateway is outside the host subnet',gw:`192.168.${x+1}.1`,why:`The host is in 192.168.${x}.0/24 but the gateway 192.168.${x+1}.1 is in a different subnet, so the host can never ARP for it: nothing leaves the subnet. Fix the gateway or the mask.`},
    {a:'The gateway address equals the host address',gw:`192.168.${x}.${y}`,why:'A host cannot use its own address as the gateway; it is a typing mistake (or a duplicate address). Use the router\'s interface address.'},
    {a:'The configuration is valid',gw:`192.168.${x}.1`,why:`Host and gateway are in the same /24 and are different addresses: the addressing is fine, so look at the gateway, routing or DNS next.`}];
  const v=pick(V);
  return{title:'Read the IP configuration',html:`A PC reaches local printers but nothing else. <code>ipconfig</code> shows:${pre('IPv4 Address . . . : 192.168.'+x+'.'+y+'\nSubnet Mask  . . . : 255.255.255.0\nDefault Gateway . : '+v.gw)}`,
    f:[{l:'What is wrong?',a:v.a,o:V.map(q=>q.a)}],why:v.why}});

/* ---- tier 3: traceroute ---- */
ex(3,()=>{
  const n=8,dst=`203.0.113.${1+rnd(200)}`,rt=i=>`${1+rnd(9)+i*3} ms`,hop=(i,ok)=>ok?` ${i}  10.${i}.0.1  ${rt(i)}  ${rt(i)}  ${rt(i)}`:` ${i}  * * *`;
  const kind=pick(['stop','filtered','ok']),k=3+rnd(3);let L=[];
  for(let i=1;i<=n;i++){const ok=kind=='stop'?i<=k:kind=='filtered'?i!=k:true;L.push(i==n&&ok?` ${i}  ${dst}  ${rt(i)}  ${rt(i)}  ${rt(i)}`:hop(i,ok))}
  const V={stop:{r:'No',v:'There is a fault at or just after the last hop that answered',why:`Every hop from ${k+1} on times out and the destination never answers: the packet is lost after hop ${k} (missing route, ACL, or a down link just beyond it). Look at hop ${k}'s routing table and the link after it.`},
    filtered:{r:'Yes',v:'Normal: that router just does not answer ICMP',why:`Hop ${k} shows * * * but hops after it answer and the destination is reached, so traffic passes through hop ${k}; the router simply does not send ICMP time-exceeded replies. Not a fault.`},
    ok:{r:'Yes',v:'No fault: the path is complete',why:'Every hop answers and the destination is reached; latency rises gently along the path, which is normal.'}}[kind];
  return{title:'Read the traceroute',html:`<code>traceroute ${dst}</code>${pre(L.join('\n'))}`,
    f:[{l:'Is the destination reached?',a:V.r,o:YN},{l:'Verdict',a:V.v,o:['There is a fault at or just after the last hop that answered','Normal: that router just does not answer ICMP','No fault: the path is complete']}],why:V.why}});

/* ---- tier 4: OSPF neighbours ---- */
ex(4,()=>{
  const V=[
    {st:'FULL/DR',a:'Healthy: adjacency formed and databases are synchronised',why:'FULL means the neighbours have exchanged their link-state databases: a working adjacency. (On Ethernet one side is also DR or BDR.)'},
    {st:'2WAY/DROTHER',a:'Normal: two routers that are neither DR nor BDR stay at 2-Way',why:'On a broadcast segment only the DR and BDR form full adjacencies with everyone; two DROTHER routers correctly stay at 2-Way. It is not a fault.'},
    {st:'EXSTART/DR',a:'Stuck while exchanging databases: suspect an MTU mismatch',why:'Neighbours that sit in ExStart/Exchange usually disagree about the interface MTU (their database description packets are dropped). Make the MTUs match.'},
    {st:'INIT/-',a:'One-way hellos: we hear them but they do not hear us',why:'Init means we received their Hello but our own Hello does not reach them (or they do not list us): check ACLs, mismatched timers or authentication and that Layer 2 works in both directions.'}];
  const v=pick(V),id=`${rnd(200)+1}.${rnd(200)+1}.${rnd(200)+1}.${rnd(200)+1}`,addr=`10.0.${rnd(100)}.${2+rnd(200)}`;
  return{title:'Read the OSPF neighbour table',html:`<code>show ip ospf neighbor</code>${pre('Neighbor ID      Pri   State        Dead Time   Address       Interface\n'+id.padEnd(16)+'1     '+v.st.padEnd(13)+'00:00:3'+rnd(10)+'     '+addr.padEnd(14)+'Gi0/1')}`,
    f:[{l:'What does this state mean?',a:v.a,o:V.map(q=>q.a)}],why:v.why}});

/* ---- tier 4: routing table ---- */
ex(4,()=>{
  const lan=`192.168.${1+rnd(100)}.0/24`,gw=`192.168.${lan.split('.')[2]}.1`,V=[
    {a:'There is no default route',t:`Gateway of last resort is not set\n\nC    ${lan} is directly connected, Gi0/0\nS    10.20.0.0/16 [1/0] via ${gw}`,why:'Without a default route (0.0.0.0/0) anything not in a more specific route is dropped: the Internet is unreachable. Add 0.0.0.0/0 via the ISP next hop.'},
    {a:'The default route is present: the fault is elsewhere',t:`Gateway of last resort is ${gw} to network 0.0.0.0\n\nC    ${lan} is directly connected, Gi0/0\nS*   0.0.0.0/0 [1/0] via ${gw}`,why:'The router knows where to send unknown destinations, so the local table is fine; check the next hop, NAT, the ISP or the return path.'},
    {a:'The default route\'s next hop is not in any connected subnet',t:`Gateway of last resort is 172.31.9.1 to network 0.0.0.0\n\nC    ${lan} is directly connected, Gi0/0\nS*   0.0.0.0/0 [1/0] via 172.31.9.1`,why:'A next hop must be reachable through a connected route. 172.31.9.1 is not inside 192.168.x.0/24, so the router cannot resolve it and the default route is unusable. Correct the next hop address.'}];
  const v=pick(V);
  return{title:'Read the routing table',html:`Users cannot reach the Internet. <code>show ip route</code>${pre(v.t)}`,f:[{l:'What does the table tell you?',a:v.a,o:V.map(q=>q.a)}],why:v.why}});

/* ---- tier 4: DNS lookup output ---- */
ex(4,()=>{
  const srv=`192.168.${rnd(100)}.${2+rnd(200)}`,ip=`93.184.${rnd(250)}.${1+rnd(250)}`,V=[
    {a:'The name resolved: it has an A record',t:`Server:  ${srv}\nAddress: ${srv}#53\n\nNon-authoritative answer:\nName:    example.org\nAddress: ${ip}`,two:ip,why:`The server answered with an address (${ip}); "non-authoritative" only means the answer came from a cache.`},
    {a:'The name does not exist (NXDOMAIN)',t:`Server:  ${srv}\nAddress: ${srv}#53\n\n** server can't find examp1e.org: NXDOMAIN`,why:'The DNS server is reachable and said the name does not exist: usually a typo or a missing record, not a network fault.'},
    {a:'The DNS server cannot be reached (not a name problem)',t:`;; connection timed out; no servers could be reached`,why:'No server answered at all: look at the DNS server address in the DHCP/network settings, the path to it, and firewall rules for UDP/TCP 53.'}];
  const v=pick(V),f=[{l:'What does this output tell you?',a:v.a,o:V.map(q=>q.a)}];
  if(v.two)f.push({l:'Address returned',a:v.two});
  return{title:'Read the DNS lookup',html:`<code>nslookup</code> from a user's PC:${pre(v.t)}`,f,why:v.why}});

/* ---- tier 5: read the log ---- */
ex(5,()=>{
  const a=gi(1,1+rnd(24)),b=gi(1,1+rnd(24)),V=[
    {a:'A Layer 2 loop (the same MAC seen on two ports)',t:`%SW_MATM-4-MACFLAP_NOTIF: Host ${mac()} in vlan ${pick([10,20,30])} is flapping between port ${a} and port ${b}`,why:'One MAC address alternately learned on two ports means frames are arriving by two paths: a loop (or a mis-wired/duplicate device). Find the second path and make sure spanning tree is on.'},
    {a:'A switch was plugged into a user port and BPDU guard shut the port',t:`%SPANTREE-2-BLOCK_BPDUGUARD: Received BPDU on port ${a} with BPDU Guard enabled. Disabling port.`,why:'BPDU guard shuts an edge port that receives spanning-tree frames, which only switches send: someone connected a switch or a loop cable. Remove it, then re-enable the port.'},
    {a:'A duplex mismatch between two neighbours',t:`%CDP-4-DUPLEX_MISMATCH: duplex mismatch discovered on ${a} (not half duplex), with Switch2 ${b} (half duplex).`,why:'The two ends use different duplex settings, giving late collisions and slow throughput. Set both ends to auto or to the same fixed setting.'},
    {a:'A flapping link: failing cable, connector or transceiver',t:`%LINK-3-UPDOWN: Interface ${a}, changed state to down\n%LINK-3-UPDOWN: Interface ${a}, changed state to up\n%LINK-3-UPDOWN: Interface ${a}, changed state to down\n%LINK-3-UPDOWN: Interface ${a}, changed state to up`,why:'A port that keeps going down and up within seconds is a physical-layer fault: swap the cable, clean or replace the transceiver, test the far-end port.'},
    {a:'A rogue DHCP server: snooping dropped its offers',t:`%DHCP_SNOOPING-5-DHCP_SNOOPING_UNTRUSTED_PORT: DHCP_SNOOPING drop message on untrusted port ${a}, message type DHCPOFFER`,why:'DHCP offers must come from a trusted (server-facing) port. An offer on an untrusted user port means someone is running a DHCP server (often a home router): find and remove it.'}];
  const v=pick(V),ports=v.a.startsWith('A Layer 2 loop')?null:a;
  const f=[{l:'Most likely cause',a:v.a,o:V.map(q=>q.a)}];
  if(ports)f.push({l:'Port to inspect first',a:ports});
  return{title:'Read the switch log',html:`This appeared in the switch log:${pre(v.t)}`,f,why:v.why}});
}

/* hand-written questions for the lessons on Layer 2 security, transport, monitoring and QoS */
hw(2,'Switching',[
'Which feature limits how many MAC addresses a switch port will learn?|Port security|Spanning tree|Link aggregation|Trunking|It blunts MAC flooding and can shut the port on a violation.',
'What does DHCP snooping do on a switch?|Blocks DHCP offers from untrusted ports|Assigns addresses itself|Encrypts DHCP|Speeds up leases|Only ports facing the real DHCP server are marked trusted.',
'What does Dynamic ARP Inspection check ARP replies against?|The DHCP snooping binding table|The routing table|The VLAN database|The NTP clock|Replies that do not match a known IP-to-MAC binding are dropped.',
'Which attack sends a frame carrying two VLAN tags so it reaches another VLAN?|Double tagging|MAC flooding|ARP spoofing|Port mirroring|The outer tag is the native VLAN and is stripped by the first switch.',
'Which setting best prevents double-tagging attacks on trunks?|Use an unused VLAN as the native VLAN|Use VLAN 1 as the native VLAN|Enable more VLANs|Disable STP|The attacker cannot match the native VLAN if nobody is in it.',
'What does BPDU guard do on an edge port?|Disables the port if a BPDU arrives|Forwards BPDUs faster|Removes the VLAN|Changes the root bridge|It stops rogue switches from joining the spanning tree.',
'What is the purpose of a private VLAN?|Stop hosts in one subnet talking directly to each other|Increase bandwidth|Create more subnets automatically|Encrypt traffic|Isolated ports reach only the promiscuous port such as the gateway.',
'What is the safest thing to do with an unused switch port?|Shut it down and put it in an unused VLAN|Leave it enabled in VLAN 1|Make it a trunk|Enable DHCP on it|An open port is an invitation to plug in.']);
hw(4,'NAT, DHCP, DNS, ACL, HA',[
'What does the TCP three-way handshake do?|Opens a connection before data flows|Encrypts the session|Assigns an IP address|Resolves a name|SYN, SYN-ACK, ACK agree the starting sequence numbers.',
'Which TCP flag does a server send to accept a connection request?|SYN-ACK|FIN|RST|URG|It acknowledges the client SYN and sends its own SYN.',
'Which flag abruptly resets a TCP connection?|RST|SYN|ACK|PSH|FIN ends a connection politely, RST tears it down at once.',
'Which transport protocol suits a live voice call?|UDP|TCP with long retransmits|ICMP|ARP|Late packets are useless, so retransmitting them only adds delay.',
'What identifies the application receiving a packet on a host?|The port number|The MAC address|The VLAN ID|The TTL|The IP address finds the host and the port finds the service.',
'Ping to a server works but the web page times out. What is a likely cause?|A firewall blocking TCP port 443|A wrong MAC address|A duplex mismatch on the printer|An STP loop|Ping uses ICMP, which says nothing about a TCP port.',
'What does NetFlow (or IPFIX) export?|Records of conversations: addresses, ports and byte counts|Full packet contents|Device passwords|Cable test results|It is good for finding top talkers without storing payloads.',
'Which protocol lets a monitoring server poll interface counters on a device?|SNMP|DHCP|ARP|STP|Use SNMPv3 for authentication and encryption.',
'What is a major weakness of SNMP versions 1 and 2c?|The community string is sent in plain text|They cannot read counters|They need a VPN|They use TCP only|v3 adds authentication and encryption.',
'Which syslog severity number is the most serious?|0 (emergency)|7 (debug)|3 (error)|5 (notice)|Severities run from 0 emergency down to 7 debug.',
'Why send device logs to a central syslog server?|They survive a device crash or compromise|It raises throughput|It assigns addresses|It speeds up routing|Local logs vanish with the device.',
'What is a bastion (jump) host?|A hardened gateway used to reach management networks|A backup router|A DHCP relay|A type of switch|Admins connect to it first, which gives one audited entry point.',
'What is out-of-band management?|Reaching a device over a separate path from production traffic|Using Wi-Fi only|Monitoring with SNMP|A kind of VLAN tag|It still works when the production network is down.',
'What does DSCP do?|Marks packets with a priority for QoS|Assigns IP addresses|Encrypts packets|Resolves names|It is a field in the IP header that queues can act on.',
'Which Layer 2 field carries priority in a VLAN-tagged frame?|The 802.1p bits|The FCS|The TTL|The preamble|Three priority bits sit inside the 802.1Q tag.',
'What is the difference between shaping and policing?|Shaping buffers excess traffic, policing drops it|They are identical|Shaping drops, policing buffers|Policing encrypts traffic|Shaping smooths bursts, policing enforces a hard limit.',
'What does ECMP do?|Uses several equal-cost routes at once|Picks the longest route|Blocks redundant links|Encrypts the path|Flows are spread over the equal paths.',
'What is the wildcard mask for a /26?|0.0.0.63|0.0.0.192|255.255.255.192|0.0.0.31|A wildcard mask is the inverse of the subnet mask 255.255.255.192.',
'What is dual stack?|Running IPv4 and IPv6 together on the same device|Two routers in one box|Two switches stacked|Two VLANs on a port|It is the usual way to transition to IPv6.',
'What problem does hairpin NAT solve?|Inside users reaching an inside server by its public address|Slow DNS|Loops in the LAN|Duplicate MACs|The router translates the traffic back out of the same inside interface.',
'What is the main job of a site-to-site VPN?|Join two networks over an untrusted path with an encrypted tunnel|Speed up Wi-Fi|Assign VLANs|Replace DNS|Typically IPsec between two gateways.',
'Why does a VPN tunnel often lower the usable MTU?|The tunnel adds extra headers to each packet|Encryption slows the link|It removes the IP header|It disables fragmentation|Large packets may then need fragmenting or a smaller MSS.']);

hw(2,'Switching',[
'Which Wi-Fi security option is broken and should never be used?|WEP|WPA3|WPA2 with AES|WPA3 Enterprise|WEP keys can be recovered in minutes.',
'What does WPA3 use to resist offline passphrase guessing?|SAE|WEP|TKIP|A hidden SSID|Simultaneous Authentication of Equals replaces the old handshake.',
'What does a RADIUS server do for enterprise Wi-Fi?|Checks each user\'s own credentials|Assigns IP addresses|Amplifies the signal|Routes between VLANs|It is the authentication server behind 802.1X.',
'Why put guest Wi-Fi in its own VLAN?|To keep guests away from internal systems|To make the signal stronger|To hide the SSID|To skip encryption|Separation limits what a guest device can reach.',
'What does a wireless controller do?|Configures and coordinates many access points|Replaces the router|Acts as a DHCP client|Stores user files|It can set channels, power and fast roaming centrally.']);
hw(4,'NAT, DHCP, DNS, ACL, HA',[
'What three protections does TLS provide?|Encryption, integrity and authentication|Routing, caching and speed|Addressing, naming and leasing|Compression, mirroring and logging|It protects data on top of TCP.',
'Who signs a server certificate?|A certificate authority|The DHCP server|The default gateway|The user|Clients trust the CA, so they trust what it signed.',
'A browser warns that a certificate has expired. What should you do?|Renew the certificate on the server|Ignore the warning|Disable TLS|Change the VLAN|Expiry dates must be tracked and renewed.',
'What is a reverse proxy?|A server that receives client requests on behalf of the real servers|A client-side filter|A type of switch|A DHCP relay|It hides and protects the servers behind it.',
'What does TLS termination mean?|The proxy or load balancer decrypts the traffic|The connection is closed|The certificate is deleted|TLS is turned off for good|The certificate lives on that device.']);

hw(4,'NAT, DHCP, DNS, ACL, HA',[
'Which access technology shares a coaxial segment between neighbours?|Cable (DOCSIS)|Leased line|GPON|DSL|Speed can drop when many neighbours are busy.',
'What limits DSL speed most?|Distance from the exchange|The colour of the cable|The VLAN ID|The DNS server|The longer the copper line, the slower the speed.',
'What does PPPoE do for a home router?|Logs in to the provider with a username and password|Assigns VLANs|Encrypts Wi-Fi|Resolves names|The provider then assigns an address and a speed plan.',
'What is CGNAT?|The provider shares one public address between many customers|A type of firewall rule|A cable standard|A VLAN feature|It stretches the shrinking IPv4 address supply.',
'Which service gives guaranteed symmetric capacity and a strong SLA?|Leased line|Consumer cable|4G|Public Wi-Fi|It is a dedicated path, which is why it costs more.',
'What does SD-WAN add to ordinary Internet links?|Central policy that steers each application over the best path|Longer cables|Free bandwidth|A new IP version|Tunnels, monitoring and automatic failover.',
'What does a BNG do at the provider?|Authenticates subscribers and applies their speed plan|Cuts fibre|Stores web pages|Replaces DNS|It is the edge gateway for broadband customers.',
'What does an SLA define?|The uptime, speed or repair time the provider promises|The colour of the cable|The VLAN numbering|The subnet mask|Check it before choosing a link for a critical site.']);

hw(3,'IPv6',[
'What is the first IPv6 address a host builds on an interface?|A link-local address starting fe80|A global unicast address|A multicast address|A broadcast address|It lets the host talk on the local link straight away.',
'Which message carries the prefix to IPv6 hosts?|Router Advertisement|DHCP Offer|ARP reply|Echo reply|SLAAC hosts build their address from it.',
'Which device announces the default gateway to IPv6 hosts?|The router, in its Router Advertisement|The DHCPv6 server|The DNS server|The switch|DHCPv6 does not carry a default gateway.',
'What does duplicate address detection check?|That no one else on the link already uses the address|That the cable is good|That DNS works|That the VLAN is allowed|It uses a Neighbor Solicitation before the address is used.',
'What is prefix delegation?|The provider gives the router a block it slices into /64s|A host chooses its own prefix|NAT for IPv6|A DNS feature|For example a /56 split into 256 subnets.',
'Which subnet size should an IPv6 LAN normally use?|/64|/128|/48|/24|SLAAC needs a 64-bit interface identifier.',
'What does dual stack mean?|Hosts run IPv4 and IPv6 at the same time|Two routers share one address|Two VLANs on a port|IPv6 inside IPv4 only|It is the usual transition method.',
'Which transition method lets IPv6-only clients reach IPv4-only servers?|NAT64 with DNS64|Dual stack|Tunnel broker|VRRP|The translator maps IPv4 addresses into an IPv6 prefix.']);
hw(4,'NAT, DHCP, DNS, ACL, HA',[
'Which DNS record maps a name to an IPv6 address?|AAAA|A|MX|PTR|A is for IPv4.',
'Which DNS record gives an alias for another name?|CNAME|NS|SOA|TXT|The alias then follows the target name.',
'Which DNS record maps an IP address back to a name?|PTR|MX|A|NS|It is used in reverse lookups.',
'Which DNS record type is often used for SPF and domain ownership proofs?|TXT|MX|PTR|SOA|It holds free-form text.',
'What does an authoritative DNS server hold?|The real records for a zone|Only cached answers|Only reverse records|Only mail|Resolvers cache, authoritative servers own the data.',
'What should you do before a planned DNS change?|Lower the TTL in advance|Raise the TTL|Delete the zone|Disable DNSSEC|Caches then expire quickly after the change.',
'You can ping a server by IP address but not by name. What is wrong?|Name resolution|The cable|The default gateway|The speed duplex setting|The network path works, so the naming layer is the problem.']);

hw(5,'Operations',[
'Why should documentation be updated as part of each change?|Out-of-date diagrams mislead and cause outages|It makes the network faster|It is required by DHCP|It reduces cable length|A wrong diagram is worse than none.',
'What is a maintenance window?|An agreed, announced time for planned disruption|A hardware fault|A type of switch|A firewall rule|Users are told when to expect interruptions.',
'What should be ready before implementing a change?|A tested rollback plan|A new logo|More VLANs|A faster server|You need to be able to undo the change quickly.',
'What is the best order for a change on a live network?|Plan, approve, back up, implement stepwise, verify, document|Implement, hope, document|Document, implement, back up|Approve, implement, plan|Safe change follows a process.',
'What does RTO measure?|How long the service may be down|How much data may be lost|The number of backups|The link speed|Recovery time objective.',
'A business can lose at most 15 minutes of data. What does that set?|The RPO, so backups must run at least every 15 minutes|The RTO|The MTU|The VLAN count|RPO decides backup frequency.',
'A backup has never been restored. What can you say about it?|You do not know if it works|It is guaranteed to work|It is encrypted|It is off site|Only a tested restore proves a backup.',
'Why keep configuration backups off the device itself?|The device may be the thing that fails|Off-device copies run faster|They save addresses|They replace diagrams|A dead router cannot hand you its own backup.',
'What does least privilege mean for administrators?|Each gets only the access they need|Everyone shares one account|Admins have no passwords|Nobody may log in|Named accounts with limited rights.',
'What is a runbook?|Step-by-step instructions for a routine or emergency task|A type of cable tester|A monitoring graph|A VLAN list|It lets any engineer follow the procedure under pressure.',
'Why test a disaster recovery plan?|To prove it works before a real failure|To slow the network|To save power|To change the subnet mask|Untested plans fail when needed.']);
