"""
New Video Compare - Spec Profiles API Endpoints
Exposes available technical specification profiles from spec-qa-engine.
"""

from typing import Any, Dict, List
from fastapi import APIRouter

from services.spec_qa_service import list_profile_options, reload_registry

router = APIRouter(prefix="/spec-profiles", tags=["Spec Profiles"])


@router.get("", response_model=List[Dict[str, Any]])
@router.get("/", response_model=List[Dict[str, Any]], include_in_schema=False)
async def get_spec_profiles() -> List[Dict[str, Any]]:
    """List available QA technical specification profiles for UI selection."""
    reload_registry()
    return list_profile_options()
