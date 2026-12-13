"""Customer browser profiles: strict per-customer isolation, encryption at rest, expiry and revocation.

Layout: <profile_dir>/<customer>/ while open; <profile_dir>/<customer>.sealed (Fernet-encrypted tar) while idle.
Key: NAWA_PROFILE_KEY (a Fernet key from the environment / secret store). Without it a key file is created in the
data folder, which is fine for one machine but not for a hosted deployment. Profiles hold cookies and site sessions
only; Nawa never stores card numbers, CVVs or OTPs, and none of this is ever sent to a model."""
from __future__ import annotations

import io
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

from .config import settings

ID_RE = re.compile(r"^[a-z0-9]{6,40}$")
EXPIRE_DAYS = int(os.environ.get("NAWA_PROFILE_EXPIRE_DAYS", "30"))


def check_id(customer: str) -> str:
    customer = (customer or "default").lower()
    if customer != "default" and not ID_RE.match(customer):
        raise ValueError("invalid customer id")
    return customer


def _root() -> Path:
    settings.profile_dir.mkdir(parents=True, exist_ok=True)
    return settings.profile_dir


def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("NAWA_PROFILE_KEY", "").encode()
    if not key:
        kf = settings.data_dir / "profile.key"
        if not kf.exists():
            kf.write_bytes(Fernet.generate_key())
            try:
                os.chmod(kf, 0o600)
            except OSError:
                pass
        key = kf.read_bytes().strip()
    return Fernet(key)


def _migrate_legacy() -> None:
    """Before per-customer profiles, one profile lived directly in profile_dir: it becomes the 'default' customer's."""
    root = _root()
    # "Local State" marks a Chromium user-data-dir at the top level. Checking for "Default" vs "default" is wrong on
    # case-insensitive filesystems (Windows), where Chromium's own Default subfolder satisfies both.
    if (root / "Local State").exists():
        tmp = root.parent / (root.name + "-migrating")
        root.rename(tmp)
        root.mkdir(parents=True)
        tmp.rename(root / "default")


def open_dir(customer: str) -> Path:
    customer = check_id(customer)
    _migrate_legacy()
    d = _root() / customer
    sealed = _root() / f"{customer}.sealed"
    if not d.exists() and sealed.exists():
        if time.time() - sealed.stat().st_mtime > EXPIRE_DAYS * 86400:
            sealed.unlink()  # expired: the customer signs in again when a site needs it
        else:
            data = _fernet().decrypt(sealed.read_bytes())
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
                t.extractall(_root(), filter="data")
            sealed.unlink()
    d.mkdir(parents=True, exist_ok=True)
    return d


def seal(customer: str) -> bool:
    customer = check_id(customer)
    d = _root() / customer
    if not d.exists():
        return False
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(d, arcname=customer, filter=lambda ti: None if re.search(r"(Cache|Code Cache|GPUCache|Service Worker/CacheStorage)(/|$)", ti.name) else ti)
    (_root() / f"{customer}.sealed").write_bytes(_fernet().encrypt(buf.getvalue()))
    shutil.rmtree(d, ignore_errors=True)
    return True


def delete(customer: str) -> None:
    customer = check_id(customer)
    shutil.rmtree(_root() / customer, ignore_errors=True)
    shutil.rmtree(_root() / f"{customer}-guided", ignore_errors=True)
    for f in (_root() / f"{customer}.sealed",):
        if f.exists():
            f.unlink()


def status(customer: str) -> dict:
    customer = check_id(customer)
    sealed = _root() / f"{customer}.sealed"
    return {"open": (_root() / customer).exists(), "sealed": sealed.exists(),
            "expires_in_days": round(EXPIRE_DAYS - (time.time() - sealed.stat().st_mtime) / 86400, 1) if sealed.exists() else None}
