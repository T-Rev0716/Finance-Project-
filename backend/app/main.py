"""AdvisorLens API.

Synthetic-data portfolio analysis only: no brokerage links and no market data
APIs. Results and audit records are stored in SQLite. Every route except the
minimal /health check is protected by the shared-demo access control in
security.py; browsers reach the API only through the Next.js server.
"""

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from . import ENGINE_VERSION, allocations, db, reviews, households, reports, security
from .brief import GENERATORS, brief_to_html, brief_to_markdown, generate_brief, is_current, resolve_generator
from .ingestion import IngestionError
from .llm import LLMConfig
from .pdf_export import PdfRenderError, html_to_pdf_bytes
from .service import analyze_csv

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SAMPLES_DIR = Path(os.environ.get("ADVISORLENS_SAMPLES_DIR", REPO_ROOT / "data" / "samples"))
DB_PATH = Path(os.environ.get("ADVISORLENS_DB", db.DEFAULT_DB_PATH))

MAX_UPLOAD_BYTES = 1_000_000  # synthetic CSVs are tiny; reject anything larger

# Raises (preventing startup) when production access protection is missing or invalid.
_ENVIRONMENT = security.startup_check()
_DOCS = _ENVIRONMENT == "development"

app = FastAPI(
    title="AdvisorLens API",
    version=ENGINE_VERSION,
    docs_url="/docs" if _DOCS else None,
    redoc_url="/redoc" if _DOCS else None,
    openapi_url="/openapi.json" if _DOCS else None,
)
# No CORS middleware: browsers never call this API directly, and CORS is not authentication.
app.add_middleware(security.AccessControlMiddleware, db_path_provider=lambda: DB_PATH)


@app.get("/health")
def health() -> dict:
    """Public liveness check; deliberately reveals nothing about configuration."""
    return {"status": "ok"}


@app.get("/generator")
def generator_info() -> dict:
    llm_config = LLMConfig.from_env()
    return {
        "engine_version": ENGINE_VERSION,
        "default_brief_generator": resolve_generator(),
        "llm_configured": llm_config.is_configured,
        "llm_model": llm_config.model if llm_config.is_configured else None,
    }


@app.get("/samples")
def list_samples() -> dict:
    """The fictional portfolios. The fingerprint tells an earlier analysis of one from an edited copy with its name."""
    files = sorted(SAMPLES_DIR.glob("*.csv"))
    return {"samples": [p.name for p in files], "sha256": {p.name: db.file_sha256(p.read_bytes()) for p in files}}


@app.post("/analyze/sample/{name}")
def analyze_sample(name: str) -> dict:
    if "/" in name or "\\" in name or not name.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Invalid sample name.")
    path = SAMPLES_DIR / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Sample '{name}' not found.")
    return _analyze(path.read_bytes(), source_name=name)


@app.post("/analyze/upload")
async def analyze_upload(file: UploadFile) -> dict:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (limit 1 MB).")
    return _analyze(data, source_name=file.filename or "uploaded.csv")


@app.get("/analyses")
def list_analyses(limit: int = 20) -> dict:
    return {"analyses": db.list_analyses(DB_PATH, limit=max(1, min(limit, 100)))}


@app.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: int) -> dict:
    result = db.get_analysis(DB_PATH, analysis_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.")
    del result["findings"]  # The reviews route returns them with their review status.
    return result


def _get_or_generate_brief(
    analysis_id: int, regenerate: bool = False, generator: str | None = None
) -> dict:
    analysis = db.get_analysis(DB_PATH, analysis_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.")
    if not regenerate:
        stored = db.get_latest_brief(DB_PATH, analysis_id)
        if stored is not None and is_current(stored, analysis):
            # Briefs stored before engine 0.3.0 name the version that wrote them, not the one that made the analysis.
            return {**stored, "engine_version": analysis["engine_version"]}
    brief = generate_brief(analysis, generator=generator)
    db.save_brief(DB_PATH, analysis_id, brief)
    return brief


@app.get("/analyses/{analysis_id}/brief")
def get_brief(analysis_id: int) -> dict:
    """Return the brief for an analysis. It is written and stored on the first request, and again
    after the client's risk answer has changed."""
    return _get_or_generate_brief(analysis_id)


@app.post("/analyses/{analysis_id}/brief")
def regenerate_brief(analysis_id: int, generator: str | None = None) -> dict:
    """Force regeneration of the brief (stored as a new brief record).

    Optional `generator` query param requests a specific generator
    (e.g. llm-v1); omitted, the deterministic default applies.
    """
    if generator is not None and generator not in GENERATORS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown generator '{generator}'. Available: {sorted(GENERATORS)}.",
        )
    return _get_or_generate_brief(analysis_id, regenerate=True, generator=generator)


@app.get("/analyses/{analysis_id}/brief/markdown")
def export_brief_markdown(analysis_id: int) -> PlainTextResponse:
    brief = _get_or_generate_brief(analysis_id)
    return PlainTextResponse(
        brief_to_markdown(brief),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="review-brief-analysis-{analysis_id}.md"'
        },
    )


@app.get("/analyses/{analysis_id}/brief/html")
def export_brief_html(analysis_id: int) -> HTMLResponse:
    brief = _get_or_generate_brief(analysis_id)
    return HTMLResponse(brief_to_html(brief))


@app.get("/analyses/{analysis_id}/brief/pdf")
def export_brief_pdf(analysis_id: int) -> Response:
    brief = _get_or_generate_brief(analysis_id)
    try:
        pdf_bytes = html_to_pdf_bytes(brief_to_html(brief))
    except PdfRenderError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="review-brief-analysis-{analysis_id}.pdf"'
        },
    )


def _analyze(data: bytes, source_name: str) -> dict:
    try:
        return analyze_csv(data, source_name=source_name, db_path=DB_PATH)
    except IngestionError as exc:
        db.log_event(
            DB_PATH,
            None,
            "ingestion_rejected",
            {"source_name": source_name, "errors": exc.errors},
        )
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc


@app.get("/analyses/{analysis_id}/reviews")
def get_finding_reviews(analysis_id: int) -> dict:
    try:
        return reviews.get_reviews(DB_PATH, analysis_id)
    except reviews.ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/analyses/{analysis_id}/reviews/{finding_id}")
def save_finding_review(analysis_id: int, finding_id: str, update: reviews.ReviewUpdate) -> dict:
    try:
        return reviews.update_review(DB_PATH, analysis_id, finding_id, update)
    except reviews.ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except reviews.ReviewConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except reviews.ReviewInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/worklist")
def get_worklist() -> dict:
    return reviews.worklist(DB_PATH)


app.include_router(allocations.router(lambda: DB_PATH))
app.include_router(households.router(lambda: DB_PATH))
app.include_router(reports.router(lambda: DB_PATH))
app.include_router(security.router(lambda: DB_PATH))
