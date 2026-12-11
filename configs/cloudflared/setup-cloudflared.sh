#!/bin/bash
# Runs INSIDE lab-cloudflared (10.60.0.31, unprivileged LXC). Installs cloudflared only.
# Nothing is published until you start a tunnel yourself (see README, step 9).
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates >/dev/null
curl -fsSL -o /tmp/cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
dpkg -i /tmp/cloudflared.deb >/dev/null
id cloudflared >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin cloudflared
cat > /usr/local/bin/lab-quick-tunnel <<'QT'
#!/bin/bash
# TEST ONLY: a Cloudflare "quick tunnel" (random *.trycloudflare.com URL, no account, no Access login).
# It publishes ONLY the lab placeholder panel (10.60.0.40:80). Stop it with Ctrl-C.
# Never point a quick tunnel at Proxmox, GenieACS, the MikroTik or anything with real data.
exec sudo -u cloudflared cloudflared tunnel --no-autoupdate --url http://10.60.0.40:80
QT
chmod 755 /usr/local/bin/lab-quick-tunnel
command -v sudo >/dev/null || apt-get install -y -qq sudo >/dev/null
echo "cloudflared $(cloudflared --version 2>&1 | head -1) installed. Quick test: lab-quick-tunnel"
