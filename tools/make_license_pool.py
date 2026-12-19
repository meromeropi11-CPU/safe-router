#!/usr/bin/env python3
"""Owner-only: pre-issue a pool of Pro licenses for auto-delivery.

The pool file is a secret: upload it to the delivery worker as the
LICENSE_POOL secret, never commit it to the repository.

  python tools/make_license_pool.py \
      --private-key ~/private/license-private.pem --count 50 \
      --out ~/private/license-pool.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))
import issue_license  # noqa: E402
import router as sr  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-issue a license pool")
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--label", default="Safe Router Pro")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    repo = Path(__file__).parent.parent.resolve()
    if repo in args.out.resolve().parents:
        print("refusing to write the license pool inside the repository",
              file=sys.stderr)
        return 1

    pool = [issue_license.issue(args.private_key, args.label, 0)
            for _ in range(args.count)]
    for key in pool:  # every pooled key must verify before it can be sold
        if sr.verify_license(key) is None:
            print("generated key failed verification", file=sys.stderr)
            return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(pool))
    args.out.chmod(0o600)
    print(f"wrote {len(pool)} verified licenses to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
