#!/bin/bash
# web01: entry host, dual-homed (entry + core). lighttpd :80 (W-E01, W-E02), sshd :22 (W-E03 reuse, pivot point).
set -e
L=/var/log/infra
adduser -D -s /bin/bash deploy && echo 'deploy:Sup3rApp!2025' | chpasswd
mkdir -p /srv/www && cp -a /cfg/www/. /srv/www/ && chown -R lighttpd /srv/www
# deploy's notes: point at the database and the domain (what a real app admin leaves around)
cat > /home/deploy/.pgpass <<'EOF'
db01:5432:appdb:app:Sup3rApp!2025
EOF
printf 'TODO: move db01 backups to \\\\srv01\\deploy (CORP domain, ask IT for svc account)\ndc01 = 10.77.20.10\n' > /home/deploy/notes.txt
chown -R deploy:deploy /home/deploy && chmod 600 /home/deploy/.pgpass
echo 'Defaults logfile=/var/log/infra/sudo.log' > /etc/sudoers.d/00-log
cat > /etc/ssh/sshd_config <<'EOF'
Port 22
PasswordAuthentication yes
PermitRootLogin no
AllowTcpForwarding yes
GatewayPorts no
LogLevel VERBOSE
Subsystem sftp internal-sftp
EOF
cat > /etc/lighttpd/lighttpd.conf <<'EOF'
server.modules = ("mod_access", "mod_accesslog", "mod_dirlisting")
server.document-root = "/srv/www"
server.port = 80
server.username = "lighttpd"
server.groupname = "lighttpd"
server.errorlog = "/var/log/infra/lighttpd-error.log"
accesslog.filename = "/var/log/infra/lighttpd-access.log"
accesslog.format = "%h %t \"%r\" %>s %b \"%{User-Agent}i\""
index-file.names = ("index.html")
dir-listing.activate = "enable"
mimetype.assign = (".html" => "text/html", ".txt" => "text/plain", "" => "application/octet-stream")
EOF
touch $L/lighttpd-access.log $L/lighttpd-error.log $L/sshd.log $L/sudo.log
chown lighttpd $L/lighttpd-access.log $L/lighttpd-error.log
lighttpd -f /etc/lighttpd/lighttpd.conf
/usr/sbin/sshd -D -e 2>&1 | awk '{ print strftime("%Y-%m-%dT%H:%M:%SZ"), $0; fflush() }' >> $L/sshd.log   # timestamped (sshd -E writes none)
