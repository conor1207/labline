FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY labline ./labline
RUN pip install --no-cache-dir .
# The database lives on the host's disk, mounted at /data. Without a disk the server
# refuses to start, rather than lose readings at the next deploy.
ENV HOST=0.0.0.0 DATABASE_PATH=/data/labline.db PYTHONUNBUFFERED=1
# One process: call limits and overlapping turns are tracked in memory.
CMD ["python", "-m", "labline.main"]
