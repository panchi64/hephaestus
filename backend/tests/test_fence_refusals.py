"""How a refusal by the VM's fence is classified."""

from __future__ import annotations

import pytest

from services.sandbox.refusals import denied_host, is_egress_denied, vm_refusal

PIP_TUNNEL = (
    "ProxyError('Cannot connect to proxy.', OSError('Tunnel connection failed: 403 Forbidden')): "
    "HTTPSConnectionPool(host='files.example.org', port=443)"
)
CURL_TUNNEL = "curl: (56) CONNECT tunnel failed, response 403\ncurl: https://api.example.net/v1"
DNS_FAILURE = "curl: (6) Could not resolve host: registry.example.io"
NO_HOST = "Temporary failure in name resolution"


class TestVMRefusals:
    def test_a_name_the_vm_could_not_resolve_is_the_host_it_refused(self):
        refusal = vm_refusal(ok=False, stdout="", stderr=DNS_FAILURE)
        assert refusal is not None
        assert refusal.denied_host == "registry.example.io"
        assert "code_request_egress" in refusal.note

    def test_a_refused_https_tunnel_names_the_host_the_client_was_reaching(self):
        pip = vm_refusal(ok=False, stdout="", stderr=PIP_TUNNEL)
        curl = vm_refusal(ok=False, stdout="", stderr=CURL_TUNNEL)
        assert pip is not None and pip.denied_host == "files.example.org"
        assert curl is not None and curl.denied_host == "api.example.net"

    def test_a_failure_that_names_no_host_still_points_at_the_egress_request(self):
        refusal = vm_refusal(ok=False, stdout="", stderr=NO_HOST)
        assert refusal is not None
        assert refusal.denied_host is None and "code_request_egress" in refusal.note

    def test_a_command_that_succeeded_gets_no_note_for_text_it_printed(self):
        assert vm_refusal(ok=True, stdout="", stderr=DNS_FAILURE) is None

    def test_a_read_only_project_is_reported(self):
        refusal = vm_refusal(ok=False, stdout="", stderr="touch: Read-only file system")
        assert refusal is not None and "read-only" in refusal.note

    @pytest.mark.parametrize(
        "stderr",
        [
            "Traceback (most recent call last):\nFileNotFoundError: [Errno 2] No such file: 'x'",
            "ModuleNotFoundError: No module named 'numpy'",
        ],
    )
    def test_an_ordinary_failure_is_not_a_refusal(self, stderr: str):
        assert vm_refusal(ok=False, stdout="", stderr=stderr) is None
        assert not is_egress_denied(stderr)

    def test_the_denied_host_needs_a_resolution_failure_to_name_it(self):
        assert denied_host("curl: (7) Failed to connect to example.com port 443") is None
        assert denied_host(DNS_FAILURE) == "registry.example.io"
