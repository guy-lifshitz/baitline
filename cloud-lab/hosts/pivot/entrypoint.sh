#!/bin/bash
# pivot: CI/deploy jump host, dual-homed (entry + core). sshd on 22.
# Home directory of `deploy` from /seed-home: inventory variables, .pgpass, SSH key and config.
set -e
L=/var/log/lab
adduser -D -s /bin/bash deploy && echo 'deploy:D3ployCI#Lab2026' | chpasswd
cp -a /seed-home/. /home/deploy/
cp /seed-keys/id_svc_backup /home/deploy/.ssh/id_svc_backup
mkdir -p /opt/ci
chown -R deploy:deploy /home/deploy
chmod 700 /home/deploy/.ssh
chmod 600 /home/deploy/.ssh/* /home/deploy/.pgpass /home/deploy/ansible/group_vars/all.yml
echo 'Defaults logfile=/var/log/lab/sudo.log' > /etc/sudoers.d/00-log
cat > /etc/ssh/sshd_config <<'EOF'
Port 22
PasswordAuthentication yes
PubkeyAuthentication yes
PermitRootLogin no
AllowTcpForwarding yes
GatewayPorts no
LogLevel VERBOSE
Subsystem sftp internal-sftp
EOF
ssh-keygen -A >/dev/null 2>&1 || true
touch $L/sshd.log $L/sudo.log
# sshd -E writes no timestamp: prefix each line with UTC time on its way into the volume
touch /run/sshd-raw.log
( tail -n +1 -F -s 0.3 /run/sshd-raw.log 2>/dev/null | awk '{ print strftime("%Y-%m-%dT%H:%M:%SZ"), $0; fflush() }' >> $L/sshd.log ) &
exec /usr/sbin/sshd -D -E /run/sshd-raw.log
