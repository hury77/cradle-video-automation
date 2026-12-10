"""
New Video Compare - Spec Profiles API Endpoints
Exposes available technical specification profiles from spec-qa-engine.
"""

from typing import Any, Dict, List
from fastapi import APIRouter, Body, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse

from services.spec_qa_service import (
    SpecProfileConflictError,
    SpecProfileNotFoundError,
    SpecProfileValidationError,
    create_custom_profile,
    generate_profile_pdf,
    get_profile_details,
    get_profile_logo_path,
    list_profile_options,
    reload_registry,
    save_profile_logo,
)

router = APIRouter(prefix="/spec-profiles", tags=["Spec Profiles"])


@router.get("", response_model=List[Dict[str, Any]])
@router.get("/", response_model=List[Dict[str, Any]], include_in_schema=False)
async def get_spec_profiles() -> List[Dict[str, Any]]:
    """List available QA technical specification profiles for UI selection."""
    reload_registry()
    return list_profile_options()


@router.get("/{profile_id}", response_model=Dict[str, Any])
async def get_spec_profile_detail(profile_id: str) -> Dict[str, Any]:
    """Return technical rule defaults and metadata for a specific spec profile."""
    try:
        return get_profile_details(profile_id)
    except SpecProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def post_spec_profile(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """Create a custom QA specification profile YAML cloned from a base profile."""
    try:
        return create_custom_profile(payload)
    except SpecProfileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except SpecProfileConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SpecProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{profile_id}/logo", response_model=Dict[str, Any])
async def post_spec_profile_logo(
    profile_id: str,
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    """Upload a publisher logo (.png, .jpg, .jpeg, .svg up to 2 MB) for a spec profile."""
    try:
        # Read up to 2 MB + 1 byte to enforce size limit before buffering arbitrarily large files
        content = await file.read(2 * 1024 * 1024 + 1)
        return save_profile_logo(profile_id, file.filename or "", content)
    except SpecProfileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except SpecProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{profile_id}/logo")
async def get_spec_profile_logo(profile_id: str) -> FileResponse:
    """Serve the uploaded publisher logo image for a spec profile."""
    try:
        logo_path = get_profile_logo_path(profile_id)
    except SpecProfileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if logo_path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brak logo dla profilu '{profile_id}'.")

    media_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
    }
    return FileResponse(
        path=logo_path,
        media_type=media_types.get(logo_path.suffix.lower(), "application/octet-stream"),
    )


@router.get("/{profile_id}/pdf")
async def get_spec_profile_pdf(profile_id: str) -> Response:
    """Generate and download an A4 technical specification PDF card for a spec profile."""
    try:
        pdf_bytes = generate_profile_pdf(profile_id)
    except SpecProfileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except SpecProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{profile_id}_spec.pdf"',
        },
    )
