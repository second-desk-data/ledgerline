"""Fail closed API key handling for Ledgerline.

Real keys live only in LEDGERLINE_KEYS_JSON or in a file named by
LEDGERLINE_KEYS_FILE. This package ships no usable key store. A missing,
unreadable, malformed, or demo only store leaves every keyed route closed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

PRODUCTS = {"entity_risk", "pi_reports"}
_KEY_RE = re.compile(r"^ll_(live|trial)_[A-Za-z0-9_-]{16,}$")
_BANNED = ("demo", "sample", "example", "placeholder", "changeme")


def _utc_now():
    return datetime.now(timezone.utc)


def _periods(now):
    return now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")


class KeyStore:
    """Scoped keys with daily, monthly, and report unit quotas."""

    def __init__(self, cfg=None, source="none"):
        self.source = source
        self.available = False
        self.load_error = None
        self.keys = {}
        self.rejected_keys = set()
        self.rejected_count = 0
        self.usage = defaultdict(int)
        self.lock = threading.Lock()
        if cfg is not None:
            self._load_cfg(cfg)

    @classmethod
    def load(cls, env=None):
        env = os.environ if env is None else env
        raw = env.get("LEDGERLINE_KEYS_JSON")
        if raw:
            try:
                cfg = json.loads(raw)
            except Exception as exc:
                store = cls(source="env:LEDGERLINE_KEYS_JSON")
                store.load_error = f"invalid_json:{type(exc).__name__}"
                return store
            return cls(cfg, source="env:LEDGERLINE_KEYS_JSON")
        path = env.get("LEDGERLINE_KEYS_FILE")
        if path:
            try:
                cfg = json.loads(Path(path).read_text(encoding="utf-8"))
            except Exception as exc:
                store = cls(source=f"file:{path}")
                store.load_error = f"unreadable:{type(exc).__name__}"
                return store
            return cls(cfg, source=f"file:{path}")
        store = cls(source="none")
        store.load_error = "not_configured"
        return store

    def _load_cfg(self, cfg):
        if isinstance(cfg, list):
            cfg = {"keys": cfg}
        entries = cfg.get("keys") if isinstance(cfg, dict) else None
        if not isinstance(entries, list):
            self.load_error = "missing_keys_list"
            return
        for entry in entries:
            if not isinstance(entry, dict):
                self.rejected_count += 1
                continue
            key = entry.get("key")
            if not self._key_is_real_format(key):
                self.rejected_count += 1
                if isinstance(key, str):
                    self.rejected_keys.add(key)
                continue
            products = set(entry.get("products") or [])
            if not products or not products.issubset(PRODUCTS):
                self.rejected_count += 1
                self.rejected_keys.add(key)
                continue
            clean = dict(entry)
            clean["products"] = sorted(products)
            scope = dict(clean.get("scope") or {"type": "all"})
            if scope.get("state"):
                scope["state"] = str(scope["state"]).upper()
            clean["scope"] = scope
            self.keys[key] = clean
        self.available = bool(self.keys)
        if not self.available:
            self.load_error = "no_valid_real_keys"

    @staticmethod
    def _key_is_real_format(key):
        if not isinstance(key, str) or not _KEY_RE.match(key):
            return False
        lowered = key.lower()
        return not any(word in lowered for word in _BANNED)

    @staticmethod
    def _identity(key):
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    def check(self, key, product, now=None, consume=True):
        """Return (ok, status, info).

        With consume=True, quota is consumed only on a successful check.
        With consume=False, the key and remaining quota are validated but
        nothing is consumed. PI Reports uses the second form until a report
        is ready to deliver, so no match and ambiguous match responses do
        not spend a report unit.
        """
        now = now or _utc_now()
        if not self.available:
            return False, 503, {
                "error": "key_store_unavailable",
                "detail": "Ledgerline is closed because no valid private key store is live.",
                "key_source": self.source,
            }
        if not key:
            return False, 401, {
                "error": "invalid_or_missing_api_key",
                "detail": "Send a Ledgerline key in the X-API-Key header.",
            }
        if key in self.rejected_keys:
            return False, 401, {
                "error": "demo_or_sample_key_refused",
                "detail": "Demo and sample keys never answer Ledgerline traffic.",
            }
        entry = self.keys.get(key)
        if entry is None:
            return False, 401, {
                "error": "invalid_or_missing_api_key",
                "detail": "Send a Ledgerline key in the X-API-Key header.",
            }
        status = str(entry.get("status") or "active").lower()
        if status == "suspended":
            return False, 402, {"error": "plan_past_due", "tier": entry.get("plan")}
        if status != "active":
            return False, 401, {"error": "api_key_revoked", "tier": entry.get("plan")}
        expires = entry.get("expires_at")
        if expires:
            try:
                expiry = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                if now >= expiry:
                    return False, 401, {"error": "api_key_expired", "tier": entry.get("plan")}
            except ValueError:
                return False, 503, {"error": "key_store_entry_invalid"}
        if product not in set(entry.get("products") or []):
            return False, 403, {
                "error": "product_scope_refused",
                "detail": "This key does not carry the requested Ledgerline product.",
                "product": product,
            }

        today, month = _periods(now)
        identity = self._identity(key)
        checks = []
        daily_limit = entry.get("daily_limit")
        monthly_limit = entry.get("monthly_limit")
        report_limit = entry.get("report_monthly_limit") if product == "pi_reports" else None
        if daily_limit is not None:
            checks.append(("daily", f"{identity}:d:{today}", int(daily_limit)))
        if report_limit is not None:
            checks.append(("report_monthly", f"{identity}:r:{month}", int(report_limit)))
        elif monthly_limit is not None:
            checks.append(("monthly", f"{identity}:m:{month}", int(monthly_limit)))
        if not checks:
            # A real key with no stated limit is a contract error, not an
            # unlimited key. Fail closed rather than inventing a plan.
            return False, 503, {"error": "key_plan_limit_missing", "tier": entry.get("plan")}

        with self.lock:
            for kind, usage_key, limit in checks:
                if self.usage[usage_key] >= limit:
                    return False, 429, {
                        "error": f"{kind}_quota_exceeded",
                        "tier": entry.get("plan"),
                        "limit": limit,
                        "detail": "The plan quota for this period has been used.",
                    }
            info = {
                "tier": entry.get("plan") or entry.get("tier"),
                "customer": entry.get("customer"),
                "scope": entry.get("scope") or {"type": "all"},
                "product": product,
                "usage": {},
            }
            for kind, usage_key, limit in checks:
                if consume:
                    self.usage[usage_key] += 1
                used = self.usage[usage_key]
                info["usage"][kind] = {
                    "limit": limit,
                    "used": used,
                    "remaining": limit - used,
                }
            return True, 200, info

    def commit(self, key, product, now=None):
        """Consume quota after deferred validation succeeds."""
        return self.check(key, product, now=now, consume=True)

    def public_status(self):
        return {
            "ready": self.available,
            "source": self.source,
            "valid_key_count": len(self.keys),
            "rejected_key_count": self.rejected_count,
            "load_error": self.load_error,
        }
