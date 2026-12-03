# IDIA integration design assistant

IDIA is a local, end-to-end proof of concept for the Integration Design Intelligence Assistant described in `IDIA-implementation-plan.md`.

## Run it

Requires Python 3.10 or newer. The PDF reader is bundled under `vendor/pypdf` (license included). IDIA supports an OpenAI Responses API model with a local retrieval corpus. Without an API key, it deliberately reports that it is using the local rules fallback.

```sh
python3 server.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Stop the server with `Ctrl+C`.

## Connect the LLM

1. Create an API key in an approved OpenAI API project.
2. Copy `.env.example` to `.env` and set `OPENAI_API_KEY`. Keep `.env` private; it is ignored by Git.
3. Set `OPENAI_MODEL` to a model enabled for your API project. `OPENAI_EMBEDDING_MODEL` defaults to `text-embedding-3-small`.
4. Restart `python3 server.py`. The Knowledge Library shows whether the provider is connected.

IDIA sends the requirement text and retrieved passages to the configured OpenAI API for each analysis. When a knowledge document is uploaded while the key is configured, its chunks are also sent to the embeddings endpoint. Confirm your organization has approved this processing before using business or personal data. API key usage and billing belong to your OpenAI API project.

## Add historical designs to RAG

Sign in as the designated designer and open **Knowledge library**. Upload approved past designs, architecture standards, or vendor documents. IDIA extracts supported documents, chunks the text, and stores it in `data/idia_knowledge.sqlite3`. With embeddings available, retrieval uses vector similarity; otherwise it uses local lexical matching. Each model analysis receives the most relevant passages and shows the retrieved references beside its recommendation. The designer can remove corpus documents from the library.

The corpus is shared by this local workspace and is not encrypted or tenant-isolated. Do not load confidential records until your data-handling controls and provider approval are in place.

On first launch, create the designated Integration Designer account. The designer can add regular user accounts from **Review & audit**. Use **Load example** in the design workspace to try the full intake, requirement gate, multi-component recommendation, and design-pack flow.

## What works

- React frontend bundled locally (no CDN dependency), with larger, responsive typography.
- First-run designer setup, sign-in, password hashing, session cookies, and designer-managed user accounts.
- Server-enforced approval authorization: user accounts can draft designs, while only the designated designer account can approve, request changes, or reject.
- Multi-document intake with local text extraction for PDF, DOCX, PPTX, XLSX, ODT, ODS, ODP, TXT, MD, CSV, TSV, JSON, XML, HTML, RTF, YAML, and UTF-8 text.
- Structured requirement fields, model-assisted extraction, deterministic completeness gate, and targeted clarification questions.
- Capability-based multi-component chains across source capture, orchestration/transformation, API policy, managed transport, operations, and destination delivery.
- OpenAI Responses API analysis grounded in retrieved historical designs and vendor references, with source-aware toolchain options and alternatives.
- A local SQLite RAG corpus with document ingestion, chunking, OpenAI embeddings, local lexical fallback, and designer-only corpus management.
- Rules-based fallback when no API key is configured; the UI labels this mode instead of implying that it used an LLM.
- Generated integration design draft with flow, security/operations controls, questions, developer checklist, and initial test scenarios; download as Markdown.
- Human review outcome capture in `data/review-audit.jsonl`. Original business requests are not written to that audit file.
- Evaluation Lab that imports up to 100 SME-labeled JSON or JSONL scenarios and reports gap recall, top-1 agreement, top-2 coverage, and safe abstention.
- Loopback-only HTTP server and restrictive browser content policy. With an API key configured, backend calls to OpenAI are made for embeddings and analysis.

## Evaluation scenario format

```json
[
  {
    "id": "CASE-001",
    "brief": "A complete integration request...",
    "fields": {"source": "Salesforce", "destination": "Partner SFTP"},
    "expectedTools": ["secure_transport"],
    "expectedMissingFields": [],
    "expectedInsufficient": false
  }
]
```

`fields` may contain any field key from the intake form. Expected values must be labeled by qualified SMEs; the supplied template is illustrative and is not a gold benchmark.

## Build the React frontend

Node.js is needed only when rebuilding the frontend bundle. Install the dependencies recorded in `package-lock.json`, then run:

```sh
npm ci
npm run build
```

The bundled application is served from `web/app.js` and `web/app.css`.

## Important limits

This remains a local prototype, not an enterprise deployment. The first-run account store is local password authentication, not enterprise SSO. Scanned PDFs/images need OCR before upload. Legacy `.doc`, `.xls`, and `.ppt` binary formats are not parsed; convert them to Office Open XML or PDF. The app does not deploy integrations or perform production actions. It has no tenant isolation, encrypted database, enterprise secret vault, production monitoring, or managed retention. Before a controlled pilot, add approved identity, encrypted/tenant-isolated retrieval storage, retention and deletion policy, security reviews, SME-labeled evaluation cases, and operational monitoring.
