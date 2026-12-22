"""Typed, snapshot-based lineage helpers for finalized workspace outputs.

New outputs store ``source_refs`` as a durable display and identity snapshot.  The
legacy ``source_ids`` field and the Node 4.2 ``parameters.source_lineage`` field
remain readable so older workspaces do not require destructive migration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .processing_artifacts import list_processing_results
from .workspace import load_workspace

_SUPPORTED_KINDS = {
    "processing_result",
    "fit_result",
    "workspace_output",
    "spectrum",
    "artifact",
}
_OPTIONAL_FIELDS = (
    "processing_variant_id",
    "source_spectrum_id",
    "original_display_name",
    "output_type",
)


def normalize_output_source_refs(
    source_refs: Iterable[dict[str, Any]] | None,
    *,
    require_display_name: bool = True,
) -> list[dict[str, str]]:
    """Validate and canonicalize typed source references.

    References are deduplicated by ``(kind, id)`` while preserving source order.
    A formal new Output must provide a display-name snapshot.  Compatibility
    readers may set ``require_display_name=False`` and enrich old refs later.
    """

    if source_refs is None:
        return []
    if isinstance(source_refs, (str, bytes, dict)):
        raise TypeError("source_refs 必須是由物件組成的序列。")

    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in source_refs:
        if not isinstance(raw, dict):
            raise TypeError("每一筆 source_ref 都必須是物件。")
        kind = str(raw.get("kind") or "").strip()
        reference_id = str(raw.get("id") or "").strip()
        display_name = str(raw.get("display_name") or "").strip()
        if kind not in _SUPPORTED_KINDS:
            raise ValueError(f"不支援的 Output 來源類型：{kind or '空白'}")
        if not reference_id:
            raise ValueError("Output source_ref 缺少 id。")
        if require_display_name and not display_name:
            raise ValueError("Output source_ref 缺少 display_name 快照。")

        identity = (kind, reference_id)
        if identity in seen:
            continue
        seen.add(identity)
        item = {
            "kind": kind,
            "id": reference_id,
            "display_name": display_name or reference_id,
        }
        for field in _OPTIONAL_FIELDS:
            value = str(raw.get(field) or "").strip()
            if value:
                item[field] = value
        normalized.append(item)
    return normalized


def processing_result_source_ref(entry: dict[str, Any]) -> dict[str, str]:
    """Build a formal source ref from one PlotSource entry."""

    required = (
        "processing_result_id",
        "processing_variant_id",
        "source_spectrum_id",
        "display_name",
    )
    missing = [field for field in required if not str(entry.get(field) or "").strip()]
    if missing:
        raise ValueError(f"處理結果來源缺少欄位：{missing}")
    ref = {
        "kind": "processing_result",
        "id": str(entry["processing_result_id"]),
        "display_name": str(entry["display_name"]),
        "processing_variant_id": str(entry["processing_variant_id"]),
        "source_spectrum_id": str(entry["source_spectrum_id"]),
    }
    original_name = str(entry.get("original_display_name") or "").strip()
    if original_name:
        ref["original_display_name"] = original_name
    return normalize_output_source_refs([ref])[0]


def workspace_output_source_ref(entry: dict[str, Any]) -> dict[str, str]:
    """Build a direct parent-Output ref for a derived finalized Output."""

    output_id = str(entry.get("output_id") or "").strip()
    display_name = str(entry.get("display_name") or "").strip()
    if not output_id or not display_name:
        raise ValueError("來源 Output 缺少 output_id 或 display_name。")
    ref = {
        "kind": "workspace_output",
        "id": output_id,
        "display_name": display_name,
    }
    output_type = str(entry.get("output_type") or "").strip()
    if output_type:
        ref["output_type"] = output_type
    return normalize_output_source_refs([ref])[0]


def _workspace_name_maps(
    workspace_path: str | Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    manifest = load_workspace(workspace_path)
    spectrum_names = {
        str(key): str(value.get("display_name") or key)
        for key, value in manifest.get("spectra", {}).items()
        if isinstance(value, dict)
    }
    output_names = {
        str(key): str(value.get("display_name") or key)
        for key, value in manifest.get("outputs", {}).items()
        if isinstance(value, dict)
    }
    try:
        result_names = {
            result.processing_result_id: result.processed_display_name
            for result in list_processing_results(workspace_path)
        }
    except Exception:
        result_names = {}
    fit_result_names = {}
    return spectrum_names, result_names, output_names, fit_result_names


def _enrich_refs(
    workspace_path: str | Path,
    refs: Iterable[dict[str, Any]],
) -> list[dict[str, str]]:
    (
        spectrum_names,
        result_names,
        output_names,
        fit_result_names,
    ) = _workspace_name_maps(workspace_path)
    normalized = normalize_output_source_refs(refs, require_display_name=False)
    enriched: list[dict[str, str]] = []
    for ref in normalized:
        item = dict(ref)
        if item["display_name"] == item["id"]:
            if item["kind"] == "processing_result":
                item["display_name"] = result_names.get(item["id"], item["id"])
            elif item["kind"] == "fit_result":
                item["display_name"] = fit_result_names.get(item["id"], item["id"])
            elif item["kind"] == "workspace_output":
                item["display_name"] = output_names.get(item["id"], item["id"])
            elif item["kind"] == "spectrum":
                item["display_name"] = spectrum_names.get(item["id"], item["id"])
        enriched.append(item)
    return enriched


def resolve_output_source_refs(
    workspace_path: str | Path,
    entry: dict[str, Any],
    *,
    metadata: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Resolve Output lineage using new-to-old compatibility fallbacks.

    Resolution order:
    1. formal ``source_refs`` in metadata or manifest entry;
    2. Node 4.2 ``parameters.source_lineage``;
    3. legacy untyped ``source_ids`` interpreted as Spectrum references.
    """

    metadata = metadata if isinstance(metadata, dict) else {}
    formal = metadata.get("source_refs")
    if not isinstance(formal, list) or not formal:
        formal = entry.get("source_refs")
    if isinstance(formal, list) and formal:
        return _enrich_refs(workspace_path, formal)

    parameters = metadata.get("parameters")
    lineage = parameters.get("source_lineage") if isinstance(parameters, dict) else None
    if isinstance(lineage, list) and lineage:
        return _enrich_refs(workspace_path, lineage)

    legacy_refs = [
        {"kind": "spectrum", "id": str(source_id)}
        for source_id in entry.get("source_ids", [])
        if str(source_id).strip()
    ]
    return _enrich_refs(workspace_path, legacy_refs)


def resolve_output_source_labels(
    workspace_path: str | Path,
    entry: dict[str, Any],
    *,
    metadata: dict[str, Any] | None = None,
) -> list[str]:
    """Return stable source display labels for tables and galleries."""

    return [
        ref["display_name"]
        for ref in resolve_output_source_refs(
            workspace_path,
            entry,
            metadata=metadata,
        )
    ]
