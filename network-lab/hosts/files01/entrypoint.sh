#!/bin/bash
# files01: entry host. vsftpd :21 anonymous read (W-E04), snmpd udp/161 community "public" (W-E05).
set -e
L=/var/log/infra
mkdir -p /srv/ftp/pub && cp -a /cfg/pub/. /srv/ftp/pub/ && chown -R root:root /srv/ftp && chmod -R a+rX,go-w /srv/ftp
cat > /etc/vsftpd/vsftpd.conf <<'EOF'
listen=YES
anonymous_enable=YES
anon_root=/srv/ftp
no_anon_password=YES
local_enable=NO
write_enable=NO
seccomp_sandbox=NO
pasv_enable=YES
pasv_min_port=30000
pasv_max_port=30009
xferlog_enable=YES
xferlog_std_format=NO
vsftpd_log_file=/var/log/infra/vsftpd.log
log_ftp_protocol=YES
dual_log_enable=NO
EOF
cat > /etc/snmp/lab.conf <<'EOF'
agentAddress udp:0.0.0.0:161
rocommunity public default
sysLocation Server room B, rack 2
sysContact it-helpdesk@corp.local
sysName files01.corp.local
EOF
touch $L/vsftpd.log $L/snmpd.log
( snmpd -f -a -Lo -C -c /etc/snmp/lab.conf 2>&1 | awk '{ print strftime("%Y-%m-%dT%H:%M:%SZ"), $0; fflush() }' >> $L/snmpd.log ) &
exec vsftpd /etc/vsftpd/vsftpd.conf
