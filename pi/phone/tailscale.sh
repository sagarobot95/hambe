#!/bin/sh
# Runs in Tailscale's own image: the encrypted link between your phone and the gateway's socket. usage: tailscale.sh setup|run
TS="tailscale --socket=/tmp/ts.sock"
tailscaled --tun=userspace-networking --statedir=/state --socket=/tmp/ts.sock --no-logs-no-support >/tmp/ts.log 2>&1 &
D=$!
trap 'kill $D; wait $D; exit 0' INT TERM
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/ts.sock ] && break; sleep 0.5; done
if [ "$1" = setup ]; then
  $TS up --hostname=hambe --accept-dns=false || exit 1
  $TS serve --bg unix:/hambe/phone-sock/api || exit 1
  $TS status --json | sed -n 's/^ *"DNSName": "\(.*\)\.",*$/\1/p' | head -1 > /state/address
  kill $D; wait $D
  exit 0
fi
wait $D
