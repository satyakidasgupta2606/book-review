FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
# CPU-only PyTorch first (~200 MB instead of several GB of CUDA libraries —
# Cloud Run has no GPU). sentence-transformers then reuses this torch.
RUN pip install --upgrade pip \
 && pip install torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r requirements.txt

# Copies app/ (and assets/fonts/ if you ever add a custom PDF font).
# .dockerignore keeps .env, key files, books/, FAISS/ and venv/ out.
COPY . .

# ONE worker on purpose: app/jobs.py keeps job state in process memory,
# so a second worker (or a second Cloud Run instance) would not see jobs
# started by the first, and /jobs/{id} polling would 404 at random.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1
