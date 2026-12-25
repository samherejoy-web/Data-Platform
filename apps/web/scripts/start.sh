#!/bin/sh
# Starts the build in the same way as the container. Run "npm run build" first.
set -eu
cp -r public .next/standalone/
cp -r .next/static .next/standalone/.next/
exec node .next/standalone/server.js
