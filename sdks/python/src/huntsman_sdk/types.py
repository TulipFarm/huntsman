from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Metadata:
    title: str
    source_url: str
    status_code: int
    fetched_at: str
    engine: str
    html_tokens: int | None = None
    markdown_tokens: int | None = None
    description: str | None = None
    published_time: str | None = None
    published_date: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Metadata:
        return cls(
            title=str(raw.get("title", "")),
            source_url=str(raw.get("sourceURL", "")),
            status_code=int(raw.get("statusCode", 0)),
            fetched_at=str(raw.get("fetchedAt", "")),
            engine=str(raw.get("engine", "")),
            html_tokens=raw.get("htmlTokens"),
            markdown_tokens=raw.get("markdownTokens"),
            description=raw.get("description"),
            published_time=raw.get("publishedTime"),
            published_date=raw.get("publishedDate"),
        )


@dataclass(frozen=True)
class Document:
    markdown: str
    links: list[str]
    metadata: Metadata

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Document:
        return cls(
            markdown=str(raw.get("markdown", "")),
            links=list(raw.get("links") or []),
            metadata=Metadata.from_dict(raw.get("metadata") or {}),
        )


@dataclass(frozen=True)
class Job:
    id: str
    status: str
    cached: bool = False
    data: Document | None = None
    error: str | None = None
    crawl_id: str | None = None
    depth: int | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Job:
        data_raw = raw.get("data")
        return cls(
            id=str(raw["id"]),
            status=str(raw["status"]),
            cached=bool(raw.get("cached", False)),
            data=Document.from_dict(data_raw) if isinstance(data_raw, dict) else None,
            error=raw.get("error"),
            crawl_id=raw.get("crawlId"),
            depth=raw.get("depth"),
        )


@dataclass(frozen=True)
class ScrapeResult:
    status: str
    cached: bool = False
    id: str | None = None
    data: Document | None = None


@dataclass(frozen=True)
class BatchResult:
    jobs: list[Job] = field(default_factory=list)


@dataclass(frozen=True)
class CrawlStartResult:
    id: str


@dataclass(frozen=True)
class CrawlResult:
    id: str
    status: str
    total: int
    completed: int
    failed: int
    jobs: list[Job] = field(default_factory=list)
    next: int | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CrawlResult:
        return cls(
            id=str(raw["id"]),
            status=str(raw["status"]),
            total=int(raw.get("total", 0)),
            completed=int(raw.get("completed", 0)),
            failed=int(raw.get("failed", 0)),
            jobs=[Job.from_dict(j) for j in (raw.get("jobs") or [])],
            next=raw.get("next"),
        )


@dataclass(frozen=True)
class HealthResult:
    success: bool
