"""A node that fails on purpose: forwards to the URL in argv[1] on port argv[2], but refuses storage reads while the
file argv[3] exists."""
import http.server
import json
import os
import sys
import urllib.request


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        if os.path.exists(sys.argv[3]) and b"eth_getStorageAt" in body:
            out = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "out of order"}}).encode()
        else:
            out = urllib.request.urlopen(urllib.request.Request(sys.argv[1], body, {"content-type": "application/json"})).read()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()
