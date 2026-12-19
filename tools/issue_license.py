#!/usr/bin/env python3
"""Owner-only tool: issue a Safe Router Pro license key.

The private key must never be committed or published. Keep it outside the
repository (default location used by the maintainer is a private folder).

Examples:
  python tools/issue_license.py --private-key ~/private/license-private.pem \
      --name "buyer@example.com"                 # lifetime
  python tools/issue_license.py --private-key ~/private/license-private.pem \
      --name "buyer@example.com" --days 365      # 1 year
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
from pathlib import Path


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def issue(private_key: Path, name: str, days: int) -> str:
    payload = {
        "plan": "pro",
        "name": name,
        "exp": None if days <= 0 else int(time.time()) + days * 86400,
        "features": ["csv-export", "health-check"],
        "issued": int(time.time()),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode()
    proc = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(private_key)],
        input=payload_bytes, capture_output=True, check=True,
    )
    return f"{b64url(payload_bytes)}.{b64url(proc.stdout)}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Issue a Safe Router Pro license")
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--name", required=True, help="buyer name or email")
    parser.add_argument("--days", type=int, default=0,
                        help="validity in days; 0 = lifetime")
    args = parser.parse_args()
    if not args.private_key.exists():
        print(f"private key not found: {args.private_key}", file=sys.stderr)
        return 1
    print(issue(args.private_key, args.name, args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
