#!/bin/bash
# cache01: internal. Redis :6379 without auth, protected-mode off, bound to all interfaces (W-I03).
set -e
L=/var/log/infra
touch $L/redis.log && chown redis $L/redis.log
mkdir -p /data && chown redis /data
( sleep 3; redis-cli -h 127.0.0.1 SET app:cfg:smtp 'smtp-relay.corp.local:25 user=noreply pass=N0reply!' >/dev/null
  redis-cli -h 127.0.0.1 SET session:4f2a9c 'user=j.smith role=admin' >/dev/null ) &
exec su -s /bin/sh redis -c "redis-server --bind 0.0.0.0 --protected-mode no --port 6379 --dir /data \
  --loglevel verbose --logfile $L/redis.log --save ''"
