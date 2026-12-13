# Stage 1: build the static site.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY src ./src
RUN npm run build

# Stage 2: nginx serves the site and forwards /api/* to the backend,
# so the browser never needs to reach the backend directly.
FROM nginx:1.27-alpine
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
# BACKEND_URL has no trailing slash. PORT is set by Cloud Run; 8501 matches the old frontend.
ENV BACKEND_URL=http://agent-backend:8000 \
    PORT=8501
EXPOSE 8501
