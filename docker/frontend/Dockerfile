FROM nginx:1.28-alpine
COPY frontend/ /usr/share/nginx/html/
COPY infra/frontend.conf /etc/nginx/conf.d/default.conf
COPY infra/runtime-config.js /usr/share/nginx/html/runtime-config.js
EXPOSE 8080
