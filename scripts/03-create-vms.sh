#!/usr/bin/env bash
# Step 3: create the lab VMs (they are created stopped). Safe to run again: existing VMs are skipped.
#   pf-main / pf-backup  pfSense CE edge pair       (Netgate installer ISO)
#   mt-bng               MikroTik CHR (BNG)         (CHR raw image)
#   pf-home              home pfSense               (Netgate installer ISO)
#   vyos-lab             VyOS = ER7206 stand-in     (VyOS ISO)
#   subsim               Debian 12: BNG Blaster, pppd client, genieacs-sim (cloud image + cloud-init)
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve; ensure_secrets

net_args() { # build --netN args from the inventory, deterministic MACs, firewall off (CARP/VRRP MACs)
  local id="$1" idx br extra s
  while IFS='|' read -r idx br extra; do
    s="virtio=$(mac_for "$id" "$idx"),bridge=$br,firewall=0"
    [ -n "$extra" ] && s="$s,$extra"
    printf -- '--net%s\n%s\n' "$idx" "$s"
  done < <(vm_nics "$id")
}

create_vm() { # id name cores mem_mb then extra qm args...
  local id="$1" name="$2" cores="$3" mem="$4"; shift 4
  if guest_exists_vm "$id"; then ok "VM $id ($name) exists, skipped"; return; fi
  local -a nets; mapfile -t nets < <(net_args "$id")
  log "Creating VM $id $name"
  run qm create "$id" --name "$name" --cores "$cores" --memory "$mem" --cpu host --numa 0 \
      --onboot 0 --tags isp-lab "${nets[@]}" "$@"
}

PF_ISO="$ISO_STORAGE:iso/$PFSENSE_ISO"
[ -f "$ISO_DIR/$PFSENSE_ISO" ] || warn "pfSense ISO not uploaded yet; VMs are created anyway, attach it later: qm set <id> --ide2 $PF_ISO,media=cdrom"

for pair in "$VM_PF_MAIN:lab-pf-main" "$VM_PF_BKP:lab-pf-backup"; do
  create_vm "${pair%%:*}" "${pair##*:}" 2 2048 --machine q35 --ostype other --scsihw virtio-scsi-single \
    --scsi0 "$STORAGE:16" --ide2 "$PF_ISO,media=cdrom" --boot "order=scsi0;ide2" --serial0 socket --vga std
done
create_vm "$VM_PF_HOME" lab-pf-home 1 1536 --machine q35 --ostype other --scsihw virtio-scsi-single \
    --scsi0 "$STORAGE:12" --ide2 "$PF_ISO,media=cdrom" --boot "order=scsi0;ide2" --serial0 socket --vga std

CHR_IMG="$(cat "$STATE_DIR/chr-image" 2>/dev/null)"
[ -f "$CHR_IMG" ] || die "Run 02-download-images.sh first (CHR image missing)."
create_vm "$VM_MT" lab-mt-bng 2 1024 --ostype l26 --virtio0 "$STORAGE:0,import-from=$CHR_IMG" \
    --boot order=virtio0 --serial0 socket --vga std
guest_exists_vm "$VM_MT" && [ "$DRY_RUN" != 1 ] && qm resize "$VM_MT" virtio0 1G >/dev/null 2>&1 || true

VYOS="$(cat "$STATE_DIR/vyos-iso" 2>/dev/null)"
create_vm "$VM_VYOS" lab-vyos-er7206 1 1024 --ostype l26 --scsihw virtio-scsi-single --scsi0 "$STORAGE:10" \
    --ide2 "$ISO_STORAGE:iso/$VYOS,media=cdrom" --boot "order=scsi0;ide2" --serial0 socket --vga std

DC="$(cat "$STATE_DIR/debian-cloud-image" 2>/dev/null)"
[ -f "$DC" ] || die "Run 02-download-images.sh first (Debian cloud image missing)."
if ! guest_exists_vm "$VM_SUBSIM"; then
  create_vm "$VM_SUBSIM" lab-subsim 2 2048 --ostype l26 --scsihw virtio-scsi-single \
      --scsi0 "$STORAGE:0,import-from=$DC" --boot order=scsi0 --serial0 socket --vga serial0 \
      --ide2 "$STORAGE:cloudinit" --ciuser lab --sshkeys "$LAB_KEY.pub" \
      --ipconfig0 "ip=$SUBSIM_SETUP_IP/24,gw=${JUMP_CIDR%/*}" --nameserver "$LAB_DNS_BOOT" --agent 1
  run qm resize "$VM_SUBSIM" scsi0 12G
fi

echo
ok "VMs ready (stopped). MAC addresses (you need them when assigning interfaces):"
for id in $(ALL_VMS); do
  guest_exists_vm "$id" || continue
  printf '  %s %-16s' "$id" "$(qm config "$id" | awk '/^name:/{print $2}')"
  while IFS='|' read -r idx br extra; do printf ' net%s=%s(%s%s)' "$idx" "$(mac_for "$id" "$idx")" "$br" "${extra:+ $extra}"; done < <(vm_nics "$id")
  echo
done
