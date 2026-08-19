from knowledge_worker.extractors import extract_input
from knowledge_worker.domain import SelectedInput
import knowledge_worker.extractors as extractors
from knowledge_worker.link_routing import (
    LinkKind,
    LinkReadResult,
    LinkResolution,
    classify_link,
)


def test_github_repository_subpath_is_normalized_without_losing_original_url() -> None:
    result = classify_link(
        "https://t.co/example",
        "https://github.com/OpenAI/Agents/issues/42?tab=readme",
    )

    assert result.original_url == "https://t.co/example"
    assert result.final_url == "https://github.com/OpenAI/Agents/issues/42?tab=readme"
    assert result.kind is LinkKind.GITHUB_REPOSITORY
    assert result.github_repo == "openai/agents"


def test_resolved_x_link_keeps_the_existing_content_route() -> None:
    result = classify_link(
        "https://t.co/post",
        "https://x.com/example/status/123",
    )

    assert result.kind is LinkKind.X
    assert result.github_repo is None


def test_resolved_wechat_article_keeps_the_existing_content_route() -> None:
    result = classify_link(
        "https://short.example/wechat",
        "https://mp.weixin.qq.com/s/article-token",
    )

    assert result.kind is LinkKind.WECHAT
    assert result.github_repo is None


def test_link_reader_exposes_limited_github_evidence_without_losing_route_metadata(tmp_path) -> None:
    class FakeLinkReader:
        def read(self, original_url: str) -> LinkReadResult:
            assert original_url == "https://github.com/OpenAI/Agents"
            return LinkReadResult(
                resolution=LinkResolution(
                    original_url=original_url,
                    final_url=original_url,
                    kind=LinkKind.GITHUB_REPOSITORY,
                    github_repo="openai/agents",
                ),
                text="用途：构建智能体应用\n技术栈：Python",
                content_type="github",
                title_hint="OpenAI Agents",
            )

    result = extract_input(
        SelectedInput(kind="link", value="https://github.com/OpenAI/Agents"),
        temp_dir=tmp_path,
        link_reader=FakeLinkReader(),
    )

    assert result.text == "用途：构建智能体应用\n技术栈：Python"
    assert result.content_type == "github"
    assert result.title_hint == "OpenAI Agents"
    assert result.link_kind is LinkKind.GITHUB_REPOSITORY


def test_default_link_reader_classifies_by_redirect_target_and_keeps_short_link(
    tmp_path, monkeypatch
) -> None:
    class Headers:
        def get_content_type(self) -> str:
            return "text/html"

    class Response:
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def geturl(self) -> str:
            return "https://github.com/OpenAI/Agents/issues/42"

        def read(self) -> bytes:
            return b"<html><head><title>Agents</title></head><body><p>Project</p></body></html>"

    monkeypatch.setattr(extractors, "urlopen", lambda *args, **kwargs: Response())
    result = extract_input(
        SelectedInput(kind="link", value="https://short.example/github"),
        temp_dir=tmp_path,
    )

    assert result.link_kind is LinkKind.GITHUB_REPOSITORY
    assert result.title_hint == "Agents"


def test_default_website_reader_limits_temporary_summary_evidence(tmp_path, monkeypatch) -> None:
    class Headers:
        def get_content_type(self) -> str:
            return "text/html"

    class Response:
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def geturl(self) -> str:
            return "https://example.com/article"

        def read(self) -> bytes:
            return ("<html><body><p>" + ("证据" * 10000) + "</p></body></html>").encode()

    monkeypatch.setattr(extractors, "urlopen", lambda *args, **kwargs: Response())
    result = extract_input(
        SelectedInput(kind="link", value="https://example.com/article"),
        temp_dir=tmp_path,
    )

    assert result.link_kind is LinkKind.WEBSITE
    assert len(result.text) <= 12000


def test_default_github_reader_combines_metadata_and_readme_as_project_evidence(
    tmp_path, monkeypatch
) -> None:
    class Headers:
        def __init__(self, content_type: str) -> None:
            self.content_type = content_type

        def get_content_type(self) -> str:
            return self.content_type

    class Response:
        def __init__(self, final_url: str, content_type: str, payload: bytes) -> None:
            self._final_url = final_url
            self.headers = Headers(content_type)
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def geturl(self) -> str:
            return self._final_url

        def read(self) -> bytes:
            return self._payload

    responses = iter(
        [
            Response(
                "https://github.com/OpenAI/Agents/issues/42",
                "text/html",
                b"<html><head><title>Agents</title></head><body><p>repository page</p></body></html>",
            ),
            Response(
                "https://api.github.com/repos/openai/agents",
                "application/json",
                b'{"full_name":"OpenAI/Agents","description":"Build agent apps","language":"Python","default_branch":"main"}',
            ),
            Response(
                "https://raw.githubusercontent.com/openai/agents/main/README.md",
                "text/plain",
                b"# Agents\nREADME evidence",
            ),
        ]
    )
    requested_urls: list[str] = []

    def fake_urlopen(request, **kwargs):
        requested_urls.append(request if isinstance(request, str) else request.full_url)
        return next(responses)

    monkeypatch.setattr(extractors, "urlopen", fake_urlopen)
    result = extract_input(
        SelectedInput(
            kind="link",
            value="https://github.com/OpenAI/Agents/issues/42?tab=readme",
        ),
        temp_dir=tmp_path,
    )

    assert result.content_type == "github"
    assert result.link_kind is LinkKind.GITHUB_REPOSITORY
    assert result.title_hint == "OpenAI/Agents"
    assert "Build agent apps" in result.text
    assert "Python" in result.text
    assert "README evidence" in result.text
    assert requested_urls[1:] == [
        "https://api.github.com/repos/openai/agents",
        "https://raw.githubusercontent.com/openai/agents/main/README.md",
    ]


def test_default_website_reader_includes_meta_description_in_summary_evidence(
    tmp_path, monkeypatch
) -> None:
    class Headers:
        def get_content_type(self) -> str:
            return "text/html"

    class Response:
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def geturl(self) -> str:
            return "https://example.com/tools"

        def read(self) -> bytes:
            return (
                '<html><head><title>工具站</title>'
                '<meta name="description" content="面向开发者的自动化工具集合">'
                '</head><body><p>提供工作流工具。</p></body></html>'
            ).encode()

    monkeypatch.setattr(extractors, "urlopen", lambda *args, **kwargs: Response())
    result = extract_input(
        SelectedInput(kind="link", value="https://example.com/tools"),
        temp_dir=tmp_path,
    )

    assert result.title_hint == "工具站"
    assert "面向开发者的自动化工具集合" in result.text
    assert "提供工作流工具。" in result.text
