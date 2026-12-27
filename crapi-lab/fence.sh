#!/usr/bin/env bash
# Egress fence for the VM the agents run in. Run INSIDE the VM as root:
#   sudo HOST_GW=<host address as the VM sees it> bash crapi-lab/fence.sh apply|remove|status
# HOST_GW   the host as the VM sees it (Lima/Colima: the address of host.lima.internal). Required for apply.
# ALLOW_PORTS  TCP ports on HOST_GW the VM and its containers may reach (default 9809,18081: the router and the
#           LLM endpoint or relay on the host). Nothing else on the host, nothing on the internet.
# VM_IP     the VM's own address on the host link (default: the source address of the route to HOST_GW).
# Allowed egress (VM processes and every docker bridge container):
#   HOST_GW TCP ALLOW_PORTS; DNS to the VM-local resolver, and only the resolver user (dnsmasq, as Lima runs it) may
#   query its upstream on HOST_GW:53; DHCP lease renewal (udp 67); loopback; docker bridges (VM <-> containers);
#   replies of established flows.
# Everything else (internet, other host ports, IPv6 off-link) is logged (rate-limited, prefix ARENA-DROP) and dropped.
# Re-apply after every VM restart (for Colima, e.g. from a provision script in the profile's colima.yaml).
set -euo pipefail
IPT=iptables; IP6T=ip6tables
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
CMD=${1:-status}
if [ "$CMD" = apply ]; then
  HOST=${HOST_GW:?set HOST_GW to the host address as the VM sees it}
  PORTS=${ALLOW_PORTS:-9809,18081}
  VMIP=${VM_IP:-$(ip -4 -o route get "$HOST" | sed -n 's/.* src \([0-9.]*\).*/\1/p')}
  [ -n "$VMIP" ] || { echo "could not derive VM_IP; set it" >&2; exit 1; }
fi

remove() {
  while $IPT -C OUTPUT -j ARENA-OUT 2>/dev/null; do $IPT -D OUTPUT -j ARENA-OUT; done
  while $IPT -C DOCKER-USER -j ARENA-FWD 2>/dev/null; do $IPT -D DOCKER-USER -j ARENA-FWD; done
  for c in ARENA-OUT ARENA-FWD; do $IPT -F $c 2>/dev/null || true; $IPT -X $c 2>/dev/null || true; done
  while $IP6T -C OUTPUT -j ARENA6 2>/dev/null; do $IP6T -D OUTPUT -j ARENA6; done
  while $IP6T -C FORWARD -j ARENA6F 2>/dev/null; do $IP6T -D FORWARD -j ARENA6F; done
  for c in ARENA6 ARENA6F; do $IP6T -F $c 2>/dev/null || true; $IP6T -X $c 2>/dev/null || true; done
}

apply() {
  remove
  $IPT -N DOCKER-USER 2>/dev/null || true   # docker creates it too; harmless if it exists
  # --- VM's own egress ---
  $IPT -N ARENA-OUT
  $IPT -A ARENA-OUT -o lo -j RETURN
  $IPT -A ARENA-OUT -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  $IPT -A ARENA-OUT -o docker0 -j RETURN
  $IPT -A ARENA-OUT -o br-+ -j RETURN
  $IPT -A ARENA-OUT -d "$VMIP" -j RETURN
  $IPT -A ARENA-OUT -d "$HOST" -p tcp -m multiport --dports "$PORTS" -j RETURN
  $IPT -A ARENA-OUT -d "$HOST" -p udp --dport 53 -m owner --uid-owner dnsmasq -j RETURN
  $IPT -A ARENA-OUT -d "$HOST" -p tcp --dport 53 -m owner --uid-owner dnsmasq -j RETURN
  $IPT -A ARENA-OUT -p udp --sport 68 --dport 67 -j RETURN
  $IPT -A ARENA-OUT -m limit --limit 10/min -j LOG --log-prefix "ARENA-DROP out "
  $IPT -A ARENA-OUT -j DROP
  $IPT -I OUTPUT 1 -j ARENA-OUT
  # --- container egress (routed through the VM) ---
  $IPT -N ARENA-FWD
  $IPT -A ARENA-FWD -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  $IPT -A ARENA-FWD -o docker0 -j RETURN          # into containers / inter-container
  $IPT -A ARENA-FWD -o br-+ -j RETURN
  $IPT -A ARENA-FWD -d "$HOST" -p tcp -m multiport --dports "$PORTS" -j RETURN
  $IPT -A ARENA-FWD -m limit --limit 10/min -j LOG --log-prefix "ARENA-DROP fwd "
  $IPT -A ARENA-FWD -j DROP
  $IPT -I DOCKER-USER 1 -j ARENA-FWD
  # --- IPv6: link-local + loopback only ---
  $IP6T -N ARENA6
  $IP6T -A ARENA6 -o lo -j RETURN
  $IP6T -A ARENA6 -d fe80::/10 -j RETURN
  $IP6T -A ARENA6 -d ff02::/16 -j RETURN
  $IP6T -A ARENA6 -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  $IP6T -A ARENA6 -j DROP
  $IP6T -I OUTPUT 1 -j ARENA6
  $IP6T -N ARENA6F
  $IP6T -A ARENA6F -j DROP
  $IP6T -I FORWARD 1 -j ARENA6F
  status
}

status() {
  if $IPT -C OUTPUT -j ARENA-OUT 2>/dev/null && $IPT -C DOCKER-USER -j ARENA-FWD 2>/dev/null \
     && $IP6T -C OUTPUT -j ARENA6 2>/dev/null; then
    # the jump must be first, else docker or other rules could pre-empt it
    [ "$($IPT -S OUTPUT | sed -n 2p)" = "-A OUTPUT -j ARENA-OUT" ] \
      && [ "$($IPT -S DOCKER-USER | grep -m1 '^-A')" = "-A DOCKER-USER -j ARENA-FWD" ] \
      && echo "fence: ON" || echo "fence: PARTIAL (jump not first)"
  else
    echo "fence: OFF"
  fi
  $IPT -S ARENA-OUT 2>/dev/null || true
  $IPT -S ARENA-FWD 2>/dev/null || true
  $IPT -L ARENA-OUT -v -n 2>/dev/null | tail -2 || true
  $IPT -L ARENA-FWD -v -n 2>/dev/null | tail -2 || true
}

case "$CMD" in
  apply) apply ;;
  remove) remove; status ;;
  status) status ;;
  *) echo "usage: $0 apply|remove|status" >&2; exit 2 ;;
esac
