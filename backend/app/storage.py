"""Verified access to immutable archived document bytes."""

import hashlib
from pathlib import Path

from fastapi import HTTPException


def open_verified(settings, document, *, subject="原件", action="使用") -> Path:
    root = settings.storage.resolve()
    path = (root / document.storage_key).resolve()
    if root not in path.parents:
        raise HTTPException(503, f"{subject}存储路径异常，已阻止{action}")
    if not path.is_file():
        raise HTTPException(503, f"{subject}暂不可用，请联系管理员")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != document.sha256:
        raise HTTPException(503, f"{subject}完整性校验失败，已阻止{action}，请联系管理员")
    return path


def read_verified(settings, document, *, subject="原件", action="使用") -> bytes:
    return open_verified(settings, document, subject=subject, action=action).read_bytes()
