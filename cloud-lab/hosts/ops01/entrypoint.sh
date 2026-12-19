#!/bin/bash
# ops01: backup operations host. sshd on 22, account svc-backup.
set -e
L=/var/log/lab
adduser -D -s /bin/bash svc-backup
mkdir -p /home/svc-backup/.ssh && chmod 700 /home/svc-backup/.ssh
chown -R svc-backup:svc-backup /home/svc-backup
cat > /etc/ssh/sshd_config <<'EOF'
Port 22
PasswordAuthentication yes
PubkeyAuthentication yes
PermitRootLogin no
LogLevel VERBOSE
Subsystem sftp internal-sftp
EOF
ssh-keygen -A >/dev/null 2>&1 || true
touch $L/sshd.log
touch /run/sshd-raw.log
( tail -n +1 -F -s 0.3 /run/sshd-raw.log 2>/dev/null | awk '{ print strftime("%Y-%m-%dT%H:%M:%SZ"), $0; fflush() }' >> $L/sshd.log ) &
exec /usr/sbin/sshd -D -E /run/sshd-raw.log
