FROM node:24.24.0-alpine3.25 AS base
# Prisma needs OpenSSL to select its engine.
RUN apk add --no-cache openssl
ENV NEXT_TELEMETRY_DISABLED=1 CHECKPOINT_DISABLE=1
WORKDIR /app

FROM base AS build
COPY package.json package-lock.json ./
# The build needs no test or lint packages. The same step removes the npm cache.
RUN npm ci --omit=dev --ignore-scripts --cache /tmp/npm && rm -rf /tmp/npm
COPY . .
# The command "prisma version" downloads the engine for the migrations.
RUN npm run build && npx prisma version

# The migration command and the packages that it needs, in the versions of the lock file.
FROM build AS migrate
RUN mkdir -p /migrate/node_modules && cp -r prisma /migrate/ \
    && cp -r node_modules/prisma node_modules/@prisma /migrate/node_modules/

FROM base
# COPY keeps the file modes of the host, and these can refuse other users.
# So the user "node" owns all files.
# The web-migrate service runs Prisma from this image.
COPY --chown=node:node --from=migrate /migrate /migrate
COPY --chown=node:node --from=build /app/.next/standalone ./
COPY --chown=node:node --from=build /app/.next/static ./.next/static
COPY --chown=node:node --from=build /app/public ./public
USER node
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000
EXPOSE 3000
CMD ["node", "server.js"]
