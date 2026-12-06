# syntax=docker/dockerfile:1.14
FROM node:24-alpine AS ci-deps
WORKDIR /app
COPY package*.json ./
RUN npm ci

FROM ci-deps AS build
COPY . .
ARG NEXT_PUBLIC_DEMO_TOKEN
ENV NEXT_PUBLIC_DEMO_TOKEN=$NEXT_PUBLIC_DEMO_TOKEN
ARG NEXT_PUBLIC_OIDC_AUTHORITY
ENV NEXT_PUBLIC_OIDC_AUTHORITY=$NEXT_PUBLIC_OIDC_AUTHORITY
ARG RELEASE_SHA=local
ENV RELEASE_SHA=$RELEASE_SHA
ENV NEXT_TELEMETRY_DISABLED=1
ENV API_URL=http://api:8000
RUN npm run build
FROM node:24-alpine
WORKDIR /app
ENV NODE_ENV=production
COPY --from=build --chmod=u=rwX,go=rX /app/.next/standalone ./
COPY --from=build --chmod=u=rwX,go=rX /app/.next/static ./.next/static
COPY --from=build --chmod=u=rwX,go=rX /app/public ./public
USER node
EXPOSE 3000
CMD ["node","server.js"]
