"""
New Video Compare - Spec Profiles API Endpoints
Exposes available technical specification profiles from spec-qa-engine.
"""

from typing import Any, Dict, List
from fastapi import APIRouter, Body, HTTPException, status

from services.spec_qa_service import (
    SpecProfileConflictError,
    SpecProfileNotFoundError,
    SpecProfileValidationError,
    create_custom_profile,
    get_profile_details,
    list_profile_options,
    reload_registry,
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
