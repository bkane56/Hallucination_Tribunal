"""Centralized citation and claim-ID validation (Phase D / R20-04).

Valid citations must be present in the run catalog (when provided) and in the
agent-authorized evidence set. Catalog membership alone is never sufficient.
Invalid IDs are stripped/flagged; claim IDs are never silently remapped.
"""

from __future__ import annotations

from typing import Any

from hallucination_tribunal.constants.tribunal import (
    CANONICAL_OBJECTION_TYPES,
    WARNING_DUPLICATE_CITATION,
    WARNING_DUPLICATE_OBJECTION,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
    WARNING_MALFORMED_CHUNK_ID,
    WARNING_MALFORMED_CLAIM_ID,
    WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
    WARNING_PROSECUTOR_MALFORMED_OBJECTION,
    WARNING_UNAUTHORIZED_CHUNK_ID,
    WARNING_UNKNOWN_CHUNK_ID,
    WARNING_UNKNOWN_CLAIM_ID,
)
from hallucination_tribunal.models.domain import (
    EvidenceCatalog,
    ProsecutorObjection,
    ValidationWarning,
)


def authorized_chunk_ids_from_sources(sources: list[Any]) -> set[str]:
    """Collect chunk IDs from RetrievedSource-like objects."""
    return {src.chunk_id for src in sources if getattr(src, "chunk_id", None)}


def validate_claim_id(
    claim_id: Any,
    *,
    known_claim_ids: set[str],
    warnings: list[ValidationWarning] | None = None,
    context: str = "entry",
) -> str | None:
    """Return claim_id when known; otherwise None with a warning (no remap)."""
    if claim_id is None or (isinstance(claim_id, str) and not claim_id.strip()):
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_MALFORMED_CLAIM_ID,
                    message=f"Dropped {context} with missing/blank claim_id",
                )
            )
        return None
    if not isinstance(claim_id, str):
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_MALFORMED_CLAIM_ID,
                    message=(
                        f"Dropped {context} with malformed claim_id "
                        f"type={type(claim_id).__name__}"
                    ),
                )
            )
        return None
    if claim_id not in known_claim_ids:
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_UNKNOWN_CLAIM_ID,
                    message=f"Dropped {context} with unknown claim_id={claim_id!r}",
                    claim_id=claim_id,
                )
            )
        return None
    return claim_id


def validate_citation_ids(
    raw_ids: Any,
    *,
    authorized_chunk_ids: set[str],
    catalog_chunk_ids: set[str] | None = None,
    catalog: EvidenceCatalog | None = None,
    document_ids: set[str] | list[str] | None = None,
    claim_id: str | None = None,
    field_name: str = "citations",
    warnings: list[ValidationWarning] | None = None,
    require_catalog_membership: bool = False,
) -> list[str]:
    """Validate and filter citation chunk IDs for one agent emission.

    Rules:
    - Malformed entries are dropped (MALFORMED_CHUNK_ID).
    - IDs not in the agent-authorized set are dropped.
      * If also in the catalog -> UNAUTHORIZED_CHUNK_ID (wrong agent set).
      * Otherwise -> UNKNOWN_CHUNK_ID (invented / absent).
    - When a catalog is provided, IDs must also exist in the catalog.
    - When ``require_catalog_membership`` is True (independent path), a missing
      catalog set falls back to the authorized set so catalog membership is
      never silently skipped (V1 callers leave this False).
    - Optional document_ids scope check against catalog item document_id.
    - Duplicates keep the first occurrence (DUPLICATE_CITATION).
    """
    collected_warnings: list[ValidationWarning] = []
    if raw_ids is None:
        return []
    if not isinstance(raw_ids, list):
        collected_warnings.append(
            ValidationWarning(
                code=WARNING_PROSECUTOR_MALFORMED_OBJECTION
                if field_name == "contradicted_by_sources"
                else WARNING_MALFORMED_CHUNK_ID,
                message=f"{field_name} was not a list; coerced to []",
                claim_id=claim_id,
            )
        )
        if warnings is not None:
            warnings.extend(collected_warnings)
        return []

    # None = unrestricted; empty list = explicitly empty authorized set.
    if document_ids is None:
        allowed_docs = None
    else:
        allowed_docs = set(document_ids)
    catalog_ids = set(catalog_chunk_ids) if catalog_chunk_ids is not None else None
    if catalog is not None and catalog_ids is None:
        catalog_ids = set(catalog.items.keys())
    if require_catalog_membership and catalog_ids is None:
        # Independent callers must not bypass membership: constrain to authorized.
        catalog_ids = set(authorized_chunk_ids)

    valid: list[str] = []
    seen: set[str] = set()
    for entry in raw_ids:
        if not isinstance(entry, str) or not entry.strip():
            collected_warnings.append(
                ValidationWarning(
                    code=WARNING_MALFORMED_CHUNK_ID,
                    message=f"Dropped malformed {field_name} entry",
                    claim_id=claim_id,
                    chunk_id=str(entry) if entry is not None else None,
                )
            )
            continue
        chunk_id = entry.strip()

        if chunk_id in seen:
            collected_warnings.append(
                ValidationWarning(
                    code=WARNING_DUPLICATE_CITATION,
                    message=f"Dropped duplicate {field_name} entry {chunk_id!r}",
                    claim_id=claim_id,
                    chunk_id=chunk_id,
                )
            )
            continue

        in_authorized = chunk_id in authorized_chunk_ids
        in_catalog = catalog_ids is None or chunk_id in catalog_ids

        if not in_authorized:
            if catalog_ids is not None and chunk_id in catalog_ids:
                code = WARNING_UNAUTHORIZED_CHUNK_ID
                message = (
                    f"Dropped {field_name} entry {chunk_id!r}: present in catalog "
                    "but not authorized for this agent"
                )
            else:
                code = WARNING_UNKNOWN_CHUNK_ID
                message = (
                    f"Dropped {field_name} entry not present in authorized "
                    f"evidence: {chunk_id!r}"
                )
            collected_warnings.append(
                ValidationWarning(
                    code=code,
                    message=message,
                    claim_id=claim_id,
                    chunk_id=chunk_id,
                )
            )
            continue

        if not in_catalog:
            collected_warnings.append(
                ValidationWarning(
                    code=WARNING_UNKNOWN_CHUNK_ID,
                    message=(
                        f"Dropped {field_name} entry {chunk_id!r}: not present in "
                        "evidence catalog"
                    ),
                    claim_id=claim_id,
                    chunk_id=chunk_id,
                )
            )
            continue

        if catalog is not None and allowed_docs is not None:
            item = catalog.items.get(chunk_id)
            if item is not None and item.document_id not in allowed_docs:
                collected_warnings.append(
                    ValidationWarning(
                        code=WARNING_DOCUMENT_SCOPE_VIOLATION,
                        message=(
                            f"Dropped {field_name} entry {chunk_id!r}: document "
                            f"{item.document_id} outside authorized document_ids"
                        ),
                        claim_id=claim_id,
                        chunk_id=chunk_id,
                    )
                )
                continue

        seen.add(chunk_id)
        valid.append(chunk_id)

    if warnings is not None:
        warnings.extend(collected_warnings)
    return valid


def validate_prosecutor_objections(
    raw_objections: Any,
    *,
    known_claim_ids: set[str],
    authorized_chunk_ids: set[str],
    catalog_chunk_ids: set[str] | None = None,
    catalog: EvidenceCatalog | None = None,
    document_ids: set[str] | list[str] | None = None,
    warnings: list[ValidationWarning] | None = None,
    objection_factory: Any = None,
    require_catalog_membership: bool = False,
) -> list[ProsecutorObjection]:
    """Validate Prosecutor objections: claim IDs + agent-authorized citations.

    Only an explicit list is accepted. ``None``, missing payloads, and non-list
    values are malformed. An empty list is valid and means zero objections.
    Missing or blank ``objection_type`` is rejected; it is never defaulted.
    """
    if raw_objections is None:
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                    message="Prosecutor objections field was missing or null",
                )
            )
        return []
    if isinstance(raw_objections, str):
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                    message=(
                        "Prosecutor objections payload was a string rather than "
                        "a list"
                    ),
                )
            )
        return []
    if not isinstance(raw_objections, list):
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                    message=(
                        "Prosecutor objections payload was not a list "
                        f"(type={type(raw_objections).__name__})"
                    ),
                )
            )
        return []

    from uuid import uuid4

    from hallucination_tribunal.constants.tribunal import (
        WARNING_PROSECUTOR_ALL_OBJECTIONS_REJECTED,
    )
    from hallucination_tribunal.models.domain import ProsecutorObjection as PO

    factory = objection_factory or PO.model_validate
    seen_claims: set[str] = set()
    objections: list[ProsecutorObjection] = []
    rejected_entries = 0

    for item in raw_objections:
        if not isinstance(item, dict):
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                        message="Skipped non-object prosecutor objection entry",
                    )
                )
            continue

        claim_id = validate_claim_id(
            item.get("claim_id"),
            known_claim_ids=known_claim_ids,
            warnings=warnings,
            context="objection",
        )
        if claim_id is None:
            rejected_entries += 1
            continue

        if claim_id in seen_claims:
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_DUPLICATE_OBJECTION,
                        message=(
                            f"Duplicate objection for claim_id={claim_id}; keeping first"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue

        filtered_sources = validate_citation_ids(
            item.get("contradicted_by_sources"),
            authorized_chunk_ids=authorized_chunk_ids,
            catalog_chunk_ids=catalog_chunk_ids,
            catalog=catalog,
            document_ids=document_ids,
            claim_id=claim_id,
            field_name="contradicted_by_sources",
            warnings=warnings,
            require_catalog_membership=require_catalog_membership,
        )

        if "objection_type" not in item:
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
                        message=(
                            "Rejected objection with missing objection_type; "
                            "type is never defaulted"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue

        objection_type = item.get("objection_type")
        if not isinstance(objection_type, str):
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
                        message=(
                            "Rejected objection with non-string objection_type "
                            f"type={type(objection_type).__name__}"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue
        normalized_type = objection_type.strip().lower()
        if not normalized_type:
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
                        message="Rejected objection with blank objection_type",
                        claim_id=claim_id,
                    )
                )
            continue
        if normalized_type not in CANONICAL_OBJECTION_TYPES:
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
                        message=(
                            "Rejected objection with invalid objection_type="
                            f"{objection_type!r}"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue

        try:
            objections.append(
                factory(
                    {
                        "objection_id": str(uuid4()),
                        "claim_id": claim_id,
                        "objection_type": normalized_type,
                        "explanation": item.get("explanation", ""),
                        "missing_evidence": item.get("missing_evidence"),
                        "contradicted_by_sources": filtered_sources,
                    }
                )
            )
        except Exception as exc:  # noqa: BLE001 - reject malformed entries safely
            rejected_entries += 1
            if warnings is not None:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                        message=(
                            "Rejected malformed prosecutor objection entry: "
                            f"{type(exc).__name__}"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue
        # Only mark the claim as seen after a valid objection is retained.
        seen_claims.add(claim_id)

    if raw_objections and not objections and rejected_entries > 0 and warnings is not None:
        warnings.append(
            ValidationWarning(
                code=WARNING_PROSECUTOR_ALL_OBJECTIONS_REJECTED,
                message=(
                    "Prosecutor returned objection entries but none were valid; "
                    "empty retained list is not a successful zero-objection outcome"
                ),
            )
        )
    return objections
