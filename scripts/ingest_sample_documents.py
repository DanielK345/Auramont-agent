"""Ingest the sample documents in seed-data/documents/ through the running backend.

It goes through the same Admin HTTP API as the Documents tab (upload, then approve the
LLM classification) instead of writing to MySQL/Qdrant directly, so every document gets
the real pipeline: magic-byte check, prompt-injection scan, Gemini classification,
chunking, embedding, conflict scan and the answer-cache flush.

Idempotent: a document whose title already exists is skipped (or only approved, if it
is still waiting for review). A previous `failed` attempt is deleted and re-uploaded.

Usage (backend must be up, catalogue loaded, Gemini key configured):
    python scripts/ingest_sample_documents.py
    python scripts/ingest_sample_documents.py --project the-beverly --project hai-au
    python scripts/ingest_sample_documents.py --include-conflict-demo
    docker compose exec backend python scripts/ingest_sample_documents.py

Every upload makes several Gemini calls (classification, embeddings, conflict checks),
so the full set of 34 documents needs a few hundred requests' worth of quota; on the free
tier use --project to ingest a subset, and raise --delay if you hit rate limits.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS_DIR = REPO_ROOT / "seed-data" / "documents"
MANIFEST_PATH = DOCUMENTS_DIR / "manifest.json"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
# Fields of a pending LLM suggestion that the approval PATCH accepts; echoing them back
# approves the suggestion exactly as the Admin UI's "approve" button would.
APPROVAL_FIELDS = (
    "category",
    "section_classifications",
    "subcategory",
    "subdivision_names",
    "building_codes",
    "unit_types",
    "applicable_area",
    "document_summary",
    "version_label",
    "issued_date",
    "effective_date",
    "expiry_date",
    "applicable_period",
    "legal_document_type",
    "legal_document_number",
    "legal_issuer",
    "legal_domain",
    "legal_status",
)
# Uploads and approvals run the whole ingestion synchronously, Gemini calls included.
REQUEST_TIMEOUT = httpx.Timeout(10.0, read=600.0)


class QuotaExhaustedError(RuntimeError):
    pass


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-url", default=os.getenv("SEED_API_URL", "http://localhost:8000"))
    parser.add_argument("--username", default=os.getenv("SEED_ADMIN_USERNAME", "admin_test"))
    parser.add_argument("--password", default=os.getenv("SEED_ADMIN_PASSWORD", "pass1234"))
    parser.add_argument(
        "--project",
        action="append",
        dest="projects",
        metavar="PROJECT_ID",
        help="Only ingest documents of this project id (repeatable), e.g. the-beverly.",
    )
    parser.add_argument(
        "--include-conflict-demo",
        action="store_true",
        help="Also ingest the deliberately contradicting revision in seed-data/documents/conflict-demo/.",
    )
    parser.add_argument(
        "--no-approve",
        action="store_true",
        help="Leave documents waiting for Admin review instead of approving the LLM classification.",
    )
    parser.add_argument("--delay", type=float, default=2.0, help="Seconds to wait between documents (rate limits).")
    parser.add_argument("--dry-run", action="store_true", help="List what would be ingested and exit.")
    return parser.parse_args()


def _select(manifest: dict, args: argparse.Namespace) -> list[dict]:
    selected = []
    for entry in manifest["documents"]:
        if entry["group"] == "conflict-demo" and not args.include_conflict_demo:
            continue
        if args.projects and entry["project_id"] not in args.projects:
            continue
        selected.append(entry)
    # Conflict-demo revisions go last so the original they contradict is already indexed.
    return sorted(selected, key=lambda entry: entry["group"] == "conflict-demo")


def _detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))
    except ValueError:
        return response.text[:300]


def _check(response: httpx.Response, action: str) -> httpx.Response:
    if response.status_code == 503 and response.headers.get("Retry-After"):
        raise QuotaExhaustedError(f"{action}: {_detail(response)}")
    if response.is_error:
        raise RuntimeError(f"{action} failed with HTTP {response.status_code}: {_detail(response)}")
    return response


def _login(client: httpx.Client, username: str, password: str) -> None:
    response = client.post("/api/v1/auth/login", data={"username": username, "password": password})
    _check(response, "login")
    body = response.json()
    if body.get("user", {}).get("role") != "admin":
        raise RuntimeError(f"User '{username}' is not an Admin; uploads need the Admin role.")
    client.headers["Authorization"] = f"Bearer {body['access_token']}"


def _existing_documents(client: httpx.Client) -> dict[str, dict]:
    response = _check(client.get("/api/v1/documents"), "listing documents")
    # Newest last, so a retried title maps to its latest attempt.
    return {doc["title"]: doc for doc in sorted(response.json(), key=lambda doc: doc["id"])}


def _document(client: httpx.Client, document_id: int) -> dict:
    for doc in _check(client.get("/api/v1/documents"), "listing documents").json():
        if doc["id"] == document_id:
            return doc
    raise RuntimeError(f"Document {document_id} disappeared after upload.")


def _upload(client: httpx.Client, entry: dict) -> dict:
    path = DOCUMENTS_DIR / entry["file"]
    with path.open("rb") as handle:
        response = client.post(
            "/api/v1/documents/upload",
            files={"file": (path.name, handle, DOCX_MIME)},
            data={"project_id": entry["project_id"], "visibility": entry["visibility"]},
        )
    body = _check(response, f"upload {path.name}").json()
    return _document(client, body["document_id"])


def _approve(client: httpx.Client, doc: dict) -> dict:
    payload = {field: doc.get(field) for field in APPROVAL_FIELDS if doc.get(field) is not None}
    response = client.patch(f"/api/v1/documents/{doc['id']}/classification", json=payload)
    return _check(response, f"approve {doc['title']}").json()


def _ingest_one(client: httpx.Client, entry: dict, existing: dict[str, dict], approve: bool) -> tuple[str, dict | None]:
    title = Path(entry["file"]).name
    doc = existing.get(title)

    if doc is not None and doc["status"] == "failed":
        _check(client.delete(f"/api/v1/documents/{doc['id']}"), f"delete failed attempt of {title}")
        doc = None

    if doc is None:
        doc = _upload(client, entry)
        outcome = "uploaded"
    else:
        outcome = "already present"

    if approve and doc["status"] == "completed" and doc["review_status"] == "pending":
        doc = _approve(client, doc)
        outcome += ", approved"
    return outcome, doc


def main() -> int:
    args = _parse_args()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entries = _select(manifest, args)
    if not entries:
        print("Nothing selected. Check --project against project_id values in seed-data/documents/manifest.json.")
        return 1

    if args.dry_run:
        for entry in entries:
            print(f"{entry['visibility']:<8} {entry['project_id']:<24} {entry['file']}")
        print(f"{len(entries)} documents would be ingested.")
        return 0

    rows: list[tuple[str, str, str, str]] = []
    failures = 0
    with httpx.Client(base_url=args.api_url.rstrip("/"), timeout=REQUEST_TIMEOUT) as client:
        try:
            _login(client, args.username, args.password)
            existing = _existing_documents(client)
        except (httpx.HTTPError, RuntimeError) as exc:
            print(f"Cannot reach or log in to {args.api_url}: {exc}", file=sys.stderr)
            return 1

        for index, entry in enumerate(entries, start=1):
            title = Path(entry["file"]).name
            print(f"[{index}/{len(entries)}] {title} ...", flush=True)
            started = time.perf_counter()
            try:
                outcome, doc = _ingest_one(client, entry, existing, approve=not args.no_approve)
            except QuotaExhaustedError as exc:
                print(f"  Gemini quota exhausted, stopping: {exc}", file=sys.stderr)
                print("  Re-run later; documents already ingested are skipped.", file=sys.stderr)
                failures += 1
                break
            except (httpx.HTTPError, RuntimeError) as exc:
                print(f"  FAILED: {exc}", file=sys.stderr)
                rows.append((title, entry["visibility"], "failed", "-"))
                failures += 1
                continue

            state = f"{doc['status']}/{doc['review_status']}" + (", in RAG" if doc["is_current"] else ", NOT in RAG")
            if doc.get("block_reason"):
                state += f" ({doc['block_reason']})"
            print(f"  {outcome}: {state}, category={doc['category']} ({time.perf_counter() - started:.1f}s)")
            rows.append((title, entry["visibility"], state, doc["category"]))
            if index < len(entries) and outcome.startswith("uploaded"):
                time.sleep(args.delay)

    print("\nSummary")
    for title, visibility, state, category in rows:
        print(f"  {visibility:<8} {category:<20} {state:<40} {title}")
    if args.include_conflict_demo:
        print("\nThe conflict-demo revision is expected to stay out of RAG: review it in Admin > Conflicts.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
