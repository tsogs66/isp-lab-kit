#!/usr/bin/env bash
# Step 0: check that this Proxmox host can run the lab. Changes nothing.
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve

fail=0
chk() { if eval "$2"; then ok "$1"; else warn "$1  ->  $3"; fail=1; fi; }

# What hypervisor (if any) is wrapping this Proxmox host.
detect_virt() {
  local v="none"
  if command -v systemd-detect-virt >/dev/null; then
    v=$(systemd-detect-virt 2>/dev/null || echo none)
  fi
  local vendor product
  vendor=$(tr -d '\0' < /sys/class/dmi/id/sys_vendor 2>/dev/null || true)
  product=$(tr -d '\0' < /sys/class/dmi/id/product_name 2>/dev/null || true)
  if [ "$v" = "none" ] || [ -z "$v" ]; then
    case "${vendor} ${product}" in
      *[Vv][Mm]ware*) v=vmware ;;
      *Microsoft*|*Hyper-V*) v=microsoft ;;
      *innotek*|*Oracle*|*VirtualBox*) v=oracle ;;
      *QEMU*|*KVM*) v=kvm ;;
    esac
  fi
  printf '%s' "$v"
}

log "Proxmox: $(pveversion 2>/dev/null | head -1)"

virt=$(detect_virt)
vendor=$(tr -d '\0' < /sys/class/dmi/id/sys_vendor 2>/dev/null || true)
product=$(tr -d '\0' < /sys/class/dmi/id/product_name 2>/dev/null || true)
nested=0
if [ -n "$virt" ] && [ "$virt" != "none" ]; then
  nested=1
  log "This Proxmox is a nested VM (hypervisor: $virt${vendor:+, $vendor}${product:+ $product})."
  log "If the outer host is Windows, see docs/WINDOWS.md (also the PDF chapter 'Run the lab on Windows')."
  if [ "$virt" = "oracle" ]; then
    warn "VirtualBox is not recommended for this lab (nested KVM is often incomplete). Prefer VMware Workstation Pro. See docs/WINDOWS.md."
  fi
fi

hw_msg="Turn on VT-x/AMD-V in BIOS. If this Proxmox is itself a VM, turn on nested virtualisation on the outer host (README 2.1, or docs/WINDOWS.md on Windows)."
if [ "$virt" = "vmware" ]; then
  hw_msg="In VMware: enable 'Virtualize Intel VT-x/EPT or AMD-V/RVI'. If that has no effect, Windows is probably in Host VBS / Hyper-V mode — disable Hyper-V, Memory Integrity, Windows Hypervisor Platform, Virtual Machine Platform and WSL2, then reboot. See docs/WINDOWS.md section 2.2."
elif [ "$virt" = "microsoft" ]; then
  hw_msg="On Hyper-V: with the VM powered off, run: Set-VMProcessor -VMName <name> -ExposeVirtualizationExtensions \$true. See docs/WINDOWS.md section 3."
fi
chk "CPU has hardware virtualisation (vmx/svm)" "grep -Eq 'vmx|svm' /proc/cpuinfo" "$hw_msg"
if [ "$nested" = 1 ] && grep -Eq 'vmx|svm' /proc/cpuinfo; then
  ok "Nested virtualisation is visible to this Proxmox (vmx/svm present)."
fi
chk "CPU has AVX (MongoDB 5+ for GenieACS needs it)" "grep -q ' avx' /proc/cpuinfo" \
    "GenieACS's MongoDB will not start. Use a host with AVX or set the VM CPU type to host."
mem_gb=$(awk '/MemTotal/{printf "%d", $2/1048576}' /proc/meminfo)
ram_need=24
ram_msg="Run fewer services (edit SERVICES) or skip the home/lab part."
if [ "$nested" = 1 ]; then
  ram_msg="Nested labs have extra overhead. Give this VM 24 GB at least, 32 GB is more comfortable (docs/WINDOWS.md). Run fewer services (edit SERVICES) if you cannot."
fi
chk "RAM >= ${ram_need} GB (lab guests allocate ~18 GB)  [have ${mem_gb} GB]" "[ $mem_gb -ge $ram_need ]" "$ram_msg"
if [ "$nested" = 1 ] && [ "$mem_gb" -ge "$ram_need" ] && [ "$mem_gb" -lt 32 ]; then
  warn "Nested lab: this VM has ${mem_gb} GB RAM. That meets the 24 GB minimum; 32 GB is more comfortable because nesting has extra overhead."
fi
cores=$(nproc)
chk "CPU threads >= 8  [have $cores]" "[ $cores -ge 8 ]" "It still runs, just slower; failover timings get noisy. Nested: give the VM 8 vCPUs (12 is better)."
chk "Storage $STORAGE exists" "pvesm status | awk '{print \$1}' | grep -qx '$STORAGE'" "Set STORAGE in lab.conf (see: pvesm status)."
free_gb=$(pvesm status 2>/dev/null | awk -v s="$STORAGE" '$1==s{printf "%d",$6/1048576}')
chk "Free space on $STORAGE >= 120 GB  [have ${free_gb:-?} GB]" "[ \"${free_gb:-0}\" -ge 120 ]" "Free some space or pick another storage. Nested on Windows: give the Proxmox VM a 200–250 GB disk (docs/WINDOWS.md)."
chk "Open vSwitch installed" "command -v ovs-vsctl >/dev/null" "apt install openvswitch-switch   (01-host-network.sh --install does it)"
chk "nftables installed" "command -v nft >/dev/null" "apt install nftables"
chk "openssl, ssh-keygen, scp present" "command -v openssl >/dev/null && command -v ssh-keygen >/dev/null && command -v scp >/dev/null" "apt install openssl openssh-client"
chk "unzip and curl present" "command -v unzip >/dev/null && command -v curl >/dev/null" "apt install unzip curl"

# Collisions: lab names / IDs must not exist already
for id in $(ALL_VMS) $(ALL_CTS); do
  if qm status "$id" >/dev/null 2>&1 || pct status "$id" >/dev/null 2>&1; then
    n=$( (qm config "$id" 2>/dev/null || pct config "$id" 2>/dev/null) | awk '/^(name|hostname):/{print $2}')
    case "$n" in lab-*) ok "Guest $id already exists ($n, from this kit)";;
      *) warn "Guest ID $id is used by something else ($n). Change the IDs in lab.conf."; fail=1;; esac
  fi
done
for net in "${INET_CIDR%/*}" "${JUMP_CIDR%/*}"; do
  pre="${net%.*}."
  if ip -4 addr | grep -v -e "$BR_INET" -e "$BR_JUMP" | grep -q "inet ${pre}"; then
    warn "Your host already has an address in ${pre}0/24. Change INET_CIDR/JUMP_CIDR in lab.conf."; fail=1
  fi
done
if ip -4 route | grep -Eq '^(10\.(21|22|23|40|41|42|43|44|45|50|51|52|60|99)\.|100\.64\.)'; then
  warn "This host has routes into the production ranges (10.x / 100.64). That is fine (lab bridges are isolated, the host has no IP on them), but do NOT add host IPs on lab bridges."
fi
[ -f "$ISO_DIR/$PFSENSE_ISO" ] && ok "pfSense installer ISO found" || warn "pfSense ISO $ISO_DIR/$PFSENSE_ISO not found yet (step 2 tells you how to get it)."

echo
[ $fail = 0 ] && ok "Preflight passed." || warn "Preflight found issues (see above). Fix them or accept the warning, then continue."
exit $fail
