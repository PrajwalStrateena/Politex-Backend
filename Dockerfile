# Politex API on Linux (any cloud or server). SQL Server is reached over the network with a SQL login
# (DB_USER / DB_PASSWORD); Windows login only works on Windows. See deploy/README.md.
FROM python:3.14-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
 && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
      > /etc/apt/sources.list.d/mssql-release.list \
 && apt-get update \
 && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc \
 && apt-get purge -y curl gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/politex
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY db db

# Office files and keys live on mounted volumes, never in the image
VOLUME ["/srv/politex/storage", "/srv/politex/secrets"]
RUN useradd --system --home /srv/politex politex && mkdir -p storage secrets && chown -R politex storage secrets
USER politex

EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8080/api/health')" || exit 1
# One worker per container: the scheduled jobs run inside the API (alert rules take a SQL lock, so extra
# replicas are safe, but set ALERT_JOB_ENABLED=false on all but one to avoid duplicate work)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
