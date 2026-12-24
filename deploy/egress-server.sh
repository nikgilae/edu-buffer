#!/bin/bash
set -euo pipefail
# Permit the backend's documented Edu API and the VM's cloud DNS only.
# Host package updates and certificate renewal use the host network.
bridge=br-edu-buffer
chain=EDU_BUFFER_OUT
exec 9>/run/lock/edu-buffer-egress.lock
flock 9
# Configure these values from the chosen VM network.
source /etc/edu-buffer/network.env
: "${EDU_BUFFER_EXTERNAL_INTERFACE:?Missing external interface}"
: "${EDU_BUFFER_DNS_IP:?Missing approved DNS resolver}"
# Participant traffic is terminated by the host nginx; no external new
# connections may reach the database or backend Docker network directly.
if ! iptables -w -C DOCKER-USER -i "$EDU_BUFFER_EXTERNAL_INTERFACE" -o "$bridge" -m conntrack --ctstate NEW -j DROP 2>/dev/null; then
  iptables -w -I DOCKER-USER 1 -i "$EDU_BUFFER_EXTERNAL_INTERFACE" -o "$bridge" -m conntrack --ctstate NEW -j DROP
fi
iptables -w -N "$chain" 2>/dev/null || iptables -w -S "$chain" >/dev/null
if ! iptables -w -C DOCKER-USER -i "$bridge" ! -o "$bridge" -j "$chain" 2>/dev/null; then
  # Fail closed before attaching the chain if no rules have been applied yet.
  if ! iptables -w -S "$chain" | grep -q '^-A '; then
    iptables -w -A "$chain" -j REJECT
  fi
  iptables -w -I DOCKER-USER 1 -i "$bridge" ! -o "$bridge" -j "$chain"
fi
mapfile -t ips < <(getent ahostsv4 edu.donstu.ru | awk '{print $1}' | sort -u)
if (( ${#ips[@]} == 0 )); then
  echo 'Edu DNS resolution failed; keeping existing egress policy' >&2
  exit 1
fi
{
  printf '*filter\n-F %s\n' "$chain"
  printf -- '-A %s -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN\n' "$chain"
  for protocol in udp tcp; do
    printf -- '-A %s -d %s/32 -p %s --dport 53 -j RETURN\n' "$chain" "$EDU_BUFFER_DNS_IP" "$protocol"
  done
  for ip in "${ips[@]}"; do
    printf -- '-A %s -d %s/32 -p tcp --dport 443 -j RETURN\n' "$chain" "$ip"
  done
  printf -- '-A %s -j REJECT\nCOMMIT\n' "$chain"
} | iptables-restore --wait --noflush
