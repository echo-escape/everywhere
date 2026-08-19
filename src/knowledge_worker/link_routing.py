"""Domain contracts for classifying resolved source links."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit


class LinkKind(StrEnum):
    X = "x"
    WECHAT = "wechat"
    GITHUB_REPOSITORY = "github_repository"
    WEBSITE = "website"


@dataclass(frozen=True, slots=True)
class LinkResolution:
    """The original link and the resolved target used for source routing."""

    original_url: str
    final_url: str
    kind: LinkKind
    github_repo: str | None = None


@dataclass(frozen=True, slots=True)
class LinkReadResult:
    """Finite evidence returned by a link reader for one resolved link."""

    resolution: LinkResolution
    text: str
    content_type: str
    title_hint: str | None = None


def classify_link(original_url: str, final_url: str) -> LinkResolution:
    """Classify a resolved URL while retaining the user's original URL."""
    original = original_url.strip()
    final = final_url.strip()
    parsed = urlsplit(final)
    path_parts = [part for part in parsed.path.split("/") if part]
    host = (parsed.hostname or "").casefold().rstrip(".")

    if host in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
        return LinkResolution(
            original_url=original,
            final_url=final,
            kind=LinkKind.X,
        )

    if host in {"mp.weixin.qq.com", "weixin.qq.com", "www.weixin.qq.com"}:
        return LinkResolution(
            original_url=original,
            final_url=final,
            kind=LinkKind.WECHAT,
        )

    if host in {"github.com", "www.github.com"} and len(path_parts) >= 2:
        return LinkResolution(
            original_url=original,
            final_url=final,
            kind=LinkKind.GITHUB_REPOSITORY,
            github_repo=f"{path_parts[0].casefold()}/{path_parts[1].casefold()}",
        )

    return LinkResolution(
        original_url=original,
        final_url=final,
        kind=LinkKind.WEBSITE,
    )
