"""mitmproxy addon: record what the Riot/League clients send, with credentials redacted.

Record origins and selected diagnostic fields only. Treat logs as private.
The log file is
created with mode 0600. TLS failures are recorded too: a host the client refuses to talk
through the proxy is pinned or uses its own trust store. Later connections to such a host
are passed through untouched, so pinned services (login, chat) keep working; they are
logged as passthrough. DNS lookups and non-HTTP TCP connections (endpoints only, never
their contents) are recorded as well, for the transparent (WireGuard) mode.

    mitmdump -s scripts/telemetry_audit_addon.py
"""
import json
import os
import sys
import time

from mitmproxy import dns, http, tcp, tls

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audit_scrub import body_of, header, safe_headers, safe_method, safe_url  # noqa: E402


class TelemetryAudit:
    def __init__(self):
        path = os.environ.get("LEAGUE_AUDIT_LOG", "telemetry-audit.jsonl")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.log = os.fdopen(fd, "a", buffering=1)
        self.pinned = set()

    def write(self, record):
        self.log.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def response(self, flow: http.HTTPFlow):
        request = flow.request
        self.write({
            "time": time.strftime("%H:%M:%S", time.localtime(request.timestamp_start)),
            "method": safe_method(request.method),
            "url": safe_url(request.pretty_url),
            "request_headers": safe_headers(request.headers),
            "request_body": body_of(request.raw_content),
            "status": flow.response.status_code if flow.response else None,
            "response_type": header("content-type", flow.response.headers.get("content-type", "")) if flow.response else None,
            "response_bytes": len(flow.response.raw_content or b"") if flow.response else None,
        })

    def error(self, flow: http.HTTPFlow):
        self.write({"time": time.strftime("%H:%M:%S"), "url": safe_url(flow.request.pretty_url),
                    "error": "request failed"})

    @staticmethod
    def server_name(context):
        return context.server.sni or "%s:%s" % tuple(context.server.address or ("?", "?"))

    def tls_clienthello(self, data: tls.ClientHelloData):
        name = data.client_hello.sni or self.server_name(data.context)
        if name in self.pinned:
            data.ignore_connection = True
            self.write({"time": time.strftime("%H:%M:%S"), "passthrough": name})

    def tls_failed_client(self, data: tls.TlsData):
        # The client rejected our certificate: pinned, or its own CA bundle.
        name = self.server_name(data.context)
        self.pinned.add(name)
        self.write({"time": time.strftime("%H:%M:%S"), "tls_rejected_by_client": name,
                    "error": "TLS failure"})

    def dns_request(self, flow: dns.DNSFlow):
        self.write({"time": time.strftime("%H:%M:%S"),
                    "dns": [str(q.name) for q in flow.request.questions]})

    def tcp_start(self, flow: tcp.TCPFlow):
        # Non-HTTP TCP (chat, game services): where it goes, never what it says.
        server = flow.server_conn
        self.write({"time": time.strftime("%H:%M:%S"),
                    "tcp": server.sni or "%s:%s" % tuple(server.address or ("?", "?"))})


addons = [TelemetryAudit()]
