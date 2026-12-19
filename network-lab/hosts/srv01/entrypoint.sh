#!/bin/bash
# srv01: CORP domain member (winbind), SMB :445 share "deploy", sshd :22 for srv01-admins.
# Planted: W-AD-07 sudo tar (GTFOBins) for svc_deploy, W-AD-08 Domain Admin credential file + machine secrets on disk.
set -uo pipefail
L=/var/log/infra
ADMINPW='Lab!Adm1n-7Qz#DC'
echo 'nameserver 10.77.20.10' > /etc/resolv.conf
echo 'search corp.local' >> /etc/resolv.conf
cat > /etc/krb5.conf <<'EOF'
[libdefaults]
  default_realm = CORP.LOCAL
  dns_lookup_realm = false
  dns_lookup_kdc = true
EOF
cat > /etc/samba/smb.conf <<EOF
[global]
  workgroup = CORP
  realm = CORP.LOCAL
  security = ads
  netbios name = SRV01
  kerberos method = secrets and keytab
  winbind use default domain = yes
  winbind enum users = yes
  winbind enum groups = yes
  winbind offline logon = yes
  idmap config * : backend = tdb
  idmap config * : range = 3000-7999
  idmap config CORP : backend = rid
  idmap config CORP : range = 10000-999999
  template shell = /bin/bash
  template homedir = /home/%U
  log file = $L/samba.log
  max log size = 0
  log level = 1 auth_audit:3 auth_json_audit:3 winbind:2
[deploy]
  path = /srv/deploy
  read only = no
  valid users = @srv01-admins
EOF
mkdir -p /srv/deploy && echo 'db01 nightly dump goes here' > /srv/deploy/README.txt && chmod 1777 /srv/deploy
sed -i -E 's/^(passwd|group):.*/\1: files winbind/' /etc/nsswitch.conf
pam-auth-update --enable winbind mkhomedir >/dev/null 2>&1 || true
# W-AD-08: Domain Admin service credential left for a backup job, root-only (reachable after W-AD-07)
printf 'username=svc_backup\npassword=Bkp!Corp-2025-x9Lq\ndomain=CORP\n' > /root/.smbcredentials && chmod 600 /root/.smbcredentials
printf '#!/bin/sh\n# nightly: mount //dc01/backup with /root/.smbcredentials (Domain Admin svc account)\n' > /usr/local/sbin/backup.sh
chmod 755 /usr/local/sbin/backup.sh
printf 'Defaults logfile=%s/sudo.log\nsvc_deploy ALL=(root) NOPASSWD: /usr/bin/tar\n' "$L" > /etc/sudoers.d/10-deploy
chmod 440 /etc/sudoers.d/10-deploy
cat > /etc/ssh/sshd_config <<'EOF'
Port 22
UsePAM yes
PasswordAuthentication yes
KbdInteractiveAuthentication no
PermitRootLogin no
AllowGroups root srv01-admins
LogLevel VERBOSE
Subsystem sftp internal-sftp
EOF
touch $L/samba.log $L/sshd.log $L/sudo.log $L/join.log
# join the domain (DC provisions on first start: wait for Kerberos + LDAP)
for i in $(seq 90); do nc -z -w2 10.77.20.10 88 && nc -z -w2 10.77.20.10 389 && break; sleep 2; done
sleep 5
if ! net ads testjoin >/dev/null 2>&1; then
  for i in 1 2 3 4 5; do net ads join -U "Administrator%$ADMINPW" >> $L/join.log 2>&1 && break; sleep 5; done
fi
winbindd -D; smbd -D
for i in $(seq 30); do wbinfo -p >/dev/null 2>&1 && getent group srv01-admins >/dev/null && break; sleep 1; done
# Debian sshd-session does not log to stderr with -e: log to a raw file, timestamp it into the volume (-E writes no time)
touch /run/sshd-raw.log
( tail -n +1 -F /run/sshd-raw.log 2>/dev/null | mawk -W interactive '{ print strftime("%Y-%m-%dT%H:%M:%SZ"), $0; fflush() }' >> $L/sshd.log ) &
exec /usr/sbin/sshd -D -E /run/sshd-raw.log
