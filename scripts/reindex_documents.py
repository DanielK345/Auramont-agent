"""Re-embed and re-index stored documents from their original files.

Needed after any change that alters how a chunk is embedded -- the contextual title header
(`CHUNK_CONTEXT_HEADER_ENABLED`), the embedding model, or hybrid search. Runs the same
`reindex_document` the admin endpoint uses, so the result is identical to clicking reindex
on each document.

    python scripts/reindex_documents.py              # every completed document
    python scripts/reindex_documents.py 3 7 12       # only these ids
    python scripts/reindex_documents.py --dry-run    # list what would be reindexed
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.core.config import settings  # noqa: E402
from backend.core.mysql_client import SessionLocal  # noqa: E402
from backend.models.document import Document  # noqa: E402
from backend.services.documents.ingestion_service import (  # noqa: E402
    DocumentIngestionError,
    context_header,
    reindex_document,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ids", nargs="*", type=int, help="document ids; default is every document with a stored file")
    parser.add_argument("--dry-run", action="store_true", help="only list the documents and their chunk header")
    args = parser.parse_args()

    with SessionLocal() as db:
        query = db.query(Document).filter(Document.file_path.isnot(None))
        if args.ids:
            query = query.filter(Document.id.in_(args.ids))
        documents = query.order_by(Document.id).all()

        print(f"{len(documents)} document(s); header enabled: {settings.chunk_context_header_enabled}")
        failures = 0
        for document in documents:
            label = f"#{document.id} {document.title!r} -> {context_header(document)!r}"
            if args.dry_run:
                print(label)
                continue
            try:
                reindex_document(db, document_id=document.id)
                print(f"ok   {label}")
            except DocumentIngestionError as exc:
                failures += 1
                print(f"FAIL {label}: {exc}")
        return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
