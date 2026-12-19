# infra/base: one small alpine image for web01, files01, cache01, tap and the smoke probes.
FROM alpine:3
RUN apk add --no-cache bash openssh-server openssh-client sudo lighttpd vsftpd net-snmp net-snmp-tools \
      redis tcpdump curl sshpass postgresql17-client lftp \
 && ssh-keygen -A \
 && rm -rf /var/cache/apk/*
