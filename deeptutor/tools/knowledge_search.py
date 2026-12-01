"""Read-only Knowledge Center access for the chat agent.

The Knowledge Center owns libraries that are not necessarily attached to a
single conversation.  ``rag``/``kb_files`` are deliberately scoped to the
knowledge bases selected for a turn; this tool is the separate, always-available
surface for browsing and reading the libraries the signed-in user can see.

It exposes three actions:

``list``
    List libraries (no ``library``) or documents in one library.

``search``
    Semantic retrieval inside one library.  Results are raw passages with
    filename, page and chunk id so the model can cite the source.

``read``
    Read selected pages of one document.  Markdown exports carry explicit
    ``<!-- page N of M -->`` markers; PDFs are read with PyMuPDF.

The tool never writes, indexes, deletes or changes a library.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from functools import lru_cache
from pathlib import Path
import re
from typing import Any

from deeptutor.core.tool_protocol import (
    BaseTool,
    ToolDefinition,
    ToolParameter,
    ToolResult,
)

logger = logging.getLogger(__name__)

_ACTIONS = ("list", "search", "read")
_DEFAULT_TOP_K = 5
_MAX_TOP_K = 10
_MAX_RESULTS_CHARS = 16000
_MAX_READ_CHARS = 16000
_MAX_PAGES = 20
_PER_RESULT_CHARS = 4000
# Hybrid retrieval always returns its nearest top-k nodes, even for a query
# with no real match.  A small top-score floor lets ``search`` return an empty
# result (with a message) instead of presenting unrelated passages as evidence.
# This is intentionally a *top* score check: once one strong match exists, the
# lower-ranked neighbours remain useful context.
_MIN_TOP_SCORE = 0.02

_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s+of\s+(\d+)\s*-->", re.IGNORECASE)

_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}


class _ToolFailure(Exception):
    """A user-facing, structured failure from a Knowledge Center action."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _failure(
    action: str,
    code: str,
    message: str,
    *,
    library: str = "",
    **details: Any,
) -> ToolResult:
    payload = {
        "action": action,
        "error_code": code,
        "message": message,
        **({"library": library} if library else {}),
        **details,
    }
    return ToolResult(
        content=_json(payload),
        success=False,
        metadata={
            "action": action,
            "error_code": code,
            **({"library": library} if library else {}),
            **details,
        },
    )


def _catalog() -> list[dict[str, Any]]:
    from deeptutor.services.workspace.knowledge import knowledge_catalog

    return [row for row in knowledge_catalog() if isinstance(row, dict)]


def _find_library(rows: list[dict[str, Any]], reference: str) -> dict[str, Any]:
    reference = str(reference or "").strip()
    if not reference:
        raise _ToolFailure("library_required", "A library name is required.")
    by_id = [row for row in rows if str(row.get("id") or "") == reference]
    if by_id:
        return by_id[0]
    by_name = [row for row in rows if str(row.get("name") or "") == reference]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        raise _ToolFailure(
            "ambiguous_library",
            f"Several libraries are named '{reference}'. Pass the library id instead.",
            candidates=[
                {"id": row.get("id"), "name": row.get("name")} for row in by_name
            ],
        )
    raise _ToolFailure(
        "library_not_found",
        f"Library '{reference}' was not found or is not accessible.",
        available=[str(row.get("name") or "") for row in rows],
    )


def _resolve_library(row: dict[str, Any]):
    from deeptutor.services.workspace.knowledge import resolve_qualified

    try:
        return resolve_qualified(str(row.get("id") or ""))
    except Exception as exc:  # AccessError, workspace errors, damaged moves
        raise _ToolFailure(
            "library_not_accessible",
            f"Library '{row.get('name') or row.get('id')}' is not accessible.",
            detail=type(exc).__name__,
        ) from exc


def _manager(resource):
    from deeptutor.multi_user.knowledge_access import manager_for_resource

    return manager_for_resource(resource)


def _entry(manager, name: str) -> dict[str, Any]:
    entry = manager.get_kb_entry(name)
    if not isinstance(entry, dict):
        raise _ToolFailure(
            "library_not_ready",
            f"Library '{name}' has no readable configuration.",
        )
    return entry


def _document_root(resource, entry: dict[str, Any]) -> Path | None:
    from deeptutor.knowledge.manifest import document_root

    return document_root(resource.base_dir / resource.name, entry)


def _page_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(r"\d+", text)
    return int(match.group(0)) if match else None


def _first_page_marker(text: str) -> int | None:
    match = _PAGE_MARKER_RE.search(text or "")
    return int(match.group(1)) if match else None


@lru_cache(maxsize=256)
def _page_count_cached(path_str: str, mtime_ns: int, size: int) -> int | None:
    path = Path(path_str)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import pymupdf
        except Exception:
            return None
        try:
            with pymupdf.open(path) as document:
                return document.page_count
        except Exception:
            return None
    if suffix in _TEXT_SUFFIXES:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        matches = _PAGE_MARKER_RE.findall(text)
        if matches:
            return max(int(number) for number, _total in matches)
    return None


async def _page_count(path: Path) -> int | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return await asyncio.to_thread(
        _page_count_cached, str(path), stat.st_mtime_ns, stat.st_size
    )


@lru_cache(maxsize=16)
def _raw_text_cached(path_str: str, mtime_ns: int, size: int) -> str:
    return Path(path_str).read_text(encoding="utf-8", errors="replace")


def _page_from_snippet(path_str: str, snippet: str) -> int | None:
    """Find the page marker immediately before a retrieved chunk.

    Markdown exports keep ``<!-- page N of M -->`` markers in the raw file, but
    the retrieval result only carries the first 200 characters of a node.  When
    that prefix no longer contains its own marker, locate the prefix in the raw
    document and use the last marker before it.  PDFs and source-less connected
    libraries are left to their own page metadata.
    """
    path = Path(str(path_str or ""))
    if not snippet or path.suffix.lower() == ".pdf":
        return None
    try:
        stat = path.stat()
        text = _raw_text_cached(str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None
    index = text.find(snippet[:200])
    if index < 0:
        index = text.find(snippet[:80])
    if index < 0:
        return None
    matches = list(_PAGE_MARKER_RE.finditer(text, 0, index))
    return int(matches[-1].group(1)) if matches else None


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _split_text_pages(text: str) -> dict[int, str]:
    matches = list(_PAGE_MARKER_RE.finditer(text))
    if not matches:
        return {}
    pages: dict[int, str] = {}
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        pages[int(match.group(1))] = text[start:end].strip()
    return pages


def _safe_document_path(resource, entry: dict[str, Any], doc_id: str) -> Path | None:
    rel = str(doc_id or "").strip()
    if not rel or Path(rel).is_absolute():
        return None
    root = _document_root(resource, entry)
    if root is None or not root.is_dir():
        return None
    try:
        resolved_root = root.resolve()
        candidate = (root / rel).resolve()
    except OSError:
        return None
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        return None
    return candidate


def _normalise_pages(value: Any) -> list[int]:
    if value is None or value == "":
        return [1]
    if isinstance(value, (int, str)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise _ToolFailure("invalid_pages", "pages must be an array of page numbers.")
    pages: list[int] = []
    for raw in value:
        try:
            page = int(raw)
        except (TypeError, ValueError) as exc:
            raise _ToolFailure("invalid_pages", "pages must contain integers.") from exc
        if page < 1:
            raise _ToolFailure("invalid_pages", "Page numbers start at 1.")
        if page not in pages:
            pages.append(page)
    if not pages:
        return [1]
    if len(pages) > _MAX_PAGES:
        raise _ToolFailure(
            "too_many_pages",
            f"At most {_MAX_PAGES} pages can be read at once.",
        )
    return pages


def _normalise_top_k(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return _DEFAULT_TOP_K
    return max(1, min(number, _MAX_TOP_K))


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


class KnowledgeSearchTool(BaseTool):
    """List, search and read the user's Knowledge Center libraries."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="knowledge_search",
            description=(
                "Read-only access to the user's Knowledge Center libraries, "
                "including libraries not attached to this conversation. "
                "action=list lists libraries, or the documents in one library; "
                "action=search retrieves raw passages with filename/page/chunk id; "
                "action=read reads selected pages of one document. "
                "Use list first to discover library and doc ids. Never use this "
                "tool to write, delete, re-index or change a library."
            ),
            parameters=[
                ToolParameter(
                    name="action",
                    type="string",
                    required=False,
                    enum=list(_ACTIONS),
                    description="Operation to perform. Defaults to list, or search when query is present.",
                ),
                ToolParameter(
                    name="library",
                    type="string",
                    required=False,
                    description="Library name or library id. Required for search; optional for list/read.",
                ),
                ToolParameter(
                    name="query",
                    type="string",
                    required=False,
                    description="Natural-language query for action=search.",
                ),
                ToolParameter(
                    name="doc_id",
                    type="string",
                    required=False,
                    description="Document id (relative filename) from action=list; required for action=read.",
                ),
                ToolParameter(
                    name="pages",
                    type="array",
                    items={"type": "integer"},
                    required=False,
                    min_items=1,
                    max_items=_MAX_PAGES,
                    description="One-based pages for action=read. Defaults to [1].",
                ),
                ToolParameter(
                    name="top_k",
                    type="integer",
                    required=False,
                    minimum=1,
                    maximum=_MAX_TOP_K,
                    description=f"Passages for action=search (default {_DEFAULT_TOP_K}, max {_MAX_TOP_K}).",
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        action = str(kwargs.get("action") or "").strip().lower()
        library = str(kwargs.get("library") or "").strip()
        query = str(kwargs.get("query") or "").strip()
        if not action:
            action = "search" if query else "list"
        if action not in _ACTIONS:
            return _failure(
                action,
                "invalid_action",
                f"Unknown action '{action}'. Use one of: {', '.join(_ACTIONS)}.",
                library=library,
            )
        try:
            if action == "list":
                return await self._list(library)
            if action == "search":
                return await self._search(library, query, kwargs.get("top_k"))
            return await self._read(library, str(kwargs.get("doc_id") or "").strip(), kwargs.get("pages"))
        except _ToolFailure as exc:
            return _failure(action, exc.code, exc.message, library=library, **exc.details)
        except Exception:
            logger.exception("knowledge_search failed (action=%s, library=%s)", action, library)
            return _failure(
                action,
                "internal_error",
                "Knowledge Center lookup failed. Check the server log for details.",
                library=library,
            )

    async def _list(self, library: str) -> ToolResult:
        rows = await asyncio.to_thread(_catalog)
        if not library:
            libraries = [
                {
                    "library": row.get("name", ""),
                    "id": row.get("id", ""),
                    "provenance": row.get("provenance_label", ""),
                    "workspace_id": row.get("workspace_id", ""),
                }
                for row in rows
            ]
            return ToolResult(
                content=_json(
                    {
                        "action": "list",
                        "libraries": libraries,
                        "total": len(libraries),
                    }
                ),
                metadata={"action": "list", "total": len(libraries)},
            )

        row = _find_library(rows, library)
        resource = await asyncio.to_thread(_resolve_library, row)
        manager = _manager(resource)
        entry = _entry(manager, resource.name)

        from deeptutor.knowledge.manifest import build_manifest

        root = _document_root(resource, entry)
        if root is None or not root.is_dir():
            raise _ToolFailure(
                "library_unavailable",
                f"Library '{resource.name}' has no readable document folder.",
            )
        manifest = await asyncio.to_thread(
            build_manifest,
            name=resource.name,
            kb_dir=resource.base_dir / resource.name,
            entry=entry,
            limit=1000,
        )
        if manifest.unavailable:
            raise _ToolFailure(
                "library_unavailable",
                f"Library '{resource.name}' cannot be listed ({manifest.unavailable}).",
            )

        documents = []
        for document in manifest.documents:
            path = root / document.name
            pages = await _page_count(path)
            documents.append(
                {
                    "library": resource.name,
                    "doc_id": document.name,
                    "filename": document.name,
                    "pages": pages,
                    "size": document.size,
                    "indexed_at": entry.get("last_indexed_at") or "",
                    "status": entry.get("status") or manifest.status or "",
                }
            )
        payload = {
            "action": "list",
            "library": resource.name,
            "library_id": row.get("id", ""),
            "documents": documents,
            "total": manifest.total,
        }
        return ToolResult(
            content=_json(payload),
            metadata={
                "action": "list",
                "library": resource.name,
                "total": manifest.total,
            },
        )

    async def _search(self, library: str, query: str, top_k: Any) -> ToolResult:
        if not query:
            raise _ToolFailure("query_required", "action=search requires a non-empty query.")
        if not library:
            raise _ToolFailure("library_required", "action=search requires a library.")
        rows = await asyncio.to_thread(_catalog)
        row = _find_library(rows, library)
        resource = await asyncio.to_thread(_resolve_library, row)
        manager = _manager(resource)
        entry = _entry(manager, resource.name)
        if str(entry.get("status") or "").strip() not in {"", "ready"}:
            raise _ToolFailure(
                "library_not_ready",
                f"Library '{resource.name}' is not ready (status: {entry.get('status')}).",
            )

        from deeptutor.services.rag.service import RAGService

        service = RAGService(kb_base_dir=str(resource.base_dir))
        result = await service.search(
            query=query,
            kb_name=resource.name,
            rewrite=False,
            top_k=_normalise_top_k(top_k),
        )
        if result.get("error_type") or result.get("needs_reindex"):
            raise _ToolFailure(
                str(result.get("error_type") or "retrieval_failed"),
                str(
                    result.get("answer")
                    or result.get("content")
                    or "Knowledge Center retrieval failed."
                ),
            )

        raw_sources = result.get("sources") or []
        results: list[dict[str, Any]] = []
        citations: list[dict[str, Any]] = []
        used = 0
        truncated = False
        for source in raw_sources:
            if not isinstance(source, dict):
                continue
            raw_content = str(source.get("evidence_text") or source.get("content") or "")
            content, clipped = _clip(raw_content, _PER_RESULT_CHARS)
            remaining = _MAX_RESULTS_CHARS - used
            if remaining <= 0:
                truncated = True
                break
            if len(content) > remaining:
                content, _ = _clip(content, remaining)
                clipped = True
            page = _page_number(source.get("page")) or _first_page_marker(raw_content)
            if page is None:
                page = await asyncio.to_thread(
                    _page_from_snippet,
                    str(source.get("source") or ""),
                    raw_content,
                )
            filename = str(
                source.get("title")
                or Path(str(source.get("source") or "")).name
                or "unknown"
            )
            score = source.get("score")
            if isinstance(score, float) and not math.isfinite(score):
                score = None
            results.append(
                {
                    "content": content,
                    "filename": filename,
                    "doc_id": str(source.get("document_key") or filename),
                    "chunk_id": str(source.get("chunk_id") or ""),
                    "page": page,
                    "score": score,
                }
            )
            citations.append(
                {
                    "type": "knowledge_search",
                    "library": resource.name,
                    "title": filename,
                    "source": str(source.get("source") or ""),
                    "page": page,
                    "chunk_id": str(source.get("chunk_id") or ""),
                    "score": score,
                }
            )
            used += len(content)
            truncated = truncated or clipped

        numeric_scores = [
            result["score"]
            for result in results
            if isinstance(result.get("score"), (int, float))
        ]
        if numeric_scores and max(numeric_scores) < _MIN_TOP_SCORE:
            results = []
            citations = []

        if not results:
            return ToolResult(
                content=_json(
                    {
                        "action": "search",
                        "library": resource.name,
                        "query": query,
                        "results": [],
                        "total": 0,
                        "message": "No matching passages were found in this library.",
                    }
                ),
                metadata={
                    "action": "search",
                    "library": resource.name,
                    "query": query,
                    "total": 0,
                },
            )

        return ToolResult(
            content=_json(
                {
                    "action": "search",
                    "library": resource.name,
                    "query": query,
                    "results": results,
                    "total": len(results),
                    "truncated": truncated,
                }
            ),
            sources=citations,
            metadata={
                "action": "search",
                "library": resource.name,
                "query": query,
                "total": len(results),
            },
        )

    async def _read(self, library: str, doc_id: str, pages_value: Any) -> ToolResult:
        if not doc_id:
            raise _ToolFailure("doc_id_required", "action=read requires a doc_id.")
        pages = _normalise_pages(pages_value)

        if library:
            rows = await asyncio.to_thread(_catalog)
            row = _find_library(rows, library)
            resource = await asyncio.to_thread(_resolve_library, row)
            manager = _manager(resource)
            entry = _entry(manager, resource.name)
        else:
            rows = await asyncio.to_thread(_catalog)
            matches = []
            for candidate in rows:
                try:
                    resolved = await asyncio.to_thread(_resolve_library, candidate)
                    manager = _manager(resolved)
                    entry = _entry(manager, resolved.name)
                except _ToolFailure:
                    continue
                if _safe_document_path(resolved, entry, doc_id) is not None:
                    matches.append((candidate, resolved, manager, entry))
            if not matches:
                raise _ToolFailure(
                    "document_not_found",
                    f"Document '{doc_id}' was not found in any accessible library.",
                )
            if len(matches) > 1:
                raise _ToolFailure(
                    "ambiguous_document",
                    f"Document '{doc_id}' exists in several libraries. Pass the library name.",
                    candidates=[
                        {"library": resolved.name, "id": candidate.get("id", "")}
                        for candidate, resolved, _manager_obj, _entry_obj in matches
                    ],
                )
            row, resource, manager, entry = matches[0]

        if str(entry.get("status") or "").strip() not in {"", "ready"}:
            raise _ToolFailure(
                "library_not_ready",
                f"Library '{resource.name}' is not ready (status: {entry.get('status')}).",
            )

        path = _safe_document_path(resource, entry, doc_id)
        if path is None:
            raise _ToolFailure(
                "document_not_found",
                f"Document '{doc_id}' was not found in library '{resource.name}'.",
            )

        page_count = await _page_count(path)
        if page_count is None and pages != [1]:
            raise _ToolFailure(
                "page_structure_unavailable",
                f"Document '{doc_id}' has no page structure; read it without pages.",
            )
        if page_count is not None:
            too_high = [page for page in pages if page > page_count]
            if too_high:
                raise _ToolFailure(
                    "page_out_of_range",
                    f"Document '{doc_id}' has {page_count} pages; requested {too_high}.",
                    max_page=page_count,
                )

        if path.suffix.lower() == ".pdf":
            content = await asyncio.to_thread(_read_pdf_pages, path, pages)
        else:
            text = await asyncio.to_thread(_read_text, path)
            split = _split_text_pages(text)
            if split:
                content = "\n\n".join(
                    f"--- page {page} ---\n\n{split.get(page, '')}".rstrip()
                    for page in pages
                )
            else:
                content = text
        content, truncated = _clip(content, _MAX_READ_CHARS)
        payload = {
            "action": "read",
            "library": resource.name,
            "doc_id": doc_id,
            "pages": pages,
            "content": content,
            "truncated": truncated,
        }
        return ToolResult(
            content=_json(payload),
            metadata={
                "action": "read",
                "library": resource.name,
                "doc_id": doc_id,
                "pages": pages,
                "truncated": truncated,
            },
        )


def _read_pdf_pages(path: Path, pages: list[int]) -> str:
    import pymupdf

    parts: list[str] = []
    with pymupdf.open(path) as document:
        for page in pages:
            parts.append(f"--- page {page} ---\n\n{document.load_page(page - 1).get_text('text').strip()}")
    return "\n\n".join(parts)
