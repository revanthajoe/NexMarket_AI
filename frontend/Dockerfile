FROM node:20-alpine AS deps
WORKDIR /app
# npm ci installs exactly what package-lock.json records (npm install ignored it)
COPY package.json package-lock.json ./
RUN npm ci --legacy-peer-deps

FROM node:20-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# Rewrites and NEXT_PUBLIC_* values are fixed at build time.
ARG NEXT_PUBLIC_API_URL=/api/backend
ARG NEXT_PUBLIC_MEDIA_ORIGIN=http://localhost:8000
ARG BACKEND_API_URL=http://backend:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_MEDIA_ORIGIN=$NEXT_PUBLIC_MEDIA_ORIGIN
ENV BACKEND_API_URL=$BACKEND_API_URL
RUN npm run build

FROM node:20-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
COPY --from=builder /app/.next ./.next
# Static assets (favicon, ...) and the Next config live outside .next and are needed at runtime.
COPY --from=builder /app/public ./public
COPY --from=builder /app/next.config.js ./next.config.js
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/package.json ./package.json

EXPOSE 3000
CMD ["npm", "start"]
