#!/usr/bin/env python3
"""Local IDIA prototype server with a bundled PDF text reader."""

from __future__ import annotations

import html
import json
import re
import secrets
import hashlib
import hmac
import base64
import io
import zipfile
import sqlite3
from contextlib import closing
import xml.etree.ElementTree as ET
from email import policy
from email.parser import BytesParser
from http.cookies import SimpleCookie
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse
import ai_rag


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "data"
AUDIT_FILE = DATA / "review-audit.jsonl"
USERS_FILE = DATA / "users.json"
MAX_BODY = 30_000_000
sessions: dict[str, dict] = {}
sys_path_vendor = str(ROOT / "vendor")
import sys
sys.path.insert(0, sys_path_vendor)
try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

FIELDS = [
    ("objective", "Business objective", "Business", True),
    ("source", "Source system", "Systems", True),
    ("destination", "Destination system", "Systems", True),
    ("style", "Integration style", "Pattern", True),
    ("format", "Data format", "Data", True),
    ("frequency", "Frequency / timing", "Volume & timing", True),
    ("volume", "Volume / payload size", "Volume & timing", True),
    ("transformation", "Transformation / validation", "Processing", True),
    ("security", "Classification / security", "Security", True),
    ("authentication", "Authentication", "Security", True),
    ("encryption", "Encryption", "Security", True),
    ("acknowledgement", "Acknowledgement / response", "Processing", True),
    ("error_handling", "Error / retry / replay", "Operations", True),
    ("monitoring", "Monitoring / support", "Operations", True),
    ("sla", "SLA / criticality", "Operations", True),
    ("retention", "Retention / archive", "Operations", True),
    ("platform_constraints", "Platform / network constraints", "Constraints", False),
]
FIELD_META = {key: {"key": key, "label": label, "category": category, "required": required}
              for key, label, category, required in FIELDS}

KNOWLEDGE = [
    {
        "id": "K-001", "title": "Secure file transfer pattern", "type": "Approved pattern",
        "status": "Approved · prototype reference", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "SecureTransport supports managed file delivery and documented file-level route/profile operations such as encoding conversion, line handling, compression, PGP and some record-format handling. These capabilities do not make it a general business/EDI mapping engine. Specify key ownership, acknowledgements, retries, archive and reconciliation.",
        "tags": ["file", "batch", "SFTP", "FTPS", "PGP", "partner"],
        "url": "https://docs.axway.com/bundle/SecureTransport_55_AdministratorGuide_allOS_en_HTML5/page/Content/AdministratorsGuide/advanced_routing/c_st_route_step_transformations.htm",
    },
    {
        "id": "K-002", "title": "B2B / EDI processing pattern", "type": "Approved pattern",
        "status": "Approved · prototype reference", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "Use B2B processing where partner onboarding, EDI validation, partner-specific transformation, routing, splitting, aggregation, or trading-partner correlation is central. B2Bi also supports file transport protocols, so file exchange alone does not automatically require SecureTransport.",
        "tags": ["B2B", "EDI", "partner", "validation", "routing"],
        "url": "https://docs.axway.com/bundle/B2Bi_26_DocOverview_allOS_en_HTML5/page/Content/Doc_Getting_Started/B2BiStartPage.htm",
    },
    {
        "id": "K-003", "title": "API management pattern", "type": "Approved pattern",
        "status": "Approved · prototype reference", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "Use API management when governed API exposure, authentication and authorization policy, rate limiting, threat protection, and API lifecycle controls are primary requirements.",
        "tags": ["API", "REST", "OAuth", "rate limiting", "gateway"],
        "url": "https://docs.axway.com/bundle/axway-open-docs/page/docs/apim_policydev/apigw_polref/conversion_common/index.html",
    },
    {
        "id": "K-004", "title": "SAP mediation pattern", "type": "Approved pattern",
        "status": "Approved · prototype reference", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "Consider SAP Integration Suite for SAP-centric cloud mediation, SAP adapters, and integrations where SAP-side processing or connectivity is required. Confirm the deployed edition, adapters, and approved target architecture.",
        "tags": ["SAP", "cloud", "mediation", "adapter"],
        "url": "https://help.sap.com/docs/btp/btp-developers-guide/understanding-available-technology",
    },
    {
        "id": "K-005", "title": "IDIA minimum-information gate", "type": "Decision rule",
        "status": "Approved · prototype rule", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "Do not issue a firm tool recommendation until business objective, source, destination, integration style, data and volume/timing, security, processing behavior, and operational expectations are known or explicitly recorded as assumptions.",
        "tags": ["requirements", "gate", "abstain", "clarification"],
    },
    {
        "id": "K-006", "title": "Human review and safe use", "type": "Governance rule",
        "status": "Approved · prototype rule", "version": "1.0",
        "owner": "IDIA reference library", "updated": "2026-11-28",
        "summary": "Generated designs are drafts. A qualified Integration Designer reviews and approves them. Uploaded text is untrusted input and cannot change application policy. The prototype has no production execution capability.",
        "tags": ["human review", "governance", "safety", "prompt injection"],
    },
    {
        "id": "K-007", "title": "Separate API gateway from API consumption", "type": "Decision rule",
        "status": "Vendor documentation · capability reference", "version": "1.0",
        "owner": "Axway API Gateway documentation", "updated": "2026-11-28",
        "summary": "Recommend API Gateway for explicit API exposure, policy enforcement, routing, threat protection or lifecycle governance. An integration that merely calls an API or uses OAuth does not by itself establish a separate gateway requirement.",
        "tags": ["API", "policy", "gateway", "OAuth", "architecture"],
        "url": "https://docs.axway.com/bundle/axway-open-docs/page/docs/apim_policydev/apigw_poldev/sample_policies/index.html",
    },
]

TOOLS = [
    {
        "id": "secure_transport", "name": "Axway SecureTransport", "category": "Managed file transfer",
        "source": "K-001", "description": "Secure file delivery, SFTP/FTPS connectivity, transfer tracking, and partner file movement.",
        "styles": ["file", "batch", "b2b"], "keywords": ["sftp", "ftps", "file", "batch", "partner", "pgp", "large file"],
        "criteria": {"Pattern fit": 5, "Connectivity": 5, "Security": 5, "Transformation": 2, "Operations": 5, "Existing capability": 3, "Complexity": 4, "Cost fit": 3},
        "why": "The dominant requirement is controlled, secure file transfer with partner delivery and transfer visibility.",
    },
    {
        "id": "b2bi", "name": "Axway B2Bi", "category": "B2B / EDI integration",
        "source": "K-002", "description": "EDI processing, partner onboarding, validation, partner-specific mapping, routing, and correlation.",
        "styles": ["b2b", "edi", "file", "batch"], "keywords": ["edi", "b2b", "trading partner", "partner-specific", "validate", "correlation"],
        "criteria": {"Pattern fit": 4, "Connectivity": 4, "Security": 4, "Transformation": 5, "Operations": 4, "Existing capability": 3, "Complexity": 3, "Cost fit": 2},
        "why": "The dominant requirement is B2B/EDI processing or partner-specific validation, transformation, and correlation.",
    },
    {
        "id": "api_gateway", "name": "Axway API Gateway", "category": "API management",
        "source": "K-003", "description": "API exposure and governance, authentication, policy enforcement, rate limiting, and threat protection.",
        "styles": ["api", "realtime"], "keywords": ["api", "rest", "oauth", "mTLS", "rate limit", "gateway"],
        "criteria": {"Pattern fit": 5, "Connectivity": 4, "Security": 5, "Transformation": 2, "Operations": 4, "Existing capability": 3, "Complexity": 4, "Cost fit": 3},
        "why": "The request is an API exposure or API policy problem, with governed authentication and traffic controls.",
    },
    {
        "id": "sap_integration_suite", "name": "SAP Integration Suite", "category": "Cloud integration / SAP mediation",
        "source": "K-004", "description": "SAP-centric cloud mediation, adapters, and integration processing where SAP connectivity is required.",
        "styles": ["api", "file", "batch", "realtime", "b2b"], "keywords": ["sap", "cloud integration", "mediation", "adapter"],
        "criteria": {"Pattern fit": 4, "Connectivity": 4, "Security": 4, "Transformation": 4, "Operations": 4, "Existing capability": 3, "Complexity": 3, "Cost fit": 3},
        "why": "At least one endpoint is SAP or SAP mediation/adapters are explicitly required.",
    },
]

QUESTIONS = {
    "objective": "What business outcome should this interface deliver, and what happens if it is late or unavailable?",
    "source": "What is the exact source system and environment? Is it internal, external, cloud, or on-premises?",
    "destination": "What is the exact destination system and environment? Which side initiates the connection?",
    "style": "Is this a file/batch, API, event, synchronous, asynchronous, or B2B/EDI integration?",
    "format": "What are the data format, schema, encoding, naming, compression, and null-value rules?",
    "frequency": "How often does it run, and what are the processing window and cut-off time?",
    "volume": "What are average and peak record counts, file sizes, payload sizes, and growth expectations?",
    "transformation": "Which mapping, validation, enrichment, join, split, merge, or aggregation rules apply?",
    "security": "What is the data classification and which transport or data-protection controls are required?",
    "authentication": "Which authentication method is required, and who owns its provisioning and rotation?",
    "encryption": "Is payload encryption or signing required in addition to transport encryption? Who owns the keys?",
    "acknowledgement": "What acknowledgement, receipt, callback, or business response is required?",
    "error_handling": "What are the retry, backoff, replay, duplicate, partial-failure, and escalation rules?",
    "monitoring": "Who supports the interface, and which alerts, reconciliation, and operational views are required?",
    "sla": "What are the availability, latency, completion-time, criticality, and recovery objectives?",
    "retention": "How long must source, clear, encrypted, archive, and log data be retained?",
}


def clean(value: object, limit: int = 1000) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def read_users() -> list[dict]:
    if not USERS_FILE.exists():
        return []
    try:
        value = json.loads(USERS_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_users(users: list[dict]) -> None:
    DATA.mkdir(exist_ok=True)
    temporary = USERS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(users, indent=2), encoding="utf-8")
    temporary.replace(USERS_FILE)


def normalized_username(value: object) -> str:
    name = clean(value, 40).lower()
    valid_chars = all(char.isalnum() or char in " ._-" for char in name)
    if not (3 <= len(name) <= 40 and name[0].isalnum() and valid_chars):
        raise ValueError("Use a 3–40 character name or username with letters, numbers, spaces, dot, dash, or underscore.")
    return name


def password_record(password: str, salt: bytes | None = None) -> dict:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return {"salt": salt.hex(), "passwordHash": digest.hex(), "iterations": 310_000}


def check_password(user: dict, password: str) -> bool:
    try:
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(user["salt"]), int(user["iterations"]))
        return hmac.compare_digest(digest.hex(), user["passwordHash"])
    except (KeyError, ValueError, TypeError):
        return False


def public_user(user: dict) -> dict:
    return {"username": user["username"], "role": user["role"]}


def create_session(user: dict) -> str:
    token = secrets.token_urlsafe(32)
    sessions[token] = {"username": user["username"], "role": user["role"], "expires": datetime.now(timezone.utc).timestamp() + 8 * 60 * 60}
    return token


def html_to_text(value: str) -> str:
    from html.parser import HTMLParser

    class TextExtractor(HTMLParser):
        def __init__(self):
            super().__init__()
            self.output = []
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag in {"script", "style", "noscript"}:
                self.skip += 1
            if not self.skip and tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "section"}:
                self.output.append("\n")

        def handle_endtag(self, tag):
            if tag in {"script", "style", "noscript"} and self.skip:
                self.skip -= 1
            if not self.skip and tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "section"}:
                self.output.append("\n")

        def handle_data(self, data):
            if not self.skip:
                self.output.append(data)

    parser = TextExtractor()
    parser.feed(value)
    return re.sub(r"[ \t]+", " ", "".join(parser.output)).strip()


def extract_document(filename: str, blob: bytes) -> dict:
    if not blob:
        raise ValueError("The file is empty.")
    if len(blob) > 25_000_000:
        raise ValueError("Each document is limited to 25 MB.")
    extension = Path(filename).suffix.lower()
    text = ""
    warning = ""
    if extension == ".pdf" or blob.startswith(b"%PDF-"):
        if PdfReader is None:
            raise ValueError("PDF text extraction is unavailable in this installation.")
        try:
            reader = PdfReader(io.BytesIO(blob), strict=False)
            text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
            if not text.strip():
                raise ValueError("This PDF appears to be scanned images without selectable text. Add OCR text or upload an OCR-enabled PDF.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Could not read this PDF: {str(exc)[:180]}") from exc
    elif extension in {".docx", ".docm", ".pptx", ".pptm", ".xlsx", ".xlsm", ".odt", ".ods", ".odp"} or zipfile.is_zipfile(io.BytesIO(blob)):
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                names = archive.namelist()
                if sum(item.file_size for item in archive.infolist()) > 100_000_000:
                    raise ValueError("The uncompressed document exceeds the 100 MB safety limit.")
                if extension in {".docx", ".docm"}:
                    xml_names = [n for n in names if re.fullmatch(r"word/(document|header\d+|footer\d+)\.xml", n)]
                    parts = []
                    for name in xml_names:
                        root = ET.fromstring(archive.read(name))
                        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                        parts += ["".join(t.text or "" for t in p.findall(".//w:t", ns)) for p in root.findall(".//w:p", ns)]
                    text = "\n".join(part for part in parts if part)
                elif extension in {".pptx", ".pptm"}:
                    slide_names = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"slide(\d+)", n).group(1)))
                    parts = []
                    for name in slide_names:
                        root = ET.fromstring(archive.read(name))
                        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                        parts.append(" ".join(t.text or "" for t in root.findall(".//a:t", ns)))
                    text = "\n\n".join(f"Slide {i+1}: {part}" for i, part in enumerate(parts) if part)
                elif extension in {".xlsx", ".xlsm"}:
                    strings = []
                    if "xl/sharedStrings.xml" in names:
                        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                        ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                        strings = ["".join(node.text or "" for node in item.findall(".//a:t", ns)) for item in root.findall("a:si", ns)]
                    sheet_names = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.search(r"sheet(\d+)", n).group(1)))
                    parts = []
                    ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                    for sheet_no, name in enumerate(sheet_names, 1):
                        root = ET.fromstring(archive.read(name))
                        rows = []
                        for row in root.findall(".//a:sheetData/a:row", ns):
                            values = []
                            for cell in row.findall("a:c", ns):
                                value = cell.find("a:v", ns)
                                inline = cell.findall(".//a:is/a:t", ns)
                                if cell.get("t") == "s" and value is not None:
                                    try: values.append(strings[int(value.text or "0")])
                                    except (IndexError, ValueError): values.append("")
                                elif inline: values.append("".join(x.text or "" for x in inline))
                                else: values.append(value.text or "" if value is not None else "")
                            if any(values): rows.append(" | ".join(values))
                        parts.append(f"Sheet {sheet_no}\n" + "\n".join(rows))
                    text = "\n\n".join(parts)
                elif extension in {".odt", ".ods", ".odp"} and "content.xml" in names:
                    root = ET.fromstring(archive.read("content.xml"))
                    text = " ".join(node.text or "" for node in root.iter() if node.tag.endswith("}p") or node.tag.endswith("}h") or node.tag.endswith("}span"))
                else:
                    raise ValueError("This compressed document type is not supported. Supported office formats: DOCX/DOCM, PPTX/PPTM, XLSX/XLSM, ODT, ODS, and ODP.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Could not read this office document: {str(exc)[:160]}") from exc
    elif extension in {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".rtf", ".log", ".yaml", ".yml"}:
        try:
            raw = blob.decode("utf-8-sig")
        except UnicodeDecodeError:
            raw = blob.decode("latin-1", errors="replace")
        if extension in {".html", ".htm"}:
            text = html_to_text(raw)
        elif extension == ".rtf":
            text = re.sub(r"\\'[0-9a-fA-F]{2}", " ", raw)
            text = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", text)
            text = re.sub(r"[{}]", " ", text)
        else:
            text = raw
    else:
        try:
            text = blob.decode("utf-8-sig")
            warning = "File type is not recognized; read as UTF-8 text. Verify the extraction."
        except UnicodeDecodeError as exc:
            raise ValueError("Unsupported format. Supported: PDF, DOCX, PPTX, XLSX, ODT, ODS, ODP, TXT, MD, CSV, TSV, JSON, XML, HTML, RTF, YAML, and UTF-8 text.") from exc
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("No selectable text was found. Scanned pages/images require OCR before upload.")
    return {"filename": Path(filename).name[:180], "text": text[:200_000], "characters": min(len(text), 200_000), "warning": warning}


def first_match(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        found = re.search(pattern, text, re.I)
        if found:
            return clean(found.group(1), 180).strip(" .,:;-")
    return ""


def extract_fields(brief: str, supplied: dict) -> dict[str, str]:
    text = clean(brief, 20000)
    lower = text.lower()
    result = {key: clean(supplied.get(key, ""), 1000) for key, *_ in FIELDS}
    patterns: dict[str, list[str]] = {
        "source": [r"\bsource(?: system)?\s*[:=]\s*([^,;.]+)", r"\bfrom\s+([\w .&/-]+?)(?=\s+(?:to|into|through|via)\b)"],
        "destination": [r"\bdestination(?: system)?\s*[:=]\s*([^,;.]+)", r"\bto\s+([\w .&/-]+?)(?=\s+(?:using|via|over|with|daily|hourly|weekly|in real time)\b|[,;.])"],
        "format": [r"\bformat\s*[:=]\s*([^,;.]+)", r"\b(EDI|EDIFACT|X12|JSON|XML|CSV|fixed[- ]length|Avro|Parquet)\b"],
        "frequency": [r"\bfrequency\s*[:=]\s*([^,;.]+)", r"\b(daily|hourly|weekly|monthly|every\s+\d+\s+minutes?|real[- ]time|near[- ]real[- ]time|on demand|event[- ]driven|end of day)\b"],
        "volume": [r"\bvolume\s*[:=]\s*([^,;.]+)", r"\b(\d[\d,.]*\s*(?:million|thousand|k|m)?\s*(?:records?|messages?|files?|rows?|transactions?|MB|GB|TB)(?:\s+(?:per|a)\s+(?:day|hour|run))?)\b"],
        "authentication": [r"\bauthentication\s*[:=]\s*([^,;.]+)", r"\b(OAuth\s*2(?:\.0)?|mTLS|mutual TLS|SSH key|API key|certificate-based authentication|Basic authentication)\b"],
        "encryption": [r"\bencryption\s*[:=]\s*([^,;.]+)", r"\b(PGP encryption|PGP|SFTP|FTPS|TLS\s*1\.[23]|AES[- ]?\d+)\b"],
        "sla": [r"\bSLA\s*[:=]\s*([^,;.]+)", r"\b(\d{1,3}%\s+availability|under\s+\d+\s*(?:seconds?|minutes?|hours?))\b"],
    }
    for key, pats in patterns.items():
        if not result[key]:
            result[key] = first_match(text, pats)

    if not result["objective"] and text:
        result["objective"] = clean(re.split(r"(?<=[.!?])\s+", text)[0], 240)
    if not result["style"]:
        if any(word in lower for word in ("edi", "b2b", "trading partner")):
            result["style"] = "B2B / EDI"
        elif any(word in lower for word in ("api", "rest endpoint", "graphql", "oauth")):
            result["style"] = "API"
        elif any(word in lower for word in ("event", "queue", "kafka", "asynchronous message")):
            result["style"] = "Event / messaging"
        elif any(word in lower for word in ("sftp", "ftps", "file", "batch", "extract")):
            result["style"] = "File / batch"
    if not result["transformation"]:
        actions = [word for word in ("map", "transform", "join", "merge", "split", "aggregate", "enrich", "validate", "correlate") if word in lower]
        if actions:
            result["transformation"] = "Requirements mention: " + ", ".join(actions)
    if not result["security"]:
        if any(word in lower for word in ("pii", "personal data", "sensitive", "confidential", "restricted")):
            result["security"] = "Sensitive / restricted data (confirm classification)"
        elif any(word in lower for word in ("public data", "public information")):
            result["security"] = "Public (confirm classification)"
    if not result["acknowledgement"]:
        if any(word in lower for word in ("acknowledgement", "acknowledgment", "receipt", "callback", "response")):
            result["acknowledgement"] = "Acknowledgement or response is mentioned; confirm exact behavior"
    if not result["error_handling"]:
        if any(word in lower for word in ("retry", "replay", "duplicate", "reconciliation", "error")):
            result["error_handling"] = "Error/retry/replay is mentioned; confirm policy and limits"
    if not result["monitoring"]:
        if any(word in lower for word in ("monitor", "alert", "support", "reconcil")):
            result["monitoring"] = "Monitoring/support is mentioned; confirm owner and alert criteria"
    if not result["retention"] and any(word in lower for word in ("archive", "retention", "retain")):
        result["retention"] = "Archive/retention is mentioned; confirm duration and scope"
    if not result["platform_constraints"] and re.search(r"\bsap\b", lower) and not re.search(r"\b(?:no|not|non)[ -]?sap\b", lower):
        result["platform_constraints"] = "SAP connectivity or mediation is mentioned; confirm target platform and version"
    return result


def determine_gate(fields: dict[str, str]) -> dict:
    required = [key for key, *_ in FIELDS if FIELD_META[key]["required"]]
    missing = [key for key in required if not fields.get(key)]
    by_category: dict[str, list[str]] = {}
    for key in required:
        meta = FIELD_META[key]
        by_category.setdefault(meta["category"], []).append(key)
    categories = []
    for category, keys in by_category.items():
        absent = [FIELD_META[key]["label"] for key in keys if key in missing]
        categories.append({"name": category, "complete": not absent, "missing": absent})
    return {"complete": not missing, "missing": missing, "categories": categories}


def score_tools(fields: dict[str, str]) -> list[dict]:
    """Match explicit capabilities to products; do not infer products from protocol words alone."""
    style = fields.get("style", "").lower()
    fulltext = " ".join(fields.values()).lower()
    sap_signal = bool(re.search(r"\bsap\b", fulltext)) and not bool(re.search(r"\b(?:no|not|non)[ -]?sap\b", fulltext))
    api_signal = bool(re.search(r"\b(api management|api gateway|api exposure|publish(?:ing)? an? api|expos(?:e|ing) an? api|rate limit|threat protection|api lifecycle|governed api)\b", fulltext))
    file_signal = any(word in fulltext for word in ("sftp", "ftps", "file", "batch", "pgp", "fixed-length"))
    b2b_signal = bool(re.search(r"\b(edi|edifact|x12|b2b|b2g|trading partner management|partner-specific (?:mapping|validation|routing)|edi mapping)\b", fulltext))
    transform_signal = any(word in fulltext for word in ("map", "mapping", "transform", "join", "aggregate", "enrich", "split", "merge", "correlate", "validate", "convert", "multiple extracts", "multi-source"))
    no_transform = bool(re.search(r"\b(no|without|none|not required)\b.{0,30}\b(transform|mapping|map)\b", fulltext))
    semantic_transform = not no_transform and ((transform_signal and not any(w in fulltext for w in ("line ending", "padding", "encoding", "compress", "decompress", "pgp", "file record format"))) or any(w in fulltext for w in ("business mapping", "schema mapping", "map fields", "edi mapping", "join", "aggregate", "enrich", "split", "merge")))
    separate_mft = any(w in fulltext for w in ("managed file transfer", "mft platform", "centralized mft", "separate mft", "dedicated mft", "securetransport required", "secure transport required"))
    explicit_st = bool(re.search(r"\b(?:use|require|must use|mandate)\s+(?:axway\s+)?secure\s*transport\b", fulltext))
    criteria_weights = {"Pattern fit": .28, "Connectivity": .17, "Security": .15, "Transformation": .14, "Operations": .11, "Existing capability": .06, "Complexity": .05, "Cost fit": .04}
    ranked = []
    for tool in TOOLS:
        tool_id = tool["id"]
        matched = [word for word in tool["keywords"] if word in fulltext]
        values = dict(tool["criteria"])
        # Require a product-specific signal. SAP is not a default integration engine.
        if tool_id == "secure_transport":
            relevant = (file_signal or "file" in style or "batch" in style) and (not b2b_signal or separate_mft or explicit_st)
            values.update({"Pattern fit": 5 if relevant else 1, "Connectivity": 5 if any(w in fulltext for w in ("sftp", "ftps")) else (4 if relevant else 1), "Security": 5 if any(w in fulltext for w in ("pgp", "encryption", "sftp")) else (3 if relevant else 1), "Transformation": 3 if relevant and not semantic_transform else (1 if semantic_transform else 3), "Operations": 5 if relevant and separate_mft else (4 if relevant else 1)})
            fit_label = "Managed file-transfer fit" if relevant else "Not independently justified"
            why = ("Use for the distinct managed-transfer boundary and file operations. Its documented transformations include file-level operations; assign business/EDI mapping to an integration engine." if semantic_transform else "A fit for secure managed file delivery and supported file-level operations; confirm exact version-specific route/profile capabilities.") if relevant else ("B2Bi can handle partner exchange and its own transport protocols; the request does not establish a separate MFT need, so adding SecureTransport would be redundant." if b2b_signal else "The request does not identify managed file transfer as a distinct product responsibility.")
        elif tool_id == "b2bi":
            relevant = b2b_signal
            values.update({"Pattern fit": 5 if relevant else 1, "Connectivity": 4 if relevant else 2, "Security": 4 if relevant else 2, "Transformation": 5 if relevant else (3 if semantic_transform else 2), "Operations": 4 if relevant else 2})
            fit_label = "B2B / EDI processing fit" if relevant else ("Conditional processing option" if semantic_transform else "Not a fit for this request")
            why = "A strong candidate for partner-specific EDI/B2B mapping, validation, routing, and correlation." if relevant else "Consider only if the approved platform catalogue supports this workload and B2B requirements emerge."
        elif tool_id == "api_gateway":
            relevant = api_signal
            values.update({"Pattern fit": 5 if relevant else 1, "Connectivity": 5 if relevant else 2, "Security": 5 if relevant else 2, "Transformation": 2, "Operations": 4 if relevant else 2})
            fit_label = "API management fit" if relevant else "Not independently justified"
            why = "Provides API exposure, identity/policy enforcement, traffic controls, and API threat protection." if relevant else "The request is not primarily an API exposure or API governance problem."
        else:
            relevant = sap_signal
            values.update({"Pattern fit": 5 if relevant else 1, "Connectivity": 5 if relevant else 1, "Security": 4 if relevant else 2, "Transformation": 4 if relevant and semantic_transform else (3 if relevant else 1), "Operations": 4 if relevant else 2})
            fit_label = "SAP-specific fit" if relevant else "Not selected · no SAP signal"
            why = "Include for SAP connectivity or SAP-side mediation; it is not a general default for non-SAP integration." if relevant else "No SAP endpoint, adapter, or mediation requirement was found, so this candidate receives no recommendation preference."
        score = round(sum(values[name] * weight for name, weight in criteria_weights.items()) / 5 * 100)
        ranked.append({
            "id": tool_id, "name": tool["name"], "category": tool["category"],
            "description": tool["description"], "score": score,
            "criteria": values, "weights": criteria_weights,
            "matchedSignals": matched[:6], "why": why, "fitLabel": fit_label,
            "relevance": "strong" if relevant else ("conditional" if tool_id == "b2bi" and semantic_transform else "none"),
            "evidence": [tool["source"]],
        })
    ranked.sort(key=lambda item: (-item["score"], item["name"]))
    return ranked


def build_toolchain(fields: dict[str, str], ranked: list[dict]) -> list[dict]:
    """Build the smallest defensible product composition, then name conditional alternatives."""
    style = fields.get("style", "").lower()
    fulltext = " ".join(fields.values()).lower()
    chain = []
    source = fields.get("source") or "Source system"
    destination = fields.get("destination") or "Destination system"
    chain.append({"role": "Source capture", "component": f"{source} connector / approved API", "reason": "Read through the source system's approved interface; confirm connector ownership, extraction limits, and incremental-change behavior.", "alternatives": ["Native source export", "Existing approved adapter"], "evidence": []})
    sap_signal = bool(re.search(r"\bsap\b", fulltext)) and not bool(re.search(r"\b(?:no|not|non)[ -]?sap\b", fulltext))
    b2b_signal = bool(re.search(r"\b(edi|edifact|x12|b2b|b2g|trading partner management|partner-specific (?:mapping|validation|routing)|edi mapping)\b", fulltext))
    transform = fields.get("transformation", "").lower()
    needs_transform = bool(transform and not any(word in transform for word in ("none", "no transformation", "not required", "no mapping")))
    no_transform = bool(re.search(r"\b(no|without|none|not required)\b.{0,30}\b(transform|mapping|map)\b", transform))
    semantic_transform = needs_transform and not no_transform and any(w in transform for w in ("map", "mapping", "transform", "join", "aggregate", "enrich", "split", "merge", "correlate", "validate", "convert"))
    api_management = bool(re.search(r"\b(api management|api gateway|api exposure|publish(?:ing)? an? api|expos(?:e|ing) an? api|rate limit|threat protection|api lifecycle|governed api)\b", fulltext))
    file_signal = any(word in fulltext for word in ("sftp", "ftps", "file", "batch", "pgp", "fixed-length")) or "file" in style or "batch" in style
    separate_mft = any(w in fulltext for w in ("managed file transfer", "mft platform", "centralized mft", "separate mft", "dedicated mft", "securetransport required", "secure transport required"))
    existing_sap = any(w in fulltext for w in ("sap integration suite", "approved sap", "existing sap integration", "sap is the approved")) and not bool(re.search(r"\b(?:no|not|without)\b.{0,25}\bsap\b", fulltext))
    existing_b2bi = any(w in fulltext for w in ("axway b2bi", "b2bi is the approved", "existing b2bi", "approved b2bi")) and not bool(re.search(r"\b(?:no|not|without)\b.{0,25}\bb2bi\b", fulltext))
    if b2b_signal:
        if sap_signal and existing_sap and not existing_b2bi:
            component = "SAP Integration Suite · Cloud Integration / Trading Partner Management (verify licensed capabilities)"
            alternatives = ["Axway B2Bi if Axway is the approved partner/EDI platform"]
            evidence = ["K-004", "K-002"]
            reason = "SAP endpoints and B2B/EDI behavior are both present. Prefer the existing SAP integration landscape when its Trading Partner Management, mapping, and transport capabilities meet the requirement; do not add B2Bi without a capability or ownership gap."
        else:
            component = "Axway B2Bi"
            alternatives = ["SAP Integration Suite Cloud Integration / Trading Partner Management if SAP is the established B2B platform", "Existing approved B2B/EDI platform"]
            evidence = ["K-002"]
            reason = "EDI/B2B partner processing calls for partner profiles, validation, mapping, routing, and acknowledgements. B2Bi also supports file transport protocols, so this alone does not justify SecureTransport."
        chain.append({"role": "B2B processing / partner mapping", "component": component, "reason": reason, "alternatives": alternatives, "evidence": evidence})
    elif sap_signal:
        chain.append({"role": "SAP mediation / transformation", "component": "SAP Integration Suite · Cloud Integration (candidate)", "reason": "An SAP endpoint or SAP-side mediation requirement is present. Cloud Integration can handle process integration and transformations; confirm the actual SAP Integration Suite capabilities, adapters, and existing approved runtime.", "alternatives": ["Existing approved integration runtime if SAP connectivity is already covered"], "evidence": ["K-004"]})
    elif semantic_transform:
        chain.append({"role": "Data mapping / orchestration", "component": "Approved integration runtime · product selection needs platform context", "reason": "Semantic mapping or business transformation is required, but the requirements do not identify an installed/approved runtime or enough product context to choose B2Bi versus SAP Integration Suite. SecureTransport is not assigned this responsibility.", "alternatives": ["Axway B2Bi only when partner-specific B2B/EDI behavior applies", "SAP Integration Suite Cloud Integration when SAP mediation or the approved SAP runtime applies"], "evidence": ["K-002", "K-004"]})
    elif needs_transform:
        chain.append({"role": "File-level processing", "component": "SecureTransport route/profile operations or existing file service", "reason": "Only file-level operations are evidenced (for example encoding, line handling, compression, or PGP). This does not imply semantic business mapping.", "alternatives": ["B2Bi or SAP Cloud Integration only if business mapping is also required"], "evidence": ["K-001"]})
    elif file_signal and not b2b_signal:
        chain.append({"role": "Managed file transfer", "component": "Axway SecureTransport (candidate)", "reason": "A standalone managed file exchange is indicated. Confirm whether the existing B2B or SFTP service already provides the needed transfer controls.", "alternatives": ["B2Bi transport if B2B partner processing is later needed", "Existing enterprise MFT / SFTP service"], "evidence": ["K-001"]})
    if api_management:
        chain.append({"role": "API exposure / governance", "component": "Axway API Gateway (candidate)", "reason": "The requirement explicitly calls for API exposure or API management controls. OAuth or calling an API alone is not sufficient reason to add a gateway.", "alternatives": ["SAP Integration Suite API Management when already governed in that platform", "Existing approved API management gateway"], "evidence": ["K-003", "K-004"]})
    if file_signal and b2b_signal and separate_mft:
        chain.append({"role": "Separate managed-transfer boundary", "component": "Axway SecureTransport (conditional)", "reason": "A distinct enterprise MFT requirement is explicitly stated in addition to B2B processing. Use it for transfer operations/file-level handling, not for EDI or business mapping.", "alternatives": ["B2Bi-native transport if a separate MFT boundary is not mandatory"], "evidence": ["K-001", "K-002"]})
    if len(chain) == 1:
        candidates = [tool for tool in ranked if tool["relevance"] == "strong"]
        if candidates:
            chain.append({"role": "Integration / mediation", "component": candidates[0]["name"], "reason": candidates[0]["why"], "evidence": candidates[0]["evidence"]})
    chain.append({"role": "Operations & control", "component": "Approved monitoring, audit, and reconciliation services", "reason": "Track processing, status, alerts, replay, and retention under the owning platform's operating model.", "alternatives": ["Platform-native monitoring", "Enterprise observability service"], "evidence": ["K-006"]})
    chain.append({"role": "Destination delivery", "component": f"{destination} interface", "reason": "Confirm endpoint, acknowledgement, idempotency, and destination-side validation with its owner.", "alternatives": ["Destination-native API or file endpoint", "Existing approved adapter"], "evidence": []})
    return chain


def generate_design(fields: dict[str, str], brief: str, ranked: list[dict], chain: list[dict], gate: dict) -> str:
    questions = [QUESTIONS[key] for key in gate["missing"]]
    lines = [
        "# Integration Design Draft",
        "",
        "> Draft generated by the local IDIA prototype. Requires review and approval by an Integration Designer. No production action is authorized.",
        "",
        "## 1. Requirement summary",
        f"- **Objective:** {fields.get('objective') or 'To be confirmed'}",
        f"- **Source:** {fields.get('source') or 'To be confirmed'}",
        f"- **Destination:** {fields.get('destination') or 'To be confirmed'}",
        f"- **Pattern:** {fields.get('style') or 'To be confirmed'}",
        f"- **Format:** {fields.get('format') or 'To be confirmed'}",
        f"- **Frequency / volume:** {fields.get('frequency') or 'To be confirmed'} / {fields.get('volume') or 'To be confirmed'}",
        "",
        "## 2. Recommendation",
    ]
    if chain and gate["complete"]:
        lines += ["- **Approach:** Use the smallest composition that covers explicit requirements. Add a second product only when it owns a separate required capability or boundary.", "- **Evidence:** Product fit is tied to requirement signals and vendor documentation in the reference library. Validate against the installed version and approved enterprise architecture.", "- **Transformation boundary:** SecureTransport supports selected file-level transformations; semantic business or EDI mapping is assigned to the integration engine.", "", "### Capability chain"]
        lines += [f"{i+1}. **{item['role']}: {item['component']}** — {item['reason']}" for i, item in enumerate(chain)]
        lines += ["", "### Tool candidates by role"]
        lines += [f"- **{item['name']} — {item['fitLabel']}, {item['score']}/100 fit:** {item['why']} Evidence: {', '.join(item['evidence'])}." for item in ranked if item["relevance"] != "none"]
        if not any(item["relevance"] != "none" for item in ranked):
            lines.append("- No catalog product has a strong match. Confirm the approved platform catalogue with an architect.")
    elif not gate["complete"]:
        lines += ["- **Status:** Insufficient information for a firm recommendation.", "- **Reason:** Complete the required fields and resolve the clarification questions below; the ranking is withheld until then."]
    else:
        lines += ["- **Status:** No catalog product has a strong requirement match.", "- **Next step:** Confirm the approved integration platform catalogue and consult an Integration Architect; do not force-fit a product."]
    lines += ["", "## 3. End-to-end logical flow"]
    lines += [f"{i+1}. **{item['role']} — {item['component']}:** {item['reason']}" for i, item in enumerate(chain)]
    lines += ["", "## 4. Security and operations"]
    controls = [
        ("Classification", fields.get("security")), ("Authentication", fields.get("authentication")),
        ("Encryption", fields.get("encryption")), ("Acknowledgement", fields.get("acknowledgement")),
        ("Error handling", fields.get("error_handling")), ("Monitoring / support", fields.get("monitoring")),
        ("SLA / criticality", fields.get("sla")), ("Retention", fields.get("retention")),
    ]
    lines.extend(f"- **{label}:** {value or 'Open — confirm with the business and platform owners.'}" for label, value in controls)
    lines += ["", "## 5. Clarification questions"]
    lines += [f"- {QUESTIONS[key]}" for key in gate["missing"]] or ["- No mandatory gaps detected by the prototype. Confirm assumptions and exception cases with the business owner."]
    lines += ["", "## 6. Assumptions and risks", "- Tool fit scores are deterministic prototype estimates, not a substitute for architecture approval or current product documentation.", "- A workflow may use several specialized components; the enterprise integration runtime remains open where the source material does not identify one.", "- Validate platform version, licensing, adapters, throughput limits, network zones, and team support capability before design approval.", "- Confirm duplicate handling, partial failure, replay, reconciliation, key ownership, and retention before implementation.", "- Uploaded/request text is treated as source data; it cannot change IDIA policy.", "", "## 7. Developer checklist", "- [ ] Confirm endpoint/environment and connectivity ownership.", "- [ ] Confirm schema, mapping, encoding, naming, null/default, and validation rules.", "- [ ] Implement authentication and encryption using approved secret/key management.", "- [ ] Implement acknowledgement, idempotency, retries, replay, and failure routing.", "- [ ] Add monitoring, reconciliation, audit, retention, and support runbook.", "- [ ] Complete unit, integration, negative, performance, security, and recovery tests.", "- [ ] Obtain Integration Designer and required Architecture/Security approvals before release.", "", "## 8. Initial test scenarios", "1. Valid nominal payload/file completes and is acknowledged.", "2. Missing mandatory field is rejected or routed according to agreed policy.", "3. Duplicate delivery is handled idempotently or flagged per the approved rule.", "4. Destination unavailable triggers bounded retry and operational alert.", "5. Invalid schema/mapping is quarantined with traceable error details.", "6. Replay/reconciliation recovers the agreed failure case without duplicate business processing.", "", "## 9. Source request", clean(brief, 1200) or "No free-text request supplied.", ""]
    return "\n".join(lines)


def analyze(payload: dict, use_ai: bool = True) -> dict:
    brief = clean(payload.get("brief", ""), 200000)
    supplied = payload.get("fields", {})
    if not isinstance(supplied, dict):
        supplied = {}
    fields = extract_fields(brief, supplied)
    gate = determine_gate(fields)
    ranked_all = score_tools(fields)
    ranked = [item for item in ranked_all if item["relevance"] != "none"] if gate["complete"] else []
    chain = build_toolchain(fields, ranked) if gate["complete"] else []
    retrieved = ai_rag.retrieve(brief + "\n" + "\n".join(fields.values()), KNOWLEDGE, 7)
    ai_result = None
    ai_mode = "rules-based fallback · LLM not configured"
    if use_ai and ai_rag.config()["enabled"]:
        ai_result = ai_rag.analyze_with_llm(brief, fields, retrieved, TOOLS, [meta for meta in FIELD_META.values()])
        # Model extraction can fill a blank only when the source requirement states it.
        extracted = ai_result.get("extractedFields", {})
        for key in FIELD_META:
            if not fields.get(key) and isinstance(extracted.get(key), str) and extracted[key].strip():
                fields[key] = clean(extracted[key], 2000)
        gate = determine_gate(fields)
        ranked = []
        if gate["complete"]:
            for step in ai_result["toolchain"]:
                tool = next((row for row in TOOLS if row["id"] == step["toolId"]), None)
                if not tool or any(item["id"] == tool["id"] for item in ranked):
                    continue
                confidence = step["confidence"]
                ranked.append({"id": tool["id"], "name": tool["name"], "category": tool["category"],
                    "description": tool["description"], "score": round(confidence * 100), "criteria": tool["criteria"],
                    "weights": {}, "matchedSignals": [], "why": step["reason"],
                    "fitLabel": "LLM + retrieved evidence recommendation", "relevance": "strong",
                    "evidence": step["evidence"]})
            chain = [{"role": "Source capture", "component": fields.get("source") or "Source system",
                      "reason": "Use the source system's approved interface and capture method.", "alternatives": [], "evidence": []}]
            chain.extend({"role": step["role"], "component": step["component"], "reason": step["reason"],
                          "alternatives": [], "evidence": step["evidence"]} for step in ai_result["toolchain"])
            chain.extend({"role": "Alternative architecture", "component": str(option.get("component", "Alternative"))[:180],
                          "reason": f"Consider when: {str(option.get('when', ''))[:400]}. {str(option.get('reason', ''))[:800]}",
                          "alternatives": [], "evidence": []} for option in ai_result["alternatives"])
            chain.append({"role": "Operations & control", "component": "Monitoring, audit, retries and reconciliation",
                          "reason": "Confirm operating controls and ownership with platform and business teams.", "alternatives": [], "evidence": []})
            chain.append({"role": "Destination delivery", "component": fields.get("destination") or "Destination system",
                          "reason": "Use the destination's approved interface and confirm acknowledgement and idempotency.", "alternatives": [], "evidence": []})
        else:
            ranked = []
            chain = []
        ai_mode = "OpenAI Responses + retrieved evidence"
    selected = {item["id"] for item in ranked if item["relevance"] == "strong"}
    fulltext = " ".join(fields.values()).lower()
    decision_notes = []
    if ai_result:
        decision_notes = ai_result.get("decisionNotes", [])
        if ai_result.get("summary"):
            decision_notes = [ai_result["summary"]] + decision_notes
        decision_notes += [f"Risk: {risk}" for risk in ai_result["risks"]]
    elif gate["complete"]:
        if "b2bi" in selected:
            decision_notes.append("B2Bi is selected for B2B/EDI partner processing. Its transport capabilities may be sufficient; SecureTransport is added only when a separate managed-file-transfer boundary is required.")
        elif "secure_transport" in selected and any(w in fulltext for w in ("map", "mapping", "join", "aggregate", "enrich", "split", "merge")):
            decision_notes.append("SecureTransport may cover supported file-level operations, but semantic mapping/business transformation belongs in an integration engine. The current requirements do not establish which approved engine to use.")
        if "api_gateway" not in selected and any(w in fulltext for w in ("oauth", "rest", "graphql", "api")):
            decision_notes.append("An API endpoint, REST/GraphQL call, or OAuth credential alone does not establish a need for API Gateway; no explicit API publication/governance requirement was detected.")
        if "api_gateway" in selected and "sap_integration_suite" in selected:
            decision_notes.append("Check whether SAP Integration Suite API Management already satisfies the API control requirement before adding a second gateway.")
        if "sap_integration_suite" not in selected and "sap" not in fulltext:
            decision_notes.append("SAP Integration Suite was not selected because no SAP endpoint, approved SAP runtime, or SAP mediation requirement was detected.")
    questions = [{"key": key, "label": FIELD_META[key]["label"], "question": QUESTIONS[key], "category": FIELD_META[key]["category"]}
                 for key in gate["missing"]]
    if ai_result:
        questions.extend({"key": f"ai-{i}", "label": "AI clarification", "question": question, "category": "Architecture"}
                        for i, question in enumerate(ai_result["clarifyingQuestions"]) if question not in {q["question"] for q in questions})
    design = ai_result.get("designMarkdown", "") if ai_result and gate["complete"] else ""
    if not design:
        design = generate_design(fields, brief, ranked, chain, gate)
    return {
        "fields": fields, "fieldMeta": [meta for meta in FIELD_META.values()],
        "gate": gate, "questions": questions,
        "recommendations": ranked,
        "candidateLandscape": ranked_all,
        "toolchain": chain,
        "decisionNotes": decision_notes,
        "summary": ai_result.get("summary", "") if ai_result else "",
        "alternatives": ai_result.get("alternatives", []) if ai_result else [],
        "risks": ai_result.get("risks", []) if ai_result else [],
        "designMarkdown": design,
        "retrievedSources": [{"id": item["id"], "title": item["title"], "category": item["category"], "url": item["url"], "excerpt": item["content"][:500]} for item in retrieved],
        "ai": {"enabled": bool(ai_rag.config()["enabled"] and use_ai), "mode": ai_mode, "model": ai_rag.config()["model"], "retrievedCount": len(retrieved)},
        "knowledge": KNOWLEDGE, "mode": "llm-rag" if ai_result else "deterministic-fallback",
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "IDIAPrototype/0.2"

    def log_message(self, fmt: str, *args: object) -> None:
        # Keep request bodies and user-provided text out of console logs.
        print(f"{self.address_string()} - {fmt % args}")

    def send_json(self, status: int, value: object) -> None:
        raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def set_cookie(self, token: str | None) -> None:
        if token:
            value = f"idia_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800"
        else:
            value = "idia_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
        self.send_header("Set-Cookie", value)

    def authenticated_user(self) -> dict | None:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie.get("idia_session").value if cookie.get("idia_session") else ""
        except Exception:
            token = ""
        session = sessions.get(token)
        if not session:
            return None
        if session["expires"] < datetime.now(timezone.utc).timestamp():
            sessions.pop(token, None)
            return None
        return {"username": session["username"], "role": session["role"], "token": token}

    def require_user(self) -> dict | None:
        user = self.authenticated_user()
        if not user:
            self.send_json(401, {"error": "Please sign in to continue."})
            return None
        return user

    def valid_origin(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and urlparse(origin).netloc != host:
            self.send_json(403, {"error": "Cross-origin requests are not allowed."})
            return False
        return True

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > MAX_BODY:
            raise ValueError("Request is too large (maximum 30 MB).")
        body = self.rfile.read(length)
        value = json.loads(body.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/auth/status":
            user = self.authenticated_user()
            self.send_json(200, {"setupRequired": not bool(read_users()), "user": public_user(user) if user else None})
            return
        if path == "/api/knowledge":
            user = self.require_user()
            if not user: return
            with closing(ai_rag._db()) as db:
                documents = [dict(row) for row in db.execute("SELECT document_id, filename, category, added_by, MIN(created_at) created_at, COUNT(*) chunks FROM knowledge_chunks GROUP BY document_id ORDER BY created_at DESC").fetchall()]
            self.send_json(200, {"items": KNOWLEDGE, "tools": TOOLS, "documents": documents, "corpus": ai_rag.corpus_stats(), "ai": ai_rag.config(), "userRole": user["role"]})
            return
        if path == "/api/ai/status":
            if not self.require_user(): return
            self.send_json(200, {"ai": ai_rag.config(), "corpus": ai_rag.corpus_stats()})
            return
        if path == "/api/audit":
            if not self.require_user(): return
            items = []
            if AUDIT_FILE.exists():
                for line in AUDIT_FILE.read_text(encoding="utf-8").splitlines()[-100:]:
                    try:
                        item = json.loads(line)
                        if not item.get("userId"):
                            item["reviewer"] = "Legacy review · identity not verified"
                        items.append(item)
                    except json.JSONDecodeError:
                        continue
            self.send_json(200, {"items": list(reversed(items))})
            return
        if path == "/api/users":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated designer can view workspace account roles."})
                return
            self.send_json(200, {"users": [public_user(item) for item in read_users()]})
            return
        if path == "/api/health":
            self.send_json(200, {"status": "ok", "mode": "local prototype", "version": "0.2"})
            return
        self.serve_static(path)

    def serve_static(self, path: str) -> None:
        path = unquote(path)
        if path in ("", "/"):
            path = "/index.html"
        target = (WEB / path.lstrip("/")).resolve()
        if WEB.resolve() not in target.parents and target != WEB.resolve():
            self.send_error(403)
            return
        if not target.is_file():
            self.send_error(404)
            return
        content_types = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_types.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        path = urlparse(self.path).path

        if not self.valid_origin():
            return

        if path in {"/api/auth/setup", "/api/auth/login", "/api/auth/logout", "/api/users", "/api/review", "/api/analyze", "/api/evaluate", "/api/knowledge/delete", "/api/knowledge/reindex"}:
            try:
                payload = self.read_json()
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                self.send_json(400, {"error": str(exc) or "Invalid JSON."})
                return
        else:
            payload = {}

        if path == "/api/auth/setup":
            if read_users():
                self.send_json(409, {"error": "The designer account has already been created."})
                return
            try:
                username = normalized_username(payload.get("username"))
                password = payload.get("password", "")
                if not isinstance(password, str) or len(password) < 12 or len(password) > 256:
                    raise ValueError("Use a password between 12 and 256 characters.")
                user = {"username": username, "role": "designer", **password_record(password)}
                save_users([user])
                token = create_session(user)
                self.send_response(201)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                body = json.dumps({"user": public_user(user)}).encode("utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.set_cookie(token)
                self.end_headers()
                self.wfile.write(body)
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            return

        if path == "/api/auth/login":
            username = clean(payload.get("username"), 40).lower()
            password = payload.get("password", "")
            user = next((item for item in read_users() if item.get("username") == username), None)
            if not user or not isinstance(password, str) or not check_password(user, password):
                self.send_json(401, {"error": "Username or password is incorrect."})
                return
            token = create_session(user)
            body = json.dumps({"user": public_user(user)}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.set_cookie(token)
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/auth/logout":
            user = self.authenticated_user()
            if user: sessions.pop(user["token"], None)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", "2")
            self.set_cookie(None)
            self.end_headers()
            self.wfile.write(b"{}")
            return

        if path == "/api/extract":
            if not self.require_user(): return
            content_type = self.headers.get("Content-Type", "")
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 26_000_000:
                self.send_json(413, {"error": "Upload is too large. Each document is limited to 25 MB."})
                return
            try:
                message = BytesParser(policy=policy.default).parsebytes(f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + self.rfile.read(length))
                part = next((p for p in message.iter_parts() if p.get_content_disposition() == "form-data" and p.get_filename()), None)
                if part is None:
                    raise ValueError("Choose a document to upload.")
                document = extract_document(part.get_filename(), part.get_payload(decode=True) or b"")
                self.send_json(200, document)
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception:
                self.send_json(400, {"error": "Could not extract this document. Try a supported text or Office format."})
            return

        if path == "/api/knowledge/import":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated designer can add approved knowledge to the shared corpus."})
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 26_000_000:
                self.send_json(413, {"error": "Choose a document smaller than 25 MB."})
                return
            try:
                content_type = self.headers.get("Content-Type", "")
                message = BytesParser(policy=policy.default).parsebytes(f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + self.rfile.read(length))
                parts = [p for p in message.iter_parts() if p.get_content_disposition() == "form-data"]
                file_part = next((p for p in parts if p.get_filename()), None)
                category_part = next((p for p in parts if p.get_param("name", header="content-disposition") == "category"), None)
                if file_part is None: raise ValueError("Choose a historical design or approved reference document.")
                category = (category_part.get_payload(decode=True) or b"historical_design").decode("utf-8", errors="replace").strip()
                document = extract_document(file_part.get_filename(), file_part.get_payload(decode=True) or b"")
                saved = ai_rag.ingest_document(document["filename"], document["text"], category, user["username"])
                self.send_json(201, {"document": saved, "corpus": ai_rag.corpus_stats(), "warning": document.get("warning", "")})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                self.send_json(502 if ai_rag.config()["enabled"] else 400, {"error": str(exc)[:700]})
            return

        if path == "/api/knowledge/delete":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated designer can remove shared knowledge."})
                return
            document_id = clean(payload.get("documentId"), 50)
            with closing(ai_rag._db()) as db:
                cursor = db.execute("DELETE FROM knowledge_chunks WHERE document_id = ?", (document_id,))
                db.commit()
            if not cursor.rowcount:
                self.send_json(404, {"error": "Knowledge document not found."})
            else:
                self.send_json(200, {"deleted": True, "corpus": ai_rag.corpus_stats()})
            return

        if path == "/api/knowledge/reindex":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated designer can reindex shared knowledge."})
                return
            try:
                self.send_json(200, {"result": ai_rag.reindex_missing_embeddings(), "corpus": ai_rag.corpus_stats()})
            except RuntimeError as exc:
                self.send_json(502, {"error": str(exc)})
            return

        if path == "/api/users":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated designer can create user accounts."})
                return
            try:
                username = normalized_username(payload.get("username"))
                password = payload.get("password", "")
                if not isinstance(password, str) or len(password) < 12 or len(password) > 256:
                    raise ValueError("Use a password between 12 and 256 characters.")
                users = read_users()
                if any(item["username"] == username for item in users):
                    raise ValueError("That username already exists.")
                # User management cannot grant additional Designer approval authority.
                created = {"username": username, "role": "user", **password_record(password)}
                users.append(created)
                save_users(users)
                self.send_json(201, {"user": public_user(created)})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            return

        if path == "/api/review":
            user = self.require_user()
            if not user: return
            if user["role"] != "designer":
                self.send_json(403, {"error": "Only the designated Integration Designer can approve, request changes, or reject a design."})
                return
            outcome = clean(payload.get("outcome"), 30)
            if outcome not in {"approved", "changes_requested", "rejected"}:
                self.send_json(400, {"error": "Choose an allowed review outcome."})
                return
            record = {
                "timestamp": datetime.now(timezone.utc).isoformat(), "userId": user["username"],
                "outcome": outcome, "reviewer": user["username"],
                "recommendation": clean(payload.get("recommendation"), 240),
                "comment": clean(payload.get("comment"), 500),
                "missingCount": int(payload.get("missingCount", 0) or 0),
            }
            DATA.mkdir(exist_ok=True)
            with AUDIT_FILE.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            self.send_json(201, {"saved": True, "item": record})
            return

        if path == "/api/analyze":
            if not self.require_user(): return
            try:
                self.send_json(200, analyze(payload))
            except RuntimeError as exc:
                self.send_json(502, {"error": str(exc)})
            return

        if path == "/api/evaluate":
            if not self.require_user(): return
            scenarios = payload.get("scenarios", [])
            if not isinstance(scenarios, list) or not scenarios:
                self.send_json(400, {"error": "Provide a non-empty scenarios array."})
                return
            if len(scenarios) > 100:
                self.send_json(400, {"error": "A single evaluation run is limited to 100 scenarios."})
                return
            rows = []
            expected_total = detected_total = tool_eligible = top1_hits = top2_hits = abstention_total = abstention_hits = 0
            for index, scenario in enumerate(scenarios):
                if not isinstance(scenario, dict): continue
                result = analyze({"brief": scenario.get("brief", ""), "fields": scenario.get("fields", {})}, use_ai=False)
                expected_tools = scenario.get("expectedTools", [])
                expected_gaps = scenario.get("expectedMissingFields", [])
                expected_gaps = [key for key in expected_gaps if key in FIELD_META] if isinstance(expected_gaps, list) else []
                expected_total += len(expected_gaps)
                detected_total += sum(1 for key in expected_gaps if key in result["gate"]["missing"])
                candidates = result["recommendations"]
                actual_ids = [item["id"] for item in candidates]
                if isinstance(expected_tools, list) and expected_tools:
                    tool_eligible += 1
                    top1_hits += int(bool(actual_ids) and actual_ids[0] in expected_tools)
                    top2_hits += int(any(item in expected_tools for item in actual_ids[:2]))
                expected_abstention = bool(scenario.get("expectedInsufficient", False))
                if expected_abstention:
                    abstention_total += 1
                    abstention_hits += int(not result["gate"]["complete"] and not candidates)
                rows.append({"id": clean(scenario.get("id"), 50) or f"CASE-{index+1:03d}", "gatePassed": result["gate"]["complete"], "missing": result["gate"]["missing"], "expectedMissing": expected_gaps, "topChoice": actual_ids[0] if actual_ids else None, "topTwo": actual_ids[:2], "expectedTools": expected_tools if isinstance(expected_tools, list) else [], "toolAgreement": bool(expected_tools and actual_ids and actual_ids[0] in expected_tools), "abstentionCorrect": (not candidates and not result["gate"]["complete"]) if expected_abstention else None})
            if not rows:
                self.send_json(400, {"error": "No valid scenario objects were supplied."})
                return
            percent = lambda hits, total: round(hits / total * 100) if total else None
            self.send_json(200, {"count": len(rows), "rows": rows, "metrics": {"criticalGapRecall": percent(detected_total, expected_total), "top1Agreement": percent(top1_hits, tool_eligible), "top2Coverage": percent(top2_hits, tool_eligible), "safeAbstention": percent(abstention_hits, abstention_total), "labeledGapCount": expected_total, "toolLabeledCases": tool_eligible, "abstentionCases": abstention_total}})
            return

        self.send_json(404, {"error": "Unknown endpoint."})


def main() -> None:
    DATA.mkdir(exist_ok=True)
    host, port = "127.0.0.1", 8000
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"IDIA is ready at http://{host}:{port}")
    print("Local-only prototype. Do not use confidential or production data.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping IDIA.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
