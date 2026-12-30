# The same image as backend/Dockerfile. Railway looks for a file with this name at the top of the
# repository when a service has no build settings saved, so the backend builds either way.
# Change both files together: backend/tests/test_deploy_files.py compares them.
FROM python:3.11-slim

WORKDIR /app

# Playwright's installer needs libatomic, which the slim image does not include.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt \
    && playwright install --with-deps chromium

COPY backend backend
COPY data data

WORKDIR /app/backend

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
