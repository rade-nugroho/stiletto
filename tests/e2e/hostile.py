"""Runs ./stiletto against nodes that misbehave on purpose. Each must give an error or the right answer, never a wrong
one, a crash or a hang."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STILETTO = os.path.join(ROOT, "stiletto")
CONTRACT = "0x" + "c0" * 20
# Returns slot 0.
CODE = "0x5f545f5260205ff3"
A, B = "0x" + "aa" * 32, "0x" + "bb" * 32


class Node:
    """A chain of one block. `self.canonical` is its hash; `rules` change single answers."""

    def __init__(self):
        self.canonical = A
        self.header = {}
        self.by_hash = True
        self.per_batch = None
        node = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if isinstance(body, list):
                    out = [node.answer(q) if node.per_batch is None or i < node.per_batch else
                           {"jsonrpc": "2.0", "id": q["id"], "error": {"code": 429, "message": "too fast"}} for i, q in enumerate(body)]
                else:
                    out = node.answer(body)
                out = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # This machine, in a spelling not recognised, so that the cache file is used.
        self.url = "http://localhost.:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, q):
        def ok(x):
            return {"jsonrpc": "2.0", "id": q["id"], "result": x}

        def error(code, text):
            return {"jsonrpc": "2.0", "id": q["id"], "error": {"code": code, "message": text}}

        method, params = q["method"], q["params"]
        if method == "eth_chainId":
            return ok("0x5")
        if method == "eth_getBlockByNumber":
            return ok({"number": "0x64", "hash": self.canonical, "parentHash": B, "timestamp": "0x1", "miner": "0x" + "00" * 20,
                       "gasLimit": "0x1c9c380", "gasUsed": "0x0", "baseFeePerGas": "0x1", "mixHash": "0x" + "00" * 32, "transactions": [], **self.header})
        if method == "eth_getTransactionReceipt":
            return ok({"blockNumber": "0x0", "transactionIndex": "0x0", "gasUsed": "0x0", "status": "0x1"})
        block = params[-1]
        if isinstance(block, dict):
            if not self.by_hash:
                return error(-32602, "invalid argument: expected a string")
            if block["blockHash"] != self.canonical:
                return error(-32000, "header for hash not found")
        if method == "eth_getCode":
            return ok(CODE if params[0] == CONTRACT else "0x")
        if method == "eth_getStorageAt":
            return ok("0x" + ("01" if self.canonical == A else "63").rjust(64, "0"))
        return ok("0x0")


def run(work, *args, limit=20):
    env = {"PATH": os.environ["PATH"], "HOME": work, "XDG_CACHE_HOME": work}
    p = subprocess.run([STILETTO, *args], capture_output=True, text=True, timeout=limit, env=env)
    assert p.returncode in (0, 1, 2), (args, p.returncode, p.stderr)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def main():
    work = tempfile.mkdtemp()
    node = Node()
    call = ("call", CONTRACT, "a()(uint256)", "--rpc", node.url)

    assert run(work, *call)[:2] == (0, '["1"]')

    # The second time comes from the cache file, or the checks below would prove nothing.
    real = node.answer
    node.answer = lambda q: real(q) if q["method"] in ("eth_chainId", "eth_getBlockByNumber") else {"jsonrpc": "2.0", "id": q["id"], "error": {"code": 1, "message": "no"}}
    assert run(work, *call)[:2] == (0, '["1"]')
    node.answer = real

    # The block is replaced between the header and the reads: an error, and nothing wrong is kept for block A.
    shutil.rmtree(os.path.join(work, "stiletto"))

    def reorganise(q):
        out = real(q)
        if q["method"] == "eth_getBlockByNumber" and node.canonical == A:
            node.canonical = B
        return out

    for by_hash in (True, False):
        node.canonical, node.by_hash, node.answer = A, by_hash, reorganise
        status, out, _ = run(work, *call)
        assert status == 2 and out == "", (by_hash, out)
        node.canonical, node.answer = A, real
        assert run(work, *call)[:2] == (0, '["1"]'), by_hash
        shutil.rmtree(os.path.join(work, "stiletto"))
    node.by_hash = True

    # Only part of each batch is answered.
    node.per_batch = 1
    assert run(work, *call, limit=60)[:2] == (0, '["1"]')
    node.per_batch = None

    for header in ({"excessBlobGas": "0xffffffffffffffff"}, {"timestamp": "0xffffffffffffffff"}, {"number": "0xffffffffffffffff"}, {"hash": None}, {"gasLimit": "x"}):
        node.header = header
        run(work, *call)
        run(work, "trace", "0x" + "11" * 32, "--rpc", node.url)
    node.header = {"number": "0x0"}
    assert run(work, "trace", "0x" + "11" * 32, "--rpc", node.url)[0] == 2
    node.header = {}

    # A caller without ether is helped, and that is said.
    status, out, err = run(work, "call", CONTRACT, "0x", "--value", "5ether", "--rpc", node.url)
    assert status == 0 and "does not own the ether" in err
    assert json.loads(run(work, "call", CONTRACT, "0x", "--value", "5ether", "--json", "--rpc", node.url)[1])["fundedCaller"]

    assert run(work, "call", CONTRACT, "0x01", "2", "--rpc", node.url)[0] == 2
    assert run(work, "node", "--block", "5")[0] == 2
    for path in ("/dev/zero", "/dev/stdin", work):
        assert run(work, "scan", path, limit=5)[0] == 2, path
    shutil.rmtree(work)
    print("hostile nodes: ok")


if __name__ == "__main__":
    sys.exit(main())
