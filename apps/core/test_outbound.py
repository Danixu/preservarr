from unittest.mock import patch

from django import forms as django_forms
from django.test import SimpleTestCase, TestCase, override_settings

from apps.core.outbound import (
    ResponseTooLargeError,
    UnsafeURLError,
    open_url,
    read_limited,
    validate_host,
    validate_outbound_url,
)


class URLValidationTests(SimpleTestCase):
    def test_internal_services_are_allowed_by_default(self):
        self.assertEqual(
            validate_outbound_url("http://gluetun:8888/api"),
            "http://gluetun:8888/api",
        )
        self.assertEqual(
            validate_outbound_url("http://192.168.1.20:9696/"),
            "http://192.168.1.20:9696/",
        )
        self.assertEqual(
            validate_outbound_url("http://[::1]:8080/api"),
            "http://[::1]:8080/api",
        )

    def test_rejects_unsupported_schemes_and_malformed_urls(self):
        for value in (
            "",
            "gluetun:8888",
            "ftp://example.com/file",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://example.com:abc/",
            "http://example.com:0/",
            "http://exa mple.com/",
            "http://example.com\\@evil.test/",
        ):
            with self.subTest(value=value):
                with self.assertRaises(UnsafeURLError):
                    validate_outbound_url(value)

    def test_magnet_links_require_explicit_opt_in(self):
        magnet = "magnet:?xt=urn:btih:abc"
        with self.assertRaises(UnsafeURLError):
            validate_outbound_url(magnet)
        self.assertEqual(
            validate_outbound_url(magnet, allow_magnet=True), magnet
        )

    @override_settings(PRESERVARR_STRICT_OUTBOUND_URLS=True)
    def test_strict_mode_blocks_private_targets(self):
        with patch(
            "apps.core.outbound.socket.getaddrinfo",
            return_value=[
                (2, 1, 6, "", ("192.168.1.20", 9696)),
            ],
        ):
            with self.assertRaises(UnsafeURLError):
                validate_outbound_url("http://prowlarr:9696/api")

    @override_settings(PRESERVARR_STRICT_OUTBOUND_URLS=True)
    def test_strict_mode_allows_public_targets(self):
        with patch(
            "apps.core.outbound.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
        ):
            self.assertEqual(
                validate_outbound_url("https://example.com/"),
                "https://example.com/",
            )

    @override_settings(PRESERVARR_STRICT_OUTBOUND_URLS=True)
    def test_strict_mode_blocks_literal_loopback_without_dns(self):
        with self.assertRaises(UnsafeURLError):
            validate_outbound_url("http://127.0.0.1:8080/api")
        with self.assertRaises(UnsafeURLError):
            validate_outbound_url("http://localhost:8080/api")

    def test_host_validation_accepts_internal_names_and_rejects_urls(self):
        self.assertEqual(validate_host("gluetun"), "gluetun")
        self.assertEqual(validate_host("192.168.1.10"), "192.168.1.10")
        self.assertEqual(validate_host("::1"), "[::1]")
        with self.assertRaises(UnsafeURLError):
            validate_host("http://gluetun:8080/path")
        with self.assertRaises(UnsafeURLError):
            validate_host("glue\ntun")


class LimitedResponseTests(SimpleTestCase):
    def _response(self, data, content_length=None):
        class Response:
            headers = {}

            def __init__(self, payload):
                self.payload = payload
                self.position = 0

            def read(self, size=-1):
                if size is None or size < 0:
                    chunk = self.payload[self.position :]
                    self.position = len(self.payload)
                    return chunk
                chunk = self.payload[
                    self.position : self.position + size
                ]
                self.position += len(chunk)
                return chunk

        response = Response(data)
        if content_length is not None:
            response.headers = {"Content-Length": str(content_length)}
        return response

    def test_reads_small_response(self):
        self.assertEqual(read_limited(self._response(b"hello"), 10), b"hello")

    def test_rejects_declared_oversized_response(self):
        with self.assertRaises(ResponseTooLargeError):
            read_limited(self._response(b"hello", content_length=100), 10)

    def test_rejects_streamed_oversized_response(self):
        with self.assertRaises(ResponseTooLargeError):
            read_limited(self._response(b"x" * 100), 10)

    def test_supports_responses_without_size_argument(self):
        class Response:
            def read(self):
                return b"hello"

        self.assertEqual(read_limited(Response(), 10), b"hello")


class OpenURLTests(SimpleTestCase):
    def test_rejects_non_http_url_before_opening(self):
        with self.assertRaises(UnsafeURLError):
            open_url("file:///etc/passwd", timeout=1)


class FormURLValidationTests(TestCase):
    def test_prowlarr_import_accepts_internal_urls(self):
        from apps.indexers.forms import ProwlarrImportForm

        form = ProwlarrImportForm(
            {"base_url": "http://gluetun:8888", "api_key": "secret"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["base_url"], "http://gluetun:8888")

        bad = ProwlarrImportForm(
            {"base_url": "ftp://gluetun:8888", "api_key": "secret"}
        )
        self.assertFalse(bad.is_valid())

    def test_indexer_rejects_invalid_base_and_html_urls(self):
        from apps.indexers.forms import IndexerForm

        data = {
            "name": "Local Prowlarr",
            "protocol": "torrent",
            "implementation": "prowlarr",
            "base_url": "http://gluetun:9696",
            "api_key": "secret",
            "enabled": "on",
            "priority": 25,
        }
        form = IndexerForm(data)
        self.assertTrue(form.is_valid(), form.errors)

        bad = IndexerForm({**data, "name": "Bad", "base_url": "file:///tmp"})
        self.assertFalse(bad.is_valid())

        html_form = IndexerForm(
            {
                **data,
                "name": "HTML",
                "implementation": "html",
                "base_url": "http://gluetun:8080",
                "html_search_url": "/search?q={query}",
                "html_result_selector": ".result",
            }
        )
        self.assertTrue(html_form.is_valid(), html_form.errors)

        bad_html = IndexerForm(
            {
                **data,
                "name": "Bad HTML",
                "implementation": "html",
                "base_url": "",
                "html_search_url": "javascript:{query}",
                "html_result_selector": ".result",
            }
        )
        self.assertFalse(bad_html.is_valid())

    def test_download_client_host_accepts_service_names(self):
        from apps.downloadclients.forms import DownloadClientForm

        data = {
            "name": "qBittorrent",
            "implementation": "qbittorrent",
            "host": "gluetun",
            "port": 8080,
            "priority": 1,
        }
        form = DownloadClientForm(data)
        self.assertTrue(form.is_valid(), form.errors)

        bad = DownloadClientForm(
            {**data, "name": "Bad client", "host": "http://gluetun:8080"}
        )
        self.assertFalse(bad.is_valid())

    def test_webhook_form_rejects_non_http_urls(self):
        from apps.core.forms import WebhookForm

        data = {
            "name": "Local hook",
            "kind": "generic",
            "url": "http://gluetun:8888/hook",
            "min_level": "info",
            "enabled": "on",
        }
        form = WebhookForm(data)
        self.assertTrue(form.is_valid(), form.errors)

        bad = WebhookForm({**data, "name": "Bad hook", "url": "ftp://x/hook"})
        self.assertFalse(bad.is_valid())

    def test_app_setting_urls_are_validated(self):
        from apps.core.forms import AppSettingForm

        form = AppSettingForm()
        form.cleaned_data = {"romm_url": "ftp://romm:8080"}
        with self.assertRaises(django_forms.ValidationError):
            form.clean_romm_url()
        form.cleaned_data = {"url_base": "javascript:alert(1)"}
        with self.assertRaises(django_forms.ValidationError):
            form.clean_url_base()

    @override_settings(PRESERVARR_STRICT_OUTBOUND_URLS=True)
    def test_forms_enforce_strict_mode(self):
        from apps.indexers.forms import ProwlarrImportForm

        with patch(
            "apps.core.outbound.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("172.18.0.5", 8888))],
        ):
            form = ProwlarrImportForm(
                {"base_url": "http://gluetun:8888", "api_key": "secret"}
            )
            self.assertFalse(form.is_valid())
