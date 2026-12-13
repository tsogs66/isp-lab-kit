/* topolab academy: guided troubleshooting cases. General networking, no program involved.
   Each step offers four next actions; exactly one (g:1) is the most useful now. Output is shown for every choice, so wrong
   turns still teach something. The last step asks for the root cause. */
'use strict';
const CASES=[
{id:'dns',title:'"The Internet is down" for one office',level:'Tier 4',
 intro:'Several users in a small office say they cannot open any website. Email already open in their client still works. The office has one router and a switch. You are on a user PC in the office.',
 steps:[
  {ask:'First, what is the most useful test to run?',opts:[
   {t:'Reboot every PC in the office',o:'Everyone waits ten minutes. The same users still cannot browse. You learned nothing about the cause.'},
   {t:'ping 8.8.8.8',g:1,o:'Reply from 8.8.8.8: bytes=32 time=14ms (4 of 4 received). The path to the Internet works.'},
   {t:'Replace the office switch',o:'Nothing changes: users connected to the old switch had working local access anyway.'},
   {t:'Change the router password',o:'No effect on browsing. It also adds a new change to the story.'}],
   why:'A ping to a public IP address tests the path without needing names. It works, so the cable, address, gateway and routing are fine. Fault is higher up.'},
  {ask:'The IP ping works. What do you test next?',opts:[
   {t:'ping www.example.com',g:1,o:'Ping request could not find host www.example.com. Please check the name and try again.'},
   {t:'ipconfig /release then /renew',o:'The PC gets the same address again. It was fine already, so this changes nothing.'},
   {t:'Swap the Ethernet cable',o:'No change. The link was already up and passing traffic to the Internet.'},
   {t:'Check the switch for a loop',o:'No loop, no storms. The switch is healthy, and traffic to 8.8.8.8 already proved the path.'}],
   why:'Same destination by IP works but by name fails. Naming (DNS) is now the main suspect.'},
  {ask:'Name lookups fail. Which command shows who is answering DNS queries?',opts:[
   {t:'nslookup www.example.com',g:1,o:'DNS request timed out. Server: UnKnown  Address: 192.168.1.2. The PC is configured to use 192.168.1.2 as its DNS server and it does not answer.'},
   {t:'tracert 8.8.8.8',o:'Every hop answers up to the Internet. It repeats what the ping already showed.'},
   {t:'arp -a',o:'The ARP table looks normal. It is unrelated to a name lookup failure.'},
   {t:'netstat -an',o:'A long list of connections. Nothing in it points at the cause.'}],
   why:'nslookup shows which server the PC asked and that the server did not reply.'}],
 root:{ask:'What is the most likely root cause?',opts:[
   {t:'The local DNS server at 192.168.1.2 is down or unreachable',g:1},
   {t:'The ISP link has failed',g:0},
   {t:'The PCs have a duplex mismatch',g:0},
   {t:'The default gateway is wrong',g:0}],
  fix:'Restore the DNS server at 192.168.1.2, or point DHCP at a second working resolver (for example the router or a public resolver) and renew leases. The ISP link and the gateway work, as the ping to 8.8.8.8 showed. A real fix also adds a second DNS server so one failure does not repeat this.'}},

{id:'dhcp',title:'One PC with no network',level:'Tier 2',
 intro:'A new PC is plugged into a wall port in the finance office. The link light is on, but it cannot reach the file server. Other PCs in the same room work.',
 steps:[
  {ask:'What do you check first on the PC?',opts:[
   {t:'ipconfig /all',g:1,o:'IPv4 Address . . . : 169.254.37.12 (Autoconfiguration)  Subnet Mask : 255.255.0.0  Default Gateway : (empty)  DHCP Enabled : Yes'},
   {t:'Reinstall the operating system',o:'Four hours later the PC has the same problem. Costly and unnecessary.'},
   {t:'Ping the file server by name',o:'Name resolution fails because the PC has no usable address, which tells you little.'},
   {t:'Replace the file server',o:'The server was fine; other PCs reach it.'}],
   why:'169.254.x.x is an APIPA address: the PC asked for DHCP, received no answer and gave itself a link-local address.'},
  {ask:'The PC has a 169.254 address. What does that tell you?',opts:[
   {t:'It could not get a DHCP lease on this port',g:1,o:'Correct reading. The problem is between this wall port and the DHCP service.'},
   {t:'The file server is down',o:'Other PCs reach the server, so it is up.'},
   {t:'The DNS server is wrong',o:'DNS is not even in play yet; the PC has no valid address.'},
   {t:'The Internet link has failed',o:'The Internet is not involved when a PC cannot even get an address.'}],
   why:'No lease means no DHCP offer arrived on this port.'},
  {ask:'Other PCs in the room get addresses. What do you check on the network side?',opts:[
   {t:'The switch port: which VLAN is it in, and is it up?',g:1,o:'Port Gi0/14 is up, access VLAN 1. The finance PCs are in VLAN 20 and the DHCP scope for VLAN 20 exists. VLAN 1 has no DHCP server.'},
   {t:'The company website certificate',o:'Not related to a PC that has no address.'},
   {t:'The Wi-Fi channel plan',o:'The PC is wired. Not relevant.'},
   {t:'The ISP bandwidth graph',o:'The Internet link is irrelevant to a local addressing failure.'}],
   why:'A working neighbour and a failing port point at the port configuration, especially its VLAN.'}],
 root:{ask:'What is the root cause?',opts:[
   {t:'The wall port is in the wrong VLAN (VLAN 1 instead of VLAN 20)',g:1},
   {t:'The PC network card is broken',g:0},
   {t:'The DHCP server ran out of addresses for everyone',g:0},
   {t:'A duplex mismatch on the uplink',g:0}],
  fix:'Move the port into VLAN 20 (switchport access vlan 20), then renew the lease (ipconfig /renew). Check the port label against the patch panel record so the next move is documented.'}},

{id:'duplex',title:'Slow transfers to one server',level:'Tier 1',
 intro:'Users say file copies to the accounting server take minutes instead of seconds, but pings look fine and web pages load normally. Only that server is affected.',
 steps:[
  {ask:'What is the most useful first test?',opts:[
   {t:'Check the server link: speed, duplex and error counters',g:1,o:'Port Gi0/3: 100 Mb/s, half-duplex. Late collisions: 4,218. CRC errors: 913. The switch side reports auto-negotiated 100/half.'},
   {t:'Reboot the DNS server',o:'Names already resolve; this has no connection to slow file copies.'},
   {t:'Change the Wi-Fi password',o:'The server is on a cable; the password is irrelevant.'},
   {t:'Add a faster Internet link',o:'The traffic is between internal hosts and never leaves the building.'}],
   why:'Slow only on one link with normal pings suggests a Layer 1/2 problem on that link. Late collisions and CRC errors on a port that should be full-duplex gigabit are a strong sign.'},
  {ask:'The port says 100 Mb/s half-duplex. What do you check on the server side?',opts:[
   {t:'The server NIC settings: is it forced to 100/full while the switch auto-negotiates?',g:1,o:'The server NIC is manually set to 100 Mb/s full duplex. The switch is set to auto-negotiate. A forced port does not take part in negotiation, so the switch falls back to half-duplex.'},
   {t:'The server clock',o:'Time settings do not affect throughput.'},
   {t:'The DHCP lease time',o:'Not related to throughput.'},
   {t:'The server hard drive speed',o:'Disk speed can matter, but the late collisions already point at the link.'}],
   why:'One side forced and the other on auto is the classic duplex mismatch.'},
  {ask:'How should this be fixed properly?',opts:[
   {t:'Set both ends to auto-negotiate (or both to the same fixed speed and duplex), then clear the counters and retest',g:1,o:'After setting auto on both ends the link comes up 1000 Mb/s full-duplex. Errors stop increasing and a file copy finishes in seconds.'},
   {t:'Force the switch to half-duplex to match',o:'The link still performs badly, and you now have two ends configured wrongly.'},
   {t:'Tell users to copy files at night',o:'Hides the symptom and leaves a failing link.'},
   {t:'Replace the whole switch',o:'Expensive and the settings mismatch would follow the server NIC.'}],
   why:'Both ends must agree. Auto on both is the normal modern choice for gigabit and above.'}],
 root:{ask:'What was the root cause?',opts:[
   {t:'A duplex mismatch: the server NIC was forced while the switch port auto-negotiated',g:1},
   {t:'A DNS failure',g:0},
   {t:'The ISP link is saturated',g:0},
   {t:'A spanning tree loop',g:0}],
  fix:'Duplex mismatches rarely stop traffic. They collapse throughput under load and show late collisions and CRC errors, so always read the counters when "slow but not down".'}}
];
