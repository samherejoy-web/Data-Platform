#!/bin/sh
# Starts the build in the same way as the container. Run "npm run build" first.
set -eu
cp -r public .next/standalone/
cp -r .next/static .next/standalone/.next/
# Next.js reads HOSTNAME, and a container sets it to its own name.
HOSTNAME="${WEB_HOST:-127.0.0.1}" exec node .next/standalone/server.js
