#!/usr/bin/env bash
# Step 2: download the images the lab needs. Safe to run again (skips what exists).
#  - Debian 12 LXC template (pveam)         -> every container
#  - MikroTik CHR raw image (RouterOS 7)    -> MT-BNG
#  - VyOS rolling ISO                        -> stand-in for the ER7206
#  - Debian 12 generic cloud image           -> subscriber simulator VM (BNG Blaster, pppd, genieacs-sim)
#  - pfSense CE: YOU download the Netgate Installer ISO (needs a free Netgate store account)
. "$(dirname "$0")/lib/common.sh"
need_root; need_pve
mkdir -p "$IMG_DIR" "$ISO_DIR"

# --- LXC template
pveam update >/dev/null 2>&1 || warn "pveam update failed (no internet?)"
TPL="$(pveam available --section system 2>/dev/null | awk '{print $2}' | grep "^${CT_TEMPLATE_MATCH}" | sort -V | tail -1)"
[ -n "$TPL" ] || die "No template matching $CT_TEMPLATE_MATCH in 'pveam available'."
if pveam list "$TEMPLATE_STORAGE" 2>/dev/null | grep -q "$TPL"; then ok "LXC template $TPL present"
else log "Downloading $TPL"; run pveam download "$TEMPLATE_STORAGE" "$TPL"; fi
echo "$TEMPLATE_STORAGE:vztmpl/$TPL" > "$STATE_DIR/ct-template"

# --- MikroTik CHR
v="$CHR_VERSION"
if [ "$v" = auto ]; then v="$(curl -fsS --max-time 20 https://upgrade.mikrotik.com/routeros/NEWESTa7.stable | awk '{print $1}')"; fi
[ -n "$v" ] || die "Could not read the newest RouterOS version. Set CHR_VERSION in lab.conf."
if [ ! -f "$IMG_DIR/chr-$v.img" ]; then
  log "Downloading CHR $v"
  run curl -fL --max-time 600 -o "$IMG_DIR/chr-$v.img.zip" "https://download.mikrotik.com/routeros/$v/chr-$v.img.zip"
  run unzip -o -d "$IMG_DIR" "$IMG_DIR/chr-$v.img.zip"
fi
ok "CHR image: $IMG_DIR/chr-$v.img   (compare the checksum on mikrotik.com/download if you want to be sure)"
echo "$IMG_DIR/chr-$v.img" > "$STATE_DIR/chr-image"

# --- VyOS rolling ISO
if [ "$VYOS_ISO" = auto ]; then
  url="$(curl -fsS --max-time 20 https://api.github.com/repos/vyos/vyos-nightly-build/releases/latest \
        | grep -o '"browser_download_url": *"[^"]*generic-amd64\.iso"' | head -1 | sed 's/.*"\(http[^"]*\)"/\1/')"
  [ -n "$url" ] || die "Could not find the VyOS rolling ISO. Download one from https://vyos.net/get/nightly-builds/ into $ISO_DIR and set VYOS_ISO."
  iso="$(basename "$url")"
  [ -f "$ISO_DIR/$iso" ] || { log "Downloading $iso"; run curl -fL --max-time 1200 -o "$ISO_DIR/$iso" "$url"; }
else iso="$VYOS_ISO"; [ -f "$ISO_DIR/$iso" ] || die "VyOS ISO $ISO_DIR/$iso missing"; fi
ok "VyOS ISO: $ISO_DIR/$iso  (rolling = development build, fine for a lab)"
echo "$iso" > "$STATE_DIR/vyos-iso"

# --- Debian cloud image for the subscriber simulator
dc="$IMG_DIR/$(basename "$DEBIAN_CLOUD_URL")"
if [ ! -f "$dc" ]; then
  log "Downloading Debian 12 cloud image"
  run curl -fL --max-time 1200 -o "$dc" "$DEBIAN_CLOUD_URL"
  sums="$(curl -fsS --max-time 20 "$(dirname "$DEBIAN_CLOUD_URL")/SHA512SUMS" || true)"
  if [ -n "$sums" ]; then
    want="$(echo "$sums" | awk -v f="$(basename "$dc")" '$2==f{print $1}')"
    have="$(sha512sum "$dc" | awk '{print $1}')"
    [ "$want" = "$have" ] && ok "Debian image checksum OK" || die "Debian image checksum mismatch; delete $dc and retry."
  fi
fi
echo "$dc" > "$STATE_DIR/debian-cloud-image"
ok "Debian cloud image: $dc"

# --- pfSense CE
if [ -f "$ISO_DIR/$PFSENSE_ISO" ]; then ok "pfSense installer ISO present: $ISO_DIR/$PFSENSE_ISO"
else
  cat <<TXT

${C_YEL}pfSense CE installer: manual download${C_OFF}
  pfSense CE (2.9.2 on 7 Dec 2026) is installed with the free "Netgate Installer".
  1. On your PC open https://shop.netgate.com/products/netgate-installer and sign in
     (free account). Choose "AMD64 ISO (IPMI/Virtual Machines)", check out (price 0).
  2. Check the SHA-256 on Netgate's checksum page BEFORE you unzip it.
  3. Unzip (gunzip) it and upload it to Proxmox: Datacenter > $ISO_STORAGE > ISO Images > Upload,
     or: scp netgate-installer-*.iso root@<proxmox>:$ISO_DIR/$PFSENSE_ISO
  4. The installer downloads pfSense CE from the internet while installing. In the lab that
     internet comes from ISP1's simulator (DHCP on 192.168.11.100-200), so build the ISP
     simulators first (step 4) before you install pfSense.
  Offline fallback: the old full ISO pfSense-CE-2.7.2-RELEASE-amd64.iso.gz is still on
  https://atxfiles.netgate.com/mirror/downloads/ ; install it, then System > Update to the current CE.
TXT
fi
