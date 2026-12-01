# syntax=docker/dockerfile:1.7
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# Mainline nginx (1.31: the stable 1.30 image still ships a vulnerable nginx); packages upgraded at build time so the weekly rebuild picks up Alpine security
# fixes released between nginx images (CI fails on fixable HIGH/CRITICAL findings).
FROM nginxinc/nginx-unprivileged:1.31-alpine
USER root
RUN apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
