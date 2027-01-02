"""Asks anvil and `stiletto node --empty` the same questions after the same transactions: state overrides, block
overrides, the state at earlier blocks, signatures, and state dumps. Needs anvil, cast, solc and ./stiletto."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18745
ANVIL, OURS, NEW = (f"http://127.0.0.1:{PORT + i}" for i in range(3))
ME, OTHER = "0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266", "0x70997970c51812dc3a010c7d01b50e0d17dc79c8"
SOURCE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
contract Box {
    uint256 public x; mapping(address => uint256) public held; address public owner = msg.sender;
    event Set(uint256 x);
    function set(uint256 v) external payable { x = v; held[msg.sender] += v; emit Set(v); }
    function env() external view returns (uint256, uint256, uint256, address, uint256, uint256, uint256) { return (block.number, block.timestamp, block.basefee, block.coinbase, block.prevrandao, block.gaslimit, block.blobbasefee); }
    function facts(address a) external view returns (uint256, uint256, bytes32) { return (a.balance, a.code.length, a.codehash); }
    function only() external view returns (uint256) { require(msg.sender == owner, "not owner"); return x; }
    function die() external { selfdestruct(payable(msg.sender)); }
}
contract Other { function x() external pure returns (uint256) { return 77; } }
"""
failed = 0


def rpc(url, method, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    reply = json.load(urllib.request.urlopen(urllib.request.Request(url, body, {"content-type": "application/json"}), timeout=20))
    return reply["result"] if "error" not in reply else {"error": reply["error"].get("data") or "error"}


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else f": {detail}"), flush=True)


def same(name, method, *params):
    a, b = rpc(ANVIL, method, *params), rpc(OURS, method, *params)
    check(name, a == b, f"anvil {str(a)[:300]}, stiletto {str(b)[:300]}")
    return b


def block_of(url, h):
    # anvil answers before the block is there.
    while not (r := rpc(url, "eth_getTransactionReceipt", h)):
        time.sleep(0.05)
    return rpc(url, "eth_getBlockByHash", r["blockHash"], False)


def sig(text):
    return subprocess.run(["cast", "calldata", *text], capture_output=True, text=True, check=True).stdout.strip()


def start(*argv):
    p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={k: v for k, v in os.environ.items() if k != "ETH_RPC_URL"})
    return p


def up(url):
    for _ in range(100):
        try:
            return rpc(url, "eth_chainId")
        except OSError:
            time.sleep(0.1)
    sys.exit(f"no answer from {url}")


tool = os.path.join(ROOT, "stiletto")
running = [start("anvil", "--port", str(PORT), "--hardfork", "osaka", "--silent"), start(tool, "node", "--empty", "--port", str(PORT + 1))]
try:
    with tempfile.TemporaryDirectory() as d:
        up(ANVIL), up(OURS)
        with open(os.path.join(d, "Box.sol"), "w") as f:
            f.write(SOURCE)
        made = json.loads(subprocess.run(["solc", "--combined-json", "bin,bin-runtime", "--evm-version", "cancun", "--optimize", os.path.join(d, "Box.sol")], capture_output=True, text=True, check=True).stdout)["contracts"]
        code = {k.split(":")[1]: v for k, v in made.items()}
        same("the accounts are the same", "eth_accounts")
        for url in (ANVIL, OURS):
            rpc(url, "evm_setNextBlockTimestamp", 2000000000)
            rpc(url, "eth_sendTransaction", {"from": ME, "data": "0x" + code["Box"]["bin"], "gas": "0x200000"})
        box = subprocess.run(["cast", "compute-address", ME, "--nonce", "0"], capture_output=True, text=True, check=True).stdout.split()[-1]
        for v in (5, 6, 0, 9):
            for url in (ANVIL, OURS):
                rpc(url, "eth_sendTransaction", {"from": ME, "to": box, "data": sig(["set(uint256)", str(v)]), "value": hex(v), "gas": "0x100000"})
        x, held, facts = sig(["x()"]), sig(["held(address)", ME]), sig(["facts(address)", box])

        # The state at each block, and that looking back changes nothing.
        for n in range(0, 6):
            at = hex(n)
            for what, data in (("x", x), ("held", held), ("facts", facts)):
                same(f"{what} at block {n}", "eth_call", {"to": box, "data": data}, at)
            same(f"balance at block {n}", "eth_getBalance", box, at)
            same(f"nonce at block {n}", "eth_getTransactionCount", ME, at)
            same(f"code at block {n}", "eth_getCode", box, at)
            same(f"slot at block {n}", "eth_getStorageAt", box, "0x0", at)
        for url in (ANVIL, OURS):
            rpc(url, "eth_sendTransaction", {"from": ME, "to": box, "data": sig(["die()"]), "gas": "0x100000"})
        same("the balance after a selfdestruct", "eth_getBalance", box, "latest")
        same("and before it", "eth_getBalance", box, "0x5")
        same("a write in the past is forgotten", "eth_call", {"from": ME, "to": box, "data": sig(["set(uint256)", "1"])}, "0x2")
        same("the newest state is still there", "eth_call", {"to": box, "data": x}, "latest")
        check("a block by its hash", rpc(OURS, "eth_call", {"to": box, "data": x}, {"blockHash": rpc(OURS, "eth_getBlockByNumber", "0x3", False)["hash"]}) == rpc(OURS, "eth_call", {"to": box, "data": x}, "0x3"))

        # Overrides.
        word = lambda n: "0x" + hex(n)[2:].zfill(64)
        for name, call, changes in (
            ("stateDiff", x, {box: {"stateDiff": {word(0): word(123)}}}),
            ("state", x, {box: {"state": {word(1): word(1)}}}),
            ("state keeps nothing else", held, {box: {"state": {word(0): word(1)}}}),
            ("code", x, {box: {"code": "0x" + code["Other"]["bin-runtime"]}}),
            ("code at an empty account", x, {"0x00000000000000000000000000000000000000aa": {"code": "0x" + code["Other"]["bin-runtime"]}}),
            ("balance", facts, {box: {"balance": "0x1234"}}),
            ("several", sig(["only()"]), {box: {"stateDiff": {word(2): "0x" + OTHER[2:].zfill(64), word(0): word(8)}}, OTHER: {"nonce": "0x5", "balance": "0x1"}}),
        ):
            to = list(changes)[0] if "empty" in name else box
            same(f"override: {name}", "eth_call", {"from": OTHER, "to": to, "data": call}, "latest", changes)
            same(f"override at block 2: {name}", "eth_call", {"from": OTHER, "to": to, "data": call}, "0x2", changes)
        same("overrides do not last", "eth_call", {"to": box, "data": x}, "latest")
        same("the block's fields", "eth_call", {"to": box, "data": sig(["env()"])}, "latest", {}, {"number": "0x64", "time": "0x77777777", "baseFee": "0x7", "feeRecipient": OTHER, "prevRandao": word(5), "gasLimit": "0x1c9c380", "blobBaseFee": "0x3"})
        unknown = rpc(OURS, "eth_call", {"to": box, "data": x}, "latest", {box: {"balanse": "0x1"}})
        check("an unknown field is refused", "error" in unknown, unknown)
        plain = rpc(OURS, "eth_estimateGas", {"from": OTHER, "to": box, "data": sig(["set(uint256)", "1"])}, "latest")
        check("overrides reach eth_estimateGas", rpc(OURS, "eth_estimateGas", {"from": OTHER, "to": box, "data": sig(["set(uint256)", "1"])}, "latest", {box: {"stateDiff": {word(0): word(1)}}}) != plain)
        traced = rpc(OURS, "debug_traceCall", {"to": box, "data": x}, "latest", {"tracer": "callTracer", "stateOverrides": {box: {"stateDiff": {word(0): word(123)}}}})
        check("overrides reach debug_traceCall", traced.get("output") == word(123), traced)

        # Signatures: anvil's are the same to the bit, since both make the nonce from the message.
        typed = {"types": {"EIP712Domain": [{"name": "name", "type": "string"}], "Mail": [{"name": "to", "type": "address"}, {"name": "n", "type": "uint256"}]}, "primaryType": "Mail", "domain": {"name": "T"}, "message": {"to": OTHER, "n": "7"}}
        same("eth_sign", "eth_sign", ME, "0x68656c6c6f")
        same("personal_sign", "personal_sign", "0x68656c6c6f", OTHER)
        same("eth_signTypedData_v4", "eth_signTypedData_v4", ME, typed)
        asked = {"from": OTHER, "to": ME, "value": "0x5", "gas": "0x5208", "nonce": "0x0", "maxFeePerGas": "0x77359400", "maxPriorityFeePerGas": "0x0"}
        raw = rpc(OURS, "eth_signTransaction", asked)
        h = rpc(OURS, "eth_sendRawTransaction", raw)
        check("a signed transaction is accepted", rpc(OURS, "eth_getTransactionReceipt", h)["status"] == "0x1", raw)
        check("anvil takes it too", rpc(ANVIL, "eth_sendRawTransaction", raw) == h, h)
        mine, theirs = (block_of(u, h) for u in (OURS, ANVIL))
        for root in ("transactionsRoot", "receiptsRoot"):
            check(f"{root} of the same block", mine[root] == theirs[root], f"{mine[root]} {theirs[root]}")
        h = rpc(OURS, "eth_sendTransaction", {"from": ME, "to": OTHER, "value": "0x1"})
        t = rpc(OURS, "eth_getTransactionByHash", h)
        check("what the node sends for its accounts is signed", int(t["r"], 16) > 0 and int(t["s"], 16) > 0, t)
        rpc(OURS, "anvil_setBalance", box, hex(10 ** 18))
        check("strangers may send", str(rpc(OURS, "eth_sendTransaction", {"from": box, "to": OTHER, "value": "0x0"}))[:2] == "0x")
        check("and cannot sign", "error" in rpc(OURS, "eth_sign", box, "0x00"))

        # Dumps, ours and anvil's, into a new chain.
        for name, url in (("stiletto", OURS), ("anvil", ANVIL)):
            path = os.path.join(d, name)
            with open(path, "w") as f:
                f.write(json.dumps(rpc(url, "anvil_dumpState")))
            p = start(tool, "node", "--empty", "--port", str(PORT + 2), "--load-state", path)
            try:
                up(NEW)
                for what, method, params in (("balance", "eth_getBalance", [ME]), ("nonce", "eth_getTransactionCount", [ME]), ("x", "eth_call", [{"to": box, "data": x}]), ("held", "eth_call", [{"to": box, "data": held}])):
                    a, b = rpc(url, method, *params, "latest"), rpc(NEW, method, *params, "latest")
                    check(f"{name}'s dump: {what}", a == b, f"{a} {b}")
                a, b = (rpc(u, "eth_getBlockByNumber", "latest", False)["stateRoot"] for u in (url, NEW))
                check(f"{name}'s dump: stateRoot", a == b, f"{a} {b}")
            finally:
                p.terminate()
                p.wait()

        # `stiletto call` takes the same JSON.
        run = subprocess.run([tool, "call", box, "x()(uint256)", "--rpc", OURS, "--overrides", json.dumps({box: {"stateDiff": {word(0): word(123)}}})], capture_output=True, text=True)
        check("stiletto call --overrides", "123" in run.stdout, run.stdout + run.stderr)
        run = subprocess.run([tool, "call", box, "env()(uint256,uint256,uint256,address,uint256,uint256,uint256)", "--rpc", OURS, "--block-overrides", '{"number": "0x64"}'], capture_output=True, text=True)
        check("stiletto call --block-overrides", "100" in run.stdout, run.stdout + run.stderr)
finally:
    for p in running:
        p.terminate()
        p.wait()
sys.exit(1 if failed else 0)
