# Ledgerline — dependency-free (Python standard library only).
# Build:  docker build -t ledgerline .
# Run:    docker run -p 8793:8793 -e LEDGERLINE_KEYS_JSON='{"keys":[...]}' ledgerline
#
# BEFORE building, build the compressed deploy store from the lane 31
# filings lane (the same store the filings API ships):
#     python3 build_db.py --compress --out data/filings.deploy.db
# and place it at data/filings.deploy.db in this build context. The
# database is NOT in this repository and must never be committed. The
# server is disk-backed and reads only the database. Ledgerline reads
# the compressed store directly (record_json zlib decompression is in
# ledgerline/core.py), so responses match the plain store.
FROM python:3.12-slim

WORKDIR /app

COPY ledgerline/ ./ledgerline/
COPY entity-risk-api/ ./entity-risk-api/
COPY pi-reports/ ./pi-reports/
COPY data/filings.deploy.db ./data/filings.db

# HOST and PORT are read by ledgerline/server.py. The host platform may
# override PORT. Real keys come from LEDGERLINE_KEYS_JSON, set as a
# secret on the host. Never bake a key store into the image.
ENV HOST=0.0.0.0 \
    PORT=8793 \
    PYTHONUNBUFFERED=1 \
    LEDGERLINE_DB=/app/data/filings.db

EXPOSE 8793

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python3 -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8793') + '/health', timeout=4)"

CMD ["python3", "ledgerline/server.py", "--surface", "combined"]
