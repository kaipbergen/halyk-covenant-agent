"""Paths and tunables shared by every pipeline stage.

Nothing here is specific to a particular dataset: point ``DATA_DIR`` at the
public folder or the private one and the rest of the pipeline follows.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Loaded here, in the module every other one imports first, so that settings
# read at import time see .env. Doing it further down the import graph meant a
# value defined only in .env resolved to its default depending on import order.
load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = Path(os.environ.get("COVENANT_DATA_DIR", REPO_ROOT / "agentic-bank-public"))
BUILD_DIR = Path(os.environ.get("COVENANT_BUILD_DIR", REPO_ROOT / "build"))

DOCUMENTS_DIR = DATA_DIR / "documents"
LEDGER_CSV = DATA_DIR / "master_ledger_2025.csv"
SUBMISSION_TEMPLATE = DATA_DIR / "submission_template.json"
GROUND_TRUTH = DATA_DIR / "ground_truth.json"  # public set only

TEXT_DIR = BUILD_DIR / "text"
PAGE_IMAGE_DIR = BUILD_DIR / "page_images"
LLM_CACHE_DIR = BUILD_DIR / "llm_cache"

INGEST_INDEX = BUILD_DIR / "ingest_index.json"
MANIFEST = BUILD_DIR / "manifest.json"
FACTS = BUILD_DIR / "facts.json"
LEDGER_CLASSIFICATION = BUILD_DIR / "ledger_classification.json"
TRACE = BUILD_DIR / "trace.json"

# A page yielding fewer extractable characters than this is assumed to hide its
# content in a raster image or vector drawing and is routed to the vision pass.
# Deliberately generous: a needless vision call is cheap, a silently missed
# EBITDA-adjustment table costs a whole covenant.
LOW_TEXT_PAGE_CHARS = 150

# Rendering resolution for the vision pass. 150dpi resolves the small-print
# figures in these tables while keeping the base64 payload manageable.
RASTER_DPI = 150

# Identity fields written into submission.json. The contact address is read
# from the environment only and has no default: this repository is public, and a
# personal address hardcoded here would be indexed permanently. Set
# SUBMISSION_EMAIL in .env (which is not committed); the run warns if it is
# missing, because the rules require the field to be filled.
SUBMISSION_TEAM = os.environ.get("SUBMISSION_TEAM", "kaipbergen")
SUBMISSION_EMAIL = os.environ.get("SUBMISSION_EMAIL", "")
