"""
BookReview API — app/core/storage.py
─────────────────────────────────────
Storage abstraction so the rest of the app (embedder.py, books.py,
wordcloud_service.py) doesn't need to know or care whether files live on
local disk (dev) or in a GCS bucket (Cloud Run production).

Why this exists: Cloud Run containers are stateless and ephemeral — local
disk doesn't survive a redeploy, a restart, or scaling to a second
instance. PDFs and FAISS indexes need to live somewhere that outlives any
single container. GCS is the natural fit for a Cloud Run deployment.

FAISS's own read/write API only understands local file paths (no native
GCS support), so even in "gcs" mode, an index still gets downloaded to a
local scratch file before FAISS can load it, and uploaded from a local
scratch file after FAISS builds it. See download_to_local()/upload_file().

Selected via STORAGE_BACKEND in .env: "local" (default, unchanged dev
workflow) or "gcs" (requires GCS_BUCKET_NAME also set).
"""

from __future__ import annotations

import logging
import os
import shutil

from app.config import GCS_BUCKET_NAME, LOCAL_CACHE_DIR, STORAGE_BACKEND

logger = logging.getLogger(__name__)

_gcs_client = None
_gcs_bucket = None


def _get_bucket():
    """Lazily creates the GCS client/bucket — avoids requiring GCS
    credentials or even the google-cloud-storage import to succeed at all
    in local dev mode, where this is never called."""
    global _gcs_client, _gcs_bucket
    if _gcs_bucket is None:
        from google.cloud import storage as gcs_storage
        if not GCS_BUCKET_NAME:
            raise RuntimeError(
                "STORAGE_BACKEND=gcs but GCS_BUCKET_NAME is not set — check your .env "
                "or Cloud Run environment variables."
            )
        _gcs_client = gcs_storage.Client()
        _gcs_bucket = _gcs_client.bucket(GCS_BUCKET_NAME)
    return _gcs_bucket


def is_gcs() -> bool:
    return STORAGE_BACKEND == "gcs"


def upload_file(local_path: str, remote_key: str) -> None:
    """Persists a local file into the storage backend. In "local" mode
    this is a no-op if local_path already IS the canonical storage
    location (the common case — callers build local_path from BOOKS_DIR/
    FAISS_DIR already); if the paths genuinely differ, copies it there."""
    if not is_gcs():
        dest = _local_path_for(remote_key)
        if os.path.abspath(local_path) != os.path.abspath(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(local_path, dest)
        return
    bucket = _get_bucket()
    blob = bucket.blob(remote_key)
    blob.upload_from_filename(local_path)
    logger.info("Uploaded %s to gs://%s/%s", local_path, GCS_BUCKET_NAME, remote_key)


def upload_bytes(data: bytes, remote_key: str) -> None:
    """For content already in memory (e.g. an uploaded PDF's raw bytes)
    rather than an existing local file."""
    if not is_gcs():
        dest = _local_path_for(remote_key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        return
    bucket = _get_bucket()
    bucket.blob(remote_key).upload_from_string(data)


def download_to_local(remote_key: str, local_path: str | None = None) -> str:
    """Ensures a local copy of remote_key exists on disk, downloading from
    GCS if needed, and returns its local path — this is what callers pass
    to FAISS's read_index()/PDF text extraction, which only understand
    local paths.

    Caching note: if local_path already exists, it's reused as-is rather
    than re-downloaded. This is safe for this app's actual usage pattern
    — PDFs and FAISS indexes are write-once (re-embedding overwrites the
    SAME remote_key rather than versioning it, and always goes through
    the "force" checkbox, a deliberate, infrequent admin action) — but
    isn't a general-purpose cache invalidation strategy. If remote content
    changes without also changing the key, a stale local cache from
    earlier in the same container's lifetime could be served.
    """
    if not is_gcs():
        return _local_path_for(remote_key)

    if local_path is None:
        local_path = os.path.join(LOCAL_CACHE_DIR, remote_key)

    if os.path.exists(local_path):
        return local_path

    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    bucket = _get_bucket()
    blob = bucket.blob(remote_key)
    if not blob.exists():
        raise FileNotFoundError(f"gs://{GCS_BUCKET_NAME}/{remote_key} does not exist")
    blob.download_to_filename(local_path)
    return local_path


def download_bytes(remote_key: str) -> bytes:
    if not is_gcs():
        with open(_local_path_for(remote_key), "rb") as f:
            return f.read()
    bucket = _get_bucket()
    return bucket.blob(remote_key).download_as_bytes()


def list_files(prefix: str, suffix: str | tuple[str, ...] = "") -> list[str]:
    """Returns remote_keys (not local paths) under prefix, optionally
    filtered by suffix (e.g. ".pdf", or a tuple like (".pdf", ".docx") to
    match any of several). Matches os.listdir()'s non-recursive semantics
    for the local backend — GCS's list_blobs is inherently
    "flat"/prefix-based, so this returns the same shape either way."""
    suffix_check = suffix.lower() if isinstance(suffix, str) else tuple(s.lower() for s in suffix)

    if not is_gcs():
        base = _local_path_for(prefix)
        if not os.path.isdir(base):
            return []
        names = os.listdir(base)
        if suffix_check:
            names = [n for n in names if n.lower().endswith(suffix_check)]
        return sorted(names)
    bucket = _get_bucket()
    prefix_norm = prefix if prefix.endswith("/") else prefix + "/"
    names = []
    for blob in bucket.list_blobs(prefix=prefix_norm):
        name = blob.name[len(prefix_norm):]
        if not name or "/" in name:
            continue
        if suffix_check and not name.lower().endswith(suffix_check):
            continue
        names.append(name)
    return sorted(names)


def delete_file(remote_key: str) -> None:
    if not is_gcs():
        path = _local_path_for(remote_key)
        if os.path.exists(path):
            os.remove(path)
        return
    bucket = _get_bucket()
    blob = bucket.blob(remote_key)
    if blob.exists():
        blob.delete()


def delete_prefix(prefix: str) -> None:
    """Deletes every file under a prefix — used for FAISS indexes, which
    are a directory of several files (index.faiss, index.pkl) per book,
    not a single file."""
    if not is_gcs():
        path = _local_path_for(prefix)
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
        return
    bucket = _get_bucket()
    prefix_norm = prefix if prefix.endswith("/") else prefix + "/"
    for blob in bucket.list_blobs(prefix=prefix_norm):
        blob.delete()


def upload_dir(local_dir: str, remote_prefix: str) -> None:
    """Uploads every file directly inside local_dir (non-recursive) under
    remote_prefix/ — used for FAISS's index folders, which are always a
    pair of files (index.faiss + index.pkl), not a single file."""
    if not is_gcs():
        dest_dir = _local_path_for(remote_prefix)
        if os.path.abspath(local_dir) != os.path.abspath(dest_dir):
            os.makedirs(dest_dir, exist_ok=True)
            for name in os.listdir(local_dir):
                src = os.path.join(local_dir, name)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(dest_dir, name))
        return
    bucket = _get_bucket()
    prefix_norm = remote_prefix if remote_prefix.endswith("/") else remote_prefix + "/"
    for name in os.listdir(local_dir):
        src = os.path.join(local_dir, name)
        if os.path.isfile(src):
            bucket.blob(prefix_norm + name).upload_from_filename(src)


def download_dir_to_local(remote_prefix: str, local_dir: str | None = None) -> str:
    """Ensures a local directory exists containing every file found under
    remote_prefix, downloading from GCS if needed, and returns its local
    path — this is what materializes a FAISS index folder so
    FAISS.load_local() (which only understands local directories) can
    actually read it. Same write-once caching rationale as
    download_to_local() above: reused as-is if already present locally."""
    if not is_gcs():
        return _local_path_for(remote_prefix)

    if local_dir is None:
        local_dir = os.path.join(LOCAL_CACHE_DIR, remote_prefix)

    if os.path.isdir(local_dir) and os.listdir(local_dir):
        return local_dir

    os.makedirs(local_dir, exist_ok=True)
    bucket = _get_bucket()
    prefix_norm = remote_prefix if remote_prefix.endswith("/") else remote_prefix + "/"
    found_any = False
    for blob in bucket.list_blobs(prefix=prefix_norm):
        name = blob.name[len(prefix_norm):]
        if not name or "/" in name:
            continue
        blob.download_to_filename(os.path.join(local_dir, name))
        found_any = True
    if not found_any:
        raise FileNotFoundError(f"No files found at gs://{GCS_BUCKET_NAME}/{remote_prefix}")
    return local_dir


def files_exist_under(remote_prefix: str, required_names: list[str]) -> bool:
    """Whether every name in required_names exists directly under
    remote_prefix — used for the FAISS index-exists check, which
    specifically needs BOTH index.faiss AND index.pkl present, not just
    "something" at that path."""
    return all(file_exists(f"{remote_prefix.rstrip('/')}/{name}") for name in required_names)


def list_subdirs(prefix: str) -> list[str]:
    """Returns the immediate subdirectory names under prefix — used to
    discover every embedded book's FAISS folder (FAISS/<stem>/) without
    needing to know the stems in advance. Matches os.listdir()'s
    non-recursive semantics for the local backend; for GCS, derives
    "directories" from the first path segment after prefix, since GCS
    itself has no real directory concept, only key prefixes."""
    if not is_gcs():
        base = _local_path_for(prefix)
        if not os.path.isdir(base):
            return []
        return sorted(n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n)))
    bucket = _get_bucket()
    prefix_norm = prefix if prefix.endswith("/") else prefix + "/"
    subdirs = set()
    for blob in bucket.list_blobs(prefix=prefix_norm):
        rest = blob.name[len(prefix_norm):]
        if "/" in rest:
            subdirs.add(rest.split("/", 1)[0])
    return sorted(subdirs)


def file_exists(remote_key: str) -> bool:
    if not is_gcs():
        return os.path.exists(_local_path_for(remote_key))
    bucket = _get_bucket()
    return bucket.blob(remote_key).exists()


def local_scratch_path(remote_key: str) -> str:
    """Where to write a NEW file locally before persisting it — the
    canonical local path in local mode (no extra copy needed later), or a
    scratch path under LOCAL_CACHE_DIR in gcs mode (matching
    download_to_local's default location, so a later read of the same
    remote_key finds it already cached instead of re-downloading)."""
    if not is_gcs():
        return _local_path_for(remote_key)
    return os.path.join(LOCAL_CACHE_DIR, remote_key)


def _local_path_for(remote_key: str) -> str:
    """Local-mode only: maps a remote_key back to BASE_DIR-relative path —
    remote_keys are always built as "books/<file>" or "FAISS/<stem>/..."
    by callers, matching the existing BOOKS_DIR/FAISS_DIR folder layout
    exactly, so local mode needs zero migration for existing dev setups."""
    from app.config import BASE_DIR
    return os.path.join(BASE_DIR, remote_key)
