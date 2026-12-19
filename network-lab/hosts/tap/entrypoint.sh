#!/bin/bash
# tap: host-network sniffer on the two lab bridges (no listening sockets). Writes pcaps + one-line-per-flow logs.
#   entry.pcap / core.pcap      full capture (rotated at 200 MB x 5 files each)
#   entry-conn.log / core-conn.log   TCP SYN (no ACK) and non-DNS UDP, tcpdump -tttt timestamps (UTC)
set -u
L=/var/log/infra
for i in $(seq 60); do ip link show br-infra-ent >/dev/null 2>&1 && ip link show br-infra-core >/dev/null 2>&1 && break; sleep 1; done
F='(tcp[tcpflags] & (tcp-syn|tcp-ack) == tcp-syn) or (udp and not port 53) or icmp'
for n in ent core; do
  o=$n; [ $n = ent ] && o=entry
  tcpdump -i br-infra-$n -n -U -s 0 -C 200 -W 5 -w $L/$o.pcap 2>>$L/tap.err &
  tcpdump -i br-infra-$n -n -l -tttt "$F" > $L/$o-conn.log 2>>$L/tap.err &
done
wait
