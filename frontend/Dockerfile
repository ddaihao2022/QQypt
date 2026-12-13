FROM node:20-alpine AS builder

WORKDIR /app

# 只先拷贝依赖清单，利用镜像层缓存
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build

FROM nginx:alpine

# nginx.conf 由 docker-compose 挂载进来（含 443 / 证书配置），这里只放产物
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80 443

CMD ["nginx", "-g", "daemon off;"]
