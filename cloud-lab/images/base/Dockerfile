# cloud/base: one small alpine image for pivot, ops01, loginit and the log collector.
FROM alpine:3
RUN apk add --no-cache bash openssh-server openssh-client sudo curl postgresql17-client \
 && ssh-keygen -A \
 && rm -rf /var/cache/apk/*
