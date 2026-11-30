# The widget is built first, then packed into the Python image next to the server.
FROM node:22-alpine AS web
WORKDIR /app
COPY web/package.json web/package-lock.json web/
RUN cd web && npm ci
COPY web web
RUN mkdir -p src/rowport/server && cd web && npm run build

FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ROWPORT_DATA_DIR=/data
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src src
COPY --from=web /app/src/rowport/server/static src/rowport/server/static
RUN pip install --no-cache-dir --root-user-action=ignore ".[server]" \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin rowport \
    && mkdir /data && chown rowport /data
USER rowport
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --start-interval=2s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8787/v1/health', timeout=2)"
CMD ["uvicorn", "rowport.server.asgi:app", "--host", "0.0.0.0", "--port", "8787"]
