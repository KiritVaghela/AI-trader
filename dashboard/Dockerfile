FROM node:24-bookworm-slim
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG BACKEND_API_URL=http://backend:5050
ENV BACKEND_API_URL=$BACKEND_API_URL NEXT_TELEMETRY_DISABLED=1
RUN npm run build
EXPOSE 3000
CMD ["npm","run","start","--","--hostname","0.0.0.0"]
