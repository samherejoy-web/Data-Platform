FROM node:24.24.0-alpine3.25 AS base
# Prisma needs OpenSSL to select its engine.
RUN apk add --no-cache openssl
ENV NEXT_TELEMETRY_DISABLED=1 CHECKPOINT_DISABLE=1
WORKDIR /app

FROM base AS build
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
# The command "prisma version" downloads the engine for the migrations.
RUN npm run build && npx prisma version

# The migration command and the packages that it needs, in the versions of the lock file.
FROM build AS migrate
RUN mkdir -p /migrate/node_modules && cp -r prisma /migrate/ \
    && cp -r node_modules/prisma node_modules/@prisma /migrate/node_modules/

FROM base
# The web-migrate service runs Prisma from this image.
COPY --from=migrate /migrate /migrate
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
USER node
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000
EXPOSE 3000
CMD ["node", "server.js"]
