# Real install notes (8-9 Dec 2026)

This chapter lists the problems that came up while building the lab for real, on the lab host
(AMD Ryzen 7 H255, 8 cores / 16 threads, 64 GB RAM). For each one you get **what you saw**, **why it happened**
and **how to fix it**. Every fix is already built into the kit scripts, unless the note says it is not.

Read it once before you start. Then, if something goes wrong, look it up here.

| # | What you saw | Fixed in the kit? |
|---|---|---|
| 1 | The zip had no top folder | Not a script problem: see 1 |
| 2 | "Permission denied" when running a script | No: see 2 |
| 3 | Perl locale warnings | Harmless: see 3 |
| 4 | Containers could not resolve deb.debian.org | Yes, `scripts/lib/common.sh` |
| 5 | OLT stub `snmpd` failed to start | Yes, `setup-olt.sh` |
| 6 | "Nexthop has invalid gateway" | Yes, `scripts/lib/common.sh` |
| 7 | GenieACS "bad unit file setting" | Yes, `setup-genieacs.sh` |
| 8 | pfSense installer got no DHCP lease | Yes, `setup-isp.sh` |
| 9 | "Cannot try eligibility of the system" | Workaround (offline ISO): see 9 |
| 10 | Proxmox host "Temporary failure in name resolution" | No: host DNS, see 10 |
| 11 | Updating the kit without losing `lab.conf` | How-to: see 11 |
| 12 | Browser console steals Ctrl+W | No: see 12 |
| 13 | Which local files can be reused | No: see 13 |
| 14 | Running the lab offline | Partly: see 14 |
| 15 | Hardware sizing (Ryzen 7 H255, 64 GB RAM) | How-to: see 15 |

## 1. The zip extracted with no top folder

**What you saw.** After `unzip`, there was no `isp-lab-kit` folder. The files (`README.md`, `scripts`, `configs`,
`lab.conf`) landed straight in the folder where you ran unzip, for example `/root`.

**Why.** Some zip tools make the zip without a top folder. Both kinds are fine.

**Fix.** Find the kit with `lab.conf`. It is always in the kit's top folder:
```bash
find /root -name lab.conf
```
Then go into the folder it shows. If it shows `/root/lab.conf`:
```bash
cd /root
```
If it shows `/root/isp-lab-kit/lab.conf`:
```bash
cd /root/isp-lab-kit
```
Tip: give your kit folder one fixed name, for example `/root/lab`, so every step in this guide matches.

## 2. "Permission denied" when running a script

**What you saw.**
```bash
./scripts/06-install-services.sh
bash: ./scripts/06-install-services.sh: Permission denied
```

**Why.** The zip lost the "executable" permission on the scripts. They are still fine.

**Fix.** Give the scripts the run permission once:
```bash
chmod -R +x scripts configs
```
Or run the script through `bash`, which does not need that permission:
```bash
bash scripts/06-install-services.sh
```

**If you see `$'\r': command not found`** or `bad interpreter: /bin/bash^M`, the files have Windows line endings.
Strip them:
```bash
sed -i 's/\r$//' scripts/*.sh scripts/lib/*.sh configs/*/*.sh lab.conf
```

If "Permission denied" came from `scp` in PowerShell ("Permission denied, please try again"), the root
password was typed wrong. Type it again slowly. Nothing shows on screen while you type. That is normal.

## 3. Perl locale warnings

**What you saw.** Lines like `perl: warning: Setting locale failed.` or
`perl: warning: Please check that your locale settings...`.

**Why.** The container's language settings do not match the ones on the host. It does not break anything.

**Fix.** None needed. If the warnings annoy you, turn them off for this shell:
```bash
export LC_ALL=C.UTF-8
```

## 4. Containers could not resolve deb.debian.org

**What you saw.** A container install failed with `Temporary failure resolving 'deb.debian.org'`,
although the Proxmox host had internet.

**Why.** During setup the scripts move a container's network card to the internet bridge for a short time.
A container that was **already running** kept its old DNS settings (`/etc/resolv.conf`), so it could reach
IP addresses but could not look up names.

**Fix.** Already fixed in `scripts/lib/common.sh` (function `ct_with_internet`): the script now writes the
DNS server into the container after it starts. Copy in the new scripts (see 11) and rerun the step that failed.

## 5. OLT stub: snmpd failed to start during setup

**What you saw.** Step 5 stopped at the OLT stub (CT 9032) because `snmpd`, its SNMP service, failed to start.
Everything else had installed.

**Why.** During setup the container has a temporary IP to borrow internet. `snmpd` and the OLT web page are set
to listen only on `10.22.0.2`, which is not on the container at that moment.

**Fix.** After the step ends and the container is back on its normal network, restart the two services:
```bash
pct exec 9032 -- systemctl restart snmpd olt-web
pct exec 9032 -- systemctl is-active snmpd olt-web
```
Both should say `active`. Already fixed in `setup-olt.sh`: it no longer stops on this.

## 6. "Nexthop has invalid gateway" when switching a container's network card

**What you saw.** While setting up the clients, for example CT 9746 (the stand-in for the ESP32 inverter reader),
the step failed with `Nexthop has invalid gateway`.

**Why.** The script changed the network card of a **running** container from DHCP to static. That switch
did not take.

**Fix.** Stop the container, then rerun the same step. It quickly redoes the ones that already worked:
```bash
pct stop 9746
bash ./scripts/05-configure-base.sh clients
```
If another container fails with the same message, run `pct stop` on that container's number, then run the
same step again. Already fixed: the script now stops the container before it switches the network card.

## 7. GenieACS: "bad unit file setting"

**What you saw.** GenieACS installed, but its services did not start, with a message about a bad unit file.

**Why.** The script could not find where npm had put the GenieACS programs. The path in the service file
was empty.

**Fix.** Already fixed in `setup-genieacs.sh`: it now finds the folder with `npm prefix -g` and stops with a
clear `ERROR: ... not found` if the install itself failed. Rerun:
```bash
bash ./scripts/06-install-services.sh
```
The many `TAR_ENTRY_ERROR ... fchown` lines from npm are **harmless**. The lab containers are "unprivileged"
for safety, so they cannot give files to the owner IDs inside npm's packages. npm warns and installs the
files owned by root instead. GenieACS works fine that way. The end should list `genieacs-cwmp active`
and the other three GenieACS services.

If you see `WARNING: CPU has no AVX`, MongoDB (used by GenieACS) will not run. MongoDB needs a CPU with AVX.

## 8. The pfSense installer got no DHCP lease

**What you saw.** In the pfSense installer, the network step failed with "Cannot reach netgate server".
A packet watch inside ISP1 (CT 9011) showed that pfSense asked for an address and ISP1 answered every time,
but pfSense kept asking:
```bash
pct exec 9011 -- tcpdump -ni eth1 -c 10 port 67 or port 68
```

**Why.** TX checksum offload on the container's virtual network card. The container sends packets with an
unfinished checksum. Linux accepts them, but FreeBSD (what pfSense runs on) drops them. So the DHCP
answers never arrived.

**Fix.** Make the ISP simulator fill in the checksum itself:
```bash
pct exec 9011 -- apt-get install -y ethtool
pct exec 9011 -- ethtool -K eth1 tx off
```
Already fixed for good in `setup-isp.sh`: it installs a small service, `isp-offload.service`, that turns
TX checksum offload off on every ISP start. To apply it to all five ISP simulators, copy in the new scripts
(see 11) and run:
```bash
bash ./scripts/05-configure-base.sh isp
```
Then, in the pfSense installer, retry the network step with **vtnet0** and **DHCP**.

Inside pfSense itself, also tick **System > Advanced > Networking > Disable hardware checksum offload**,
save and reboot (MAIN step 9).

## 9. Netgate installer: "Cannot try eligibility of the system"

**What you saw.** The Netgate installer could not check in with Netgate's servers. Networking was fine by then
(DHCP worked). The installer file was an old beta build (`24.06-beta-7`).

**Why.** The installer asks Netgate's servers if it may install. An old build may no longer be accepted.

**Fix that worked.** Use the full **offline** pfSense CE 2.7.2 ISO. It installs without any check-in.
The download is a `.gz` file, so unpack it first with `gunzip`.
```bash
cd /var/lib/vz/template/iso
wget https://atxfiles.netgate.com/mirror/downloads/pfSense-CE-2.7.2-RELEASE-amd64.iso.gz
gunzip pfSense-CE-2.7.2-RELEASE-amd64.iso.gz
qm stop 9021
qm set 9021 --ide2 local:iso/pfSense-CE-2.7.2-RELEASE-amd64.iso,media=cdrom
qm set 9022 --ide2 local:iso/pfSense-CE-2.7.2-RELEASE-amd64.iso,media=cdrom
qm start 9021
```
In the console, accept the defaults, choose **Install**, and use ZFS or UFS on the single disk. When it
finishes:
```bash
qm set 9021 --ide2 none
```
Then reboot the VM and continue with the console setup (MAIN steps 4-6). Later, upgrade under
**System > Update** to the current CE version. That uses normal package downloads, not the installer check-in.

## 10. Proxmox host: "Temporary failure in name resolution"

**What you saw.** `wget` on the Proxmox host could not find the download server by name.

**Why.** The host can reach the internet by IP, but its DNS setting is missing or wrong, or the PC that
gives it internet is offline.

**Fix.** Check both:
```bash
ping -c2 1.1.1.1
cat /etc/resolv.conf
```
If the ping fails, the host has no internet. Check the cable or Wi-Fi of the PC it uses.
If the ping works, set DNS:
```bash
echo "nameserver 1.1.1.1" > /etc/resolv.conf
echo "nameserver 8.8.8.8" >> /etc/resolv.conf
```
To make it permanent, use the Proxmox web UI: click your node, then **System > DNS**, then **Edit**.
Or download the file on your Windows PC and copy it over:
```bash
scp pfSense-CE-2.7.2-RELEASE-amd64.iso.gz root@<proxmox-ip>:/var/lib/vz/template/iso/
```

## 11. Updating the kit without losing your lab.conf

You do not need to start again. Copy only the new `scripts` and `configs` over your kit. Your `lab.conf`
and your built guests stay as they are.

**A. In Windows PowerShell**, from the folder with the new zip:
```bash
scp isp-lab-kit.zip root@<proxmox-ip>:/root/kit-new.zip
```
**B. On Proxmox:**
```bash
rm -rf /tmp/kitnew && mkdir /tmp/kitnew
unzip -oq /root/kit-new.zip -d /tmp/kitnew
cp -r /tmp/kitnew/isp-lab-kit/scripts /tmp/kitnew/isp-lab-kit/configs /root/lab/
chmod -R +x /root/lab/scripts /root/lab/configs
```
Change `/root/lab` to your kit folder if it has another name. If the new zip has no top folder (see 1),
leave out `/isp-lab-kit` in the `cp` line.

## 12. The browser console steals Ctrl+W

**What you saw.** In the Proxmox web console, pressing Ctrl+W (for example in `nano`, to search) closed the
browser tab instead.

**Why.** The browser keeps Ctrl+W for itself ("close tab").

**Fix.** Use a normal SSH session from Windows PowerShell instead of the web console:
```bash
ssh root@<proxmox-ip>
```
Or edit files with `sed` instead of `nano`.

## 13. Reusing files you already have

- **VyOS ISO:** yes, you can reuse it. Put it in `/var/lib/vz/template/iso` and set its file name in
  `lab.conf`: `VYOS_ISO="your-vyos-file.iso"`.
- **MikroTik x86 installer ISO:** no. The lab needs the **CHR** raw disk image (`chr-<version>.img`),
  not the x86 installer ISO. Let `bash ./scripts/02-download-images.sh` download the CHR image.

## 14. Running the lab offline after it is built

**What needs internet**

- Building: downloading the images (step 3) and installing packages inside the containers (steps 5 and 6).
- The Netgate installer (it downloads pfSense). The offline 2.7.2 ISO (see 9) does not need it.
- pfSense **System > Update** and package installs.
- The MikroTik CHR trial licence (step 8.2) and the Cloudflare tunnel (step 12).

**What works offline:** once everything is installed, the lab's own networks, CARP, VLANs and the
internal checks work without internet.

**The catch:** pfSense checks each ISP with a public **monitor IP**: 1.1.1.1, 8.8.8.8, 9.9.9.9, 1.0.0.1
and 8.8.4.4 (MAIN step 15). Offline, those do not answer, so **Status > Gateways** shows the ISPs offline
and the gateway groups do not work as expected.

**Untested workaround:** make the Proxmox host answer on those addresses on the `labinet` bridge:
```bash
for ip in 1.1.1.1 8.8.8.8 9.9.9.9 1.0.0.1 8.8.4.4; do ip addr add $ip/32 dev labinet; done
```
> **Untested.** This was not tried on the laptop build. It disappears when the host reboots. Remove the
> addresses before you go back online, or the host may send real traffic for those addresses into the lab:
> `for ip in 1.1.1.1 8.8.8.8 9.9.9.9 1.0.0.1 8.8.4.4; do ip addr del $ip/32 dev labinet; done`

## 15. Hardware sizing (AMD Ryzen 7 H255, 8 cores / 16 threads, 64 GB RAM)

The full default lab allocates about **17.6 GB of RAM** to its guests. On a 64 GB host it fits with plenty of
room: you can run every guest at once, plus the optional LibreQoS VM (4 GB) and extra test guests.

The Network Builder Command center shows the host's RAM, the RAM committed by running guests and the vCPU count.
Its rules for this host:

- **Warn** when running guests commit more than **80 %** of RAM (about 51 GB).
- **Stop** (phase 3 provisioning will refuse to create or clone) if a change would leave less than **4 GB** free.
- **Warn** above **48 vCPUs** on running guests (3 per thread on 16 threads).
- **Warn** when the guest storage is more than **85 %** full.

Habits that still help:

- **Save after every stage** with snapshots, so you never have to redo a stage:
```bash
for id in $(pct list | awk 'NR>1{print $1}'); do pct snapshot $id base; done
qm snapshot 9021 interfaces
```
  A snapshot name can be anything, for example `base`, `interfaces` or `built`.
- **Running on smaller hardware** (for example 16 GB): shorten `SERVICES` in `lab.conf` (for example
  `SERVICES="radius genieacs"`) and start only the guests you are working on. Before the pfSense install,
  keep only ISP1 running (the installer needs it):
```bash
for id in $(pct list | awk 'NR>1 && $1!=9011{print $1}'); do pct stop $id; done
pct start 9011
```
