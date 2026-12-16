"""Measure photo search and recognition against a running backend."""

import argparse
import json
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", type=Path, help="Directory with the pilot photographs")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--user-id", default="", help="Only for a server started with AUTH_REQUIRED=false")
    parser.add_argument("--email", default="elena@12storeez.com", help="Account with an indexed wardrobe")
    parser.add_argument("--password", default="password123")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    media_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    photos = [p for p in sorted(args.photos.iterdir()) if p.is_file() and p.suffix.lower() in media_types]
    if not photos:
        parser.error("No JPEG, PNG or WebP images found")

    rows = []
    with httpx.Client(base_url=args.base_url, timeout=90) as client:
        if not args.user_id:  # the server takes the user from the pass, not from user_id
            login = client.post("/api/auth/login", json={"email": args.email, "password": args.password})
            login.raise_for_status()
            client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        for photo in photos:
            upload = {"headers": {"Content-Type": media_types[photo.suffix.lower()]}, "content": photo.read_bytes()}
            search = client.post("/api/wardrobe/similar", params={"user_id": args.user_id} if args.user_id else None, **upload)
            search.raise_for_status()
            recognition = client.post("/api/wardrobe/recognize", **upload)
            recognition.raise_for_status()
            verdict = recognition.json()
            rows.append({"photo": photo.name, "similar_ids": search.json(), **verdict})

    summary = {
        "photos": len(rows),
        "with_search_results": sum(bool(row["similar_ids"]) for row in rows),
        "recognized": sum(bool(row["suggestion"] and row["suggestion"].get("category")) for row in rows),
        "one_piece": sum(row.get("unsupported_kind") == "one_piece" for row in rows),
        "silent_refusals": sum(not (row["suggestion"] or row.get("unsupported_kind") or row.get("message")) for row in rows),
    }
    args.output.write_text(json.dumps({"summary": summary, "photos": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
