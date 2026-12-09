# Sample documents for RAG

The rest of `seed-data/` is the project catalogue, which the backend loads into MySQL on startup. This folder
holds the **documents** for the RAG side. They go into Qdrant only after they are uploaded through the Admin
pipeline: parse → prompt-injection scan → Gemini classification → chunk → embed → conflict scan. Without them a
fresh clone has an empty knowledge base, so no answer has a source to cite.

> These files are **demo material**. They were rendered from the catalogue JSON next to this folder, and every
> document says so in its header. They are not documents released by any developer.

## Contents

| Folder | Visibility | Per project | Content |
| --- | --- | --- | --- |
| `public/` | `public` | 17 (all projects) | `*_Gioi_thieu_du_an.docx`: overview, location, tower details, unit types and areas, amenities. **No prices**, so this is the tier customer chat may retrieve. |
| `internal/` | `internal` | 17 | `*_Bang_gia_va_chinh_sach_ban_hang.docx`: price table, sales policies and payment schedule (villas). Sale/Admin only. Villa and shop prices are "Liên hệ" because the catalogue has none. |
| `conflict-demo/` | `internal` | 1 (The Beverly) | A "bản điều chỉnh" whose 2-bedroom price, Early Bird discount and loan ratio contradict `internal/The_Beverly_…`. It exists to demo conflict detection and is **not ingested by default**. |

`manifest.json` lists every file with its `project_id`, `visibility` and `group`. The ingest script reads it.

All files are DOCX because the generator only needs `python-docx`, which is already a backend dependency. The
upload pipeline also accepts PDF.

## Ingest

You need a running backend with the catalogue loaded (automatic on `docker compose up`) and `GEMINI_API_KEY`
set. The script logs in as an Admin (`admin_test` by default) and uses the same endpoints as the Documents tab.
It uploads each file, then approves the LLM classification, because uploads otherwise wait for Admin review
(`CLASSIFICATION_REQUIRE_ADMIN_APPROVAL_BEFORE_INDEXING=true`).

```bash
docker compose exec backend python scripts/ingest_sample_documents.py            # all 34 default documents
python scripts/ingest_sample_documents.py --project the-beverly --project hai-au  # a subset, from the host
python scripts/ingest_sample_documents.py --include-conflict-demo                 # + the contradicting revision
python scripts/ingest_sample_documents.py --no-approve                            # leave them in the review queue
python scripts/ingest_sample_documents.py --dry-run                               # list only
```

| Option / env | Default |
| --- | --- |
| `--api-url` / `SEED_API_URL` | `http://localhost:8000` |
| `--username` / `SEED_ADMIN_USERNAME` | `admin_test` |
| `--password` / `SEED_ADMIN_PASSWORD` | `pass1234` |
| `--delay` | 2 s between uploads |

- **Safe to re-run.** A title that already exists is skipped. A pending one is only approved, and a `failed`
  attempt is deleted and uploaded again.
- **Gemini quota.** Each document costs several Gemini calls (classification, embeddings, conflict checks). On
  the free tier, ingest a few projects with `--project`. If quota runs out the script stops, and the next run
  continues where it stopped.
- **Classification `other`.** If the LLM classifies a document as `other`, the approval is refused and the script
  reports it. Fix the category in Admin → Documents.

### Conflict demo

Run the ingest with `--include-conflict-demo`. The revision is uploaded after the original and should be flagged
in **Admin → Conflicts**. It stays out of retrieval (`is_current=false`) until an Admin resolves it.

## Regenerate

After changing the catalogue JSON:

```bash
python scripts/seed/generate_sample_documents.py   # or: make sample-docs
```

The output is deterministic: fixed zip timestamps and core properties. Unchanged JSON produces no git diff.
Documents that are already ingested are matched by file name, so after a content change, delete the old document
in Admin → Documents before you ingest again.
