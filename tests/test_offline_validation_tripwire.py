"""Automated network tripwire regression for offline validation and isolated --refresh-sources behavior."""

from __future__ import annotations

import argparse
import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest

from app.cli import handle_demo, handle_validate
from app.export.exporter import validate_exported_package


@pytest.fixture
def valid_demo_package(tmp_path: Path) -> Path:
    """Generate a complete valid demo package."""
    demo_dir = tmp_path / "demo_out"
    args = argparse.Namespace(output_dir=str(demo_dir), json=True)
    code = handle_demo(args)
    assert code == 0
    subdirs = [d for d in demo_dir.iterdir() if d.is_dir()]
    assert len(subdirs) == 1
    return subdirs[0]


def test_validation_network_tripwire_zero_socket_access(valid_demo_package: Path):
    """1. Prove normal package validation completes offline without network access when sockets are blocked."""

    def block_socket(*args, **kwargs):
        raise RuntimeError("TRIPWIRE: Socket connection attempted during offline validation!")

    with patch.object(socket.socket, "connect", side_effect=block_socket):
        is_valid, issues = validate_exported_package(valid_demo_package)
        assert is_valid, f"Validation failed: {issues}"


def test_default_validate_never_invokes_refresh_sources(valid_demo_package: Path):
    """2. Prove that standard CLI validate never invokes refresh_package_sources or network calls."""
    args = argparse.Namespace(path=str(valid_demo_package), json=True, refresh_sources=False)

    with patch("app.export.exporter.refresh_package_sources") as mock_refresh:
        code = handle_validate(args)
        assert code == 0
        mock_refresh.assert_not_called()


def test_refresh_sources_flag_executes_isolated_http_refresh(valid_demo_package: Path):
    """3. Prove --refresh-sources writes source_refresh_report.json while keeping research.json immutable."""
    res_file = valid_demo_package / "research.json"
    res_data = json.loads(res_file.read_text(encoding="utf-8"))
    existing_doc_id = (
        res_data["source_documents"][0]["id"] if res_data.get("source_documents") else "doc_1"
    )
    res_data["source_documents"] = [
        {
            "id": existing_doc_id,
            "url": "https://nature.com/articles/d41586-026-00999",
            "resolved_url": "https://nature.com/articles/d41586-026-00999",
            "title": "Sample Nature Article",
            "author": "Sample Author",
            "published_date": "2026-01-01",
            "fetched_at": "2026-01-01T00:00:00Z",
            "http_status": 200,
            "raw_text": "Sample text",
            "content_hash": "a" * 64,
            "provenance": {"provider": "searxng", "query": "test"},
        }
    ]
    orig_content = json.dumps(res_data, indent=2)
    res_file.write_text(orig_content, encoding="utf-8")

    args = argparse.Namespace(path=str(valid_demo_package), json=True, refresh_sources=True)

    class MockResponse:
        status_code = 200
        url = "https://nature.com/articles/d41586-026-00999"
        content = b"refreshed_content_data"
        headers = {}

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url):
            return MockResponse()

    # Mock DNS resolution for nature.com to a public IP
    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
    with (
        patch("socket.getaddrinfo", return_value=public_dns),
        patch("httpx.Client", side_effect=MockClient),
    ):
        code = handle_validate(args)
        assert code == 0

    # Verify research.json was NOT mutated (package immutability)
    assert res_file.read_text(encoding="utf-8") == orig_content

    # Verify source_refresh_report.json sidecar was created
    report_file = valid_demo_package / "source_refresh_report.json"
    assert report_file.exists()
    report_data = json.loads(report_file.read_text(encoding="utf-8"))
    assert report_data["refreshed_count"] == 1
    doc_report = report_data["documents"][0]
    assert doc_report["http_status"] == 200
    assert doc_report["success"] is True
    assert len(doc_report["content_hash"]) == 64


def test_refresh_sources_blocks_ssrf_and_invalid_schemes(tmp_path: Path):
    """4. Verify that SSRF targets (127.0.0.1, 169.254.169.254) and file:// schemes are strictly rejected."""
    from app.export.exporter import refresh_package_sources

    pkg_dir = tmp_path / "ssrf_pkg"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    research_data = {
        "source_documents": [
            {"id": "doc_file", "url": "file:///etc/passwd"},
            {"id": "doc_loopback", "url": "http://127.0.0.1/admin"},
            {"id": "doc_linklocal", "url": "http://169.254.169.254/latest/meta-data/"},
        ]
    }
    (pkg_dir / "research.json").write_text(json.dumps(research_data))

    loopback_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
    linklocal_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]

    def mock_dns(host, port, *args, **kwargs):
        if "127.0.0.1" in host or "admin" in host:
            return loopback_dns
        return linklocal_dns

    with patch("socket.getaddrinfo", side_effect=mock_dns):
        result = refresh_package_sources(pkg_dir)

    assert result["refreshed_count"] == 3
    docs = result["documents"]
    for d in docs:
        assert d["success"] is False
        assert any(err in d["error"] for err in ("ERR_INVALID_SCHEME", "ERR_SSRF_BLOCKED"))
