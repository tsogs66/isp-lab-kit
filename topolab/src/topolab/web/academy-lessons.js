/* topolab academy: curriculum. Six tiers, each with lessons (explanation + visual + common mistakes + commands). */
'use strict';
const V=(n,a)=>`<div class="viz" data-v="${n}"${a?` data-a='${JSON.stringify(a)}'`:''}></div>`;
const TIERS=[
{id:0,name:'Foundations',sub:'What a network is, models, units, binary',icon:'🧭',goal:'Describe what a network is, name the OSI/TCP-IP layers and their data units, convert binary/hex, and calculate transfer times.',
 lessons:[
 {id:'0.1',title:'What is a network?',obj:['Define a network and its purpose','Distinguish LAN, WAN, Internet','Name the common topologies'],
  body:`<p>A <b>{{network}}</b> is two or more devices connected so they can exchange data. Everything else — web pages, video calls, printing — is built on that single idea: <i>move bits from one place to another reliably enough to be useful.</i></p>
  <h4>The building blocks</h4><ul><li><b>End devices</b> (hosts): PCs, phones, servers, cameras. They create and consume data.</li><li><b>Intermediate devices</b>: {{switch}}es, {{router}}s, {{firewall}}s, access points. They move data between hosts.</li><li><b>Media</b>: copper cable, fibre, radio. The path the signal travels.</li><li><b>Protocols</b>: the agreed rules that make a conversation possible (like grammar for languages).</li></ul>
  <h4>Sizes of network</h4><ul><li><b>{{LAN}}</b>: one building or floor, one owner, fast and cheap (Ethernet, Wi-Fi).</li><li><b>{{WAN}}</b>: sites far apart, usually rented from a carrier.</li><li>The <b>{{Internet}}</b>: millions of independent networks joined by routers, agreeing to speak IP.</li></ul>
  <h4>How the devices are arranged (topology)</h4><p><b>Star</b> (everything to a central switch) is the modern standard because one broken cable only affects one device. <b>Mesh</b> adds redundancy by providing several paths. <b>Bus</b> and <b>ring</b> are historic. Physical topology is the cabling; <i>logical</i> topology is how data actually flows. They can differ.</p>
  <h4>Why this matters</h4><p>When something breaks, a technician first asks: <i>what is connected to what, and through which device?</i> Being able to draw the network on paper is the first professional habit.</p>`,
  mistakes:['Confusing "the internet" with "the web". The web (HTTP) is just one service running on the internet.','Assuming a Wi-Fi router is only a router. Usually it is a router + switch + access point + DHCP server in one box.'],
  cli:[['Linux','ip addr   # your interfaces and addresses'],['Windows','ipconfig /all'],['Any','ping 127.0.0.1   # does my own network stack work?']],
  recap:['A network = devices + media + protocols','LAN is local, WAN is far, the Internet is a network of networks','Star topology is the standard for LANs']},
 {id:'0.2',title:'Layers and the OSI model',obj:['List the 7 OSI layers in order','Match devices, protocols and PDUs to layers','Explain why layering exists'],
  body:`<p>Networking is too big to design as one thing, so it is split into <b>layers</b>. Each layer solves exactly one problem and only talks to the layer above and below it. That is why you can swap Wi-Fi for Ethernet without rewriting your web browser.</p>
  ${V('osi')}
  <h4>Remember the order</h4><p>From the top: <i>All People Seem To Need Data Processing</i> (Application, Presentation, Session, Transport, Network, Data link, Physical). From the bottom: <i>Please Do Not Throw Sausage Pizza Away</i>.</p>
  <h4>The three layers you will live in</h4><ul><li><b>Layer 1 – Physical:</b> cables, light, radio. Is there a signal?</li><li><b>Layer 2 – Data Link:</b> frames, MAC addresses, switches, VLANs. Can neighbours on the same link talk?</li><li><b>Layer 3 – Network:</b> packets, IP addresses, routers. Can we get across many networks?</li></ul>
  <h4>OSI vs TCP/IP</h4><p>OSI is the <i>reference vocabulary</i>; TCP/IP is what really runs. TCP/IP merges the top three OSI layers into <b>Application</b>, keeps <b>Transport</b>, calls Layer 3 <b>Internet</b> and merges Layers 1–2 into <b>Link</b>. We use OSI numbers because technicians say "that is a Layer 2 problem".</p>`,
  mistakes:['Thinking a "Layer 3 switch" is not a router. It routes between VLANs in hardware.','Treating the layers as separate boxes: one device normally implements several layers.'],
  cli:[['Idea','Test layer by layer: link light (L1) → arp -a (L2) → ping gateway (L3) → telnet host 443 (L4) → browser (L7).']],
  recap:['7 layers, each with one job','Know the PDU: data, segment, packet, frame, bits','Troubleshoot by layer']},
 {id:'0.3',title:'Encapsulation: how data travels down the stack',obj:['Explain headers and trailers','Name the PDU at each layer','Know which address belongs to which layer'],
  body:`<p>When an application sends a message, every layer wraps it in its own <b>{{header}}</b> — like putting a letter in an envelope, then in a bigger envelope. This is <b>{{encapsulation}}</b>. At the far end each layer removes its own envelope (<b>de-encapsulation</b>).</p>${V('encap')}
  <h4>Who adds what?</h4><ul><li><b>Transport (TCP/UDP)</b> adds <b>port numbers</b>: which program should get this?</li><li><b>Network (IP)</b> adds <b>IP addresses</b>: which host, anywhere in the world?</li><li><b>Data link (Ethernet)</b> adds <b>MAC addresses</b>: which neighbour on this one link? It also adds a checksum trailer, the FCS.</li><li><b>Physical</b> turns the frame into a signal.</li></ul>
  <h4>The most important idea in networking</h4><p>The <b>IP addresses</b> stay the same from sender to receiver, but the <b>MAC addresses change at every router</b>, because MACs only mean something on one link. Remember this and routing, ARP and troubleshooting all become clear.</p>`,
  mistakes:['Saying "packet" for everything. Be precise: segment (L4), packet (L3), frame (L2).','Believing MAC addresses travel end to end across the Internet. They do not.'],
  cli:[['Linux','sudo tcpdump -i eth0 -e -n icmp   # -e shows the Ethernet header, so you can see MACs and IPs together']],
  recap:['Headers are added going down and removed going up','Ports = app, IP = host, MAC = next neighbour','IP stays, MAC changes at each router']},
 {id:'0.4',title:'Binary, hexadecimal and why computers count that way',obj:['Convert 8-bit numbers between binary and decimal','Read hex','Explain why IPv4 uses 32 bits'],
  body:`<p>A signal on a wire is either on or off, so networks are built on <b>{{binary}}</b>: only the digits 0 and 1. Each position is worth double the one to its right: 128, 64, 32, 16, 8, 4, 2, 1. An 8-bit group is a <b>{{byte}}</b> or <b>octet</b>, and covers 0–255.</p>${V('binary',{oct:4})}
  <h4>Method: decimal → binary</h4><p>Take 200. Does 128 fit? yes → 1, remainder 72. 64 fits → 1, remainder 8. 32? no → 0. 16? no → 0. 8 yes → 1. 4,2,1 → 0. So 200 = <code>11001000</code>.</p>
  <h4>Hexadecimal</h4><p>{{Hexadecimal}} uses 16 symbols (0–9, A–F). One hex digit is exactly 4 bits, so a byte is two hex digits: 11001000 = <code>C8</code>. MAC addresses and IPv6 use hex because it is a compact way to write binary.</p>
  <h4>Why this is useful</h4><p>Subnet masks are binary in disguise: 255.255.255.192 is <code>11111111.11111111.11111111.11000000</code>. If you can think in bits, subnetting is easy.</p>`,
  mistakes:['Forgetting that 255 is the largest octet (8 ones), not 256.','Reading hex digits as decimal: 0x10 is 16, not 10.'],
  cli:[['Linux','printf "%d\\n" 0xC8   # hex → decimal'],['Python','bin(200), hex(200), int("11001000", 2)']],
  recap:['Place values double: 128 64 32 16 8 4 2 1','Byte = 8 bits = 0–255','Hex digit = 4 bits']},
 {id:'0.5',title:'Speed, bandwidth, latency and units',obj:['Distinguish bandwidth, throughput, latency, jitter','Convert bits and bytes','Estimate transfer times'],
  body:`<p>"Fast" can mean three different things. <b>{{Bandwidth}}</b> is the capacity of the pipe. <b>Throughput</b> is what you really get. <b>{{Latency}}</b> is how long one bit takes to get there. Streaming video needs bandwidth; gaming and voice calls need low latency and low <b>{{jitter}}</b>.</p>${V('xfer')}
  <h4>Bits vs bytes</h4><p>Links are measured in <b>bits</b> per second (Mbps), files in <b>bytes</b> (MB). 1 byte = 8 bits. A 100 Mbps link tops out around 12.5 MB/s, never 100.</p>
  <h4>Why the real number is lower</h4><p>Headers consume capacity (Ethernet + IP + TCP ≈ 66 bytes per 1460 of data), acknowledgements share the link, and congestion causes retransmission. A well-behaved gigabit link gives roughly 940 Mbps of TCP goodput.</p>
  <h4>Packet loss</h4><p>If a packet is lost, TCP slows down and retransmits; voice just glitches. One percent loss can cut TCP throughput dramatically on long links. Loss is almost always a sign of congestion, bad cabling or a duplex mismatch.</p>`,
  mistakes:['Quoting "100 Mb" when you mean 100 MB.','Blaming bandwidth for a delay that is really latency (e.g. a satellite link).'],
  cli:[['Any','ping -c 20 host   # shows latency, jitter (mdev) and loss'],['Linux','iperf3 -c server   # measures throughput']],
  recap:['Bandwidth = capacity, throughput = reality, latency = delay','1 byte = 8 bits','Loss and jitter hurt real-time traffic']},
 {id:'0.6',title:'Addresses and names: MAC, IP, port, hostname',obj:['Tell the four identifiers apart','Know unicast vs broadcast vs multicast'],
  body:`<p>Four different identifiers solve four different problems: <b>{{MAC address}}</b> (which interface on this link), <b>{{IP address}}</b> (which host in the world and which network), <b>{{port}}</b> (which program on that host), and a <b>hostname</b> (a human-friendly name that {{DNS}} turns into an IP).</p>
  <table class="kv"><tr><th>Identifier</th><th>Size</th><th>Layer</th><th>Example</th><th>Scope</th></tr><tr><td>MAC</td><td>48 bit</td><td>2</td><td>3c:52:82:aa:01:7f</td><td>one link</td></tr><tr><td>IPv4</td><td>32 bit</td><td>3</td><td>192.168.1.20</td><td>global (or private)</td></tr><tr><td>IPv6</td><td>128 bit</td><td>3</td><td>2001:db8::20</td><td>global</td></tr><tr><td>Port</td><td>16 bit</td><td>4</td><td>443</td><td>one host</td></tr></table>
  <h4>Delivery types</h4><ul><li><b>{{Unicast}}</b>: one sender to one receiver (most traffic).</li><li><b>{{Broadcast}}</b>: to everyone on the local network (ARP, DHCP discover).</li><li><b>{{Multicast}}</b>: to a group that asked to listen (routing protocols, IPTV).</li></ul>
  <h4>A complete example</h4><p>You type <code>https://example.com</code>. DNS finds the IP. Your PC picks a random source port (e.g. 51000) and connects to destination port 443 at that IP. The frame carries the MAC of your gateway. Four identifiers, one request.</p>`,
  mistakes:['Thinking the IP address identifies the machine forever: DHCP changes it; the MAC identifies the NIC.'],
  cli:[['Linux','ip -br addr; ip neigh'],['Windows','getmac; arp -a'],['Any','nslookup example.com']],
  recap:['MAC = link, IP = host/network, port = program, name = human','Unicast, broadcast, multicast','Ports are 16 bits (0–65535)']}
 ]},
{id:1,name:'Layer 1 · Physical',sub:'Cables, fibre, signals, PoE, Wi-Fi radio',icon:'🔌',goal:'Choose and terminate the right medium, explain signalling and interference, size PoE and fibre budgets and diagnose physical faults.',
 lessons:[
 {id:'1.1',title:'Copper: twisted pair and Ethernet cabling',obj:['Explain why pairs are twisted','Wire T568A/T568B','Choose straight vs crossover'],
  body:`<p>Ethernet over copper uses four <b>twisted pairs</b> (eight wires) inside an {{RJ45}} plug. Each pair carries a signal and its mirror image. Noise hits both wires equally, so the receiver subtracts one from the other and the noise cancels. Twisting also stops pairs interfering with each other (<b>{{crosstalk}}</b>).</p>${V('wave')}
  <h4>Categories</h4><p>The category is a quality grade: <b>Cat5e</b> (1 Gbit/s), <b>Cat6</b> (1 Gbit/s, 10G to ~55 m), <b>Cat6a</b> (10 Gbit/s to 100 m), <b>Cat8</b> (25/40G, 30 m). Always buy the category above what you need today. The 100-metre limit (90 m fixed + 10 m patch cords) comes from {{attenuation}}.</p>
  <h4>Wiring a plug</h4>${V('cable')}
  <h4>Practical rules</h4><ul><li>Keep pairs twisted to within 13 mm of the connector.</li><li>Never exceed the bend radius (4× cable diameter); kinks change the geometry and cause errors.</li><li>Do not run UTP parallel to mains cable; cross at 90°.</li><li>Test every cable with a tester: continuity, pairs, and ideally a certifier for length and crosstalk.</li></ul>`,
  mistakes:['Wiring split pairs (e.g. pins 3,4 as a pair). It passes a continuity test but fails with CRC errors.','Using solid-core cable for patch cords. It breaks when moved; use stranded for patches.'],
  cli:[['Linux','ethtool eth0   # speed, duplex, link detected'],['Switch','show interfaces status; show interfaces Gi0/1 counters errors']],
  recap:['Twisting cancels noise','Max 100 m per channel','T568B both ends = straight; A↔B = crossover']},
 {id:'1.2',title:'Fibre optics',obj:['Compare single-mode and multimode','Pick connectors and transceivers','Calculate a loss budget'],
  body:`<p>{{Fibre}} carries data as light inside a glass core. It is immune to electrical noise, has enormous bandwidth and goes kilometres. You need two strands for a duplex link: one carries light each way.</p>${V('fibre')}
  <h4>Transceivers</h4><p>Switches have cages for pluggable modules: <b>{{SFP}}</b> (1G), <b>SFP+</b> (10G), <b>SFP28</b> (25G), <b>QSFP+</b> (40G), <b>QSFP28</b> (100G). The optic must match the fibre type and the wavelength at both ends: an SR (short-reach) optic needs multimode, an LR (long-reach) optic needs single-mode.</p>
  <h4>Loss budget</h4><p>Light weakens as it travels. <b>Total loss = length × dB/km + 0.5 dB per connector pair + 0.1 dB per splice.</b> The result must be below the optic's budget, with about 3 dB spare. Try it in the exercises.</p>
  <h4>Handling</h4><p>Clean connectors before every plug-in (dust is the number-one fault), never look into a live fibre, and respect the bend radius.</p>`,
  mistakes:['Plugging a long-reach optic into a very short fibre without an attenuator.','Mixing multimode patch cords with single-mode optics.'],
  cli:[['Switch','show interfaces transceiver detail   # Tx/Rx power in dBm'],['Linux','ethtool -m eth0']],
  recap:['Single-mode = long distance, multimode = short','Match optic, fibre and wavelength','Budget = length×loss + connectors + splices']},
 {id:'1.3',title:'Signals, encoding and the Ethernet standards',obj:['Explain how bits become signals','Decode standard names such as 1000BASE-T','Recognise half and full duplex'],
  body:`<p>At Layer 1, a bit is just a voltage level, a light pulse or a radio phase. A receiver samples the line at precise instants; if noise or attenuation pushes a level across the threshold, the bit flips. To help, Ethernet uses <b>line codes</b>: Manchester (10 Mbit/s) puts a transition in every bit so the clock can be recovered; faster standards use multi-level signalling (PAM-5, PAM-16) and error correction.</p>
  <h4>Reading a standard name</h4><p><b>1000BASE-T</b> = <b>1000</b> Mbit/s, <b>BASE</b>band signalling, <b>T</b>wisted pair. <b>10GBASE-LR</b> = 10 Gbit/s, Long Reach, fibre. Letters: <b>T</b> twisted, <b>S/SR</b> short (multimode), <b>L/LR</b> long (single-mode), <b>E/ER</b> extended (40 km).</p>
  <h4>Duplex</h4><p>{{Half-duplex}} means one direction at a time and needs {{CSMA/CD}}; {{full-duplex}} means both at once and has no collisions. All modern switched Ethernet is full-duplex. <b>Auto-negotiation</b> agrees speed and duplex; if one side is hard-coded and the other auto, the auto side falls back to half-duplex and a <b>duplex mismatch</b> results.</p>${V('scene:csma')}`,
  mistakes:['Hard-coding speed/duplex on only one end.','Believing "collisions" occur on switched links: they do not unless a hub or a mismatch is involved.'],
  cli:[['Linux','ethtool eth0 | grep -E "Speed|Duplex|Auto"'],['Cisco','show interface Gi0/1 | include duplex|collisions']],
  recap:['Bits = signal levels sampled by a clock','Names: speed + BASE + medium','Duplex mismatch = slow link with late collisions']},
 {id:'1.4',title:'Power over Ethernet and structured cabling',obj:['Explain PoE classes','Budget PoE power','Describe a structured cabling plant'],
  body:`<p>{{PoE}} sends DC power over the same cable as data, so phones, cameras and access points need no power socket. The switch (power sourcing equipment) first sends a small voltage to detect a valid device, classifies how much it needs, and then powers it.</p>
  <table class="kv"><tr><th>Standard</th><th>Source power</th><th>Typical use</th></tr><tr><td>802.3af (Type 1)</td><td>15.4 W</td><td>IP phones, basic APs</td></tr><tr><td>802.3at (PoE+)</td><td>30 W</td><td>Wi-Fi 5/6 APs, PTZ cameras</td></tr><tr><td>802.3bt (Type 3/4)</td><td>60 / 90 W</td><td>Pan-tilt cameras, displays, laptops</td></tr></table>
  <p><b>Budget:</b> a switch has a total PoE budget (e.g. 370 W). The number of devices = budget ÷ power per device, rounded down. Exceed it and the switch refuses or drops lower-priority ports.</p>
  <h4>Structured cabling</h4><p>Professional sites are wired as: wall outlet → horizontal cable (≤ 90 m) → patch panel in the comms room → patch cord → switch. Cables are labelled at both ends, documented, and tested. This lets you move a user by changing a 1 m patch cord instead of recabling.</p>`,
  mistakes:['Forgetting that cable losses mean the powered device receives less than the switch sends.','Running PoE over damaged or CCA (copper-clad aluminium) cable which overheats.'],
  cli:[['Cisco','show power inline'],['Linux','lldpctl   # what is the far-end device, and what power class?']],
  recap:['af 15.4 W, at 30 W, bt 60–90 W','Devices = budget ÷ draw','Label and test every run']},
 {id:'1.5',title:'Wireless fundamentals',obj:['Explain bands, channels and SSIDs','Choose non-overlapping channels','Explain why Wi-Fi uses CSMA/CA'],
  body:`<p>Wi-Fi is Ethernet-like framing over radio (IEEE 802.11). An <b>{{access point}}</b> bridges the radio cell to the wired LAN. Clients <b>associate</b> to an <b>{{SSID}}</b> (the network name). Because radio is shared, only one device can talk at a time on a channel, and a station cannot hear collisions while transmitting, so Wi-Fi <i>avoids</i> them (<b>CSMA/CA</b>) with random back-off and acknowledgements.</p>
  <h4>Bands and channels</h4><ul><li><b>2.4 GHz</b>: long range, few channels. Use 1, 6, 11 only. Crowded with Bluetooth, microwaves and neighbours.</li><li><b>5 GHz</b>: many channels, higher speed, shorter range.</li><li><b>6 GHz</b> (Wi-Fi 6E/7): clean spectrum, shortest range.</li></ul>
  <h4>Generations</h4><p>Wi-Fi 4 = 802.11n, Wi-Fi 5 = ac, Wi-Fi 6 = ax, Wi-Fi 7 = be. Newer means more efficient (OFDMA, wider channels, MU-MIMO), not just "faster".</p>
  <h4>Design basics</h4><p>Aim for about -65 dBm at the client edge and an SNR over 25 dB; overlap cells by 15–20 %; keep high power off small rooms (clients cannot reply at the same power).</p>`,
  mistakes:['Using channels 3 and 9 "to avoid" 1/6/11: they overlap both neighbours.','Maxing AP transmit power: clients can hear the AP but cannot answer.'],
  cli:[['Linux','iw dev wlan0 link; nmcli dev wifi'],['Windows','netsh wlan show interfaces']],
  recap:['Radio is shared: CSMA/CA','2.4 GHz → 1/6/11','Design for signal and SNR, not just range']},
 {id:'1.6',title:'Troubleshooting Layer 1',obj:['Read link LEDs and counters','Isolate a bad cable, port or module','Recognise duplex and interference symptoms'],
  body:`<p>If Layer 1 is broken nothing above can work, so always start here. Use the checklist:</p><ol><li><b>Is there a link?</b> LED green / <code>ethtool</code> says <i>Link detected: yes</i>. No link = cable, port, transceiver or the far-end device is off.</li><li><b>What speed and duplex?</b> 1 Gbit/s expected but 100 Mbit/s negotiated means a damaged pair (gigabit needs all four).</li><li><b>Errors?</b> Increasing <b>CRC/FCS</b>, runts, giants, late collisions = bad cable, interference or duplex mismatch.</li><li><b>Swap, don't theorise.</b> Change one thing: cable, port, module. Test again.</li></ol>
  <h4>Typical symptoms</h4><table class="kv"><tr><th>Symptom</th><th>Likely cause</th></tr><tr><td>No link</td><td>cable unplugged/cut, wrong fibre polarity, dead port</td></tr><tr><td>Link flaps up/down</td><td>loose RJ45, damaged cable, failing optic</td></tr><tr><td>Link at 100M</td><td>one broken pair, poor termination</td></tr><tr><td>CRC errors rising</td><td>EMI, over-length run, bad connector</td></tr><tr><td>Late collisions</td><td>duplex mismatch</td></tr></table>`,
  mistakes:['Replacing the switch before checking a $2 patch cord.','Ignoring error counters because "the link is up".'],
  cli:[['Switch','show interfaces Gi0/1 | include errors|CRC|collisions'],['Linux','ip -s link show eth0; ethtool -S eth0 | grep -i err']],
  recap:['Link → speed/duplex → errors','Swap parts one at a time','Counters tell the truth']}
 ]},
{id:2,name:'Layer 2 · Data Link',sub:'MAC, switching, VLAN, STP, ARP, LAG',icon:'🔀',goal:'Explain how switches learn and forward, design VLANs and trunks, prevent loops with STP, and troubleshoot Layer 2 faults.',
 lessons:[
 {id:'2.1',title:'Ethernet frames and MAC addresses',obj:['Read the fields of a frame','Explain unicast/broadcast/multicast MACs','Know MTU and frame limits'],
  body:`<p>The unit of data at Layer 2 is the <b>{{frame}}</b>. An Ethernet frame starts with a destination and source {{MAC address}}, an <b>EtherType</b> that says what is inside (IPv4, ARP, IPv6), the payload, and a trailer, the <b>{{FCS}}</b>, which lets the receiver detect corruption.</p>${V('crc')}
  <h4>MAC addresses</h4><p>48 bits written in hex. The first 3 bytes are the <b>OUI</b> (manufacturer), the last 3 are a serial number. <code>ff:ff:ff:ff:ff:ff</code> is the <b>broadcast</b>; addresses starting <code>01:00:5e</code> are IPv4 multicast.</p>
  <h4>Sizes</h4><p>Frames are 64 to 1518 bytes (1522 with a VLAN tag). The <b>{{MTU}}</b> — largest payload — is 1500 bytes. Jumbo frames (≈9000) help storage networks but every device on the path must be configured for them.</p>`,
  mistakes:['Thinking the FCS corrects errors. It only <i>detects</i> them; bad frames are dropped and TCP retransmits.'],
  cli:[['Linux','ip link show; ip -s link'],['Capture','sudo tcpdump -e -n -c 5   # shows MACs and EtherType']],
  recap:['Frame = MACs + type + payload + FCS','Broadcast MAC is all ones','MTU 1500, min frame 64 B']},
 {id:'2.2',title:'How a switch works',obj:['Describe learning, flooding, forwarding, filtering','Distinguish collision and broadcast domains','Read a MAC table'],
  body:`<p>A {{switch}} is a smart Layer 2 device. It builds a <b>MAC address table</b> by watching the <i>source</i> address of each frame, then forwards each frame only out of the port where the <i>destination</i> lives. Try it yourself:</p>${V('switchsim')}
  <h4>The four actions</h4><ol><li><b>Learn</b> the source MAC → port.</li><li><b>Forward</b> if the destination is known (one port only).</li><li><b>Flood</b> if the destination is unknown or broadcast (every port except the incoming one).</li><li><b>Filter</b> if the destination is on the same port the frame came from.</li></ol>
  <h4>Domains</h4><p>Each switch port is its own <b>{{collision domain}}</b>; all ports in a VLAN share one <b>{{broadcast domain}}</b>. Routers split broadcast domains; switches (without VLANs) do not.</p>
  <h4>Ageing</h4><p>Entries that are not refreshed for ~5 minutes are removed, so moved devices are relearned.</p>`,
  mistakes:['Believing a switch learns from destination addresses.','Expecting a switch to stop broadcasts: only VLANs and routers do.'],
  cli:[['Cisco','show mac address-table'],['Linux bridge','bridge fdb show'],['MikroTik','/interface bridge host print']],
  recap:['Learn source, forward by destination','Unknown/broadcast = flood','Port = collision domain, VLAN = broadcast domain']},
 {id:'2.3',title:'ARP: from IP to MAC',obj:['Explain why ARP exists','Follow an ARP exchange','Know when the gateway MAC is used'],
  body:`<p>Applications use IP addresses but frames need MAC addresses. {{ARP}} bridges the gap on a local network: "who has 192.168.1.20? tell 192.168.1.10". The request is a broadcast; the reply is a unicast.</p>${V('scene:arp')}
  <h4>Local or remote?</h4><p>A host first compares the destination IP with its own subnet. If it is on-link it ARPs for the target. If not, it ARPs for the <b>default gateway</b> and sends the frame to the gateway's MAC while keeping the final destination IP. Wrong mask or gateway = this decision goes wrong.</p>
  <h4>Security and tricks</h4><p>ARP has no authentication, so a hostile device can answer for someone else (<b>ARP spoofing</b>). Switch features such as Dynamic ARP Inspection fight it. A <b>gratuitous ARP</b> announces "I am now at this MAC": used after HA failover.</p>`,
  mistakes:['Expecting ARP to cross a router: it is link-local.'],
  cli:[['Linux','ip neigh; arping 192.168.1.1'],['Windows','arp -a'],['Cisco','show ip arp']],
  recap:['Broadcast request, unicast reply','On-link → target MAC, off-link → gateway MAC','ARP cache entries expire']},
 {id:'2.4',title:'VLANs and trunking',obj:['Explain VLANs and why they are used','Configure access and trunk ports','Understand 802.1Q tagging and the native VLAN'],
  body:`<p>A {{VLAN}} splits one physical switch into several logical switches. Hosts in different VLANs cannot exchange frames at Layer 2, even on the same hardware. Why bother? Smaller broadcast domains, security separation (guests, servers, cameras), and flexible grouping without rewiring.</p>${V('switchsim',{vlan:true})}
  <h4>Access vs trunk</h4><ul><li>An <b>{{access port}}</b> belongs to one VLAN and sends <i>untagged</i> frames (PCs, printers).</li><li>A <b>{{trunk}}</b> carries many VLANs between switches, using the {{802.1Q}} tag (4 bytes, 12-bit VID: 1–4094).</li><li>The <b>native VLAN</b> is the one sent untagged on a trunk. Keep it identical at both ends and unused for user traffic.</li></ul>${V('scene:vlan')}
  <h4>Good practice</h4><ul><li>Never use VLAN 1 for users or management.</li><li>Prune trunks: allow only the VLANs you need.</li><li>Disable DTP, set unused ports to an unused VLAN and shut them.</li></ul>`,
  mistakes:['Creating the VLAN on one switch only (the VLAN must exist everywhere it is used).','Assuming VLAN = subnet by magic: you still need an IP subnet per VLAN and a router between them.'],
  cli:[['Cisco','show vlan brief; show interfaces trunk'],['MikroTik','/interface bridge vlan print'],['Linux','bridge vlan show']],
  recap:['VLAN = separate broadcast domain','Access = untagged, trunk = tagged','Different VLAN needs a router']},
 {id:'2.5',title:'Spanning Tree and loops',obj:['Explain why Layer 2 loops are fatal','Describe root election and port roles','Know PortFast and BPDU Guard'],
  body:`<p>Redundant cables are good, but Ethernet frames have no TTL, so a loop makes broadcasts circulate and multiply until the network dies (a <b>broadcast storm</b>). {{STP}} prevents this by electing a <b>root bridge</b> and blocking exactly enough ports to leave a loop-free tree. When a link fails it unblocks a port.</p>${V('scene:stp')}
  <h4>How it chooses</h4><ol><li><b>Root bridge</b>: lowest <i>priority</i> (default 32768) then lowest MAC. Set it deliberately on your core switch.</li><li><b>Root port</b>: on each other switch, the port with the lowest cost to the root.</li><li><b>Designated port</b>: the forwarding port on each segment. All the rest are <b>blocked/discarding</b>.</li></ol>
  <h4>RSTP and protection</h4><p>Rapid STP (802.1w) converges in about a second. Use <b>PortFast</b> on edge ports and <b>BPDU Guard</b> to shut a port if someone plugs in a rogue switch. <b>Root Guard</b> stops a newcomer taking the root.</p>`,
  mistakes:['Leaving all switches at the default priority: the oldest MAC becomes root, often an access switch.','Turning STP off "to fix" slowness, then creating a loop.'],
  cli:[['Cisco','show spanning-tree; show spanning-tree root'],['Linux','bridge link; brctl showstp br0']],
  recap:['Loops without TTL = storms','Lowest bridge ID = root','Blocked port is a standby path']},
 {id:'2.6',title:'Link aggregation and port security',obj:['Build a LAG with LACP','Explain per-flow hashing','Apply simple port security and 802.1X'],
  body:`<p>{{LACP}} (802.3ad/802.1AX) bundles several physical links into one logical link: more bandwidth, and survive a single cable failure. STP treats the bundle as one link. Traffic is <b>hashed per flow</b> (MACs/IPs/ports), so one big transfer still uses only one member: four 1G links give 4G in total but 1G for a single flow.</p>
  <h4>Securing access ports</h4><ul><li><b>Port security</b> limits how many/which MACs may use the port.</li><li><b>DHCP snooping</b> and <b>Dynamic ARP Inspection</b> stop rogue DHCP servers and ARP spoofing.</li><li><b>802.1X</b> makes the user or device authenticate (via RADIUS) before the port opens.</li><li><b>Storm control</b> limits broadcast floods.</li></ul>`,
  mistakes:['Mismatched LAG mode (one side static, other LACP).','Expecting a LAG to speed up one TCP stream.'],
  cli:[['Cisco','show etherchannel summary'],['Linux','cat /proc/net/bonding/bond0']],
  recap:['LACP = standard bundling','Per-flow hashing','Lock down access ports']},
 {id:'2.7',title:'Troubleshooting Layer 2',obj:['Verify VLAN, trunk, MAC and STP state','Spot loops and flapping MACs','Resolve duplicate IP/MAC problems'],
  body:`<p>A Layer 2 fault looks like "I have an IP, I can ping my gateway… no, I cannot", or "two hosts in the same subnet cannot reach each other". Checklist:</p><ol><li><b>Port state:</b> up/up? err-disabled? (port security, BPDU guard, loop guard).</li><li><b>VLAN:</b> is the port in the right VLAN? Does the VLAN exist on every switch on the path?</li><li><b>Trunk:</b> allowed VLAN list, native VLAN match.</li><li><b>MAC table:</b> is the host's MAC learned on the expected port?</li><li><b>ARP:</b> incomplete = nobody answered at Layer 2.</li><li><b>STP:</b> root where you want it? Anything blocking a needed link? MACs flapping between ports = loop.</li></ol>
  <h4>Symptoms</h4><table class="kv"><tr><th>Symptom</th><th>Check</th></tr><tr><td>ARP incomplete</td><td>VLAN/port/link</td></tr><tr><td>Everything slow, CPU 100 %</td><td>loop, storm, STP</td></tr><tr><td>Connectivity intermittent</td><td>duplicate IP, flapping link</td></tr><tr><td>One VLAN missing at far switch</td><td>trunk allowed list, VLAN db</td></tr></table>`,
  mistakes:['Changing IP addresses when the real fault is the VLAN.','Missing a native VLAN mismatch warning in the logs.'],
  cli:[['Cisco','show vlan brief; show mac address-table interface Gi0/5; show errdisable recovery'],['Linux','bridge vlan; ip neigh show']],
  recap:['Port → VLAN → trunk → MAC → ARP → STP','Loops show as flapping MACs and high CPU']}
 ]},
{id:3,name:'Layer 3 · Addressing',sub:'IPv4, subnetting, VLSM, IPv6, ICMP',icon:'🧮',goal:'Calculate subnets in your head, design VLSM plans and summaries, understand IPv6 basics and use ICMP tools.',
 lessons:[
 {id:'3.1',title:'IPv4 addresses and masks',obj:['Read an IPv4 address and mask','Separate network and host parts','Know the special ranges'],
  body:`<p>An {{IPv4}} address has 32 bits, written as four octets. It has two parts: the <b>network</b> (which subnet) and the <b>host</b> (which device in it). The <b>{{subnet mask}}</b> says where the split is: ones mark the network part. 255.255.255.0 is 24 ones = <code>/24</code> ("slash 24", the <b>{{prefix length}}</b>).</p>${V('subnet')}
  <h4>Two special addresses in every subnet</h4><ul><li><b>Network address</b>: all host bits 0. Names the subnet.</li><li><b>Broadcast address</b>: all host bits 1. Reaches everyone.</li></ul><p>So usable hosts = 2<sup>host bits</sup> − 2.</p>
  <h4>Ranges you must know</h4><table class="kv"><tr><th>Range</th><th>Meaning</th></tr><tr><td>10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16</td><td>private (RFC 1918)</td></tr><tr><td>127.0.0.0/8</td><td>loopback</td></tr><tr><td>169.254.0.0/16</td><td>link-local (APIPA): DHCP failed</td></tr><tr><td>224.0.0.0/4</td><td>multicast</td></tr><tr><td>100.64.0.0/10</td><td>carrier-grade NAT</td></tr><tr><td>0.0.0.0/0</td><td>"any" / default route</td></tr></table>
  <h4>Classes are history</h4><p>The old classes (A/B/C) were replaced by <b>{{CIDR}}</b> in 1993: any prefix length is allowed, so networks fit their needs.</p>`,
  mistakes:['Assigning the network or broadcast address to a host.','Using 172.32.x.x as private (the private block is only 172.16–172.31).'],
  cli:[['Linux','ip -4 addr; ipcalc 192.168.1.77/26'],['Windows','ipconfig']],
  recap:['Mask ones = network part','Hosts = 2^h − 2','Memorise the private ranges']},
 {id:'3.2',title:'Subnetting step by step',obj:['Calculate network, broadcast and ranges','Use the magic-number method','Check if two hosts share a subnet'],
  body:`<p>Subnetting looks scary but is one trick: find the <b>block size</b> in the interesting octet and count in multiples of it.</p><ol><li>Prefix /26 → mask 255.255.255.<b>192</b>. The interesting octet is the 4th.</li><li>Block size = 256 − 192 = <b>64</b>. Subnets start at 0, 64, 128, 192.</li><li>Host 192.168.10.77 lies in 64–127 → network <b>.64</b>, broadcast <b>.127</b>, usable .65–.126 (62 hosts).</li></ol>${V('subnet',{ip:'192.168.10.77',p:26})}
  <h4>The cheat-sheet</h4>${V('cidrtable')}
  <h4>Are two hosts on the same subnet?</h4><p>Apply the mask to both addresses; if the network addresses are equal they can talk directly, otherwise they need a router. This is exactly what your PC does before every packet.</p>`,
  mistakes:['Forgetting that the mask can split an octet in the middle (e.g. /22 spans four third-octet values).','Counting from 1 instead of 0 for the first subnet.'],
  cli:[['Linux','ipcalc 10.4.4.130/27'],['Python','import ipaddress; ipaddress.ip_network("10.4.4.130/27", strict=False)']],
  recap:['Block size = 256 − mask octet','Network = nearest multiple below, broadcast = next − 1','Same subnet = same network address']},
 {id:'3.3',title:'VLSM, planning and summarisation',obj:['Allocate different-size subnets from one block','Plan largest first','Summarise routes'],
  body:`<p><b>{{VLSM}}</b> means each subnet gets the size it needs: a /24 for 200 users, a /27 for 25 servers, a /30 for a router link. This wastes the fewest addresses.</p><h4>Method</h4><ol><li>List the requirements, largest first. Add 2 (network + broadcast) and round up to a power of two.</li><li>Allocate from the start of the block; each next subnet starts right after the previous one.</li><li>Keep a spreadsheet (an IPAM): subnet, prefix, VLAN, gateway, purpose.</li></ol>
  <p><b>Example</b> from 10.0.0.0/24: Users 100 hosts → 102 → 128 → /25 (10.0.0.0/25); Servers 25 → 27 → 32 → /27 (10.0.0.128/27); Link 2 → 4 → /30 (10.0.0.160/30).</p>
  <h4>Summarisation</h4><p>Four aligned /24s (10.0.0.0–10.0.3.0) become one <code>10.0.0.0/22</code>. One route instead of four: smaller tables and fewer updates. It works only when the blocks are contiguous and aligned to the block size.</p>`,
  mistakes:['Starting with the small subnets and running out of aligned space.','Summarising blocks that are not contiguous, which blackholes traffic.'],
  cli:[['Planning','Use a spreadsheet or a tool like phpIPAM / NetBox'],['Python','ipaddress.collapse_addresses([...])']],
  recap:['Largest first','Round up to powers of two','Aligned contiguous blocks summarise']},
 {id:'3.4',title:'IPv6',obj:['Read and shorten IPv6 addresses','Know address types','Explain SLAAC and NDP'],
  body:`<p>{{IPv6}} has 128-bit addresses (3.4×10³⁸), so address shortage and NAT disappear. It is written as eight 16-bit hex groups: <code>2001:0db8:0000:0000:0000:0000:0000:0001</code>. Shorten by dropping leading zeros and replacing <i>one</i> run of zero groups with <code>::</code> → <code>2001:db8::1</code>.</p>
  <table class="kv"><tr><th>Prefix</th><th>Type</th></tr><tr><td>::1</td><td>loopback</td></tr><tr><td>fe80::/10</td><td>link-local (every interface has one)</td></tr><tr><td>2000::/3</td><td>global unicast</td></tr><tr><td>fc00::/7</td><td>unique local (private)</td></tr><tr><td>ff00::/8</td><td>multicast (replaces broadcast)</td></tr></table>
  <h4>Differences</h4><ul><li>No broadcast: multicast instead.</li><li>No ARP: <b>Neighbor Discovery</b> (ICMPv6).</li><li>LANs are always <b>/64</b>. Hosts self-configure from the router's advertisement (<b>{{SLAAC}}</b>) or use DHCPv6.</li><li>Routers do not fragment; ICMPv6 is essential and must not be blocked.</li></ul>`,
  mistakes:['Using :: twice in one address.','Blocking all ICMPv6 on a firewall and breaking neighbour discovery.'],
  cli:[['Linux','ip -6 addr; ping -6 ::1; ip -6 route'],['Windows','ipconfig; ping -6']],
  recap:['128 bits, hex, :: once','Link-local fe80::, global 2000::/3','/64 LANs, NDP instead of ARP']},
 {id:'3.5',title:'ICMP, TTL, ping and traceroute',obj:['Explain ICMP messages','Explain TTL','Use traceroute to find where a path breaks'],
  body:`<p>{{ICMP}} is IP's error-reporting and diagnostic protocol. <code>ping</code> sends <b>echo request</b> (type 8) and waits for <b>echo reply</b> (type 0). Routers send <b>destination unreachable</b> (3) when they have no route and <b>time exceeded</b> (11) when TTL hits zero.</p>${V('scene:trace')}
  <h4>TTL</h4><p>Every IP packet carries a <b>{{TTL}}</b> (Time To Live) counter, usually starting at 64, 128 or 255. Each router subtracts one; at zero the packet is dropped. This prevents routing loops from circulating forever, and traceroute exploits it.</p>
  <h4>Reading results</h4><ul><li><b>Request timed out</b>: no reply (dropped, filtered or down).</li><li><b>Destination unreachable</b>: someone has no route or an ACL rejected it.</li><li><b>* * *</b> in traceroute: that hop does not answer ICMP, not necessarily broken.</li></ul>`,
  mistakes:['Concluding a host is down because ping fails: firewalls often block ICMP.','Judging a hop by its reply time in traceroute: routers deprioritise ICMP.'],
  cli:[['Linux','ping -c4 host; traceroute -n host; mtr host'],['Windows','ping host; tracert host; pathping host']],
  recap:['Echo 8/0, unreachable 3, time exceeded 11','TTL stops loops','Traceroute increments TTL']}
 ]},
{id:4,name:'Layer 3 · Routing & services',sub:'Routing tables, OSPF, NAT, DHCP, DNS, ACL, HA',icon:'🛣️',goal:'Explain how routers decide, configure static/dynamic routing, inter-VLAN routing, NAT, DHCP, DNS, ACLs and gateway redundancy.',
 lessons:[
 {id:'4.1',title:'How a router decides',obj:['Read a routing table','Apply longest-prefix match','Follow a packet through two routers'],
  body:`<p>A {{router}} connects different IP networks. For each packet it looks up the destination in its <b>{{routing table}}</b>, finds the best match, rewrites the Layer 2 header for the next hop and decrements TTL.</p>${V('lpm')}
  <h4>Where routes come from</h4><ol><li><b>Connected</b>: networks on the router's own interfaces (automatic when an interface has an IP and is up).</li><li><b>Static</b>: typed by an administrator.</li><li><b>Dynamic</b>: learned from OSPF, BGP, RIP…</li></ol>
  <h4>Choosing between routes</h4><ol><li><b>Longest prefix</b> wins first.</li><li>If equal, lowest <b>{{administrative distance}}</b> (trust of the source: connected 0, static 1, eBGP 20, OSPF 110, RIP 120).</li><li>If still equal, lowest <b>metric</b> inside the protocol.</li></ol>${V('scene:journey')}`,
  mistakes:['Forgetting the return route: the packet gets there but the reply has no route back.','Believing the router forwards by MAC. MAC is just the hop-by-hop envelope.'],
  cli:[['Cisco','show ip route'],['Linux','ip route; ip route get 8.8.8.8'],['MikroTik','/ip route print']],
  recap:['Longest prefix first, then AD, then metric','Layer 2 header rewritten at each hop','Routes need both directions']},
 {id:'4.2',title:'Static and default routes',obj:['Write static routes','Use a default route','Create a floating backup route'],
  body:`<p>A <b>{{static route}}</b> says "to reach network X, send to next hop Y". It is simple, predictable and costs no CPU, ideal for small networks and stub sites. Its weakness: no automatic reaction to failure.</p><p>A <b>{{default route}}</b> <code>0.0.0.0/0</code> is the route of last resort: "anything I do not know, send to the ISP".</p>
  <h4>Floating static</h4><p>Give a second route a higher administrative distance (e.g. 200 against 1). It stays hidden until the primary disappears, an easy backup link design.</p>
  <h4>The three mistakes</h4><ul><li>Next hop not reachable (not on a connected network).</li><li>No return route on the far router.</li><li>Overlapping prefixes by accident, so the longer prefix steals traffic.</li></ul>`,
  mistakes:['Pointing a static route at an interface that is not point-to-point.','Adding a default route on both the router and the ISP pointing at each other: a loop.'],
  cli:[['Cisco','ip route 10.5.0.0 255.255.0.0 10.9.9.2'],['Linux','ip route add 10.5.0.0/16 via 10.9.9.2'],['MikroTik','/ip route add dst-address=10.5.0.0/16 gateway=10.9.9.2']],
  recap:['Static = simple but manual','Default = 0.0.0.0/0','Floating static = backup']},
 {id:'4.3',title:'Dynamic routing: RIP, OSPF, BGP',obj:['Compare distance-vector and link-state','Explain OSPF operation and cost','Place BGP in the picture'],
  body:`<p>Dynamic routing lets routers discover each other and adapt to failures automatically. Two main families:</p><ul><li><b>Distance-vector</b> (RIP): routers tell neighbours "I can reach X in N hops". Simple but slow to converge; RIP's maximum is 15 hops.</li><li><b>Link-state</b> ({{OSPF}}, IS-IS): every router floods a description of its own links so each builds the same map, then runs <b>Dijkstra's SPF</b> to find the cheapest paths.</li></ul>${V('scene:ospf')}
  <h4>OSPF key facts</h4><ul><li>Cost = reference bandwidth ÷ interface bandwidth. Raise the reference (e.g. 100 Gbit/s) so 1G and 10G links differ.</li><li>Areas: Area 0 is the backbone; all others attach to it.</li><li>Neighbours must agree on area, hello/dead timers and subnet.</li></ul>
  <h4>BGP</h4><p>{{BGP}} connects separate organisations (autonomous systems) and runs the Internet. It is a <i>policy</i> protocol: decisions are made by attributes (AS-path length, local-pref) rather than by speed. Learn it later; know that ISPs use it.</p>`,
  mistakes:['Mismatched OSPF timers or subnet masks blocking the adjacency.','Redistributing routes without filtering: loops.'],
  cli:[['Cisco','show ip ospf neighbor; show ip route ospf'],['FRR/Linux','vtysh -c "show ip ospf neighbor"']],
  recap:['Link-state: same map, SPF per router','Cost from bandwidth','BGP = Internet policy routing']},
 {id:'4.4',title:'Inter-VLAN routing and Layer 3 switching',obj:['Compare router-on-a-stick and SVIs','Choose gateway addresses','Troubleshoot inter-VLAN failures'],
  body:`<p>Each VLAN is its own subnet, so a Layer 3 device must route between them. Two common designs:</p>${V('scene:intervlan')}<ul><li><b>Router-on-a-stick:</b> one trunk to a router, one <b>sub-interface</b> per VLAN (e.g. Gi0.10 = 10.0.10.1/24). Cheap, but a single link is the bottleneck.</li><li><b>Layer 3 switch with SVIs:</b> a virtual interface per VLAN on the switch; routing happens in hardware at wire speed. Standard in campuses.</li></ul>
  <p>Each host's <b>default gateway</b> is the router/SVI address in <i>its own</i> VLAN's subnet.</p>
  <h4>Typical faults</h4><ul><li>Gateway IP not in the host's subnet.</li><li>VLAN missing on the trunk to the router.</li><li>SVI down because no active port is in that VLAN.</li><li>Firewall ACL between VLANs blocking the traffic you expected.</li></ul>`,
  mistakes:['Putting two sub-interfaces in the same subnet.','Forgetting `ip routing` on an L3 switch.'],
  cli:[['Cisco','interface vlan 10 / ip address 10.0.10.1 255.255.255.0; ip routing'],['Linux','ip link add link eth0 name eth0.10 type vlan id 10']],
  recap:['One subnet per VLAN','Gateway in the same VLAN','SVI = hardware routing']},
 {id:'4.5',title:'NAT and PAT',obj:['Explain private addressing and NAT','Follow a PAT translation','Know the limits of NAT'],
  body:`<p>Private addresses (10/8, 172.16/12, 192.168/16) are not routable on the Internet. <b>{{NAT}}</b> rewrites them at the border to a public address. <b>PAT</b> (overload, masquerade) lets thousands of hosts share one address by also rewriting the source <i>port</i>.</p>${V('scene:nat')}
  <h4>Types</h4><ul><li><b>Static NAT</b>: one-to-one, for servers that must be reachable (port forward / DNAT).</li><li><b>Dynamic NAT</b>: pool of public addresses.</li><li><b>PAT</b>: many-to-one.</li></ul>
  <h4>Limits</h4><p>NAT breaks end-to-end addressing: protocols that embed IPs (some VoIP/FTP) need helpers; inbound connections need explicit mapping; logs must record the translation. NAT is not a security feature by itself, but a stateful firewall usually comes with it. IPv6 removes the need for NAT.</p>`,
  mistakes:['Applying NAT to traffic that should stay private (VPN between two private ranges).','Forgetting to NAT the right interface direction (inside vs outside).'],
  cli:[['Cisco','show ip nat translations'],['Linux','iptables -t nat -A POSTROUTING -o wan0 -j MASQUERADE; conntrack -L'],['MikroTik','/ip firewall nat add chain=srcnat action=masquerade out-interface=ether1']],
  recap:['NAT rewrites addresses; PAT adds ports','Servers need static/port-forward','Not a firewall']},
 {id:'4.6',title:'DHCP and DNS',obj:['Describe DORA','Explain relay agents and reservations','Walk through DNS resolution'],
  body:`<p><b>{{DHCP}}</b> gives hosts their address, mask, gateway, DNS and a lease automatically.</p>${V('scene:dhcp')}
  <p>Because the first message is a broadcast, a DHCP server in a different subnet needs a <b>relay agent</b> (<code>ip helper-address</code>) on the gateway. Use <b>reservations</b> (fixed IP per MAC) for printers and servers.</p>
  <h4>DNS</h4><p>{{DNS}} turns names into addresses through a hierarchy: root → TLD (.com) → the domain's authoritative servers. Your <b>recursive resolver</b> does the walking and caches answers for the record's <b>TTL</b>.</p>${V('scene:dns')}
  <table class="kv"><tr><th>Record</th><th>Use</th></tr><tr><td>A / AAAA</td><td>name → IPv4 / IPv6</td></tr><tr><td>CNAME</td><td>alias</td></tr><tr><td>MX</td><td>mail servers</td></tr><tr><td>NS</td><td>authoritative servers</td></tr><tr><td>PTR</td><td>reverse (IP → name)</td></tr><tr><td>TXT</td><td>SPF/verification text</td></tr></table>`,
  mistakes:['Two DHCP servers (e.g. a rogue home router) handing out wrong addresses.','Treating "DNS down" as "internet down".'],
  cli:[['Linux','dig example.com A +short; dig -x 8.8.8.8; resolvectl status'],['Windows','nslookup example.com; ipconfig /renew']],
  recap:['DORA, relay for other subnets','Resolver walks root→TLD→authoritative','Cache TTL controls change speed']},
 {id:'4.7',title:'Firewalls and ACLs',obj:['Write ordered rules','Explain stateless vs stateful','Design simple zones (LAN/DMZ/WAN)'],
  body:`<p>An {{ACL}} (access control list) is an ordered list of permit/deny rules matched on source, destination, protocol and port. The <b>first match wins</b>, and there is an invisible <b>deny all</b> at the end.</p>${V('scene:acl')}
  <h4>Stateless vs stateful</h4><p>A stateless ACL judges each packet alone, so replies must be explicitly allowed. A <b>stateful firewall</b> remembers each connection and automatically permits the replies of connections it allowed outward. Use stateful firewalls at the border; ACLs on routers for coarse filtering.</p>
  <h4>Zones and the DMZ</h4><p>Group networks by trust: <b>LAN</b> (high), <b>DMZ</b> (public servers, medium), <b>WAN</b> (untrusted). Rules: LAN → WAN allowed, WAN → DMZ only the published service, DMZ → LAN denied. This limits the damage when a public server is compromised.</p>
  <h4>Good practice</h4><p>Least privilege, specific rules above general ones, comment every rule, log denies, review regularly.</p>`,
  mistakes:['Putting a broad permit above a specific deny.','Forgetting DNS/NTP/DHCP when locking down.'],
  cli:[['Cisco','show access-lists'],['Linux','nft list ruleset; iptables -S'],['pfSense','Firewall → Rules (per interface, top-down)']],
  recap:['First match wins, implicit deny','Stateful tracks replies','Zones: LAN/DMZ/WAN']},
 {id:'4.8',title:'High availability: gateway redundancy',obj:['Explain VRRP/CARP/HSRP','Follow a failover','Spot single points of failure'],
  body:`<p>If your default gateway dies, every host loses the Internet. A <b>first-hop redundancy protocol</b> (VRRP, HSRP, CARP) lets two routers or firewalls share one <b>virtual IP</b> and MAC. The highest-priority one is <b>master</b>; if its advertisements stop, the backup takes over.</p>${V('scene:vrrp')}
  <h4>Design rules</h4><ul><li>Pair devices at every layer: two firewalls, two core switches, two ISP links.</li><li>Dual-home important servers and use a LAG across two switches.</li><li>Track upstream links: if the WAN link dies, lower the priority so the other node takes over.</li><li>Test failover regularly; an untested HA pair is a hope, not a design.</li></ul>
  <p>Network engineers call this a <i>blast-radius</i> review: for every device and link ask "what stops working if this fails?" That is the habit to build: find the single point of failure before the outage does.</p>
  <div class="prog"><b>Example in the program</b>: open the Lab page's <i>Blast radius</i> tab. It lists the single points of failure of the sample ISP network and what breaks if each device or cable fails. Compare it with your own answer to "what is the single point of failure?" (optional exercise, the lesson stands without it).</div>`,
  mistakes:['Both nodes thinking they are master (split brain) because the heartbeat link failed.','Different configs on the two nodes after a change.'],
  cli:[['Linux','keepalived; ip addr show | grep vrrp'],['pfSense','Status → CARP'],['Cisco','show standby brief']],
  recap:['Virtual IP shared by master/backup','Track upstream links','Test the failover']}
 ]},
{id:5,name:'Design & Troubleshooting',sub:'Method, design, live scenarios',icon:'🛠️',goal:'Apply everything: troubleshoot with a method, design resilient networks, and predict the effect of failures using real analysis.',
 lessons:[
 {id:'5.1',title:'The troubleshooting method',obj:['Follow a repeatable process','Choose top-down, bottom-up or divide-and-conquer','Document'],
  body:`<p>Professionals do not guess; they follow a process:</p><ol><li><b>Define the problem.</b> Who? What exactly? Since when? What changed?</li><li><b>Gather facts.</b> Logs, counters, a ping from the user's side, the diagram.</li><li><b>Make a hypothesis</b> about the layer and cause.</li><li><b>Test it</b> with the smallest, safest test. Change one thing at a time.</li><li><b>Fix and verify</b> from the user's point of view.</li><li><b>Document</b> the cause and fix; update diagrams.</li></ol>
  <h4>Which approach?</h4><ul><li><b>Bottom-up</b> when you suspect cabling or a total outage.</li><li><b>Top-down</b> when one application fails.</li><li><b>Divide and conquer</b>: start at Layer 3 with ping to the gateway, then go up or down.</li></ul>${V('scene:journey')}`,
  mistakes:['Fixing three things at once and not knowing which worked.','Not asking "what changed?"'],
  cli:[['Standard sequence','1 ping 127.0.0.1 → 2 ping own IP → 3 ping gateway → 4 ping 8.8.8.8 → 5 ping name → 6 test the service port']],
  recap:['Define, gather, hypothesise, test, fix, document','Pick the approach','Ask what changed']},
 {id:'5.2',title:'The toolbox',obj:['Know what each tool answers','Interpret output'],
  body:`<p>Every tool answers a question. Pick the one that matches the layer.</p><table class="kv"><tr><th>Question</th><th>Tool</th></tr><tr><td>Is the link up, at what speed?</td><td>ethtool, show interfaces</td></tr><tr><td>What is my IP, mask, gateway?</td><td>ip addr, ipconfig</td></tr><tr><td>Who is on this link?</td><td>arp -a, ip neigh, show mac address-table</td></tr><tr><td>Can I reach it?</td><td>ping</td></tr><tr><td>Where does the path stop?</td><td>traceroute, mtr</td></tr><tr><td>What does DNS say?</td><td>dig, nslookup</td></tr><tr><td>Is the port open?</td><td>nc -vz host 443, nmap</td></tr><tr><td>What is really on the wire?</td><td>tcpdump, Wireshark</td></tr><tr><td>How fast is it?</td><td>iperf3</td></tr></table>
  <h4>Packet capture is the truth</h4><p>When theory and reality disagree, capture packets. You can see the ARP that was never answered, the SYN with no SYN-ACK (firewall), the retransmissions (loss), the TTL (loop).</p>`,
  mistakes:['Trusting ping alone. Firewalls drop ICMP; test the real port.'],
  cli:[['Capture','sudo tcpdump -ni eth0 host 10.0.0.5 and tcp port 443'],['Test','nc -vz 10.0.0.5 443; curl -v https://10.0.0.5']],
  recap:['Match tool to layer','Capture when unsure']},
 {id:'5.3',title:'Designing a network: three tiers and resilience',obj:['Explain access/distribution/core','Compute oversubscription and availability','Remove single points of failure'],
  body:`<p>Campus networks use three tiers: <b>access</b> (users plug in), <b>distribution</b> (aggregate, apply policy, route between VLANs), <b>core</b> (move packets fast). Small sites <b>collapse</b> distribution and core.</p>
  <h4>Numbers that matter</h4><ul><li><b>Oversubscription</b> = (sum of access capacity) ÷ uplink. 48×1G on a 10G uplink = 4.8:1.</li><li><b>Availability</b>: 99.9 % = 8.8 h/year down; 99.99 % = 52 min; 99.999 % = 5 min.</li></ul>
  <h4>Resilience checklist</h4><ol><li>Two paths to everything important (dual uplinks, LAG).</li><li>HA pair for gateway/firewall; track upstream.</li><li>RSTP with a deliberately chosen root; BPDU Guard at the edge.</li><li>Redundant power and different cable paths.</li><li>Document, back up configs, monitor.</li></ol>${V('scene:vrrp')}`,
  mistakes:['Redundant devices on a single power feed.','Two links in the same conduit that one digger cuts.'],
  cli:[['Planning','Draw first; label VLAN, subnet, gateway, uplink; then configure']],
  recap:['Three tiers','Oversubscription, availability maths','Eliminate single points of failure']},
 {id:'5.4',title:'Case studies: three real outages, step by step',obj:['Apply the troubleshooting method to a realistic fault','Read the evidence that separates DNS, Layer 2 and routing problems','Name the root cause and the permanent fix, not just the workaround'],
  body:`<p>Method only becomes skill when you use it on messy facts. Each case below gives the <b>report</b>, the <b>checks in order</b>, the <b>root cause</b> and the <b>permanent fix</b>. Cover the answer, decide what you would check first, then read on.</p>
  <h4>Case 1 · "The internet is down" (but only some things)</h4>
  <p><b>Report:</b> staff on one VLAN say no website loads. Chat and VPN still work.</p>
  <ol><li><b>Link and address:</b> the laptop has a valid address, gateway and a green link. Layer 1 to 3 on the host is fine.</li><li><b>Gateway:</b> <code>ping 10.20.0.1</code> answers. The local segment works.</li><li><b>Beyond the gateway by number:</b> <code>ping 8.8.8.8</code> answers. Routing, NAT and the ISP work.</li><li><b>By name:</b> <code>nslookup example.com</code> times out. The break is name resolution.</li></ol>
  <p><b>Root cause:</b> the DHCP scope for that VLAN handed out a DNS server in another VLAN, and a new ACL blocked UDP/TCP 53 between the two. <b>Fix:</b> give the scope a reachable DNS server (or permit port 53 to it), then document which DNS server each VLAN uses. <b>Lesson:</b> pinging an IP and pinging a name are different tests; together they split "network" from "DNS" in two commands.</p>
  <h4>Case 2 · The whole floor freezes after "a small change"</h4>
  <p><b>Report:</b> at 14:05 every device on floor 2 lost the network. It started right after someone plugged in a spare switch.</p>
  <ol><li><b>What changed?</b> One new switch with two cables to the floor switch.</li><li><b>Symptoms of a loop:</b> every port LED blinks together, switch CPU near 100%, the MAC table shows the same MACs moving between two ports (<i>MAC flapping</i>).</li><li><b>Contain it:</b> unplug one of the two new cables. Within seconds the network recovers.</li></ol>
  <p><b>Root cause:</b> a Layer 2 loop with no spanning tree on the new switch: a <b>broadcast storm</b>. <b>Fix:</b> enable RSTP on every switch, set the root bridge deliberately, and turn on <b>BPDU guard</b> and <b>PortFast</b> on user ports so a rogue switch is shut down instead of joining the tree. <b>Lesson:</b> "what changed?" is the fastest question in networking, and containment (remove the change) comes before the full diagnosis.</p>
  <h4>Case 3 · Branch can reach head office, head office cannot reach branch</h4>
  <p><b>Report:</b> a branch user opens the head-office intranet, but head-office staff cannot ping the branch printer at 192.168.50.10.</p>
  <ol><li><b>Direction matters:</b> forward traffic works, so the physical link and the branch side are fine.</li><li><b>Traceroute from head office</b> stops after the head-office firewall: no answer from the next hop. The packet leaves, nothing replies.</li><li><b>Routing table on the firewall:</b> no route to 192.168.50.0/24 and the default route points at the Internet.</li></ol>
  <p><b>Root cause:</b> the branch network was added to the VPN peer but nobody added the matching <b>return route</b> on the head-office side, so only branch-initiated (stateful) flows worked. <b>Fix:</b> add the static route (or advertise it dynamically) and add the prefix to the change checklist for every new site. <b>Lesson:</b> a path needs a route in <i>both</i> directions; "one way works" points at routing, not cabling.</p>
  <h4>The habit</h4><p>In every case you (1) asked what changed, (2) tested in an order that halves the search space, (3) contained before perfecting, (4) found the root cause and (5) wrote the fix down. That is the job.</p>
  <div class="prog"><b>Exercises in the program</b> (optional; the case studies above stand on their own): load the sample ISP network on the <a href="/" target="_blank">Lab</a> page, <b>predict</b> what each failure does, then fail the device or cable and compare. (1) Fail the MAIN firewall: what does the BACKUP do? (2) Fail one inter-switch cable: does spanning tree re-route? (3) Use <b>Add device</b> to put a server on VLAN 60. More on the <a href="#/lab">Exercises in the program</a> page.</div>`,
  mistakes:['Fixing the symptom (reboot, reconnect) and never finding the root cause, so the outage returns.','Testing only one direction of a path.','Changing several things at once, then not knowing which one helped.'],
  cli:[['Name vs number','ping 8.8.8.8   then   nslookup example.com'],['Where does it stop?','traceroute 192.168.50.10   (Windows: tracert)'],['Loop signs','show mac address-table  # same MAC flapping between ports']],
  recap:['Test by number, then by name','Ask what changed; contain first','Check both directions of a path','Fix the root cause and document it']}
]}
];
