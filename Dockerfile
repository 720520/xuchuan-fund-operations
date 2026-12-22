FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN sed -i 's/Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends unrar poppler-utils fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 xuchuan && useradd --uid 10001 --gid 10001 --no-create-home xuchuan
COPY backend/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
COPY --from=frontend /frontend/node_modules/playwright/ /app/frontend/node_modules/playwright/
COPY --from=frontend /frontend/node_modules/playwright-core/ /app/frontend/node_modules/playwright-core/
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/report-browsers
RUN node /app/frontend/node_modules/playwright/cli.js install --with-deps --only-shell chromium \
    && chmod -R a+rX /opt/report-browsers && rm -rf /var/lib/apt/lists/*
COPY backend/ /app/backend/
RUN pip install --no-cache-dir --no-deps ./backend && mkdir -p /data/archive && chown -R 10001:10001 /data
COPY --from=frontend /frontend/dist/ /app/frontend/dist/
COPY scripts/weekly_reports/export.mjs /app/scripts/weekly_reports/export.mjs
ENV PYTHONPATH=/app/backend HOME=/tmp
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
