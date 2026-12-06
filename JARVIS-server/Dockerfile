FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production
COPY package.json package-lock.json* ./
RUN npm install --omit=dev --no-audit --no-fund && npm cache clean --force
COPY src ./src
ENV PORT=8787 DATA_DIR=/data INTERFACE=all LAN_BEACON=0
RUN mkdir -p /data && chown node /data
VOLUME /data
EXPOSE 8787
USER node
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD wget -qO- http://127.0.0.1:${PORT}/health >/dev/null || exit 1
# The supervisor restarts the server after a crash or a hang; also run the container with --restart unless-stopped.
CMD ["node", "src/supervisor.js"]
