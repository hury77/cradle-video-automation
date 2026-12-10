#!/usr/bin/env python3
"""
Batch importer for EMEA Spec QA profiles (Wave 1+ catalog).

Reads a declarative YAML catalog (default: backend/data/emea_catalog.yaml),
clones base profiles, applies overrides & safe zones, attaches publisher logos,
reloads the Spec QA registry, and prints a summary.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

# Ensure backend root is importable regardless of current working directory
_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from config import settings
from services.spec_qa_service import (
    SpecProfileError,
    SpecProfileValidationError,
    _apply_list_rule_override,
    _load_registry,
    _validate_profile_id,
    create_custom_profile,
    reload_registry,
    save_profile_logo,
)

DEFAULT_CATALOG_PATH = _BACKEND_DIR / "data" / "emea_catalog.yaml"


def _resolve_logos_dir(catalog_data: Dict[str, Any], catalog_path: Path) -> Path:
    raw_logos_dir = catalog_data.get("logos_dir") or "emea_logos"
    logos_path = Path(str(raw_logos_dir))
    if not logos_path.is_absolute():
        logos_path = (catalog_path.parent / logos_path).resolve()
    return logos_path


def _validate_entry_dry_run(
    entry: Dict[str, Any],
    registry: Any,
    logos_dir: Path,
) -> Dict[str, Any]:
    """Validate a single catalog entry in memory without writing to disk."""
    from engine.schema import Profile

    profile_id = _validate_profile_id(entry.get("profile_id"))
    base_profile_id = str(entry.get("base_profile_id") or "digital.olv.16x9").strip()
    if registry is None or not registry.contains(base_profile_id):
        raise SpecProfileValidationError(
            f"Profil bazowy '{base_profile_id}' dla '{profile_id}' nie istnieje w rejestrze."
        )

    base_loaded = registry.get(base_profile_id)
    cloned: Dict[str, Any] = base_loaded.profile.model_dump(mode="json")
    cloned["profile_id"] = profile_id
    if entry.get("description"):
        cloned["description"] = str(entry["description"]).strip()

    rules = dict(cloned.get("rules") or {})
    _apply_list_rule_override(rules, "video.resolution", entry.get("resolutions"))
    _apply_list_rule_override(rules, "video.fps", entry.get("fps"))
    _apply_list_rule_override(rules, "container.format", entry.get("container_formats"))
    _apply_list_rule_override(rules, "video.codec", entry.get("video_codecs"))
    _apply_list_rule_override(rules, "audio.codec", entry.get("audio_codecs"), default_on_missing="review")

    if entry.get("loudness_target") is not None or entry.get("loudness_tol") is not None:
        l_rule = dict(
            rules.get("audio.loudness.integrated")
            or {"measure": "ebu_r128", "measurement_margin": 0.5, "strength": "required", "on_missing": "review"}
        )
        if entry.get("loudness_target") is not None:
            l_rule["target"] = float(entry["loudness_target"])
        if entry.get("loudness_tol") is not None:
            l_rule["tol"] = float(entry["loudness_tol"])
        rules["audio.loudness.integrated"] = l_rule

    if entry.get("true_peak_max") is not None:
        p_rule = dict(
            rules.get("audio.true_peak_db")
            or {"measure": "ebu_r128", "measurement_margin": 0.3, "strength": "required", "on_missing": "review"}
        )
        p_rule["max"] = float(entry["true_peak_max"])
        rules["audio.true_peak_db"] = p_rule

    cloned["rules"] = rules

    if entry.get("safe_zones") is not None:
        raw_zones = entry["safe_zones"]
        if not isinstance(raw_zones, list):
            raise SpecProfileValidationError(f"Pole 'safe_zones' w '{profile_id}' musi być listą.")
        cloned["safe_zones"] = raw_zones

    Profile.model_validate(cloned)

    logo_name = entry.get("logo")
    if logo_name:
        logo_path = (logos_dir / str(logo_name)).resolve()
        if not logo_path.is_file():
            raise SpecProfileValidationError(f"Brak pliku logo '{logo_path}' dla profilu '{profile_id}'.")

    return {
        "profile_id": profile_id,
        "base_profile_id": base_profile_id,
        "publisher_title": entry.get("publisher_title") or "",
        "publisher_aliases": entry.get("publisher_aliases") or [],
        "logo": logo_name or "",
        "status": "valid (dry-run)",
    }


def import_catalog(
    catalog_path: Path,
    dry_run: bool = False,
    overwrite: bool = True,
    profiles_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Load catalog YAML and import (or dry-run validate) all profiles."""
    if not catalog_path.is_file():
        raise FileNotFoundError(f"Nie znaleziono pliku katalogu: {catalog_path}")

    catalog_data = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(catalog_data, dict) or not isinstance(catalog_data.get("profiles"), list):
        raise ValueError("Katalog YAML musi zawierać klucz 'profiles' będący listą.")

    target_dir = (
        Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    ).resolve()
    logos_dir = _resolve_logos_dir(catalog_data, catalog_path)
    entries: List[Dict[str, Any]] = catalog_data["profiles"]

    registry = _load_registry(profiles_dir=target_dir)
    results: List[Dict[str, Any]] = []

    for entry in entries:
        if not isinstance(entry, dict):
            raise SpecProfileValidationError("Każdy wpis w 'profiles' musi być obiektem YAML.")

        if dry_run:
            results.append(_validate_entry_dry_run(entry, registry, logos_dir))
            continue

        payload = dict(entry)
        logo_name = payload.pop("logo", None)
        payload["overwrite"] = overwrite

        created = create_custom_profile(payload, profiles_dir=target_dir)
        pid = created["profile_id"]

        logo_attached = False
        if logo_name:
            logo_path = (logos_dir / str(logo_name)).resolve()
            if not logo_path.is_file():
                raise SpecProfileValidationError(f"Brak pliku logo '{logo_path}' dla profilu '{pid}'.")
            save_profile_logo(pid, logo_path.name, logo_path.read_bytes(), profiles_dir=target_dir)
            logo_attached = True

        results.append(
            {
                "profile_id": pid,
                "base_profile_id": entry.get("base_profile_id") or "digital.olv.16x9",
                "publisher_title": entry.get("publisher_title") or "",
                "publisher_aliases": entry.get("publisher_aliases") or [],
                "logo": logo_name if logo_attached else "",
                "status": "imported",
            }
        )

    if not dry_run:
        reload_registry(profiles_dir=target_dir)

    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Batch importer for EMEA Spec QA profiles.")
    parser.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to EMEA catalog YAML (default: backend/data/emea_catalog.yaml)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate catalog entries in memory without writing to disk.",
    )
    parser.add_argument(
        "--overwrite",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Overwrite existing profiles (default: True).",
    )
    parser.add_argument(
        "--profiles-dir",
        type=Path,
        default=None,
        help="Override target spec_profiles_dir.",
    )

    args = parser.parse_args(argv)
    try:
        results = import_catalog(
            catalog_path=args.catalog.resolve(),
            dry_run=args.dry_run,
            overwrite=args.overwrite,
            profiles_dir=args.profiles_dir,
        )
    except (FileNotFoundError, ValueError, SpecProfileError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    mode_label = "DRY-RUN" if args.dry_run else "IMPORTED"
    print(f"\n=== EMEA Spec Profiles ({mode_label}): {len(results)} profiles ===")
    for item in results:
        aliases_str = f" aliases={item['publisher_aliases']}" if item["publisher_aliases"] else ""
        logo_str = f" logo={item['logo']}" if item["logo"] else ""
        print(
            f"  - {item['profile_id']} (base={item['base_profile_id']}, "
            f"publisher={item['publisher_title']}{aliases_str}{logo_str}) -> {item['status']}"
        )
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
