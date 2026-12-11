# Run the lab on Windows

You cannot install Proxmox, or this kit, directly on Windows. WSL and WSL2 cannot run it either.

The supported way is:

**Windows PC → VMware Workstation Pro → one Proxmox VE virtual machine → then this kit inside that Proxmox, exactly as on a real server.**

All lab switches, cables, CARP and VLANs stay *inside* Proxmox. Windows only needs to reach the Proxmox management web page and give that VM internet access.

This chapter is written for a first-time trainee. After Proxmox is installed and the zip is copied in, go back to the main guide and continue from Step 0.

## 1. What the Windows PC needs

The numbers below come from the kit's real guest sizes (the `create_vm` / `create_ct` values in the scripts), plus headroom for Proxmox itself and for nesting (a hypervisor inside a hypervisor uses more than bare metal).

Default services (`radius genieacs panel smokeping kuma cloudflared`, no LibreNMS) allocate about **17.6 GB of RAM** to the lab guests (about 9.5 GB in VMs and 8.1 GB in containers) and about **125 GB of disk** if everything is fully allocated, before Proxmox's own system disk and ISO/templates. The preflight script already wants **24 GB RAM** and **120 GB free** on the Proxmox storage. Nesting needs a bit more.

| | Minimum (tight) | Recommended | Comfortable |
|---|---|---|---|
| **Windows PC RAM** | 32 GB (24 GB for Proxmox, ~8 GB left for Windows) | **48 GB** (32 GB for Proxmox, ~16 GB for Windows) | 64 GB |
| **Proxmox VM RAM** | 24 GB (preflight minimum) | **32 GB** | 32–40 GB (add 2 GB if you enable LibreNMS) |
| **Windows PC CPU** | 8 threads, with Intel VT-x + EPT or AMD-V + RVI, **and AVX** (GenieACS/MongoDB needs AVX) | **12–16 threads** (give the VM 8–12, leave some for Windows) | 16+ threads |
| **Proxmox VM vCPU** | 8 | **12** | 12–16 |
| **Free disk (SSD)** | 200 GB for the VM disk (covers the 120 GB storage check + Proxmox + ISOs) | **250 GB** SSD (room for a snapshot after the lab is built) | 300 GB+ NVMe |
| **Windows** | Windows 10 or 11, 64-bit (Home is fine for the VMware path) | Windows 11, 64-bit | |

Turn **Intel VT-x / AMD-V** on in the PC BIOS/UEFI if it is off (sometimes named "Virtualization Technology" or "SVM"). The lab will not start nested guests without it.

## 2. Main path: VMware Workstation Pro

VMware Workstation Pro is the main recommendation. As of 7 December 2026, Broadcom's Desktop Hypervisor FAQ stated it is **free for personal, educational and commercial use** and that **no licence key is required**. **Verify** this on the current FAQ before you rely on it, in case the terms change: [https://www.vmware.com/docs/desktop-hypervisor-faqs](https://www.vmware.com/docs/desktop-hypervisor-faqs).

The current release on 7 December 2026 was **26H1u1** (build 25688693, September 2026). Download **whatever the portal lists as the latest Windows installer**, and re-check.

### 2.1 Download it from the Broadcom Support Portal

There is no public "just click to download" button that stays valid. You use the official portal. These steps follow Broadcom Knowledge Base articles [368734](https://knowledge.broadcom.com/external/article/368734) and [397417](https://knowledge.broadcom.com/external/article/397417) as they read on 7 December 2026. **Verify** the menu names if the portal has changed.

1. Open [https://support.broadcom.com](https://support.broadcom.com). In the upper right, choose **Support Portal**.
2. Register a **Basic** account, or log in if you already have one. A Site ID is **not** required for Basic users downloading the free desktop hypervisor.
3. Fill in your profile and the **Trade Compliance** form with real information (name, address, country, email). Broadcom says dummy data often fails the screening and delays approval.
4. Wait until Export Compliance approves the profile. Broadcom's article said this **can take several weeks**, depending on the queue. **Verify** the current wait; some people are approved faster. Register early.
5. When you can log in fully: choose the **VMware Cloud Foundation** division if a dropdown asks for a division.
6. Open **My Downloads**, then the link **Free Software Downloads available HERE**.
7. Search for **VMware Workstation Pro**, open it, and pick the latest version for **Windows**.
8. You must open the **Terms and Conditions** link (not only tick a box) before the download becomes active. If the tick box stays grey, Broadcom suggests refreshing or trying another browser.
9. Download the Windows installer (a name like `VMware-Workstation-Full-…exe`). If a "additional verification" form appears, complete it.
10. Install it. You should **not** be asked for a licence key on current versions (**verify**). Basic users are not entitled to Broadcom phone/chat support; use the documentation and communities.

Do not download Workstation from random file-sharing sites.

### 2.2 Turn off Windows features that steal VT-x (required for nesting)

This is the step that catches people.

Workstation can run in two ways:

- **Traditional mode:** VMware talks to the CPU's VT-x / AMD-V directly. Nested virtualisation works. This is what you need.
- **Host VBS mode:** if Windows is already running its own hypervisor (Hyper-V, Virtualization-based Security, Memory Integrity, Windows Hypervisor Platform), VMware is forced to run *on top of* Windows. Broadcom's current "Limitations of Host VBS Mode" doc (Workstation 26H1, checked 7 December 2026) says **nested VMs are not supported** in that mode: the Proxmox VM will not see VT-x/AMD-V, and the lab guests will fail or crawl.

WSL2, Windows Hypervisor Platform, Virtual Machine Platform, Windows Sandbox, Memory Integrity (Core isolation) and Credential Guard all use that same Windows hypervisor. You have to turn them off for the VMware path. **This also turns WSL2 off** until you reverse the change, and it turns off some Windows security features (Memory Integrity / Credential Guard). Use a PC you can spare for the lab if you do not want to do this on your daily machine.

**Verify** the exact Windows 11 menu names if a step does not match what you see.

**A. See whether Windows is currently holding the hypervisor**

1. Press Win+R, type `msinfo32`, Enter.
2. Look at **System Summary**.
3. You want **Virtualization-based security** = **Not running**, and you do **not** want the line *"A hypervisor has been detected. Features required for Hyper-V will not be displayed."*
4. In an Administrator Command Prompt, run `bcdedit /enum {current}` and check `hypervisorlaunchtype`. You want it **Off**.

**B. Turn the conflicting features off, then reboot**

1. Press Win+R, type `OptionalFeatures.exe`, Enter. Clear (uncheck):

    - **Hyper-V** (the whole branch)
    - **Windows Hypervisor Platform**
    - **Virtual Machine Platform** (this is what WSL2 uses)
    - **Windows Sandbox** (if listed)
    - **Windows Subsystem for Linux** (if listed)

2. Open **Windows Security → Device security → Core isolation** (sometimes "Core isolation details") and set **Memory integrity** to **Off**.
3. Open an Administrator Command Prompt or PowerShell and run:

        bcdedit /set hypervisorlaunchtype off

4. Reboot Windows.
5. Run `msinfo32` again. If VBS is still **Running**, on Pro/Enterprise you can also set this Group Policy to Disabled, then reboot: `gpedit.msc` → Computer Configuration → Administrative Templates → System → Device Guard → **Turn On Virtualization Based Security**. Enterprise PCs with Credential Guard pushed by the organisation may need the IT admin to allow this. **Verify** if it still shows Running after all of the above.

Until `msinfo32` looks right, do not bother installing Proxmox: nested KVM will not work.

### 2.3 Create the Proxmox virtual machine

1. Download the Proxmox VE installer ISO from the official site only: [https://www.proxmox.com/en/downloads](https://www.proxmox.com/en/downloads). On 25 November 2026 the current ISO was **Proxmox VE 9.3-1**. **Re-check** and take the latest listed ISO.
2. In Workstation: **File → New Virtual Machine**. Choose **Typical** or **Custom**; Custom is clearer for the CPU checkbox.
3. When it asks for the installer, point it at the Proxmox ISO.
4. Guest operating system: **Linux**, then **Debian 12.x 64-bit** if listed, otherwise **Debian 11.x 64-bit** or **Other Linux 6.x kernel 64-bit** (**verify** the list in your Workstation version). Proxmox is Debian-based.
5. Name it something obvious, for example `lab-pve`. Put the files on the SSD that has enough free space.
6. Firmware: **UEFI**. Leave **Secure Boot** off for a simpler first install (**verify**: current Proxmox ISOs may work with Secure Boot, but it is an extra thing to debug).
7. **Processors:** set **8** cores (or **12** if the PC has 12+ threads to spare). Then tick:

    - **Virtualize Intel VT-x/EPT or AMD-V/RVI** — this is the one that must be on.
    - You can leave "Virtualize CPU performance counters" off.

8. **Memory:** **24 GB** minimum, **32 GB** recommended. Do not overshoot so far that Windows starts to swap (keep at least 8 GB for Windows).
9. **Hard disk:** **200 GB** (250 GB if you want a snapshot later), SCSI, one file. Thin provision (do not pre-allocate) is fine.
10. **Network Adapter:** add **exactly one** nic, as either:

    - **NAT** — simplest isolation. Windows talks to Proxmox on the VMware NAT network (VMnet8). The VM gets internet through VMware's NAT. Your home LAN never sees Proxmox.
    - **Bridged** — Proxmox gets an IP on your home/office LAN, so the web UI is just `https://that-ip:8006` from any browser. Slightly easier. Only the Proxmox *management* interface is on the LAN; the lab networks still stay inside Proxmox.

11. Do **not** add more VMware network adapters for "the lab switches". The kit creates all of those as bridges *inside* Proxmox. Extra VMware nics only add confusion.
12. Finish, then open **VM Settings** once more and confirm the VT-x / AMD-V box is still ticked (it is easy to miss in the wizard).

**Promiscuous mode and MAC spoofing.** pfSense CARP, the lab VLANs and the odd MAC addresses all run on bridges that exist only inside Proxmox. They do not go out of the single VMware nic. For the default kit you normally **do not** need to turn on promiscuous mode in the Virtual Network Editor, and you do not need MAC spoofing on that nic. **Verify** this on your Workstation version if CARP or management networking later misbehaves. If you ever attach a lab bridge to the VMware nic (do not; the kit never does), you would need promiscuous mode / forged MAC, and you would break the isolation story in the main guide.

### 2.4 Install Proxmox VE

1. Power the VM on. It should boot the ISO. If it says there is no KVM / no virtualisation, stop and go back to 2.2 and 2.3 (the VT-x box, and `msinfo32`).
2. Follow the installer: accept the licence, choose the 200 GB disk, country and timezone, a root password you will remember, and a hostname such as `lab-pve.lab.local`.
3. Management network: the one VMware nic. DHCP is fine to start. A static IP is nicer for WinSCP (on NAT, pick an address inside the VMware NAT DHCP range that is not already used — **verify** the subnet in **Edit → Virtual Network Editor → VMnet8**; it is not the same in every version).
4. Finish, reboot, take the ISO out of the virtual CD drive so it does not boot the installer again.
5. The console should print a URL like `https://192.168.x.y:8006/`. That is the address you will use from Windows. Optional, inside the Proxmox shell after the first login: `apt update && apt install -y open-vm-tools` (package name **verify** on your Proxmox version) so the VM shuts down cleanly from Workstation.
6. If `apt update` fails with a subscription or enterprise-repository error, you are on the paid repository with no subscription. Switch to the no-subscription repository using the current Proxmox wiki: [Package Repositories](https://pve.proxmox.com/wiki/Package_Repositories). **Verify** the current file names; do not guess.

A snapshot or Workstation "Snapshot" now, with the VM clean and just-installed, is a good undo point.

### 2.5 Open the Proxmox web UI from Windows

- **Bridged:** in any Windows browser, open `https://<the-ip-from-the-console>:8006/`. Accept the self-signed certificate warning, log in as `root`.
- **NAT:** same URL, using the NAT IP from the console. Windows already has a "VMware Network Adapter VMnet8" on that virtual network, so you do **not** need a port forward. If the page does not load, from Windows ping the IP, and in the Proxmox console run `ip -4 addr show vmbr0`.

SSH works on the same IP, port 22, user `root`.

### 2.6 Copy the kit in, then follow the main guide

1. On Windows, get `isp-lab-kit.zip`.
2. Copy it into the VM with either:

    - **WinSCP** (a free Windows app): protocol SFTP, host = the Proxmox IP, user `root`, the password you set. Drag the zip to `/root/`.
    - Or, in Windows PowerShell (OpenSSH is built in on current Windows 10/11, **verify**):

            scp isp-lab-kit.zip root@192.168.x.y:/root/

3. In the Proxmox web UI, open a shell (or SSH in) and unpack it:

        cd /root
        unzip isp-lab-kit.zip
        cd isp-lab-kit

4. Run the normal kit, starting at Step 0 / Step 1 of the main guide:

        bash ./scripts/00-preflight.sh

    The preflight script detects VMware or Hyper-V and warns if RAM is tight or VT-x did not pass through. Then continue with `01-host-network.sh`, and so on.

Do not run the kit from Windows, from WSL, or from a shared folder as if it were the Proxmox host. The scripts must run **as root on the Proxmox VM**.

## 3. Alternative: Hyper-V

Use this if you already live in Hyper-V and do not want VMware. It works, but the VMware path is better documented for nested Proxmox on a desktop, and Hyper-V is not officially part of **Windows 11 Home** (**verify** your edition: Settings → System → About).

Official nested-virtualisation and MAC-spoofing commands are in Microsoft's docs: [Run Hyper-V in a Virtual Machine with Nested Virtualization](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/enable-nested-virtualization).

Brief steps (VM must be **off** for the processor command):

1. Enable the Hyper-V Windows feature and reboot. Create a virtual switch (Default Switch / Internal is enough if you only need NAT-style access from Windows; an External switch puts Proxmox on your LAN — same trade-off as VMware Bridged).
2. New VM, **Generation 2**, name e.g. `lab-pve`. Assign **8–12** vCPUs, **24–32 GB** of RAM (leave **Dynamic Memory off**; **verify** current nested-virtualisation limits), a **200–250 GB** disk, and the Proxmox ISO. Turn **Secure Boot** off unless you have confirmed the current ISO boots with it (**verify**).
3. In an Administrator PowerShell, with the VM still off:

        Set-VMProcessor -VMName "lab-pve" -ExposeVirtualizationExtensions $true
        Get-VMNetworkAdapter -VMName "lab-pve" | Set-VMNetworkAdapter -MacAddressSpoofing On

    The first command is required (it is what passes VT-x/AMD-V into Proxmox). The second is recommended. For the default kit, lab traffic is NAT'd by Proxmox and leaves with the Proxmox host MAC, so spoofing may not be strictly required — **verify** if management or later experiments fail without it. Turn it on anyway; it is the Microsoft-documented setting for nested guests.

4. Start the VM, install Proxmox the same way as section 2.4, open `https://<ip>:8006` from Windows, copy the zip with WinSCP or `scp`, and run the kit as usual.

## 4. What not to use

- **VirtualBox is not recommended.** Nested VT-x/AMD-V support has been incomplete or awkward for a long time, especially on AMD, and it is a poor fit for a lab full of bridges, CARP and Open vSwitch. Do not start here.
- **WSL / WSL2 cannot run this lab.** They are not Proxmox, they cannot host this set of KVM VMs and LXCs, and WSL2 keeps the Windows hypervisor running, which blocks the VMware nested path.

## 5. Troubleshooting (Windows / nested)

| Symptom | What to check |
|---|---|
| Proxmox installer or `00-preflight.sh` says no VT-x / no `vmx`/`svm` | In VMware, the "Virtualize Intel VT-x/EPT or AMD-V/RVI" box must be ticked. `msinfo32` must not show a hypervisor detected. Memory Integrity, Hyper-V, Windows Hypervisor Platform, Virtual Machine Platform and WSL2 must be off, then reboot. On Hyper-V, rerun `Set-VMProcessor … -ExposeVirtualizationExtensions $true` with the VM off. |
| VMware warned at install that it will use Windows Hypervisor Platform | That is Host VBS mode: nested virtualisation will not work. Go back to section 2.2. |
| Browser cannot open port 8006 | Use the IP printed on the Proxmox console. Ping it from Windows. For NAT, confirm you are using the VMnet8 address, not a LAN address. Accept the certificate warning. |
| `apt update` on Proxmox fails | No-subscription repository — see section 2.4 and the Proxmox wiki. |
| Preflight warns about RAM | Give the VM 24 GB at least, 32 GB preferably. Close other apps on Windows. Do not enable LibreNMS on a tight host. |
| Failover test times look worse than the guide | Expected on a nested lab: timings are noisier. Use the same host for every run if you are comparing before/after. |
| Windows is sluggish | The VM is taking too much RAM. Lower it toward 24 GB or add RAM to the PC. Keep 8 GB+ for Windows. |
| You need WSL2 again later | Reverse section 2.2 (turn the features back on, `bcdedit /set hypervisorlaunchtype auto`, Memory Integrity on, reboot). You cannot use WSL2 and this nested lab at the same time on the VMware path. |

## 6. Items to verify (Windows path)

These were checked against public Broadcom, Microsoft and Proxmox documentation on 7 December 2026, not against a live Windows PC in this kit build:

- Broadcom portal menu wording, Trade Compliance flow, and how long export-compliance approval takes.
- Current Workstation Pro version, installer name, and whether it is still free with no licence key (FAQ and portal).
- Whether Virtual Network Editor on Windows Workstation still exposes a Promiscuous Mode control, and whether the default isolated lab ever needs it (expected: no).
- VMware NAT (VMnet8) default subnet on your version, if you pick a static management IP.
- Guest OS list entry for "Debian 12" in your Workstation version.
- `open-vm-tools` package name on your Proxmox version.
- Current Proxmox ISO version and no-subscription repository file names.
- Hyper-V on Windows Home; Secure Boot with the current Proxmox ISO on a Generation 2 VM; Dynamic Memory vs nested virtualisation.
- Current Windows 11 labels for Memory Integrity / Core isolation, and whether a domain-joined PC can actually turn VBS off.
