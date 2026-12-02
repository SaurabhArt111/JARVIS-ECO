FROM node:22-alpine
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install --omit=dev --no-audit --no-fund
COPY src ./src
ENV PORT=8787 DATA_DIR=/data
RUN mkdir -p /data && chown node /data
VOLUME /data
EXPOSE 8787
USER node
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD wget -qO- http://127.0.0.1:${PORT}/health >/dev/null || exit 1
# The supervisor restarts the server after a crash; run the container with --restart unless-stopped as well.
CMD ["node", "src/supervisor.js"]
