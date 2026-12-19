# infra/samba: Debian Samba for dc01 (AD DC) and srv01 (domain member). arm64-native (Debian packages).
FROM debian:trixie-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends samba samba-ad-dc samba-ad-provision samba-dsdb-modules samba-vfs-modules winbind \
      libpam-winbind libnss-winbind krb5-user smbclient ldb-tools openssh-server sudo iproute2 procps \
      netcat-openbsd ca-certificates \
 && rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/man/* \
 && rm -f /etc/samba/smb.conf /etc/krb5.conf \
 && mkdir -p /run/sshd
